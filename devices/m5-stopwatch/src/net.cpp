#include "net.h"
#include <HTTPClient.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <Update.h>
#include <mbedtls/sha256.h>

namespace net {
namespace {
WiFiClient plain;
WiFiClientSecure secure;

bool beginHttp(HTTPClient &http, const String &url) {
  if (url.startsWith("https://")) {
    secure.setInsecure();  // LAN 内の自己署名を想定。固定（ピン留め）は未対応（docs/design-companion-stopwatch.md）
    return http.begin(secure, url);
  }
  return http.begin(plain, url);
}

String apiUrl(const Settings &s, const String &path) { return s.url + "/api/v1/companion/device" + path; }

String detailOf(const String &body, int code) {
  JsonDocument doc;
  if (!deserializeJson(doc, body) && doc["detail"].is<const char *>()) return String((const char *)doc["detail"]);
  if (code <= 0) return String("通信できません（") + HTTPClient::errorToString(code) + "）";
  return String("エラー ") + code;
}

void authorize(HTTPClient &http, const Settings &s) {
  http.addHeader("Authorization", "Bearer " + s.key);
  http.addHeader("User-Agent", String("ControlDeckCompanion/") + FIRMWARE);
  http.addHeader("X-Firmware", FIRMWARE);   // 名乗った版を ControlDeck が控える（画面の「今の版」）
}

// 送る本文を小分けに読むための入れ物（HTTPClient が 1 回に TCP の大きさずつ書く）。
class MemStream : public Stream {
 public:
  MemStream(const uint8_t *p, size_t n) : p_(p), n_(n) {}
  int available() override { return (int)(n_ - i_); }
  int read() override { return i_ < n_ ? p_[i_++] : -1; }
  int peek() override { return i_ < n_ ? p_[i_] : -1; }
  size_t readBytes(char *buf, size_t len) override {
    size_t k = min(len, n_ - i_);
    memcpy(buf, p_ + i_, k);
    i_ += k;
    return k;
  }
  size_t write(uint8_t) override { return 0; }
  void flush() override {}
 private:
  const uint8_t *p_;
  size_t n_, i_ = 0;
};

// 返事を受ける前に切れた失敗（相手に届いていない）だけ、1 回送り直してよい。
bool notDelivered(int code) {
  return code == HTTPC_ERROR_CONNECTION_REFUSED || code == HTTPC_ERROR_SEND_HEADER_FAILED ||
         code == HTTPC_ERROR_SEND_PAYLOAD_FAILED || code == HTTPC_ERROR_NOT_CONNECTED;
}

// 大きな本文の POST。省電力の Wi-Fi で一度に書くと send payload failed になる（0.3.1 の診断で 3 回）。
// 小分けに書き、届く前に切れたときだけ 1 回送り直す。resp に返事の本文を入れる。
int postBytes(const Settings &s, const String &path, const char *type, const uint8_t *data, size_t bytes,
              uint32_t timeoutMs, String *resp) {
  int code = HTTPC_ERROR_CONNECTION_REFUSED;
  for (int attempt = 0; attempt < 2; attempt++) {
    if (attempt) delay(400);
    HTTPClient http;
    if (!beginHttp(http, apiUrl(s, path))) return HTTPC_ERROR_CONNECTION_REFUSED;
    http.setTimeout(timeoutMs);
    http.addHeader("Content-Type", type);
    authorize(http, s);
    MemStream body(data, bytes);
    code = http.sendRequest("POST", &body, bytes);
    if (resp) *resp = code > 0 ? http.getString() : String();
    http.end();
    if (!notDelivered(code)) break;
  }
  return code;
}

// 本文を PSRAM へ小分けに読む（Content-Length が分かるものだけ。maxBytes を超えるものは断る）。
// 返事のヘッダ X-Sample-Rate・X-Chunks・X-Center-Id を拾う。失敗は nullptr と error。
uint8_t *getBody(const Settings &s, const String &path, size_t maxBytes, uint32_t timeoutMs, size_t &len, uint32_t *rate,
                 int *chunks, long *center, String &error) {
  HTTPClient http;
  if (!beginHttp(http, apiUrl(s, path))) {
    error = "住所が正しくありません";
    return nullptr;
  }
  http.setTimeout(timeoutMs);
  const char *want[] = {"X-Sample-Rate", "X-Chunks", "X-Center-Id"};
  http.collectHeaders(want, 3);
  authorize(http, s);
  int code = http.GET();
  if (code != 200) {
    String resp = code > 0 ? http.getString() : String();
    error = detailOf(resp, code);
    http.end();
    return nullptr;
  }
  int size = http.getSize();
  if (size <= 0 || (size_t)size > maxBytes) {
    error = "応答の大きさが不正です";
    http.end();
    return nullptr;
  }
  if (rate && http.hasHeader("X-Sample-Rate")) *rate = http.header("X-Sample-Rate").toInt();
  if (chunks && http.hasHeader("X-Chunks")) *chunks = http.header("X-Chunks").toInt();
  if (center && http.hasHeader("X-Center-Id")) *center = http.header("X-Center-Id").toInt();
  uint8_t *buf = (uint8_t *)ps_malloc(size);
  if (!buf) {
    error = "メモリが足りません";
    http.end();
    return nullptr;
  }
  WiFiClient *stream = http.getStreamPtr();
  size_t got = 0;
  uint32_t last = millis();
  while (got < (size_t)size && millis() - last < 20000) {
    int avail = stream->available();
    if (avail > 0) {
      got += stream->readBytes(buf + got, min((size_t)avail, (size_t)size - got));
      last = millis();
    } else if (!stream->connected()) {
      break;
    } else {
      delay(2);
    }
  }
  http.end();
  if (got < (size_t)size) {
    free(buf);
    error = "取得が途中で切れました";
    return nullptr;
  }
  len = size;
  return buf;
}

// JSON を GET して doc に読む。失敗は理由を error に（ControlDeck の detail をそのまま）。
bool getJson(const Settings &s, const String &path, JsonDocument &doc, String &error) {
  HTTPClient http;
  if (!beginHttp(http, apiUrl(s, path))) {
    error = "住所が正しくありません";
    return false;
  }
  http.setTimeout(30000);   // Noesis の読みを待つ
  authorize(http, s);
  int code = http.GET();
  String resp = code > 0 ? http.getString() : String();
  http.end();
  if (code != 200) {
    error = detailOf(resp, code);
    return false;
  }
  if (deserializeJson(doc, resp)) {
    error = "応答を読めません";
    return false;
  }
  return true;
}

String urlEncode(const String &v) {
  static const char *hex = "0123456789ABCDEF";
  String out;
  for (size_t i = 0; i < v.length(); i++) {
    uint8_t c = v[i];
    if (isalnum(c) || c == '-' || c == '_' || c == '.' || c == '~') out += (char)c;
    else {
      out += '%';
      out += hex[c >> 4];
      out += hex[c & 15];
    }
  }
  return out;
}
}  // namespace

void wifiBegin(const Settings &s) {
  if (WiFi.status() == WL_CONNECTED) return;
  WiFi.mode(WIFI_STA);
  WiFi.setSleep(false);  // 使うときだけ点け、15 秒で切る（wifiOff）。省電力のままだと大きな送信が失敗する
  WiFi.begin(s.ssid.c_str(), s.wifiPass.c_str());
}

bool wifiUp() { return WiFi.status() == WL_CONNECTED; }

bool wifiWait(uint32_t timeoutMs) {
  uint32_t start = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - start < timeoutMs) delay(50);
  return WiFi.status() == WL_CONNECTED;
}

void wifiOff() {
  WiFi.disconnect(true, false);
  WiFi.mode(WIFI_OFF);
}

bool pair(const Settings &s, const String &code, String &keyOut, String &error) {
  HTTPClient http;
  if (!beginHttp(http, apiUrl(s, "/pair"))) {
    error = "ControlDeck の住所が正しくありません";
    return false;
  }
  http.setTimeout(15000);
  http.addHeader("Content-Type", "application/json");
  JsonDocument req;
  req["code"] = code;
  req["name"] = s.name;
  req["firmware"] = FIRMWARE;
  String body;
  serializeJson(req, body);
  int status = http.POST(body);
  String resp = status > 0 ? http.getString() : String();
  http.end();
  if (status != 201) {
    error = detailOf(resp, status);
    return false;
  }
  JsonDocument doc;
  if (deserializeJson(doc, resp) || !doc["key"].is<const char *>()) {
    error = "応答を読めません";
    return false;
  }
  keyOut = String((const char *)doc["key"]);
  return true;
}

// talk・approve・result の返事（同じ形）を読む
void parseReply(int status, const String &resp, Reply &r) {
  r.status = status;
  if (status != 200) {
    r.error = detailOf(resp, status);
    return;
  }
  JsonDocument doc;
  if (deserializeJson(doc, resp)) {
    r.error = "応答を読めません";
    return;
  }
  r.said = String((const char *)(doc["said"] | ""));
  r.text = String((const char *)(doc["reply"] | ""));
  r.turn = String((const char *)(doc["turn"] | ""));
  r.state = String((const char *)(doc["state"] | "done"));
  r.chunks = doc["chunks"] | 0;
  r.rate = doc["sample_rate"] | SPEECH_RATE_DEFAULT;
  if (doc["approval"].is<JsonObject>()) {
    r.approvalId = String((const char *)(doc["approval"]["id"] | ""));
    r.approvalText = String((const char *)(doc["approval"]["text"] | ""));
  }
  r.ok = r.text.length() > 0;
  if (!r.ok) r.error = "返事が空でした";
}

Reply talk(const Settings &s, const uint8_t *pcm, size_t bytes) {
  Reply r;
  String resp;
  int code = postBytes(s, "/talk", "application/octet-stream", pcm, bytes, 120000, &resp);  // 認識と返事は数十秒かかることがある
  parseReply(code, resp, r);
  return r;
}

Reply approve(const Settings &s, const String &id, const char *decision) {
  Reply r;
  String resp, body;
  JsonDocument req;
  req["id"] = id;
  req["decision"] = decision;
  serializeJson(req, body);
  int code = postBytes(s, "/approve", "application/json", (const uint8_t *)body.c_str(), body.length(), 70000, &resp);  // 続きを最大 40 秒待つ
  parseReply(code, resp, r);
  return r;
}

Reply result(const Settings &s) {
  Reply r;
  String resp;
  static const uint8_t empty[] = {'{', '}'};
  int code = postBytes(s, "/result", "application/json", empty, 2, 30000, &resp);
  parseReply(code, resp, r);
  return r;
}

Status status(const Settings &s) {
  Status st;
  HTTPClient http;
  if (!beginHttp(http, apiUrl(s, "/status"))) {
    st.error = "住所が正しくありません";
    return st;
  }
  http.setTimeout(10000);
  authorize(http, s);
  st.status = http.GET();
  String resp = st.status > 0 ? http.getString() : String();
  http.end();
  if (st.status != 200) {
    st.error = detailOf(resp, st.status);
    return st;
  }
  JsonDocument doc;
  if (deserializeJson(doc, resp)) {
    st.error = "応答を読めません";
    return st;
  }
  st.now = doc["now"] | 0;
  st.utcOffsetMin = doc["utc_offset_min"] | 540;
  st.attention = doc["attention"]["total"] | 0;
  st.top = String((const char *)(doc["attention"]["top"] | ""));
  st.jobs = doc["jobs_running"] | 0;
  st.lastReply = String((const char *)(doc["last_reply"] | ""));
  st.speech = doc["speech"] | false;
  st.shotRequested = doc["shot_requested"] | false;
  st.unreadReady = doc["unread"]["ready"] | false;
  st.unreadPending = doc["unread"]["pending"] | false;
  if (doc["unread"]["approval"].is<JsonObject>()) {
    st.approvalId = String((const char *)(doc["unread"]["approval"]["id"] | ""));
    st.approvalText = String((const char *)(doc["unread"]["approval"]["text"] | ""));
  }
  if (doc["firmware"].is<JsonObject>()) {
    st.fw.available = true;
    st.fw.version = String((const char *)(doc["firmware"]["version"] | ""));
    st.fw.sha256 = String((const char *)(doc["firmware"]["sha256"] | ""));
    st.fw.size = doc["firmware"]["size"] | 0;
    st.fw.force = doc["firmware"]["force"] | false;
    if (!st.fw.version.length() || st.fw.sha256.length() != 64 || st.fw.size < 65536) st.fw = FwOffer();
  }
  st.ok = true;
  return st;
}

int history(const Settings &s, Message *out, int maxCount) {
  HTTPClient http;
  if (!beginHttp(http, apiUrl(s, "/history"))) return 0;
  http.setTimeout(10000);
  authorize(http, s);
  int code = http.GET();
  String resp = code > 0 ? http.getString() : String();
  http.end();
  if (code != 200) return 0;
  JsonDocument doc;
  if (deserializeJson(doc, resp)) return 0;
  JsonArray arr = doc["messages"].as<JsonArray>();
  int n = 0, total = arr.size(), skip = total > maxCount ? total - maxCount : 0, i = 0;
  for (JsonObject m : arr) {
    if (i++ < skip) continue;
    if (n >= maxCount) break;
    out[n].role = String((const char *)(m["role"] | ""));
    out[n].text = String((const char *)(m["text"] | ""));
    n++;
  }
  return n;
}

bool postDiag(const Settings &s, const String &json) {
  HTTPClient http;
  if (!beginHttp(http, apiUrl(s, "/diag"))) return false;
  http.setTimeout(10000);
  http.addHeader("Content-Type", "application/json");
  authorize(http, s);
  int code = http.POST(json);
  http.end();
  return code == 202;
}

bool postScreenshot(const Settings &s, const uint8_t *png, size_t bytes) {
  return postBytes(s, "/screenshot", "image/png", png, bytes, 15000, nullptr) == 201;
}

bool downloadFirmware(const Settings &s, const FwOffer &offer, void (*progress)(float), String &error) {
  HTTPClient http;
  if (!beginHttp(http, apiUrl(s, "/firmware/bin"))) {
    error = "住所が正しくありません";
    return false;
  }
  http.setTimeout(30000);
  authorize(http, s);
  int code = http.GET();
  if (code != 200) {
    String resp = code > 0 ? http.getString() : String();
    error = detailOf(resp, code);
    http.end();
    return false;
  }
  int size = http.getSize();
  if (size <= 0 || (size_t)size != offer.size) {
    error = "ファームウェアの大きさが知らされた値と違います";
    http.end();
    return false;
  }
  if (!Update.begin(size, U_FLASH)) {   // ota の空いている面へ（いま動いている面は触らない）
    error = String("書き込み先を開けません: ") + Update.errorString();
    http.end();
    return false;
  }
  mbedtls_sha256_context ctx;
  mbedtls_sha256_init(&ctx);
  mbedtls_sha256_starts(&ctx, 0);
  WiFiClient *stream = http.getStreamPtr();
  static uint8_t buf[2048];
  size_t got = 0;
  uint32_t last = millis();
  bool ok = true;
  while (got < (size_t)size) {
    int avail = stream->available();
    if (avail > 0) {
      int n = stream->readBytes(buf, min((size_t)avail, min(sizeof(buf), (size_t)size - got)));
      if (n <= 0) continue;
      mbedtls_sha256_update(&ctx, buf, n);
      if (Update.write(buf, n) != (size_t)n) {
        error = String("書き込みに失敗: ") + Update.errorString();
        ok = false;
        break;
      }
      got += n;
      last = millis();
      if (progress) progress((float)got / size);
    } else if (!stream->connected() || millis() - last > 20000) {
      error = "取得が途中で切れました";
      ok = false;
      break;
    } else {
      delay(2);
    }
  }
  http.end();
  uint8_t digest[32];
  mbedtls_sha256_finish(&ctx, digest);
  mbedtls_sha256_free(&ctx);
  if (ok) {
    char hex[65];
    for (int i = 0; i < 32; i++) sprintf(hex + i * 2, "%02x", digest[i]);
    if (!String(hex).equalsIgnoreCase(offer.sha256)) {
      error = "sha256 が合いません（破棄しました）";
      ok = false;
    }
  }
  if (!ok) {
    Update.abort();    // 切り替えない。いまの面のまま
    return false;
  }
  if (!Update.end(false)) {   // 画像の検査に通ったときだけ、次の起動の面を切り替える
    error = String("画像の検査に失敗: ") + Update.errorString();
    return false;
  }
  return true;
}

int16_t *speechChunk(const Settings &s, const String &turn, int index, size_t &samples, uint32_t &rate, String &error) {
  size_t len = 0;
  uint8_t *buf = getBody(s, "/turns/" + turn + "/speech/" + String(index), 1024 * 1024, 60000, len, &rate, nullptr, nullptr, error);  // 合成を待つ
  if (!buf) return nullptr;
  samples = len / 2;
  return (int16_t *)buf;
}

int16_t *newsSpeech(const Settings &s, int articleId, int index, size_t &samples, uint32_t &rate, int &chunks, String &error) {
  size_t len = 0;
  uint8_t *buf = getBody(s, "/news/" + String(articleId) + "/speech?n=" + String(index), 1024 * 1024, 60000, len, &rate, &chunks, nullptr, error);
  if (!buf) return nullptr;
  samples = len / 2;
  return (int16_t *)buf;
}

uint8_t *kgmapPng(const Settings &s, const String &entity, size_t &len, long &centerId, String &error) {
  String path = "/kgmap";
  if (entity.length()) path += "?entity=" + urlEncode(entity);
  return getBody(s, path, 200 * 1024, 40000, len, nullptr, nullptr, &centerId, error);   // Noesis の読みと描画を待つ
}

int news(const Settings &s, NewsItem *out, int maxCount, String &error) {
  JsonDocument doc;
  if (!getJson(s, "/news?limit=" + String(maxCount), doc, error)) return -1;
  int n = 0;
  for (JsonObject it : doc["items"].as<JsonArray>()) {
    if (n >= maxCount) break;
    out[n].id = it["id"] | 0;
    out[n].headline = String((const char *)(it["headline"] | ""));
    out[n].source = String((const char *)(it["source"] | ""));
    out[n].when = String((const char *)(it["when"] | ""));
    out[n].summary = String((const char *)(it["summary"] | ""));
    if (out[n].id > 0 && out[n].headline.length()) n++;
  }
  if (n == 0) error = "いまのニュースはありません";
  return n;
}

int kgNeighbors(const Settings &s, long centerId, Neighbor *out, int maxCount, String &centerName, String &error) {
  JsonDocument doc;
  if (!getJson(s, "/kgmap/neighbors?entity=" + String(centerId), doc, error)) return -1;
  centerName = String((const char *)(doc["center"]["name"] | ""));
  int n = 0;
  for (JsonObject it : doc["neighbors"].as<JsonArray>()) {
    if (n >= maxCount) break;
    out[n].id = it["id"] | 0L;
    out[n].name = String((const char *)(it["name"] | ""));
    out[n].rel = String((const char *)(it["rel_label"] | ""));
    if (out[n].id > 0) n++;
  }
  if (n == 0) error = "つながる物はまだありません";
  return n;
}
}  // namespace net
