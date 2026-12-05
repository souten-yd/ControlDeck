# コンパニオン機器（M5Stack StopWatch）の設計

状態: 2026-12-05 第 1 版（サーバーの口とファームウェア。実機への書き込み・実機での動作確認は未実施）。
依頼（2026-12-05 利用者）: 「ControlDeck のコンパニオンを作って、M5 StopWatch にインストールできるか。AI アシスタントを直感的に操作できるように。音声入力や TTS を使えるなら使えるように」。

## 1. 機器（公式・M5Unified の資料で確認した事実）

- StopWatch（C152）: ESP32-S3R8（16MB フラッシュ・8MB PSRAM・Wi-Fi 2.4GHz）、1.75 インチ丸型 AMOLED 466×466（CO5300・QSPI）、タッチ CST820B、MEMS マイク＋ES8311、スピーカー 1W（AW8737A）、BMI270、RX8130CE（RTC）、振動モーター、ボタン 2 つ＋電源、電池 450mAh（M5PM1）。出典: https://docs.m5stack.com/en/core/StopWatch
- 公式の PlatformIO 設定（`platform = espressif32 @ 6.12.0`・`board = esp32s3box`・`default_16MB.csv`・`qio_opi`）を `platformio.ini` に合わせた。
- **M5Unified 0.3.1・M5GFX 0.3.1 が StopWatch（`board_M5StopWatch`）に対応**している（ライブラリのソースで確認）: ボタン（A=GPIO2・B=GPIO1）、マイク（I2S: MCK18・BCK17・WS15・DIN16、ES8311 の初期化つき）、スピーカー（DOUT21・AW8737A の制御つき）、振動（`M5.Power.setVibration`）、RTC、M5IOE1（表示の電源）・M5PM1（電池）。ピンはライブラリが持つので、ファームは `M5.Mic`・`M5.Speaker` を使うだけ。
- 日本語: M5GFX の `fonts::lgfxJapanGothicP_24/28`（JIS 第 1・第 2 水準）を使う。

## 2. 全体

```
StopWatch ──(Wi-Fi・必要なときだけ)── ControlDeck /api/v1/companion/device/*
  録音(16kHz PCM) ─ POST /talk ─► ASR(既存・日英自動) ─► ローカル LLM(道具なし) ─► 返事の文
  ◄ 返事の文＋区切りの数 ─ GET /turns/{id}/speech/{n} ─► TTS(既存 Supertonic)→ 24kHz PCM を区切りごと
  GET /status(要対応の数・実行中・最後の返事・時刻) / GET /history
```

### 2.1 組み付けと鍵

1. 利用者が Settings › アカウント › 「コンパニオン機器」で「組み付けの番号を出す」→ 6 桁（10 分・1 回）。
2. 機器の設定ページ（機器のアクセスポイント）に番号を入れる → 機器が `POST /companion/device/pair` → 鍵 `cdk_…` を 1 度だけ受け取り NVS に保存。
3. 鍵: 期限 90 日・取り消し可（画面の「取り消す」）。DB には sha256 だけ。1 人 5 台まで。
4. 総当たりの防止: 番号の誤り 5 回で、組み付け全体を 10 分止める（番号は誰が出したか分からないので全体で数える）。IP ごとの回数制限も併用。
5. 監査（機器ごと）: `companion.code.issue`・`companion.pair`（成功・失敗）・`companion.revoke`・`companion.talk`（長さだけ。話した内容は入れない。内容は会話に残る）。

### 2.2 守り

| 守り | 実装 |
|---|---|
| 機器の鍵で触れる範囲 | `/companion/device/*` の 6 本だけ。他の API は Cookie のセッションしか見ないので 401（試験で確認）。機器側の口は CSRF の対象外（Bearer で Cookie を読まない）、画面側の口（番号・一覧・取り消し）は対象のまま |
| 守る資料 | 機器の会話は**道具・資料検索・Web・OpenCode を使わない**直接の LLM 呼び出し。守る資料（規格・未公開特許）へ触れる道が無い |
| クラウド | 行き先は `security/offline.local_target` でローカルの LLM に限る。機器からは変えられない |
| 秘密の会話 | 持ち主が機器の会話に秘密の印を付けたら、その会話は機器へ返さず（履歴も LLM にも渡さず）、新しい会話へ替える |
| 他の会話 | 機器は自分の会話の、機器が話した分の発言だけを履歴にする（持ち主が PC から足した発言は使わない） |
| 録音 | ディスクへ残さない（ASR の一時フォルダは処理後に消える）。30 秒まで・1 分 12 回まで |
| 持ち主の権限 | `workflows.run` を失う・無効にすると機器も使えない |

### 2.3 機器の会話

機器ごとに 1 つの会話を作る（タイトル「機器: <名前>」。持ち主の会話一覧に出るので PC でも読める）。システムの指示は「声で読まれる短い返事・Markdown なし」。直近 6 往復を文脈に入れる。思考は切る（遅延を減らす）。

### 2.4 読み上げ

返事を文の区切り（60 字程度）に分け、`GET /turns/{id}/speech/{n}` が区切りごとに TTS して 24 kHz・16 bit・モノラルの生 PCM を返す。次の区切りはサーバーが先に合成する。機器は 1 つ目を鳴らしながら次を取る。TTS が未導入なら文字だけ。

## 3. ファームウェア（`devices/m5-stopwatch/`）

- 待ち受け: 時刻・日付・要対応の数と最上位の題・実行中の仕事・接続の状態・電池（縁の弧）。
- **押して話す**: A ボタンを押している間、または画面の長押しの間録音（20 秒まで。音の大きさの帯を出す）→ 離すと送る → 「考えています」→ 返事を表示（振動）→ 読み上げ。
- 返事の表示: 丸い画面の弦の幅に合わせて折り返した大きめの文字（28px）。画面のスワイプ（上下: ページ、左右: 前後の発言）・B ボタン・タップでページ送り。最後のページの次で待ち受けへ。履歴は直近 8 件（起動時にサーバーから取る）。
- 読み上げの途中: B・タップで止める、A を押すとそのまま話し直せる。
- 設定: 初回と、待ち受けで **B ボタンを 3 秒長押し**（起動時に B を押していても入る）。機器がアクセスポイント（`ControlDeck-XXXX`、パスワードは画面に出る毎回ランダムの 8 文字）になり、スマホで開いたページに Wi-Fi の名前とパスワード・ControlDeck の住所・組み付けの番号・機器の名前・音量を**利用者が自分で入れる**。Wi-Fi のパスワードはファームにも開発側にも無い。鍵は NVS。「鍵を消す」もある。
- 電池: 待ち受けは 12 秒で暗く、45 秒で画面を消し CPU 80MHz。Wi-Fi は話す・状態の更新（起こしたとき、5 分に 1 回まで）のときだけ入れ、使い終わって 15 秒で切る。時計は RTC（UTC）と、状態の応答の時刻で合わせる（NTP なし）。

## 4. 書き込み（司令塔用）

```
cd devices/m5-stopwatch
pio run -e m5-stopwatch                 # ビルド（.pio/build/m5-stopwatch/firmware.bin）
# 書き込む前に、元の内容の写しを取る（フラッシュ 16MB 全体）:
esptool.py --chip esp32s3 -p /dev/ttyACM0 read_flash 0 0x1000000 stopwatch-original-16MB.bin
pio run -e m5-stopwatch -t upload --upload-port /dev/ttyACM0
```

元に戻す: `esptool.py --chip esp32s3 -p /dev/ttyACM0 write_flash 0 stopwatch-original-16MB.bin`（取った写しをオフセット 0 から全体を書く）。M5Stack 公式の Easyloader（https://docs.m5stack.com/en/core/StopWatch の Easyloader）で工場ファームを入れ直す手もある。USB-Serial/JTAG で書き込めない状態になったら、ボタンを押しながら USB を挿してダウンロードモードに入る（公式の手順）。

## 5. 取得した外部の物（版を固定・利用者の許可 2026-12-05）

| 名前 | 版 | 出どころ | 理由 |
|---|---|---|---|
| PlatformIO Core | 6.2.0（PyPI） | https://pypi.org/project/platformio/ | ビルドの道具（作業場の外の一時 venv） |
| platform espressif32 | 6.12.0 | PlatformIO 公式レジストリ（公式の StopWatch 設定と同じ版） | Arduino ESP32 のビルド |
| m5stack/M5Unified | 0.3.1 | PlatformIO 公式レジストリ（github.com/m5stack/M5Unified） | StopWatch 対応（ボタン・マイク・スピーカー・振動・RTC） |
| m5stack/M5GFX | 0.3.1 | 同（github.com/m5stack/M5GFX） | CO5300 の画面・日本語フォント |
| bblanchon/ArduinoJson | 7.4.2 | PlatformIO 公式レジストリ | 応答の JSON |

## 6. 未対応・限界

- **実機で未確認**: 画面の見え方・A/B ボタンがどちらの物理ボタンか・マイクの音量・スピーカーの音量と音質・振動の強さ・電池の持ち。コンパイルが通っただけ。
- https は証明書を確かめない（`setInsecure`）。http も含め、鍵は LAN の中を平文か未検証の TLS で流れる。家の LAN の中だけで使う前提。固定（ピン留め）は今後。
- 待ち受けの消費電力: ライトスリープ・ボタンでの起床・ウェイクワード・常時表示は未対応。
- 読み上げはサーバーで合成するので、返事の後に数秒の間がある。区切りごとに先読みして短くしている。
- 認識の言語は ASR の設定（日英自動）に従う。機器から設定は変えられない。
- 画面の表示の自動試験なし（ホストでの描画の試験は未作成）。サーバー側の口の試験（`test_companion.py`）のみ。
