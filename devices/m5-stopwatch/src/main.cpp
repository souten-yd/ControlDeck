// ControlDeck コンパニオン（M5Stack StopWatch / C152）。
// 待ち受け（時刻・要対応）→ 押して話す → 返事の表示と読み上げ。設計: docs/design-companion-stopwatch.md
#include <M5Unified.h>
#include <ArduinoJson.h>
#include <WiFi.h>
#include <esp_core_dump.h>
#include <esp_ota_ops.h>
#include <esp_system.h>
#include <sys/time.h>
#include <time.h>
#include <functional>
#include <vector>
#include "net.h"
#include "portal.h"
#include "store.h"

// OTA の巻き戻し: Arduino の既定は起動直後に「正常」と印を付けてしまうので、自分で印を付ける（下の validateOta）。
// 新しい面が起動して印を付ける前に再起動（クラッシュ・電源断・ウォッチドッグ）すると、ブートローダーが前の面へ戻す。
bool verifyRollbackLater() { return true; }

namespace {
constexpr int W = 466, CX = 233, CY = 233;
constexpr int ROWS = 7, ROW_H = 40, ROW_Y0 = 84;
constexpr int MAX_MSGS = 8;
constexpr uint32_t MIC_RATE = 16000;
constexpr size_t MAX_REC_SAMPLES = MIC_RATE * 20;   // 録音は 20 秒まで（PSRAM 640KB）
constexpr size_t MIC_CHUNK = 512;
constexpr uint32_t WIFI_OFF_MS = 15000, STATUS_EVERY_MS = 300000, STATUS_WAIT_MS = 30000;

enum class Mode { Idle, Reader, Setup, News, Map, MapList, Approve, Menu };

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
bool pendingVerify = false;   // OTA で入った版が、まだ「正常」と確かめられていない
String otaFailedVersion;

// ---- Noesis のニュースと知識の地図（0.4.0）
constexpr int MAX_NEWS = 8, MAX_NB = 12, NB_ROWS = 6;
constexpr uint32_t NEWS_KEEP_MS = 300000, BROWSE_IDLE_MS = 40000;
net::NewsItem news[MAX_NEWS];
int newsCount = 0, newsIndex = 0, newsTitleLines = 0;
uint32_t newsAt = 0;
uint8_t *mapPng = nullptr;     // 今出している地図の PNG（PSRAM。出し直しに使う。待ち受けへ戻るとき捨てる）
size_t mapLen = 0;
long mapCenter = 0;
net::Neighbor nbs[MAX_NB];
int nbCount = 0, nbPage = 0;
String nbCenterName;

// ---- 承認と裏の仕事（#984）。state が approval なら「はい／いいえ」の画面、accepted なら裏で続く
String apId, apText, apNotified;   // 承認待ち（id が空なら無い）・知らせ済みの id
bool bgPending = false;            // 裏の仕事の結果待ち（待つあいだは状態を 30 秒ごとに見る）
bool readyNotified = false;

// ---- 設定アプリ（A+B を 1 秒押し続ける。0.4.1）
enum class MenuView { List, Info, Confirm };
MenuView menuView = MenuView::List;
int menuPage = 0, confirmAction = 0;   // confirmAction: 0 ペアリングをやり直す・1 再起動
String infoRows[7];
constexpr int MENU_ROWS = 6, MENU_ITEMS = 10;
const uint8_t BRIGHT_LV[5] = {30, 60, 100, 140, 200};
const uint8_t VOLUME_LV[5] = {40, 90, 140, 200, 255};
const uint16_t DIM_LV[5] = {5, 12, 30, 60, 120};   // 暗くなるまでの秒。画面を消すのは +33 秒（既定 12→45 の比）
uint32_t dimMs() { return (uint32_t)cfg.dimSec * 1000; }
uint32_t sleepMs() { return (uint32_t)cfg.sleepSec * 1000; }
int brightVal() { return BRIGHT_LV[constrain((int)cfg.bright, 1, 5) - 1]; }

// ---- 診断（ControlDeck へ状態の更新のついでに送る。docs/design-companion-stopwatch.md 8 章）
struct ErrEntry {
  uint32_t t;
  char m[80];
};
ErrEntry errRing[50];
int errCount = 0;           // 入れた総数（リングは古いものから上書き）
struct DiagState {
  uint32_t wifiConnectMs = 0;
  int wifiFail = 0;
  uint32_t recMs = 0;
  int recPeak = 0;
  int recSent = -1;         // -1 まだ / 0 失敗 / 1 成功
  int playOk = -1;
  int playChunksOk = 0, playChunksTotal = 0;
  String ota = "none";
  String panicJson;         // 起動時に読んだ前回のクラッシュの要約（送ったら消す）
} dg;
bool shotPending = false;

void logErr(const String &text) {
  ErrEntry &e = errRing[errCount % 50];
  e.t = millis() / 1000;
  strlcpy(e.m, text.c_str(), sizeof(e.m));
  errCount++;
}

const char *resetName() {
  switch (esp_reset_reason()) {
    case ESP_RST_POWERON: return "poweron";
    case ESP_RST_SW: return "software";
    case ESP_RST_PANIC: return "panic";
    case ESP_RST_INT_WDT: return "int_wdt";
    case ESP_RST_TASK_WDT: return "task_wdt";
    case ESP_RST_WDT: return "wdt";
    case ESP_RST_DEEPSLEEP: return "deepsleep";
    case ESP_RST_BROWNOUT: return "brownout";
    default: return "other";
  }
}

void readCoredump() {
  if (esp_core_dump_image_check() != ESP_OK) return;
  auto *sum = (esp_core_dump_summary_t *)calloc(1, sizeof(esp_core_dump_summary_t));
  if (!sum) return;
  if (esp_core_dump_get_summary(sum) == ESP_OK) {
    JsonDocument d;
    d["task"] = (const char *)sum->exc_task;
    char pc[12];
    snprintf(pc, sizeof(pc), "0x%08x", (unsigned)sum->exc_pc);
    d["pc"] = pc;
    JsonArray bt = d["bt"].to<JsonArray>();
    for (uint32_t i = 0; i < sum->exc_bt_info.depth && i < 12; i++) {
      char a[12];
      snprintf(a, sizeof(a), "0x%08x", (unsigned)sum->exc_bt_info.bt[i]);
      bt.add(a);
    }
    serializeJson(d, dg.panicJson);
  }
  free(sum);
}      // 失敗した版は、再起動か「更新する」まで繰り返さない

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

void layoutMore(const String &text) {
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

void layout(const String &text) {
  lines.clear();
  layoutMore(text);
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
  if (st.ok && apId.length()) {
    cv.setFont(&fonts::lgfxJapanGothicP_20);
    cv.setTextColor(C_WARN);
    cv.drawString("承認待ち・タップで開く", CX, 376);
    cv.setFont(&fonts::lgfxJapanGothicP_24);
  } else if (st.ok && st.unreadReady) {
    cv.setFont(&fonts::lgfxJapanGothicP_20);
    cv.setTextColor(C_WARN);
    cv.drawString("結果があります・タップで読む", CX, 376);
    cv.setFont(&fonts::lgfxJapanGothicP_24);
  } else {
    cv.drawString(clockKnown() && connState != 3 ? "ボタンを押して話す" : "BtnB 長押しで設定", CX, 372);
  }
  if (cfg.ready() && connState != 3) {
    cv.setFont(&fonts::lgfxJapanGothicP_20);
    cv.setTextColor(C_DIM);
    cv.drawString("← ニュース　地図 →", CX, 398);   // 左右のスワイプ
    cv.setFont(&fonts::lgfxJapanGothicP_16);
    cv.drawString("A+B 長押しで設定", CX, 421);
  }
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

void drawNews() {
  cv.fillSprite(C_BG);
  rim(M5.Power.getBatteryLevel() / 100.0f);
  const net::NewsItem &n = news[newsIndex];
  cv.setFont(&fonts::lgfxJapanGothicP_24);
  cv.setTextDatum(top_center);
  cv.setTextColor(C_ACCENT);
  char head[32];
  snprintf(head, sizeof(head), "ニュース %d/%d", newsIndex + 1, newsCount);
  cv.drawString(head, CX, 40);
  cv.setFont(&fonts::lgfxJapanGothicP_28);
  cv.setTextDatum(top_left);
  for (int r = 0; r < ROWS; r++) {
    int idx = page * ROWS + r;
    if (idx >= (int)lines.size()) break;
    cv.setTextColor(idx < newsTitleLines ? C_FG : C_DIM);   // 見出しは白・要約は薄く
    cv.drawString(lines[idx], CX - rowWidth(r) / 2, ROW_Y0 + r * ROW_H);
  }
  cv.setTextDatum(top_center);
  cv.setFont(&fonts::lgfxJapanGothicP_24);
  cv.setTextColor(C_DIM);
  String foot = n.source;
  while (foot.length() > 3 && cv.textWidth(foot) > 150) foot.remove(foot.length() - 3);
  foot += " " + n.when + (pageCount() > 1 ? " ▼" : "");
  cv.drawString(foot, CX, 392);
  present();
}

void drawMap() {
  cv.fillSprite(C_BG);
  if (mapPng) cv.drawPng(mapPng, mapLen, 0, 0);
  present();
}

void drawMapList() {
  cv.fillSprite(C_BG);
  rim(M5.Power.getBatteryLevel() / 100.0f);
  cv.setFont(&fonts::lgfxJapanGothicP_24);
  cv.setTextDatum(top_center);
  cv.setTextColor(C_ACCENT);
  String head = nbCenterName;
  while (head.length() > 3 && cv.textWidth(head) > 250) head.remove(head.length() - 3);
  cv.drawString(head, CX, 40);
  cv.setFont(&fonts::lgfxJapanGothicP_28);
  cv.setTextDatum(top_left);
  cv.setTextColor(C_FG);
  for (int r = 0; r < NB_ROWS; r++) {
    int idx = nbPage * NB_ROWS + r;
    if (idx >= nbCount) break;
    String name = nbs[idx].name;
    int w = rowWidth(r);
    while (name.length() > 3 && cv.textWidth(name) > w) name.remove(name.length() - 3);
    cv.drawString(name, CX - w / 2, ROW_Y0 + r * ROW_H);
  }
  cv.setTextDatum(top_center);
  cv.setFont(&fonts::lgfxJapanGothicP_24);
  cv.setTextColor(C_DIM);
  int pages = max(1, (nbCount + NB_ROWS - 1) / NB_ROWS);
  char foot[40];
  snprintf(foot, sizeof(foot), "選ぶと移ります %s%d/%d", pages > 1 ? "▼ " : "", nbPage + 1, pages);
  cv.drawString(foot, CX, 392);
  present();
}

void drawApprove() {
  cv.fillSprite(C_BG);
  rim(M5.Power.getBatteryLevel() / 100.0f);
  cv.setFont(&fonts::lgfxJapanGothicP_24);
  cv.setTextDatum(top_center);
  cv.setTextColor(C_WARN);
  cv.drawString("確認してください", CX, 40);
  layout(apText);
  cv.setFont(&fonts::lgfxJapanGothicP_28);
  cv.setTextDatum(top_left);
  cv.setTextColor(C_FG);
  for (int r = 0; r < 5 && r < (int)lines.size(); r++) cv.drawString(lines[r], CX - rowWidth(r) / 2, ROW_Y0 + r * ROW_H);
  cv.fillRoundRect(60, 296, 166, 76, 16, 0x8000);    // いいえ（左・赤）
  cv.fillRoundRect(240, 296, 166, 76, 16, 0x0400);   // はい（右・緑）
  cv.setTextDatum(middle_center);
  cv.setTextColor(C_FG);
  cv.drawString("いいえ", 143, 334);
  cv.drawString("はい", 323, 334);
  present();
}

const char *menuLabel(int i, char *buf, size_t n) {
  int vol = 0;
  for (int k = 0; k < 5; k++)
    if (abs((int)cfg.volume - VOLUME_LV[k]) < abs((int)cfg.volume - VOLUME_LV[vol])) vol = k;
  int dim = 0;
  for (int k = 0; k < 5; k++)
    if (abs((int)cfg.dimSec - DIM_LV[k]) < abs((int)cfg.dimSec - DIM_LV[dim])) dim = k;
  switch (i) {
    case 0: return "情報";
    case 1: return "更新を確かめる";
    case 2: snprintf(buf, n, "明るさ  %d/5", cfg.bright); return buf;
    case 3: snprintf(buf, n, "音量  %d/5", vol + 1); return buf;
    case 4: snprintf(buf, n, "暗くなる  %d 秒", cfg.dimSec); (void)dim; return buf;
    case 5: return "Wi-Fi をやり直す";
    case 6: return "ペアリングをやり直す";
    case 7: return "診断を今すぐ送る";
    case 8: return "画面の写しを送る";
    default: return "再起動";
  }
}

void drawMenu() {
  cv.fillSprite(C_BG);
  rim(M5.Power.getBatteryLevel() / 100.0f);
  cv.setTextDatum(top_center);
  cv.setFont(&fonts::lgfxJapanGothicP_24);
  cv.setTextColor(C_ACCENT);
  if (menuView == MenuView::Confirm) {
    cv.drawString("確認してください", CX, 40);
    cv.setFont(&fonts::lgfxJapanGothicP_28);
    cv.setTextColor(C_FG);
    cv.setTextDatum(top_left);
    layout(confirmAction == 0 ? "鍵を消してペアリングをやり直します。よいですか。" : "再起動します。よいですか。");
    for (int r = 0; r < 5 && r < (int)lines.size(); r++) cv.drawString(lines[r], CX - rowWidth(r) / 2, ROW_Y0 + r * ROW_H);
    cv.fillRoundRect(60, 296, 166, 76, 16, 0x8000);
    cv.fillRoundRect(240, 296, 166, 76, 16, 0x0400);
    cv.setTextDatum(middle_center);
    cv.setTextColor(C_FG);
    cv.drawString("いいえ", 143, 334);
    cv.drawString("はい", 323, 334);
  } else if (menuView == MenuView::Info) {
    cv.drawString("情報", CX, 40);
    cv.setTextDatum(top_left);
    cv.setTextColor(C_FG);
    for (int r = 0; r < 7; r++) {
      String row = infoRows[r];
      int w = rowWidth(r);
      while (row.length() > 3 && cv.textWidth(row) > w) {
        int n = row.length() - 1;
        while (n > 0 && ((uint8_t)row[n] & 0xC0) == 0x80) n--;   // UTF-8 の 1 字ぶん
        row.remove(n);
      }
      cv.drawString(row, CX - w / 2, ROW_Y0 - 6 + r * 38);
    }
  } else {
    cv.drawString("設定", CX, 40);
    cv.setFont(&fonts::lgfxJapanGothicP_28);
    cv.setTextDatum(top_left);
    cv.setTextColor(C_FG);
    char buf[40];
    for (int r = 0; r < MENU_ROWS; r++) {
      int idx = menuPage * MENU_ROWS + r;
      if (idx >= MENU_ITEMS) break;
      cv.drawString(menuLabel(idx, buf, sizeof(buf)), CX - rowWidth(r) / 2, ROW_Y0 + r * ROW_H);
    }
    cv.setTextDatum(top_center);
    cv.setFont(&fonts::lgfxJapanGothicP_24);
    cv.setTextColor(C_DIM);
    cv.drawString(menuPage == 0 ? "◀ 戻る(B)   ▼ 次" : "◀ 戻る(B)   ▲ 前", CX, 392);
  }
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
  else if (mode == Mode::News) drawNews();
  else if (mode == Mode::Map) drawMap();
  else if (mode == Mode::MapList) drawMapList();
  else if (mode == Mode::Approve) drawApprove();
  else if (mode == Mode::Menu) drawMenu();
  else drawSetup();
  lastDraw = millis();
}

// ---------------------------------------------------------------- 画面の電源

void freeMap() {
  if (mapPng) free(mapPng);
  mapPng = nullptr;
  mapLen = 0;
}

void goIdle() {
  freeMap();
  mode = Mode::Idle;
}

void wake() {
  lastActive = millis();
  if (!screenOn) {
    setCpuFrequencyMhz(240);
    M5.Display.wakeup();
    screenOn = true;
  }
  if (dimmed) {
    M5.Display.setBrightness(brightVal());
    dimmed = false;
  }
}

void powerTick() {
  uint32_t idle = millis() - lastActive;
  if (mode == Mode::Setup) return;
  if (screenOn && !dimmed && idle > dimMs()) {
    M5.Display.setBrightness(20);
    dimmed = true;
  }
  if (screenOn && idle > sleepMs()) {
    M5.Display.sleep();
    screenOn = false;
    goIdle();
  }
  if (net::wifiUp() && millis() - lastNetUse > WIFI_OFF_MS) net::wifiOff();
  if (!screenOn && !net::wifiUp() && getCpuFrequencyMhz() != 80) setCpuFrequencyMhz(80);
}

// ---------------------------------------------------------------- 返事・履歴

void addMsg(const String &role, const String &text) {
  if (role == "error") logErr(text);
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
  uint32_t began = millis();
  net::wifiBegin(cfg);
  bool ok = net::wifiWait(timeoutMs);
  if (ok) dg.wifiConnectMs = millis() - began;
  else dg.wifiFail++;
  lastNetUse = millis();
  return ok;
}

void detectPendingVerify() {
  esp_ota_img_states_t state;
  if (esp_ota_get_state_partition(esp_ota_get_running_partition(), &state) == ESP_OK && state == ESP_OTA_IMG_PENDING_VERIFY)
    pendingVerify = true;
}

// 動いて ControlDeck と話せた（または 60 秒落ちずに動いた）ら、この版を正常とする。以後は巻き戻らない
void validateOta() {
  if (!pendingVerify) return;
  esp_ota_mark_app_valid_cancel_rollback();
  pendingVerify = false;
}

void otaProgress(float f) {
  static uint32_t at = 0;
  if (millis() - at < 250) return;
  at = millis();
  drawBanner("更新しています", "電源を切らないでください", C_WARN, f);
}

// 新しい版があれば入れる。条件: 充電中か電池 50% 以上（画面の「更新する」を押したときは 20% 以上か充電中）
void maybeUpdate(const net::FwOffer &o) {
  if (!o.available) return;
  if (o.version == otaFailedVersion && !o.force) return;
  int batt = M5.Power.getBatteryLevel();
  bool charging = M5.Power.isCharging();
  bool allowed = o.force ? (charging || batt >= 20) : (charging || batt >= 50);
  if (!allowed) return;
  wake();
  drawBanner("更新しています", o.version.c_str(), C_WARN, 0);
  String err;
  dg.ota = "downloading " + o.version;
  if (net::downloadFirmware(cfg, o, otaProgress, err)) {
    dg.ota = "installed " + o.version;
    drawBanner("更新しました", "再起動します", C_OK);
    delay(1200);
    ESP.restart();   // 新しい面が起動し、正常と確かめられなければ前の面へ戻る
  }
  otaFailedVersion = o.version;
  dg.ota = "failed " + o.version;
  addMsg("error", "更新に失敗しました: " + err);
}

// 画面の写し: 画面は必ず `cv`（スプライト）を経由して出すので、今の画面は cv にある。半分に縮めて PNG にする
bool sendScreenshot() {
  M5Canvas small(&M5.Display);
  small.setColorDepth(16);
  small.setPsram(true);
  if (!small.createSprite(cv.width() / 2, cv.height() / 2)) return false;
  small.fillSprite(0);
  cv.pushRotateZoom(&small, small.width() / 2.0f, small.height() / 2.0f, 0, 0.5f, 0.5f);
  size_t len = 0;
  void *png = small.createPng(&len);
  bool ok = png && len > 0 && len < 190 * 1024 && net::postScreenshot(cfg, (const uint8_t *)png, len);
  if (png) free(png);
  small.deleteSprite();
  if (!ok) logErr("画面の写しを送れませんでした");
  return ok;
}

String buildDiag() {
  JsonDocument d;
  d["fw"] = net::FIRMWARE;
  d["uptime_s"] = millis() / 1000;
  d["reset"] = resetName();
  if (dg.panicJson.length()) {
    JsonDocument p;
    deserializeJson(p, dg.panicJson);
    d["panic"] = p;
  }
  JsonObject b = d["battery"].to<JsonObject>();
  b["mv"] = M5.Power.getBatteryVoltage();
  b["pct"] = M5.Power.getBatteryLevel();
  b["charging"] = M5.Power.isCharging();
  JsonObject w = d["wifi"].to<JsonObject>();
  w["rssi"] = WiFi.status() == WL_CONNECTED ? WiFi.RSSI() : 0;
  w["connect_s"] = dg.wifiConnectMs / 1000.0f;
  w["fail"] = dg.wifiFail;
  JsonObject m = d["mem"].to<JsonObject>();
  m["heap"] = ESP.getFreeHeap();
  m["heap_min"] = ESP.getMinFreeHeap();
  m["psram"] = ESP.getFreePsram();
  JsonObject sc = d["screen"].to<JsonObject>();
  sc["on"] = screenOn;
  sc["dim"] = dimmed;
  sc["mode"] = mode == Mode::Idle ? "idle" : mode == Mode::Reader ? "reader" : mode == Mode::News ? "news" : mode == Mode::Map ? "map" : mode == Mode::MapList ? "maplist" : mode == Mode::Approve ? "approve" : mode == Mode::Menu ? "menu" : "setup";
  JsonObject r = d["rec"].to<JsonObject>();
  r["ms"] = dg.recMs;
  r["peak"] = dg.recPeak;
  r["sent"] = dg.recSent;
  JsonObject pl = d["play"].to<JsonObject>();
  pl["ok"] = dg.playOk;
  pl["chunks_ok"] = dg.playChunksOk;
  pl["chunks"] = dg.playChunksTotal;
  d["ota"] = dg.ota + (pendingVerify ? " (pending verify)" : "");
  JsonArray errs = d["errors"].to<JsonArray>();
  int n = min(errCount, 50);
  for (int i = max(0, errCount - n); i < errCount; i++) {
    JsonObject e = errs.add<JsonObject>();
    e["t"] = errRing[i % 50].t;
    e["m"] = errRing[i % 50].m;
  }
  String out;
  serializeJson(d, out);
  while (out.length() > 7500 && errs.size() > 0) {   // 大きすぎたら古いエラーから落とす
    errs.remove(0);
    out = "";
    serializeJson(d, out);
  }
  return out;
}

// 結果・承認の知らせ。承認は画面を開いて振動、結果は待ち受けに印を出して振動（M5 StopWatch には振動がある）
void notifyUnread() {
  bgPending = st.unreadPending;
  apId = st.approvalId;
  apText = st.approvalText;
  if (apId.length() && apId != apNotified) {
    apNotified = apId;
    wake();
    freeMap();
    mode = Mode::Approve;
    buzz(200);
    show();
  } else if (!apId.length()) {
    apNotified = "";
  }
  if (st.unreadReady && !readyNotified) {
    readyNotified = true;
    wake();
    buzz(200);
    if (mode == Mode::Idle) show();
  } else if (!st.unreadReady) {
    readyNotified = false;
  }
}

void refreshStatus(bool force = false, bool quiet = false) {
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
    validateOta();
    if (s.now > 1735689600) setClock(s.now, s.utcOffsetMin);
    notifyUnread();
    if (quiet) return;     // 結果待ちの 30 秒ごとの見張りは、知らせの確認だけ（診断・更新・履歴は 5 分の通常の更新で）
    if (!historyLoaded) {
      net::Message tmp[MAX_MSGS];
      int n = net::history(cfg, tmp, MAX_MSGS);
      msgCount = 0;
      for (int i = 0; i < n; i++) addMsg(tmp[i].role, tmp[i].text);
      historyLoaded = true;
    }
    shotPending = s.shotRequested;
    if (net::postDiag(cfg, buildDiag()) && dg.panicJson.length()) {
      dg.panicJson = "";
      esp_core_dump_image_erase();   // 送れたので消す（次は別のクラッシュだけを報告する）
    }
    maybeUpdate(s.fw);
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

// 区切りを 1 つ取る関数（番号 → PCM。総数が分かれば total に入れる。失敗は nullptr と err）
using ChunkFetch = std::function<int16_t *(int, size_t &, uint32_t &, int &, String &)>;

// 読み上げ。次の区切りを取りながら鳴らす。ボタン B・タップで止める。A を押したら話し直す（talkRequestedByButton）
void speakWith(ChunkFetch fetch, int total, uint32_t rate) {
  M5.Speaker.begin();
  M5.Speaker.setVolume(cfg.volume);
  int16_t *cur = nullptr;
  size_t curN = 0;
  String err;
  bool stop = false;
  dg.playChunksOk = 0;
  dg.playChunksTotal = total;
  dg.playOk = 1;
  cur = fetch(0, curN, rate, total, err);
  dg.playChunksTotal = total;
  if (!cur) {
    dg.playOk = 0;
    logErr("読み上げの取得に失敗: " + err);
  }
  for (int i = 0; i < total && cur && !stop; i++) {
    M5.Speaker.playRaw(cur, curN, rate, false, 1, 0, true);
    int16_t *next = nullptr;
    size_t nextN = 0;
    dg.playChunksOk++;
    if (i + 1 < total) {
      next = fetch(i + 1, nextN, rate, total, err);
      if (!next) {
        dg.playOk = 0;   // 次の区切りを取れず途切れる
        logErr("読み上げが途切れました: " + err);
      }
    }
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

void speak(const net::Reply &r) {
  speakWith([&r](int i, size_t &n, uint32_t &rate, int &, String &err) { return net::speechChunk(cfg, r.turn, i, n, rate, err); }, r.chunks, r.rate);
}

// 返事（話した・承認の答え・裏の結果。どれも同じ形）を受けたあとの共通の流れ。承認が要るなら「はい／いいえ」の画面
void handleReply(const net::Reply &r) {
  lastNetUse = millis();
  if (!r.ok) {
    connState = r.status == 401 || r.status == 403 ? 3 : (r.status > 0 ? 1 : 2);
    addMsg("error", r.error);
    openMsg(msgCount - 1);
    wake();
    return;
  }
  connState = 1;
  if (r.said.length()) addMsg("user", r.said);
  addMsg("assistant", r.text);
  bgPending = r.state == "accepted";    // 裏で続く: 結果を 30 秒ごとに見に行く
  if (bgPending) st.unreadReady = false;
  if (r.state == "approval" && r.approvalId.length()) {
    apId = apNotified = r.approvalId;
    apText = r.approvalText.length() ? r.approvalText : r.text;
    mode = Mode::Approve;
  } else {
    apId = "";
    openMsg(msgCount - 1);
  }
  buzz(120);   // 返事が来た
  wake();
  show();
  if (r.chunks > 0) speak(r);
  lastActive = millis();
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
  dg.recMs = samples * 1000 / MIC_RATE;
  {
    int peak = 0;
    for (size_t i = 0; i < samples; i += 4) peak = max(peak, (int)abs((int)buf[i]));
    dg.recPeak = peak;
  }
  drawBanner("考えています…", "聞き取って返事を作っています", C_WARN);
  if (!net::wifiWait(15000)) {
    dg.wifiFail++;
    dg.recSent = 0;
    free(buf);
    connState = 2;
    addMsg("error", "Wi-Fi につながりません。BtnB 長押しで設定を見直せます");
    openMsg(msgCount - 1);
    return;
  }
  net::Reply r = net::talk(cfg, (const uint8_t *)buf, samples * 2);
  free(buf);
  dg.recSent = r.ok ? 1 : 0;
  handleReply(r);
}

// ---------------------------------------------------------------- Noesis のニュースと知識の地図

void showError(const String &text) {
  addMsg("error", text);
  openMsg(msgCount - 1);
  wake();
}

void layoutNews() {
  const net::NewsItem &n = news[newsIndex];
  lines.clear();
  layoutMore(n.headline);
  newsTitleLines = lines.size();
  layoutMore(n.summary);
  page = 0;
}

void openNewsCard(int index) {
  newsIndex = constrain(index, 0, max(0, newsCount - 1));
  layoutNews();
  mode = Mode::News;
}

// 待ち受けで左へスワイプ。一覧は 5 分覚える（毎回 Noesis へ聞かない）
void openNews() {
  wake();
  if (!newsCount || millis() - newsAt > NEWS_KEEP_MS) {
    drawBanner("ニュースを取っています", "Noesis から読みます", C_ACCENT);
    if (!ensureNet(12000)) {
      connState = 2;
      showError("Wi-Fi につながりません");
      return;
    }
    String err;
    int n = net::news(cfg, news, MAX_NEWS, err);
    lastNetUse = millis();
    if (n <= 0) {
      showError(err.length() ? err : "ニュースを読めません");
      return;
    }
    newsCount = n;
    newsAt = millis();
    newsIndex = 0;
    connState = 1;
  }
  openNewsCard(newsIndex);
}

void speakNews() {
  int id = news[newsIndex].id;
  drawBanner("読み上げます", "要約を合成しています", C_ACCENT);
  if (!ensureNet(12000)) {
    showError("Wi-Fi につながりません");
    return;
  }
  speakWith([id](int i, size_t &n, uint32_t &rate, int &total, String &err) { return net::newsSpeech(cfg, id, i, n, rate, total, err); }, 0, net::SPEECH_RATE_DEFAULT);
  lastActive = millis();
}

// 地図を取って出す（entity は id か名前。空は今日のニュースで目立つ物）。失敗したら今の画面のまま理由だけ出す
void openMap(const String &entity) {
  wake();
  drawBanner("地図を描いています", "Noesis の知識の地図", C_ACCENT);
  if (!ensureNet(12000)) {
    connState = 2;
    showError("Wi-Fi につながりません");
    return;
  }
  String err;
  size_t len = 0;
  long center = 0;
  uint8_t *png = net::kgmapPng(cfg, entity, len, center, err);
  lastNetUse = millis();
  if (!png) {
    showError(err.length() ? err : "地図を読めません");
    return;
  }
  connState = 1;
  freeMap();
  mapPng = png;
  mapLen = len;
  mapCenter = center;
  nbCount = 0;
  mode = Mode::Map;
}

// 地図をタップ: 隣の一覧
void openMapList() {
  if (!nbCount) {
    drawBanner("つながりを取っています", "", C_ACCENT);
    if (!ensureNet(12000)) {
      showError("Wi-Fi につながりません");
      return;
    }
    String err;
    nbCount = max(0, net::kgNeighbors(cfg, mapCenter, nbs, MAX_NB, nbCenterName, err));
    lastNetUse = millis();
    if (!nbCount) {
      showError(err.length() ? err : "つながる物はまだありません");
      mode = Mode::Map;
      return;
    }
  }
  nbPage = 0;
  mode = Mode::MapList;
}

// 承認の答え（画面のボタン）。返事は talk と同じ形なので、読み上げまで続ける
void decide(const char *decision) {
  String id = apId;
  drawBanner("送っています", decision[0] == 'y' ? "はい" : "いいえ", C_ACCENT);
  if (!ensureNet(12000)) {
    connState = 2;
    showError("Wi-Fi につながりません");
    return;
  }
  apId = "";
  st.approvalId = "";
  net::Reply r = net::approve(cfg, id, decision);
  handleReply(r);
}

// 待ち受けのタップ: 裏で終わった結果を読む
void fetchResult() {
  drawBanner("結果を取っています", "", C_ACCENT);
  if (!ensureNet(12000)) {
    connState = 2;
    showError("Wi-Fi につながりません");
    return;
  }
  st.unreadReady = false;
  readyNotified = false;
  handleReply(net::result(cfg));
}

// ---- 設定アプリ

void enterSetup();   // 下の「設定モード」（Wi-Fi の設定ページ）

void openMenu() {
  wake();
  freeMap();
  menuView = MenuView::List;
  menuPage = 0;
  mode = Mode::Menu;
}

void buildInfo() {
  drawBanner("つないでいます…", "情報を集めています", C_ACCENT);
  ensureNet(8000);
  char b[96];
  int up = millis() / 1000;
  infoRows[0] = String("版 ") + net::FIRMWARE;
  infoRows[1] = String("名前 ") + cfg.name;
  infoRows[2] = net::wifiUp() ? String("IP ") + WiFi.localIP().toString() : String("IP 未接続");
  snprintf(b, sizeof(b), "Wi-Fi %s %s", cfg.ssid.c_str(), net::wifiUp() ? (String(WiFi.RSSI()) + "dBm").c_str() : "");
  infoRows[3] = b;
  snprintf(b, sizeof(b), "電池 %d%% %.2fV%s", M5.Power.getBatteryLevel(), M5.Power.getBatteryVoltage() / 1000.0f, M5.Power.isCharging() ? " 充電中" : "");
  infoRows[4] = b;
  infoRows[5] = cfg.url;
  snprintf(b, sizeof(b), "稼働 %dh%02dm", up / 3600, up / 60 % 60);
  infoRows[6] = b;
  menuView = MenuView::Info;
}

void toast(const char *title, const char *sub, uint16_t color) {
  drawBanner(title, sub, color);
  delay(1600);
}

void menuUpdate() {
  drawBanner("確かめています", "ControlDeck に聞いています", C_ACCENT);
  if (!ensureNet(12000)) {
    toast("つながりません", "Wi-Fi を確かめてください", C_ERR);
    return;
  }
  net::Status s = net::status(cfg);
  lastNetUse = millis();
  if (!s.ok) {
    toast("確かめられません", s.error.c_str(), C_ERR);
    return;
  }
  st = s;
  connState = 1;
  if (!s.fw.available) {
    toast("最新です", net::FIRMWARE, C_OK);
    return;
  }
  if (!(M5.Power.isCharging() || M5.Power.getBatteryLevel() >= (s.fw.force ? 20 : 50))) {
    toast("電池が足りません", "充電するか 50% 以上で", C_WARN);
    return;
  }
  maybeUpdate(s.fw);   // 成功すれば再起動する。ここへ戻るのは失敗か、見送り
  toast("更新できませんでした", otaFailedVersion.c_str(), C_ERR);
}

void menuSendDiag() {
  drawBanner("送っています", "診断", C_ACCENT);
  if (!ensureNet(12000)) {
    toast("つながりません", "Wi-Fi を確かめてください", C_ERR);
    return;
  }
  bool ok = net::postDiag(cfg, buildDiag());
  lastNetUse = millis();
  toast(ok ? "送りました" : "送れませんでした", "診断", ok ? C_OK : C_ERR);
}

void menuSendShot() {
  drawBanner("送っています", "画面の写し", C_ACCENT);
  if (!ensureNet(12000)) {
    toast("つながりません", "Wi-Fi を確かめてください", C_ERR);
    return;
  }
  bool ok = sendScreenshot();   // ControlDeck が頼んでいるときだけ受け取る（頼まれていないと 409）
  lastNetUse = millis();
  toast(ok ? "送りました" : "送れませんでした", ok ? "画面の写し" : "ControlDeck の画面で頼むと送れます", ok ? C_OK : C_WARN);
}

void cycleLevel(int item) {
  if (item == 2) {
    cfg.bright = cfg.bright % 5 + 1;
    M5.Display.setBrightness(brightVal());
  } else if (item == 3) {
    int cur = 0;
    for (int k = 0; k < 5; k++)
      if (abs((int)cfg.volume - VOLUME_LV[k]) < abs((int)cfg.volume - VOLUME_LV[cur])) cur = k;
    cfg.volume = VOLUME_LV[(cur + 1) % 5];
    M5.Speaker.begin();
    M5.Speaker.setVolume(cfg.volume);
    M5.Speaker.tone(880, 120);    // 変えた音量で短く鳴らす
    delay(160);
    M5.Speaker.end();
  } else {
    int cur = 0;
    for (int k = 0; k < 5; k++)
      if (abs((int)cfg.dimSec - DIM_LV[k]) < abs((int)cfg.dimSec - DIM_LV[cur])) cur = k;
    cfg.dimSec = DIM_LV[(cur + 1) % 5];
    cfg.sleepSec = cfg.dimSec + 33;
  }
  store::save(cfg);
}

void menuPick(int item) {
  switch (item) {
    case 0: buildInfo(); break;
    case 1: menuUpdate(); break;
    case 2: case 3: case 4: cycleLevel(item); break;
    case 5: enterSetup(); break;                  // Wi-Fi の設定ページ（既存の portal）
    case 6: confirmAction = 0; menuView = MenuView::Confirm; break;
    case 7: menuSendDiag(); break;
    case 8: menuSendShot(); break;
    case 9: confirmAction = 1; menuView = MenuView::Confirm; break;
  }
}

bool menuInput(const m5::touch_detail_t &t) {
  if (M5.BtnA.isPressed() || M5.BtnB.isPressed()) return false;   // 入ったときの押しっぱなしを使わない
  bool flick = t.wasFlicked() || t.wasDragged();
  bool vertical = flick && abs(t.distanceY()) >= abs(t.distanceX()) && abs(t.distanceY()) > 40;
  if (menuView == MenuView::Confirm) {
    if (M5.BtnB.wasClicked()) menuView = MenuView::List;
    else if (t.wasClicked() && t.y >= 290 && t.y <= 380) {
      if (t.x < CX) menuView = MenuView::List;
      else if (confirmAction == 0) {
        store::clearKey(cfg);     // 鍵を消し、既存の設定ページで番号を入れ直す
        enterSetup();
      } else {
        drawBanner("再起動します", "", C_WARN);
        delay(600);
        ESP.restart();
      }
    } else return false;
    return true;
  }
  if (menuView == MenuView::Info) {
    if (M5.BtnB.wasClicked() || t.wasClicked() || (vertical && t.distanceY() > 0)) menuView = MenuView::List;
    else return false;
    return true;
  }
  if (M5.BtnB.wasClicked() || (t.wasClicked() && t.y >= 372)) {
    goIdle();
  } else if (t.wasClicked()) {
    int r = (t.y - ROW_Y0) / ROW_H, idx = menuPage * MENU_ROWS + r;
    if (t.y >= ROW_Y0 && r < MENU_ROWS && idx < MENU_ITEMS) menuPick(idx);
    else return false;
  } else if (vertical) {
    if (t.distanceY() < 0 && (menuPage + 1) * MENU_ROWS < MENU_ITEMS) menuPage++;
    else if (t.distanceY() > 0 && menuPage > 0) menuPage--;
    else if (t.distanceY() > 0) goIdle();
  } else {
    return false;
  }
  return true;
}

// A+B を 1 秒押し続けたか（途中で離したら false）
bool chordHeld(uint32_t ms) {
  uint32_t t0 = millis();
  while (M5.BtnA.isPressed() && M5.BtnB.isPressed()) {
    if (millis() - t0 >= ms) return true;
    delay(10);
    M5.update();
  }
  return false;
}

// A を押した直後に B が来るかを短く待つ（来れば同時押し。来なければ今までどおり話す）
bool chordSoon(uint32_t ms) {
  uint32_t t0 = millis();
  while (millis() - t0 < ms) {
    if (M5.BtnB.isPressed()) return true;
    if (!M5.BtnA.isPressed()) return false;
    delay(5);
    M5.update();
  }
  return false;
}

// 待ち受け以外の見るだけの画面の操作。true なら何か変わった（再描画する）
bool browseInput(const m5::touch_detail_t &t) {
  bool flick = t.wasFlicked() || t.wasDragged();
  int dx = flick ? t.distanceX() : 0, dy = flick ? t.distanceY() : 0;
  bool horizontal = flick && abs(dx) > abs(dy) && abs(dx) > 60;
  bool vertical = flick && abs(dy) >= abs(dx) && abs(dy) > 40;
  if (mode == Mode::Approve) {
    if (t.wasClicked() && t.y >= 290 && t.y <= 380) decide(t.x >= CX ? "yes" : "no");    // 声の「はい／いいえ」も A ボタンで使える
    else if (M5.BtnB.wasClicked()) goIdle();     // 決めずに閉じる（承認待ちは待ち受けに残る）
    else return false;
    return true;
  }
  if (mode == Mode::News) {
    if (M5.BtnB.wasClicked()) {
      goIdle();
    } else if (t.wasClicked()) {
      speakNews();
    } else if (horizontal) {
      openNewsCard(newsIndex + (dx < 0 ? 1 : -1));    // 左へ: 次のニュース、右へ: 前
    } else if (vertical) {
      if (dy < 0 && page + 1 < pageCount()) page++;
      else if (dy > 0 && page > 0) page--;
      else if (dy > 0) goIdle();                       // 先頭で下へ: 閉じる
    } else {
      return false;
    }
    return true;
  }
  if (mode == Mode::Map) {
    if (M5.BtnB.wasClicked() || (vertical && dy > 0)) goIdle();
    else if (t.wasClicked()) openMapList();
    else return false;
    return true;
  }
  // MapList
  if (M5.BtnB.wasClicked() || (vertical && dy > 0 && nbPage == 0)) {
    mode = Mode::Map;
  } else if (t.wasClicked()) {
    int r = (t.y - ROW_Y0) / ROW_H, idx = nbPage * NB_ROWS + r;
    if (t.y < ROW_Y0) mode = Mode::Map;                      // 見出しをタップ: 地図へ戻る
    else if (r < NB_ROWS && idx < nbCount) openMap(String(nbs[idx].id));   // 選んだ物を中心に描き直す
    else return false;
  } else if (vertical) {
    int pages = max(1, (nbCount + NB_ROWS - 1) / NB_ROWS);
    if (dy < 0 && nbPage + 1 < pages) nbPage++;
    else if (dy > 0 && nbPage > 0) nbPage--;
  } else {
    return false;
  }
  return true;
}

// ---------------------------------------------------------------- 設定モード

void enterSetup() {
  wake();
  net::wifiOff();
  portal::begin(cfg);
  mode = Mode::Setup;
  M5.Display.setBrightness(brightVal());
  show();
}

}  // namespace

void setup() {
  auto c = M5.config();
  c.internal_mic = true;
  c.internal_spk = true;
  c.output_power = false;
  M5.begin(c);
  // 電源の緑のライトを消す（利用者 2026-12-05「電源の緑のライト消せるか」）。M5Unified は StopWatch の起動で
  // M5PM1 の LED_EN を入れる（Power_Class.inl）。充電の表示が別の部品で直に光る場合はここでは消えない。
  M5.Power.M5pm1.setLedEnLevel(false);
  M5.Display.setBrightness(brightVal());
  cv.setColorDepth(16);
  cv.setPsram(true);
  cv.createSprite(M5.Display.width(), M5.Display.height());
  detectPendingVerify();
  readCoredump();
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
  if (shotPending) {
    shotPending = false;
    sendScreenshot();
  }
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
      if (shotPending) {
        shotPending = false;
        sendScreenshot();
      }
      return;   // 起こした入力は使わない（ボタンが話し始めなど意図しない動作にならないように）
    }
  }

  // 設定アプリ: A と B を同時に 1 秒（どの画面からでも）。A が先でも B が先でも、押し間違いでは入らない。
  // A を押した瞬間に B も押されていれば（または 150ms 以内に B が来れば）同時押し。そうでなければ今までどおり話し始め
  if (M5.BtnA.wasPressed()) {
    if (M5.BtnB.isPressed() || chordSoon(150)) {
      if (chordHeld(1000)) {
        buzz(80);
        openMenu();
        show();
      }
      return;     // 同時押しは話し始めにしない
    }
    if (M5.BtnA.isPressed()) talkRequestedByButton = true;   // 待っているあいだに押し始めを使い切ったので、ここで話し始めにする
    else return;                                              // 一瞬だけ押して離した（話し始めにしない）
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
    if (cfg.ready() && (t.wasFlicked() || t.wasDragged()) && abs(t.distanceX()) > 60 && abs(t.distanceX()) > abs(t.distanceY())) {
      if (t.distanceX() < 0) openNews();      // 左へスワイプ: ニュース
      else openMap("");                        // 右へスワイプ: 知識の地図
      show();
    } else if (t.wasClicked() && st.ok && apId.length()) {
      mode = Mode::Approve;      // 承認待ちを開く
      show();
    } else if (t.wasClicked() && st.ok && st.unreadReady) {
      fetchResult();
      show();
    } else if (t.wasClicked() && msgCount > 0) {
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
  } else if (mode == Mode::Menu) {
    if (menuInput(t)) show();
    if (millis() - lastActive > 60000) {    // 60 秒操作が無ければ待ち受けへ
      goIdle();
      show();
    }
  } else if (mode == Mode::News || mode == Mode::Map || mode == Mode::MapList || mode == Mode::Approve) {
    if (browseInput(t)) show();
    if (mode != Mode::Approve && millis() - lastActive > BROWSE_IDLE_MS) {   // 見終わったら待ち受けへ
      goIdle();
      show();
    }
  } else if (mode == Mode::Reader) {
    bool changed = false;
    if (M5.BtnB.wasClicked() || t.wasClicked()) {
      if (page + 1 < pageCount()) page++;
      else goIdle();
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
      goIdle();
      show();
    }
  }

  // 裏の結果を待つあいだは 30 秒ごとに知らせの有無だけ見る（待ちが無ければ今の 5 分のまま）
  if (bgPending && mode != Mode::Setup && millis() - lastStatusAt > STATUS_WAIT_MS) refreshStatus(true, true);
  if (pendingVerify && millis() > 60000) validateOta();   // 60 秒落ちずに動いた
  powerTick();
  delay(screenOn ? 10 : 30);
}
