// 設定ページ（機器のアクセスポイント）。Wi-Fi・ControlDeck の住所・組み付けの番号は利用者がここで自分で入れる。
// 司令塔・開発側は Wi-Fi のパスワードを知らない（ファームには入っていない）。
#pragma once
#include <Arduino.h>
#include "store.h"

namespace portal {
void begin(Settings &settings);   // アクセスポイントを立てる（SSID とパスワードは apName()/apPassword()）
void loop();                      // 呼び続ける（Web とキャプティブ DNS）
void end();
bool finished();                  // 保存と組み付けが終わった（再起動してよい）
String apName();
String apPassword();
String lastMessage();             // 画面に出す 1 行（つないでいます…など）
}  // namespace portal
