// ControlDeck の機器側 API（/api/v1/companion/device/*）を呼ぶ。Wi-Fi は必要なときだけ入れる。
#pragma once
#include <Arduino.h>
#include <ArduinoJson.h>
#include "store.h"

namespace net {
#ifndef FW_VERSION
#define FW_VERSION "0.0.0"
#endif
constexpr const char *FIRMWARE = FW_VERSION;
constexpr uint32_t SPEECH_RATE_DEFAULT = 24000;

struct Reply {
  bool ok = false;
  int status = 0;
  String error;       // 画面に出す理由（サーバーの detail か通信の失敗）
  String said, text;  // 聞き取った文・返事
  String turn;
  int chunks = 0;
  uint32_t rate = SPEECH_RATE_DEFAULT;
  String state;                 // "done" / "accepted"（裏で続ける）/ "approval"（承認待ち）
  String approvalId, approvalText;
};

struct FwOffer {
  bool available = false;
  String version, sha256;
  size_t size = 0;
  bool force = false;   // ControlDeck の画面で「更新する」が押された
};

struct Status {
  bool ok = false;
  int status = 0;
  String error;
  uint32_t now = 0;
  int utcOffsetMin = 0;
  int attention = 0;
  String top, lastReply;
  int jobs = 0;
  bool speech = false;
  FwOffer fw;
  bool shotRequested = false;   // 画面の写しを頼まれている
  bool unreadReady = false;     // 裏で終わった結果がある（POST /result で取り出す）
  bool unreadPending = false;   // 裏の仕事がまだ続いている
  String approvalId, approvalText;   // 承認待ち（無ければ空）
};

struct Message {
  String role, text;
};

// Noesis のニュース（ControlDeck の GET /device/news）と知識の地図（GET /device/kgmap。PNG）
struct NewsItem {
  int id = 0;
  String headline, source, when, summary;
};
struct Neighbor {
  long id = 0;
  String name, rel;
};

void wifiBegin(const Settings &s);          // つなぎ始める（待たない）
bool wifiWait(uint32_t timeoutMs);          // つながるまで待つ
bool wifiUp();
void wifiOff();

bool pair(const Settings &s, const String &code, String &keyOut, String &error);
Reply talk(const Settings &s, const uint8_t *pcm, size_t bytes);
Status status(const Settings &s);
// 承認の答え（decision は "yes" / "no"）と、裏で終わった結果の取り出し。返事は talk と同じ形
Reply approve(const Settings &s, const String &id, const char *decision);
Reply result(const Settings &s);
int history(const Settings &s, Message *out, int maxCount);
// 診断（JSON）と画面の写し（PNG）を送る。どちらも状態の更新と同じ起床・同じ接続のついでに呼ぶ
bool postDiag(const Settings &s, const String &json);
bool postScreenshot(const Settings &s, const uint8_t *png, size_t bytes);
// ファームウェアを落として ota の空き面へ書く。sha256 が合ったときだけ切り替える（合わなければ破棄して false）。
// progress(0..1) を呼ぶ。切り替えたら true（呼び出し側が再起動する）。
bool downloadFirmware(const Settings &s, const FwOffer &offer, void (*progress)(float), String &error);
// ニュースの一覧。件数を返す（失敗は -1 で error に理由）。理由は ControlDeck の detail（Noesis に届かない等）
int news(const Settings &s, NewsItem *out, int maxCount, String &error);
// ニュースの要約の読み上げ（n 番目の区切り）。chunks に区切りの総数が入る。呼び出し側が free する
int16_t *newsSpeech(const Settings &s, int articleId, int index, size_t &samples, uint32_t &rate, int &chunks, String &error);
// 知識の地図の PNG を PSRAM に取る（entity は id か名前。空は今日目立つ物）。呼び出し側が free する。centerId に中心の id
uint8_t *kgmapPng(const Settings &s, const String &entity, size_t &len, long &centerId, String &error);
// 地図に出ている隣の一覧。件数（失敗は -1）。centerName に中心の名前
int kgNeighbors(const Settings &s, long centerId, Neighbor *out, int maxCount, String &centerName, String &error);
// 読み上げの区切りを PSRAM に取る（呼び出し側が free する）。成功なら samples を返す
int16_t *speechChunk(const Settings &s, const String &turn, int index, size_t &samples, uint32_t &rate, String &error);
}  // namespace net
