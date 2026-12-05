// ControlDeck の機器側 API（/api/v1/companion/device/*）を呼ぶ。Wi-Fi は必要なときだけ入れる。
#pragma once
#include <Arduino.h>
#include <ArduinoJson.h>
#include "store.h"

namespace net {
constexpr const char *FIRMWARE = "0.1.0";
constexpr uint32_t SPEECH_RATE_DEFAULT = 24000;

struct Reply {
  bool ok = false;
  int status = 0;
  String error;       // 画面に出す理由（サーバーの detail か通信の失敗）
  String said, text;  // 聞き取った文・返事
  String turn;
  int chunks = 0;
  uint32_t rate = SPEECH_RATE_DEFAULT;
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
};

struct Message {
  String role, text;
};

void wifiBegin(const Settings &s);          // つなぎ始める（待たない）
bool wifiWait(uint32_t timeoutMs);          // つながるまで待つ
bool wifiUp();
void wifiOff();

bool pair(const Settings &s, const String &code, String &keyOut, String &error);
Reply talk(const Settings &s, const uint8_t *pcm, size_t bytes);
Status status(const Settings &s);
int history(const Settings &s, Message *out, int maxCount);
// 読み上げの区切りを PSRAM に取る（呼び出し側が free する）。成功なら samples を返す
int16_t *speechChunk(const Settings &s, const String &turn, int index, size_t &samples, uint32_t &rate, String &error);
}  // namespace net
