# 計画: シミュレーション開発の知識を第二の脳へ（2026-12-12）

## 0. 利用者の決定

| 日付 | 決定 |
|---|---|
| 2026-11-30 | 最終ゴールは**第二の脳**。関連情報を網羅的に検索できることと、回答の質を上げることへの寄与で、優先順位を決める |
| 2026-12-12 | 「流体シミュレーションを作って」「電磁気解析ソフト」「モータ制御・センサレス制御のシミュレーション」などの注文に応えたい。パワエレをはじめとした技術データを集め、アプリの正確さを担保し、計算式を取り出したい |
| 2026-12-12 | 理論・参照の実装・検証用のベンチマークの 3 層で進める（「それで進めて」）。**第二の脳として使う**（前にも言ったこと） |
| 2026-12-12 | 国会図書館は古すぎるので、構築と取得はやめた（`docs/HANDOFF-knowledge-atlas.md`） |

## 1. 形: 別の目録を作らず、Noesis の網に入れる

- 3 層の知識は、全部 **Noesis に入れて概念でつなぐ**。
  - ① 理論: 式・前提・離散化・制御則
  - ② 参照の実装: OSS の該当箇所
  - ③ 検証用のベンチマーク: 問題の定義・基準値・許容誤差
  - 自分の物: 作ったシミュレーション・合否・メモ・考え
- 引く道は 1 つ。AI アシスタント・DeepResearch・OpenCode／Nexarch の開発は、どれも同じ検索（Noesis の知識の検索と atlas の概念の網）で引く。
- 注文で作ったシミュレーションと、そのベンチマークの合否は、Noesis へ戻す。使うほど網が育つ。
- 例: 「センサレス制御」の概念から、次の 4 つがたどれる。
  - 拡張誘起電圧の観測器の式
  - VESC・SimpleFOC の観測器の箇所
  - 基準のモータ定数と、推定誤差の測り方
  - 過去に作った模擬の結果

## 2. 正確さの担保: ベンチマークの合格を完了の条件に

- 注文の流れ: ①で式を選ぶ → ②を手本に書く → ③の基準値と比べる → 合格したものだけを渡す。
- 許容誤差は、問題ごとに根拠つきで持つ。根拠が無い問題は「参考」で、合否には使わない。
  - 解析解の問題: 収束次数と誤差
  - 実測の問題: 文献の幅
- センサレス制御の推定誤差には、公開の基準値がほとんど無い（調査）。シミュレーションの中では真の位置・速度が分かるので、「真の値 − 推定値」をその場で測る形を検証にする。
- 合否は機械が決める（Nexarch の Lean の検証の段と同じ考え方）。

## 3. 最初に入れるもの（調査の結果。詳細と確認の度合いは `docs/research-sim-knowledge.md`）

### 3.1 検証用のベンチマーク（各分野 5 問）

**流体**
- ポアズイユ・クエット流れの厳密解
- Taylor–Green 渦 2D
- 蓋駆動キャビティ（Ghia 1982）
- DFG 円柱 2D-1: C_D=5.57953523384・C_L=0.010618948146・Δp=0.11752016697。司令塔が FeatFlow の公式ページで一致を確かめた
- DFG 円柱 2D-2
- 次点: 自然対流キャビティ（熱）・Sod の衝撃波管（圧縮）

**電磁気**
- TEAM 7（渦電流・実測値つき）
- 導体球・円柱の渦電流の解析解
- 無限長導線・同軸線路
- 平行平板・誘電体球
- Mie 散乱

**モータ制御**
- PMSM の dq の電圧方程式とトルクの式（定常の検算・MTPA・電圧円）
- SVPWM の線形変調域の上限
- Modelica の電動機の標準例（BSD）で作る基準の波形
- 公開のモータ定数の組
- センサレスの「真の値 − 推定値」の測り方

### 3.2 参照の実装（写してよい・読むだけ、の区分を必ず持つ）

| 区分 | 流体 | 電磁気 | モータ制御 |
|---|---|---|---|
| 写してよい（MIT・BSD・Apache・CC BY） | CFD Python・PhiFlow・lettuce・PyFR | NGSolve/TEAM-problems（MIT・司令塔が確認）・MFEM・scikit-fem・pyleecan | gym-electric-motor・SimpleFOC・ODrive・Modelica Standard Library |
| 読んで学ぶだけ（GPL・AGPL・LGPL） | OpenFOAM・Dedalus・OpenLB・Basilisk・Palabos（AGPL）・SU2（LGPL） | Elmer・GetDP・openEMS・Meep・FEniCSx（LGPL） | VESC（GPL-3。観測器・高周波注入・始動の実装が最も豊富） |

- 読むだけの物は、考え方を引いてよい。コードはアプリへ写さない。区分は Noesis の文書の meta に持ち、開発の道具が写すときに見る。

### 3.3 理論
- CFD Python（CC BY 4.0）・PyFR の文書（CC BY 4.0）。
- MIT OCW・TU Delft OCW（CC BY-NC-SA）。家の中だけで使い、クラウドの LLM へ出さない。
  - TU Delft は基盤の入れ替えで URL が変わり、一部は消える。時期は 2026 年末〜2027 年 2 月と資料で揺れている。先に手元へ写す。
- Wikipedia（日本語のダンプは取得済み。式は英語版が多い）。

## 4. 守ること

- 基準値の数値は事実として持ち、出典を必ず付ける。利用条件の書かれていない資料（TEAM の PDF・DFG のページ）は、ファイル自体を再配布しない。数値・URL・取り方だけを持つ。
- 有料誌の原典（Ghia・de Vahl Davis・Armaly）は、二次情報の数表しか確かめていない。原典と突き合わせるまで「参考」にする。
- OSS の写しは `/data2tb/archives/sim-refs/` に置く。浅い clone で、版を固定する。
- 外へのリクエストに個人情報を入れない。

## 5. 段取り

| 段 | 中身 | 担い手 | 完了の条件 |
|---|---|---|---|
| S0 | Noesis の文書の型を決める: ベンチマーク（定義・基準値・許容誤差・出典・区分）と、参照の実装（repo・ファイル・区分）。分野の置き場（software の分野・新しい engineering の分野など）も決める | Opus | 型と置き場が ARCHITECTURE に書かれている |
| S1 | 3 分野の最初の 15 問をベンチマークの文書にする（原文で確かめた値だけ）。合否を判定する小さな道具（数表と出力を比べる）を作る | Sonnet → Opus が確認 | 15 問が Noesis にあり、判定の道具の試験が通る |
| S2 | 参照の実装の写しと索引（写してよい物を先に） | Sonnet | 写しと区分が Noesis から引ける |
| S3 | 理論: TU Delft OCW の写し（消える前に）・MIT OCW の工学・CFD Python・Wikipedia の式 | Sonnet | 家の中だけの区分で入っている |
| S4 | 開発の流れ: Nexarch／OpenCode の技能「シミュレーションを作る」が、概念の網を引き、ベンチマークの合格を完了の条件にする | Opus＋Sonnet | 3 分野で 1 本ずつ作って合格する |
| S5 | 物差し: 実際の問い 30 個で、必要な理論・実装・検証が上位 10 件に引けた割合を測り、何を深く入れるかを決める | Opus | 評価が `~/ControlDeck-評価/` にある |

## 6. S0 の決定と S1 の結果（2026-12-12）

### S0 の決定

- **置き場**: Noesis の新しい分野 **engineering**（理論・ベンチマーク・作った結果）と、既存の **software**（参照の実装）。別の目録は作らない。
- **本は YAML**: ベンチマークの本は `backend/app/simbench/benchmarks/*.yaml`（1 問 1 ファイル）。形は `backend/app/simbench/catalog.py` の Pydantic が検査する。Noesis へ送るのは**後の段**（S1 では送らない）。
- **入口は判定シート**: 資料は intake 1 つ・判定シート 1 枚を通る決まりのまま。ライセンスが非営利に限る資料（CC BY-NC-SA など）は「家の中だけ」の区分にし、クラウドの LLM へ出さない。
- **状態は 2 つ**: `verified`（一次の出典、または解析解の導出で基準値を確かめ、許容に根拠がある。合否に使う）と `reference`（二次情報だけ、または許容の根拠が無い。参考で合否に使わない）。
- 利用条件の書かれていない資料（TEAM の PDF・DFG のページ）は同梱せず、数値・URL・取り方だけを持つ。

### S1 の結果

- 15 問（流体・電磁気・モータ制御 5 問ずつ）。verified は 9 問、reference は 6 問。
  - verified: ポアズイユ・Taylor–Green 2D・DFG 2D-1・DFG 2D-2・渦電流の円柱（解析解）・同軸線路・平行平板と誘電体球・PMSM の dq の式・SVPWM の上限・GEM の既定定数。
  - reference: 蓋駆動キャビティ（Ghia の転記は二次のみ）・TEAM 7（原本 PDF が画像で未照合・許容の根拠なし）・Mie（一次の出典なし）・Modelica の標準例（波形を未生成）・センサレスの誤差（公開の基準なし。測り方だけ）。
- 合否の判定 `backend/app/simbench/judge.py`: 量ごとの差・許容・合否と全体（pass / fail / reference）。数表は点ごとの差の max_abs か rms（問題が持つ）、センサレスは真の値 − 推定値の 最大・RMS・定常の偏差。reference は全体に入れない。
- CLI: `./deck.sh simbench list|show <id>|judge <id> <出力の JSON>`。試験: `backend/tests/test_simbench.py`。
- 次の段: S2（参照の実装）、Noesis への送り込み（engineering・software）。reference の 6 問は、原典との突き合わせか許容の根拠が揃ったら verified に上げる（`missing` に足りないものを書いてある）。

## 7. S2 の結果（2026-12-12）

### 作ったもの
- **Noesis**（feat/engineering-shard）: 分野 `engineering`（技術・公開・index_only）を BUILTIN に足した。文書の種類 `benchmark`・`code_ref` を DOC_KINDS に足した。`POST /atlas/mentions` の `shard` を books・engineering・software に広げた（概念の札の `books` の数・年代・定義には books の言及だけを使い、他の分野の言及は `mentions` に shard つきで出る）。Noesis の版上げは司令塔。
- **ControlDeck**: `./deck.sh simbench push` と `./deck.sh simrefs push`（`--dry-run`・`--no-link`・`--no-lookup`・`--repo`）。通信は hub_link.call の 1 本。写しの中のコードは読むだけで実行しない。

### 送る文書の形
- ベンチマーク: 分野 engineering・種類 benchmark・ident `simbench:<id>`。本文＝問題の定義・パラメータ・比べる量と基準値と許容（根拠つき）・（解析解の導出）・（足りないもの）・出典・利用条件・使い方。meta＝YAML をそのまま辞書にした `simbench`・`status`・`domain`・`concepts`（日英）・`cost`。
- 参照の実装の索引: 分野 software・種類 code_ref・ident `simref:<owner>/<repo>:<path>`（行の範囲があれば `#L開始-終了`）。本文＝見出し（題・repo・コミット・ファイル・ライセンスと区分・選んだ理由・概念の札）＋原文の抜粋（既定で 40000 字まで。ノートブックは説明とコードのセルだけ）。meta＝repo・commit・path・lines・license・license_spdx・**copy_class**・**read_only**・domain・why・concepts。read_only の文書は本文の先頭と abstract の先頭に「読んで学ぶだけ。アプリへ写さない（GPL の義務が生じる）」。
- 判定シート: 種類 public_source（公開・AI 利用可・Noesis へ可）を通す。policy の decision に copy_class・ライセンスも入れる。シートの答えが違えば 1 件も送らない。

### 選んだ箇所（`backend/app/simbench/refs.yaml`・手で持つ表）
- 17 repo・101 箇所（repo ごと 4〜8）。流体 29（CFD Python 6・PhiFlow 4・lettuce 8・PyFR 5・OpenFOAM 6）・電磁気 33・モータ制御 39。copyable 12 repo（75 箇所）・read_only 5 repo（26 箇所。VESC・OpenFOAM・Elmer・Meep・openEMS）。
- 例: VESC の観測器・PLL・SVM・弱め界磁・HFI（foc_math.c・mcpwm_foc.c の行の範囲）／SimpleFOC の loopFOC・setPhaseVoltage・電流制御の自動設計／gym-electric-motor の PMSM／NGSolve の TEAM 7・13・23・24／MFEM の ex3（curl-curl）・tesla／scikit-fem の ex33（Nédélec）・ex46（導波管）／CFD Python の Step 4・10・11・12／lettuce の BGK・TRT・D2Q9・Taylor–Green／OpenFOAM の icoFoam。

### 概念へのつなぎ方
- 概念の札は**日英の組**（YAML の `concepts.ja[i]` と `concepts.en[i]` が同じ概念。長さが違えば形の検査・送る前の検査で止まる）。1 つの組が 1 行の言及になる: 名前＝ja（日英が同じ綴りなら別名なし）・`aliases`＝[en]。先頭のチャンク（chunk_ord 0・札が載っている）に、role=mention・basis=tag・confidence 0.8・review_status=pending・引用なしで結ぶ。
- Noesis（`POST /atlas/mentions` の `aliases`・20 まで）: 名前で既存の概念が見つからなければ別名でも探し（正規化キー・寄せた記録・別名の表の完全一致）、見つかった・作った概念へ無い別名を EntityAlias に足す。日と英が 1 つの概念にそろい、「センサレス制御」と「sensorless control」が割れない。aliases の無い従来の言及は動きが変わらない。
- 名寄せ（辞書）: 組の ja・en の両方で `GET /atlas/concepts/lookup` を引き、辞書（Wikipedia 由来の concept_dict）に当たれば日の題 → 英の題 → 別名の順でその `entity_id` を付ける（aliases も渡すので、辞書の概念へ対訳が別名として足る）。自前の札は辞書の口（`/atlas/concepts/bulk`）へ入れない（出どころを混ぜない）。
- 実際の Noesis の入口へ 116 文書と言及を通した確認では、一意の名前 約 600 が概念 284（別名 273）にそろった。再送は全件更新で増えない。報告の `matched_title`・`matched_alias`・`unmatched` で辞書に当たった割合が分かる。
- 引用（quote）は付けないので、概念の札の「定義」には混ざらない。

### 次の段
- 本番の Noesis へ送る（司令塔）: Noesis を版上げして常駐へ入れた後、`./deck.sh simbench push`・`./deck.sh simrefs push`（先に `--dry-run`）。
- S3（理論）。S4（開発の流れが概念の網を引く）。

## 8. S4 の結果（2026-12-12）: 開発の文脈（汎用の部品）

利用者「シュミレーションというワード固定とかはやめてね」（2026-12-12）。S4 は「シミュレーションの技能」ではなく、**どんな開発の依頼にも付く汎用の部品**として作った。**決まった言葉・分野・正規表現で発動しない**。

- **部品**: `backend/app/knowledge/dev_context.py` の `build(task_text, *, consumer)`。依頼の文をそのまま既存の串刺し検索（`unified_search.search`・新しい検索の道なし。types は general/paper/book/research）へ通し、返った**点数（score.final）の近さだけ**で選ぶ。守り（秘密・案件・規格）は consumer・`federated.noesis_allowed`・会話の鍵に任せ、自前の判定を持たない。種類の見分けは文書の ident の形（`simbench:`・`simref:`）だけ。
- **選び方**: 点数が 下限（Noesis の 1 つのリストで 5 位＝1.5/(60+5)）以上、かつ最も近い 1 件の 7 割以上。近いものが無ければ空（何も足さない）。しきい値は暫定で、S5（実際の問い 30 個）で較正する。参照の実装は最大 3・概念や文書は最大 3・完了の条件は最大 2。
- **完了の条件**: 目録 `simbench.catalog` で **verified** のベンチマークだけ。`./deck.sh simbench judge <id> <結果の JSON>` の使い方つき。**reference は「参考（合否に使わない）」として知識の欄にだけ**。
- **参照の実装**: 区分（`copy_class`）を写しの MANIFEST（`simbench/refs.py`）か文書の注記から読み、read_only（確認できないときも）は「読んで学ぶだけ・写さない」と明記する。
- **出力**: (a) 担い手に渡す文（「## 関連する知識（第二の脳）」「## 完了の条件（検証）」・上限 2,500 字・出典の ident つき）、(b) 構造化した結果（選んだ文書・点数・かかった時間・状態 ok/empty/failed/timeout）。検索が失敗・遅い（全体 4 秒）ときは空で続ける。
- **組み込み**（設定 `dev_context`・既定は入。OpenCode の設定 `settings.json`・`PUT /feature/opencode/workflow`）: ① AI アシスタント→OpenCode（`chat_persist._run_chat_job`。直接・自動の引き渡しの両方）: 調べた結果の次・展開した圧縮ファイルの前に足す（順序は `_code_preface`）。② Nexarch の依頼書の下書き（`agent_mcp._with_dev_context`）: 完了の条件を acceptance の**後ろ**・関連する知識を background の後ろへ足す（既存の欄は消さない。下書きなので利用者がカードで直せる）。
- 担い手の固定の指示（developer.md など）は変えない。試験 `backend/tests/test_dev_context.py`（言い回しが違っても同じ結果・語で発動しないことを含む）。

