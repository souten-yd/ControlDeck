// 設定の保存（NVS）。鍵（cdk_…）もここ。Wi-Fi のパスワードは利用者が機器のページで入れたものだけが入る。
#pragma once
#include <Arduino.h>
#include <Preferences.h>

struct Settings {
  String ssid, wifiPass;   // Wi-Fi（機器のアクセスポイントのページで利用者が入れる）
  String url;              // ControlDeck の住所（例 http://192.168.1.10:8765）。末尾の / なし
  String key;              // 機器専用の鍵（組み付けで受け取る）
  String name = "StopWatch";
  uint8_t volume = 200;    // 0〜255
  int16_t tzMin = 540;     // 時計の時差（分）。状態の応答で更新する
  bool ready() const { return ssid.length() && url.length() && key.length(); }
};

namespace store {
inline Preferences &prefs() {
  static Preferences p;
  return p;
}
inline void load(Settings &s) {
  auto &p = prefs();
  p.begin("cdcomp", true);
  s.ssid = p.getString("ssid", "");
  s.wifiPass = p.getString("wpass", "");
  s.url = p.getString("url", "");
  s.key = p.getString("key", "");
  s.name = p.getString("name", "StopWatch");
  s.volume = p.getUChar("vol", 200);
  s.tzMin = p.getShort("tz", 540);
  p.end();
}
inline void save(const Settings &s) {
  auto &p = prefs();
  p.begin("cdcomp", false);
  p.putString("ssid", s.ssid);
  p.putString("wpass", s.wifiPass);
  p.putString("url", s.url);
  p.putString("key", s.key);
  p.putString("name", s.name);
  p.putUChar("vol", s.volume);
  p.putShort("tz", s.tzMin);
  p.end();
}
inline void clearKey(Settings &s) {
  s.key = "";
  save(s);
}
}  // namespace store
