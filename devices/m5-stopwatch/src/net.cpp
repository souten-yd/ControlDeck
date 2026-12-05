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
}  // namespace

void wifiBegin(const Settings &s) {
  if (WiFi.status() == WL_CONNECTED) return;
  WiFi.mode(WIFI_STA);
  WiFi.setSleep(true);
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

Reply talk(const Settings &s, const uint8_t *pcm, size_t bytes) {
  Reply r;
  HTTPClient http;
  if (!beginHttp(http, apiUrl(s, "/talk"))) {
    r.error = "ControlDeck の住所が正しくありません";
    return r;
  }
  http.setTimeout(65000);  // 認識と返事は数十秒かかることがある（HTTPClient の上限は 65535ms。16 bit）
  http.addHeader("Content-Type", "application/octet-stream");
  authorize(http, s);
  r.status = http.POST(const_cast<uint8_t *>(pcm), bytes);
  String resp = r.status > 0 ? http.getString() : String();
  http.end();
  if (r.status != 200) {
    r.error = detailOf(resp, r.status);
    return r;
  }
  JsonDocument doc;
  if (deserializeJson(doc, resp)) {
    r.error = "応答を読めません";
    return r;
  }
  r.said = String((const char *)(doc["said"] | ""));
  r.text = String((const char *)(doc["reply"] | ""));
  r.turn = String((const char *)(doc["turn"] | ""));
  r.chunks = doc["chunks"] | 0;
  r.rate = doc["sample_rate"] | SPEECH_RATE_DEFAULT;
  r.ok = r.text.length() > 0;
  if (!r.ok) r.error = "返事が空でした";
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
  HTTPClient http;
  if (!beginHttp(http, apiUrl(s, "/screenshot"))) return false;
  http.setTimeout(15000);
  http.addHeader("Content-Type", "image/png");
  authorize(http, s);
  int code = http.POST(const_cast<uint8_t *>(png), bytes);
  http.end();
  return code == 201;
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
  HTTPClient http;
  if (!beginHttp(http, apiUrl(s, "/turns/" + turn + "/speech/" + String(index)))) {
    error = "住所が正しくありません";
    return nullptr;
  }
  http.setTimeout(60000);  // 合成を待つ
  const char *want[] = {"X-Sample-Rate"};
  http.collectHeaders(want, 1);
  authorize(http, s);
  int code = http.GET();
  if (code != 200) {
    String resp = code > 0 ? http.getString() : String();
    error = detailOf(resp, code);
    http.end();
    return nullptr;
  }
  int size = http.getSize();
  if (size <= 0 || size > 1024 * 1024) {
    error = "読み上げの大きさが不正です";
    http.end();
    return nullptr;
  }
  if (http.hasHeader("X-Sample-Rate")) rate = http.header("X-Sample-Rate").toInt();
  int16_t *buf = (int16_t *)ps_malloc(size & ~1);
  if (!buf) {
    error = "メモリが足りません";
    http.end();
    return nullptr;
  }
  WiFiClient *stream = http.getStreamPtr();
  size_t got = 0, want_bytes = size & ~1;
  uint32_t last = millis();
  uint8_t *dst = (uint8_t *)buf;
  while (got < want_bytes && millis() - last < 20000) {
    int avail = stream->available();
    if (avail > 0) {
      int n = stream->readBytes(dst + got, min((size_t)avail, want_bytes - got));
      got += n;
      last = millis();
    } else if (!stream->connected()) {
      break;
    } else {
      delay(2);
    }
  }
  http.end();
  if (got < want_bytes) {
    free(buf);
    error = "読み上げの取得が途中で切れました";
    return nullptr;
  }
  samples = want_bytes / 2;
  return buf;
}
}  // namespace net
