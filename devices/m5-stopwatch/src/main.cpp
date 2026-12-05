// ControlDeck コンパニオン（M5Stack StopWatch / C152）。
// 待ち受け（時刻・要対応）→ 押して話す → 返事の表示と読み上げ。設計: docs/design-companion-stopwatch.md
#include <M5Unified.h>
#include <sys/time.h>
#include <time.h>
#include <vector>
#include "net.h"
#include "portal.h"
#include "store.h"

namespace {
constexpr int W = 466, CX = 233, CY = 233;
constexpr int ROWS = 7, ROW_H = 40, ROW_Y0 = 84;
constexpr int MAX_MSGS = 8;
constexpr uint32_t MIC_RATE = 16000;
constexpr size_t MAX_REC_SAMPLES = MIC_RATE * 20;   // 録音は 20 秒まで（PSRAM 640KB）
constexpr size_t MIC_CHUNK = 512;
constexpr uint32_t DIM_MS = 12000, SLEEP_MS = 45000, WIFI_OFF_MS = 15000, STATUS_EVERY_MS = 300000;

enum class Mode { Idle, Reader, Setup };

Settings cfg;
M5Canvas cv(&M5.Display);
Mode mode = Mode::Idle;
net::Status st;
struct Msg { String role, text; };
Msg msgs[MAX_MSGS];
int msgCount = 0, msgIndex = 0, page = 0;
std::vector<String> lines;
bool historyLoaded = false, screenOn = true, dimmed = false;
uint32_t lastActive = 0, lastStatusAt = 0, lastNetUse = 0, lastDraw = 0;
int connState = 0;  // 0 未確認 1 良好 2 失敗 3 鍵が無効
bool talkRequestedByButton = false;

const uint16_t C_BG = 0x0000, C_FG = 0xFFFF, C_DIM = 0x7BEF, C_ACCENT = 0x07FF, C_WARN = 0xFD20, C_ERR = 0xF800, C_OK = 0x07E0;

// ---------------------------------------------------------------- 時計

void setClock(uint32_t epoch, int offsetMin) {
  struct timeval tv = {(time_t)epoch, 0};
  settimeofday(&tv, nullptr);
  cfg.tzMin = offsetMin;
  store::save(cfg);
  if (M5.Rtc.isEnabled()) {
    time_t t = epoch;
    struct tm tmv;
    gmtime_r(&t, &tmv);
    M5.Rtc.setDateTime(&tmv);   // RTC は UTC で持つ
  }
}

void restoreClockFromRtc() {
  setenv("TZ", "UTC0", 1);
  tzset();
  if (!M5.Rtc.isEnabled()) return;
  m5::rtc_datetime_t dt;
  if (!M5.Rtc.getDateTime(&dt) || dt.date.year < 2024) return;
  struct tm tmv = {};
  tmv.tm_year = dt.date.year - 1900;
  tmv.tm_mon = dt.date.month - 1;
  tmv.tm_mday = dt.date.date;
  tmv.tm_hour = dt.time.hours;
  tmv.tm_min = dt.time.minutes;
  tmv.tm_sec = dt.time.seconds;
  struct timeval tv = {mktime(&tmv), 0};
  settimeofday(&tv, nullptr);
}

bool clockKnown() { return time(nullptr) > 1735689600; }  // 2025-01-01 以降

void localTm(struct tm &out) {
  time_t t = time(nullptr) + (time_t)cfg.tzMin * 60;
  gmtime_r(&t, &out);
}

// ---------------------------------------------------------------- 文字の折り返し（丸い画面の弦の幅に合わせる）

int rowWidth(int row) {
  int top = ROW_Y0 + row * ROW_H, bottom = top + ROW_H - 4;
  auto chord = [](int y) {
    int dy = y - CY;
    int r = CX - 4;
    return 2.0f * sqrtf((float)max(0, r * r - dy * dy));
  };
  return (int)min(chord(top), chord(bottom)) - 32;
}

int utf8Len(uint8_t c) { return c < 0x80 ? 1 : (c >> 5) == 6 ? 2 : (c >> 4) == 14 ? 3 : 4; }

void layout(const String &text) {
  lines.clear();
  cv.setFont(&fonts::lgfxJapanGothicP_28);
  String cur;
  int row = 0;
  size_t i = 0;
  while (i < text.length()) {
    if (text[i] == '\n') {
      lines.push_back(cur);
      cur = "";
      row = (int)lines.size() % ROWS;
      i++;
      continue;
    }
    int n = utf8Len((uint8_t)text[i]);
    String ch = text.substring(i, i + n);
    if (cur.length() && cv.textWidth(cur + ch) > rowWidth(row)) {
      lines.push_back(cur);
      cur = "";
      row = (int)lines.size() % ROWS;
    }
    cur += ch;
    i += n;
  }
  if (cur.length()) lines.push_back(cur);
}

int pageCount() { return max(1, ((int)lines.size() + ROWS - 1) / ROWS); }

// ---------------------------------------------------------------- 画面

void rim(float level01) {
  int a0 = 120, span = (int)(300 * constrain(level01, 0.0f, 1.0f));
  cv.drawArc(CX, CY, CX - 1, CX - 5, a0 + 0, a0 + 300, 0x2104);
  if (span > 0) cv.drawArc(CX, CY, CX - 1, CX - 5, a0, a0 + span, level01 < 0.2f ? C_ERR : C_OK);
}

void present() {
  M5.Display.startWrite();
  cv.pushSprite(0, 0);
  M5.Display.endWrite();
}

void drawIdle() {
  cv.fillSprite(C_BG);
  rim(M5.Power.getBatteryLevel() / 100.0f);
  struct tm t;
  localTm(t);
  char buf[32];
  cv.setTextColor(C_FG);
  cv.setTextDatum(top_center);
  if (clockKnown()) {
    snprintf(buf, sizeof(buf), "%02d:%02d", t.tm_hour, t.tm_min);
    cv.setFont(&fonts::DejaVu72);
    cv.drawString(buf, CX, 78);
    static const char *wd[] = {"日", "月", "火", "水", "木", "金", "土"};
    snprintf(buf, sizeof(buf), "%d月%d日(%s)", t.tm_mon + 1, t.tm_mday, wd[t.tm_wday]);
    cv.setFont(&fonts::lgfxJapanGothicP_28);
    cv.setTextColor(C_DIM);
    cv.drawString(buf, CX, 170);
  } else {
    cv.setFont(&fonts::lgfxJapanGothicP_28);
    cv.setTextColor(C_DIM);
    cv.drawString("時刻はつなぐと合います", CX, 120);
  }
  cv.setFont(&fonts::lgfxJapanGothicP_28);
  if (st.ok && st.attention > 0) {
    cv.setTextColor(C_WARN);
    snprintf(buf, sizeof(buf), "要対応 %d 件", st.attention);
    cv.drawString(buf, CX, 222);
    if (st.top.length()) {
      cv.setFont(&fonts::lgfxJapanGothicP_24);
      cv.setTextColor(C_FG);
      String top = st.top;
      while (top.length() > 3 && cv.textWidth(top) > 300) top.remove(top.length() - 3);  // UTF-8 の 1 字ぶん
      cv.drawString(top, CX, 262);
    }
  } else if (st.ok) {
    cv.setTextColor(C_OK);
    cv.drawString("要対応なし", CX, 222);
  }
  if (st.ok && st.jobs > 0) {
    cv.setFont(&fonts::lgfxJapanGothicP_24);
    cv.setTextColor(C_ACCENT);
    snprintf(buf, sizeof(buf), "実行中の仕事 %d", st.jobs);
    cv.drawString(buf, CX, 302);
  }
  // 接続の状態（小さな点と言葉）
  const char *label = connState == 1 ? "接続中" : connState == 2 ? "つながりません" : connState == 3 ? "鍵が無効です" : "";
  uint16_t color = connState == 1 ? C_OK : connState == 0 ? C_DIM : C_ERR;
  cv.fillCircle(CX - 70, 350, 6, color);
  cv.setFont(&fonts::lgfxJapanGothicP_24);
  cv.setTextColor(C_DIM);
  cv.setTextDatum(top_left);
  cv.drawString(label[0] ? label : (connState == 0 ? "未確認" : ""), CX - 56, 338);
  cv.setTextDatum(top_center);
  cv.setTextColor(C_ACCENT);
  cv.drawString(clockKnown() && connState != 3 ? "ボタンを押して話す" : "BtnB 長押しで設定", CX, 384);
  present();
}

void drawReader() {
  cv.fillSprite(C_BG);
  rim(M5.Power.getBatteryLevel() / 100.0f);
  const Msg &m = msgs[msgIndex];
  bool isErr = m.role == "error", isMe = m.role == "user";
  cv.setFont(&fonts::lgfxJapanGothicP_24);
  cv.setTextDatum(top_center);
  cv.setTextColor(isErr ? C_ERR : isMe ? C_ACCENT : C_OK);
  char head[48];
  snprintf(head, sizeof(head), "%s %d/%d", isErr ? "エラー" : isMe ? "あなた" : "アシスタント", msgIndex + 1, msgCount);
  cv.drawString(head, CX, 40);
  cv.setFont(&fonts::lgfxJapanGothicP_28);
  cv.setTextColor(C_FG);
  cv.setTextDatum(top_left);
  for (int r = 0; r < ROWS; r++) {
    int idx = page * ROWS + r;
    if (idx >= (int)lines.size()) break;
    int w = rowWidth(r);
    cv.drawString(lines[idx], CX - w / 2, ROW_Y0 + r * ROW_H);
  }
  cv.setTextDatum(top_center);
  cv.setFont(&fonts::lgfxJapanGothicP_24);
  cv.setTextColor(C_DIM);
  char foot[32];
  snprintf(foot, sizeof(foot), "%s%d/%d", pageCount() > 1 ? "▼ " : "", page + 1, pageCount());
  cv.drawString(foot, CX, 392);
  present();
}

void drawBanner(const char *title, const char *sub, uint16_t color, float level = -1) {
  cv.fillSprite(C_BG);
  rim(M5.Power.getBatteryLevel() / 100.0f);
  cv.setFont(&fonts::lgfxJapanGothicP_28);
  cv.setTextDatum(middle_center);
  cv.setTextColor(color);
  cv.drawString(title, CX, CY - 30);
  cv.setFont(&fonts::lgfxJapanGothicP_24);
  cv.setTextColor(C_DIM);
  cv.drawString(sub, CX, CY + 20);
  if (level >= 0) {
    int w = (int)(220 * constrain(level, 0.0f, 1.0f));
    cv.drawRoundRect(CX - 110, CY + 60, 220, 16, 8, C_DIM);
    cv.fillRoundRect(CX - 110, CY + 60, max(w, 4), 16, 8, color);
  }
  present();
}

void drawSetup() {
  cv.fillSprite(C_BG);
  cv.setTextDatum(top_center);
  cv.setFont(&fonts::lgfxJapanGothicP_28);
  cv.setTextColor(C_ACCENT);
  cv.drawString("設定ページ", CX, 60);
  cv.setFont(&fonts::lgfxJapanGothicP_24);
  cv.setTextColor(C_FG);
  cv.drawString("スマホの Wi-Fi で", CX, 112);
  cv.setTextColor(C_WARN);
  cv.drawString(portal::apName(), CX, 148);
  cv.setTextColor(C_FG);
  cv.drawString("パスワード", CX, 196);
  cv.setTextColor(C_WARN);
  cv.setFont(&fonts::lgfxJapanGothicP_28);
  cv.drawString(portal::apPassword(), CX, 228);
  cv.setFont(&fonts::lgfxJapanGothicP_24);
  cv.setTextColor(C_FG);
  cv.drawString("につなぎ、開いたページで入力", CX, 278);
  cv.setTextColor(C_DIM);
  cv.drawString(portal::lastMessage().c_str(), CX, 332);
  cv.drawString("(開かないときは 192.168.4.1)", CX, 368);
  present();
}

void show() {
  if (mode == Mode::Idle) drawIdle();
  else if (mode == Mode::Reader) drawReader();
  else drawSetup();
  lastDraw = millis();
}

// ---------------------------------------------------------------- 画面の電源

void wake() {
  lastActive = millis();
  if (!screenOn) {
    setCpuFrequencyMhz(240);
    M5.Display.wakeup();
    screenOn = true;
  }
  if (dimmed) {
    M5.Display.setBrightness(140);
    dimmed = false;
  }
}

void powerTick() {
  uint32_t idle = millis() - lastActive;
  if (mode == Mode::Setup) return;
  if (screenOn && !dimmed && idle > DIM_MS) {
    M5.Display.setBrightness(20);
    dimmed = true;
  }
  if (screenOn && idle > SLEEP_MS) {
    M5.Display.sleep();
    screenOn = false;
    mode = Mode::Idle;
  }
  if (net::wifiUp() && millis() - lastNetUse > WIFI_OFF_MS) net::wifiOff();
  if (!screenOn && !net::wifiUp() && getCpuFrequencyMhz() != 80) setCpuFrequencyMhz(80);
}

// ---------------------------------------------------------------- 返事・履歴

void addMsg(const String &role, const String &text) {
  if (msgCount == MAX_MSGS) {
    for (int i = 1; i < MAX_MSGS; i++) msgs[i - 1] = msgs[i];
    msgCount--;
  }
  msgs[msgCount++] = {role, text};
}

void openMsg(int index) {
  msgIndex = constrain(index, 0, max(0, msgCount - 1));
  page = 0;
  layout(msgs[msgIndex].text);
  mode = Mode::Reader;
}

void buzz(int ms, int level = 160) {
  M5.Power.setVibration(level);
  delay(ms);
  M5.Power.setVibration(0);
}

bool ensureNet(uint32_t timeoutMs) {
  setCpuFrequencyMhz(240);
  lastNetUse = millis();
  net::wifiBegin(cfg);
  bool ok = net::wifiWait(timeoutMs);
  lastNetUse = millis();
  return ok;
}

void refreshStatus(bool force = false) {
  if (!cfg.ready()) return;
  if (!force && lastStatusAt && millis() - lastStatusAt < STATUS_EVERY_MS) return;
  if (!ensureNet(12000)) {
    connState = 2;
    return;
  }
  net::Status s = net::status(cfg);
  lastNetUse = millis();
  lastStatusAt = millis();
  if (s.ok) {
    st = s;
    connState = 1;
    if (s.now > 1735689600) setClock(s.now, s.utcOffsetMin);
    if (!historyLoaded) {
      net::Message tmp[MAX_MSGS];
      int n = net::history(cfg, tmp, MAX_MSGS);
      msgCount = 0;
      for (int i = 0; i < n; i++) addMsg(tmp[i].role, tmp[i].text);
      historyLoaded = true;
    }
  } else {
    connState = s.status == 401 || s.status == 403 ? 3 : 2;
    st.ok = false;
    if (connState == 3) {
      addMsg("error", s.error);
    }
  }
}

// ---------------------------------------------------------------- 録音・送信・読み上げ

float levelOf(const int16_t *p, size_t n) {
  int32_t peak = 0;
  for (size_t i = 0; i < n; i++) peak = max(peak, (int32_t)abs((int)p[i]));
  return min(1.0f, peak / 12000.0f);
}

template <typename Held>
size_t record(int16_t *buf, Held held) {
  M5.Speaker.end();
  if (!M5.Mic.begin()) return 0;
  size_t idx = 0;
  uint32_t shown = 0, start = millis();
  while (held() && idx + MIC_CHUNK <= MAX_REC_SAMPLES) {
    M5.update();
    if (M5.Mic.isRecording() < 2) {
      M5.Mic.record(buf + idx, MIC_CHUNK, MIC_RATE);
      idx += MIC_CHUNK;
    }
    if (millis() - shown > 90 && idx >= 3 * MIC_CHUNK) {
      shown = millis();
      char sub[32];
      snprintf(sub, sizeof(sub), "%.1f 秒（離すと送ります）", (millis() - start) / 1000.0f);
      drawBanner("聞いています", sub, C_ACCENT, levelOf(buf + idx - 3 * MIC_CHUNK, MIC_CHUNK));
    }
    delay(1);
  }
  uint32_t guard = millis();
  while (M5.Mic.isRecording() && millis() - guard < 500) delay(2);
  M5.Mic.end();
  return idx;
}

// 読み上げ。次の区切りを取りながら鳴らす。ボタン B・タップで止める。A を押したら話し直す（talkRequestedByButton）
void speak(const net::Reply &r) {
  M5.Speaker.begin();
  M5.Speaker.setVolume(cfg.volume);
  int16_t *cur = nullptr;
  size_t curN = 0;
  uint32_t rate = r.rate;
  String err;
  bool stop = false;
  cur = net::speechChunk(cfg, r.turn, 0, curN, rate, err);
  for (int i = 0; i < r.chunks && cur && !stop; i++) {
    M5.Speaker.playRaw(cur, curN, rate, false, 1, 0, true);
    int16_t *next = nullptr;
    size_t nextN = 0;
    if (i + 1 < r.chunks) next = net::speechChunk(cfg, r.turn, i + 1, nextN, rate, err);
    lastNetUse = millis();
    while (M5.Speaker.isPlaying()) {
      M5.update();
      if (M5.BtnA.wasPressed()) {
        talkRequestedByButton = true;
        stop = true;
      }
      if (M5.BtnB.wasPressed() || M5.Touch.getDetail().wasClicked()) stop = true;
      if (stop) {
        M5.Speaker.stop();
        break;
      }
      delay(5);
    }
    free(cur);
    cur = next;
    curN = nextN;
  }
  if (cur) free(cur);
  M5.Speaker.end();
}

template <typename Held>
void talkTurn(Held held) {
  wake();
  setCpuFrequencyMhz(240);
  net::wifiBegin(cfg);   // しゃべっている間につなぐ
  int16_t *buf = (int16_t *)ps_malloc(MAX_REC_SAMPLES * sizeof(int16_t));
  if (!buf) {
    addMsg("error", "メモリが足りません");
    openMsg(msgCount - 1);
    return;
  }
  drawBanner("聞いています", "話してください", C_ACCENT, 0);
  size_t samples = record(buf, held);
  if (samples < MIC_RATE / 2) {
    free(buf);
    addMsg("error", samples == 0 ? "マイクを使えません" : "録音が短すぎます。押したまま話してください");
    openMsg(msgCount - 1);
    return;
  }
  drawBanner("考えています…", "聞き取って返事を作っています", C_WARN);
  if (!net::wifiWait(15000)) {
    free(buf);
    connState = 2;
    addMsg("error", "Wi-Fi につながりません。BtnB 長押しで設定を見直せます");
    openMsg(msgCount - 1);
    return;
  }
  net::Reply r = net::talk(cfg, (const uint8_t *)buf, samples * 2);
  free(buf);
  lastNetUse = millis();
  if (!r.ok) {
    connState = r.status == 401 || r.status == 403 ? 3 : (r.status > 0 ? 1 : 2);
    addMsg("error", r.error);
    openMsg(msgCount - 1);
    wake();
    return;
  }
  connState = 1;
  addMsg("user", r.said);
  addMsg("assistant", r.text);
  openMsg(msgCount - 1);
  buzz(120);   // 返事が来た
  wake();
  show();
  if (r.chunks > 0) speak(r);
  lastActive = millis();
}

// ---------------------------------------------------------------- 設定モード

void enterSetup() {
  wake();
  net::wifiOff();
  portal::begin(cfg);
  mode = Mode::Setup;
  M5.Display.setBrightness(140);
  show();
}

}  // namespace

void setup() {
  auto c = M5.config();
  c.internal_mic = true;
  c.internal_spk = true;
  c.output_power = false;
  M5.begin(c);
  M5.Display.setBrightness(140);
  cv.setColorDepth(16);
  cv.setPsram(true);
  cv.createSprite(M5.Display.width(), M5.Display.height());
  restoreClockFromRtc();
  store::load(cfg);
  lastActive = millis();
  if (M5.BtnB.isPressed() || !cfg.ready()) {
    enterSetup();
    return;
  }
  drawBanner("つないでいます…", cfg.name.c_str(), C_ACCENT);
  refreshStatus(true);
  show();
}

void loop() {
  M5.update();
  auto t = M5.Touch.getDetail();
  bool anyInput = M5.BtnA.isPressed() || M5.BtnB.isPressed() || t.isPressed();

  if (mode == Mode::Setup) {
    portal::loop();
    if (millis() - lastDraw > 1000) show();
    if (portal::finished()) {
      portal::end();
      delay(500);
      ESP.restart();
    }
    delay(5);
    return;
  }

  if (anyInput) {
    bool wasOff = !screenOn;
    wake();
    if (wasOff) {
      refreshStatus();
      show();
      return;   // 起こした入力は使わない（ボタンが話し始めなど意図しない動作にならないように）
    }
  }

  // 押して話す: A ボタン、または画面の長押し（押している間。離すと送る）
  if (M5.BtnA.wasPressed() || talkRequestedByButton) {
    talkRequestedByButton = false;
    talkTurn([] { M5.update(); return M5.BtnA.isPressed(); });
    show();
    return;
  }
  if (t.wasHold()) {
    talkTurn([] { M5.update(); return M5.Touch.getDetail().isPressed(); });
    show();
    return;
  }

  // 設定へ: B 長押し 3 秒（待ち受けのとき）
  if (mode == Mode::Idle && M5.BtnB.pressedFor(3000)) {
    enterSetup();
    return;
  }

  if (mode == Mode::Idle) {
    if (t.wasClicked() && msgCount > 0) {
      openMsg(msgCount - 1);
      show();
    } else if (M5.BtnB.wasClicked() && msgCount > 0) {
      openMsg(msgCount - 1);
      show();
    } else if (screenOn && (millis() - lastDraw > 20000)) {
      show();   // 時刻を進める（暗いあいだは 20 秒ごと）
    } else if (screenOn && !dimmed && millis() - lastDraw > 5000) {
      show();
    }
  } else if (mode == Mode::Reader) {
    bool changed = false;
    if (M5.BtnB.wasClicked() || t.wasClicked()) {
      if (page + 1 < pageCount()) page++;
      else mode = Mode::Idle;
      changed = true;
    } else if (t.wasFlicked() || t.wasDragged()) {
      int dx = t.distanceX(), dy = t.distanceY();
      if (abs(dy) >= abs(dx) && abs(dy) > 40) {
        if (dy < 0 && page + 1 < pageCount()) page++;
        else if (dy > 0 && page > 0) page--;
        changed = true;
      } else if (abs(dx) > 60) {
        openMsg(dx > 0 ? msgIndex - 1 : msgIndex + 1);   // 右へ: 前の発言、左へ: 次の発言
        changed = true;
      }
    }
    if (changed) show();
    if (millis() - lastActive > 25000) {   // 見終わったら待ち受けへ
      mode = Mode::Idle;
      show();
    }
  }

  powerTick();
  delay(screenOn ? 10 : 30);
}
