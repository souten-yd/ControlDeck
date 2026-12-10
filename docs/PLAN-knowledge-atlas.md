# 技術の体系（Knowledge Atlas）の計画 — 国立国会図書館の技術図書から

2026-12-11 作成（Opus）。引き継ぎは `docs/HANDOFF-knowledge-atlas.md`。画面の設計は `docs/design-knowledge-atlas.md`（Fable）。

## 0. 目的と利用者の決定

利用者（2026-12-11）の依頼は次のとおり。
- 国会図書館を検索し、分野ごとに体系立てて知識を抽出する。
- AI アシスタント・調査・CLI・OpenCode の開発調査に使えるように、機能を作り直す。
- チームは Opus が組織し、並行で時間の効率と品質（使いやすい UI/UX）を目指す。

ベースにした構想（利用者が貼った案）のうち、次の 4 点を採る。
- 新しい DB 製品や独立アプリは作らず、ControlDeck と Noesis の 2 リポジトリの中で完結する。
- **資料の体系（図書の分類）と知識の体系（技術の概念）を分けて持ち、相互に結ぶ。**
- L0（原文）〜L4（分野）の階層を持つ。どの階層から入っても L0 の原文にたどり着けるようにする。
- 処理の段 P0〜P5 を、重要度に応じて段階的に上げる。

## 1. 事実（Phase 0 の棚卸しと調査・2026-12-11）

### 1.1 NDL の側（公式の一次情報。調査の記録は §9）

| 項目 | 事実 | 設計への影響 |
|---|---|---|
| 書誌の一括 | 「NDL オープンデータセット」の `dataset_YYYYMM_t_internet_NN.zip`（TSV。PDM・申請不要）。列は 永続的識別子・タイトル・巻次・著者・出版者・出版日（W3CDTF）・ISBN・容量・**分類（NDC/NDC8/NDC9/NDLC）・件名（NDLSH）・公開範囲・権利区分** | **P0 は API ではなくこの一括ファイルで作る**。NDL への負荷はほぼ 0 |
| 件数（実測） | `_01` の 1 ファイルが 73,950 件。権利区分は 保護期間満了 79%・裁定 14%・許諾 7%。NDC の無いものが 11.5%。NDC の 4 類と 5 類が 10.7%（54x 電気・49x 医学・45x 地学が多い） | 全体を約 37 万とすると、技術・自然科学（4・5 類）は約 4 万冊。保護期間満了はそのうち約 3 万冊（推定） |
| 全文 | 次世代デジタルライブラリー（lab.ndl.go.jp/dl）の Book API。`fulltext/{PID}` は ZIP で、コマごとの txt・座標つき json・全連結の txt と jsonl。`layouttext/{PID}` は ZIP で、コマごとの XML（LINE の TYPE・座標・CONF・ORDER＝読む順）。2025-08 から試行提供 | P1 は PID ごとに layouttext を取る。生の ZIP を保存し、形式の版を持つ |
| 対象の範囲 | 全文があるのは「保護期間満了の図書」約 28 万点と古典籍。**データセットの PID でも全文 API が `403 This PID is not allowed` を返すものがある**（実測: 953452）。検索 API で見つかる PID（例 1025358）は取れる | P1 の前に「取れるか」を知る必要がある。取れない本は P0 のまま、理由を「全文なし」として残す |
| 見本の実測 | 1025358『電気機械変圧器及非同期機』（1935・NDC 542）は 114 コマ（見開き 4048×2864）。layouttext は 305KB、fulltext は 1.1MB | 1 冊の生データは約 1.4MB。3 万冊で約 42GB（QNAP なら可） |
| **OCR の質** | 本文の CONF は約 0.8〜0.93。**数式は大半が 〓（判読不能の印）**。旧字体（變壓器・鐵心・圖）、仮名の間に空白が入る | ① 検索は**新旧字体を寄せる**のが必須 ② 数式・図は P4 で画像（IIIF）から VLM で読み直す ③ 〓 の率を OCR の質の指標にする |
| 図版 | Illustration API と IIIF の `pct:` 切り出し。検索結果に図の種類ごとの数（graphic_illust 145 など）が付く | P4 の対象の選び方に使う |
| 典拠 | NDLSH の TSV（日次更新・申請不要・出典明示）。NDLC と NDC9・NDC10 の記号を含む | 件名から概念の種（L3）を作る |
| NDC の表 | 分類表そのもの（名前と階層）は日本図書館協会の著作物。電子版の配布は無い | **分野の名前（L4）は自分たちで書く**。NDC は記号と対応だけを持ち、表の文言は写さない |
| 利用条件 | 個人・非営利は申請不要。ただし**継続的にアクセスするなら、申請の要否にかかわらず利用の連絡を求める**（ndlsearch の API の案内）。頻度の数値は非公表で、多重アクセスは避ける | 取得は直列・既定 1 件 / 3 秒・1 日の上限あり。**継続取得の連絡は使う人が出し、設定のチェックで表す**（§8） |
| 再利用 | 保護期間満了のデータは PDM。加工したら「編集・加工した旨」を書き、自由利用できる旨の表記を保つ。AI・RAG に使うことへの公式の言及は無い | 区分は「公開・AI 可」。出典の表示を資料の詳細に必ず出す |

### 1.2 ControlDeck の側（`/data1tb/ControlDeck/app-strata` の main・0710b321）

- **取り込みの入口**は `knowledge/intake.admit` の 1 つ。種類の一覧は、`intake.KIND_RULES` と `policy_sheet.KINDS` の 2 か所にある。
  - `book` は「機密・local_only」に固定されている（買った本の想定）。パブリックドメインの本の行が無い。
  - 「書誌だけ・本文は持たない」は `Admission.store_fulltext=False` で表せる。ただし、そうなる道は規格の判定だけ。
- **intake は判定シートの `decide` を呼んでいない**。後の段は legacy の読み替えで読んでいて、AGENTS.md の記述とずれている。今回は、新しい種類を判定シートの行として足すところまでにとどめる。置き換えそのものは別の課題で、`docs/ISSUES.md` に記録する。
- 本の章は `meta.book.toc` から、その都度計算している。**概念と文書を結ぶ表・NDC の欄・ISBN 以外の識別子の表は無い**。エッセンス（8 種・原文と一字一句照合）と知識マップ（書誌の関係 1〜2 hop）はある。
- docextract は PDF のパスだけを受ける。`from_docling` という外部レイアウトの変換はあるが、どこからも呼ばれていない。
- 検索の口は次のとおり。
  - 画面・AI アシスタント（`search_knowledge`）・MCP（`knowledge_search`・`noesis_search/read/changes`）がある。
  - **Deep Research は手元の Knowledge を検索していない**。**CLI に検索は無い**。
- Knowledge の画面のタブは、探す・資料・入れる・翻訳。エキスパートは `useExpert()`。

### 1.3 Noesis の側（0.2.19・main）

- **知識の分野（shard）**: 分野ごとに 索引と本体 の SQLite を 2 つ持つ。中身は FTS（bigram）・INT8 のベクトル・変更の記録。入口は `knowledge/intake.py` の 1 つ。ControlDeck は連携の鍵で、`POST /knowledge/documents` から書ける。
- **connector の枠**（`connectors.py` の `Spec`・`conn_v08.py`）がある。間隔・予算・利用条件・`Ctx.get` の礼儀を持つ。国会会議録が手本。
  - ただし結果の行き先はニュースの DB の `documents`（要旨だけ）で、**知識の分野へつなぐ道が無い**。**汎用の続き（cursor）も無い**。
  - 1 回 150 秒・直列・1 日の上限は 10 万件・4GB。
- 仕事の列は 2 つある。
  - `jobs`: 種類が固定の 6 つで、どれも記事かイベントが対象。
  - 掲示板の `board_tasks`: 汎用。
- 物（entities）・関係（relationships。part_of・uses など）・主張と根拠（claims・evidences）・地図がある。**分類の木の表と、知識の分野の文書と物を結ぶ表が無い**。抽出の流れはニュースが前提。
- 原本のファイル（ZIP・画像）を置く場所が無い（ControlDeck から送る画像だけ）。
- QNAP（J3455・16GB）では LLM を動かさない。読み書きはまとめ書きで最小にする。

## 2. 全体の形

```
NDL（一括 TSV・次世代DL の API・IIIF・NDLSH）
   │  取得は Noesis だけ（connector の礼儀・予算・利用条件）
   ▼
Noesis（QNAP・正本）
   ├ 分野 books … 図書の文書（ident ndl:<PID>）・本文・チャンク・FTS・ベクトル
   ├ 原本の置き場 … artifacts/ndl/<PID>/layout.zip（生のまま・形式の版つき）
   ├ 体系の表 … 分類の木（taxonomy）・文書の分類（doc_classes）・概念との結び（knowledge_mentions）
   ├ 物・関係 … 概念（entity type=concept）・part_of / uses / related / causes
   └ 処理の列 … jobs に「文書」が対象の種類を足す（P2〜P5）。優先度つき
   ▲   │ PC は jobs を借りて処理し、結果を書き戻す（既存の連携の鍵・hub_link.call の 1 本）
   │   ▼
ControlDeck（推論 PC）
   ├ 処理の係 atlas_worker … P2 分割・埋め込み／P3 要約・概念・エッセンス／P4 数式・図／P5 相互の検証
   ├ 読む側 … 串刺し検索（unified_search）・AI アシスタント・Deep Research・MCP・CLI
   └ 画面 … Knowledge に「体系」タブ（Fable の設計）
```

- **正本は Noesis**（PLAN-integrated-knowledge 1.6 を守る）。ControlDeck は消えても作り直せる。PC の写しは、既存の `noesis_replica` で分野 `books` を選べば持てる。
- **外への取得は Noesis の connector だけ**。ControlDeck から NDL へは取りに行かない。例外はページの画像（IIIF）で、これも Noesis が取って置き場に溜め、ControlDeck は Noesis から読む（§4.4）。

## 3. 二つの体系と階層

### 3.1 資料の体系（どの本か）

- **L4 分野**: 自分たちで書く分野の木。初版は約 12 分野で、利用者の案の 10 分野に「医学・薬学」「地学・天文」を足す。
  - 各分野は NDC の記号の範囲（前方一致の集合）で定義する。例: 電気・電子工学 = 54・549、機械工学 = 53。
  - 表は `taxonomy`（scheme=`field`）。名前・説明は自分たちの文。**NDC の表の文言は写さない**。
- **NDC・NDLC・NDLSH**: 記号と件名をそのまま doc_classes に持つ（scheme=`ndc`・`ndlc`・`ndlsh`）。記号から分野へは表で引く。
- **L1 図書・章・節**: 章と節は layouttext の `TYPE="タイトル本文"` などの見出しの行から作る。本の文書の `meta.book.toc` に入れる（ControlDeck の chapters.py と同じ形）。

### 3.2 知識の体系（何の知識か）

- **L3 概念**: entities の `type=concept`。種は 3 つ。
  - NDLSH の件名（典拠。確定）
  - 見出し（章・節の題）
  - P3 の抽出（本文から。未確認として保存）
- **概念の間の関係**: relationships の part_of（上位・下位）・uses・causes・related。根拠（evidences）が無い関係は確定しない（AGENTS の決まり・PLAN-integrated-knowledge の Evidence）。
- **概念と分野**: 概念は複数の分野に属してよい（例: 熱伝導 → 機械・電気・材料）。属する度合いは、結ばれた本の分野の数で決め、表は作らずに計算する。
- **L2 知識（エッセンス）**: 既存の essence の 8 種（原理・仕組み・制約 など）を本の章ごとに作り、概念に結ぶ。数式・物性値・設計手法は P4 で足す。
- **L0 原文**: チャンクの locator に `pid`・`koma`（コマ番号）・行の座標を持つ。どの L から入っても、ここでページ画像と原文に戻れる。

### 3.3 結びの表（Noesis のニュースの DB に足す。物と同じ場所）

```
taxonomy(id, scheme, code, label, parent_id, meta)                     -- 分野の木・NDC の記号（ラベルは分野だけ）
doc_classes(shard, doc_ident, scheme, code, basis)                     -- 文書 ⇄ 分類（basis = catalog | inferred）
knowledge_mentions(id, shard, doc_ident, chunk_ord, entity_id, role,   -- 文書の断片 ⇄ 概念
                   quote, basis, confidence, review_status, created)   --   quote は原文の一字一句（essence と同じ照合）
```

- 既存の `article_entities` はニュース専用なので、混ぜない。
- 既存の `repl_log`（Noesis 同士の同期）に載せる。

## 4. 処理の段（P0〜P5）と担当

| 段 | 中身 | 場所 | 起動 | 版 |
|---|---|---|---|---|
| P0 | 書誌・分類・権利・公開範囲（一括 TSV）。NDLSH を典拠として取り込む | Noesis connector `ndl_catalog`（月 1 回） | 自動 | `catalog_ver` |
| P1 | 全文の取得（layouttext → 無ければ fulltext）・生の ZIP の保存・コマごとの本文と見出し・目次・FTS | Noesis connector `ndl_text`（毎晩・予算内） | 対象分野・優先度順 | `text_ver` |
| P2 | 章・節の分割・チャンク・埋め込み（本文の正規化＝新旧字体を寄せる・仮名の空白を除く・〓 を数える） | ControlDeck atlas_worker | Noesis の jobs | `split_ver`・`embed_model` |
| P3 | 章の要約・概念の抽出・エッセンス・文書と概念の結び | ControlDeck（ローカル LLM） | jobs | `extract_ver` |
| P4 | 数式・図表の読み直し（IIIF の画像 → VLM）・物性値・設計手法 | ControlDeck（手元の VLM） | jobs（〓 の多い章・図の多い章から） | `figure_ver` |
| P5 | 概念の名寄せ・関係の確定（複数の本の根拠）・論文・特許・規格との結び | ControlDeck | 夜にまとめて | `link_ver` |

### 4.1 優先度（どの本から上げるか）

`score = 分野の重み（利用者の指定） + 需要（検索・AI アシスタント・調査で引かれた回数の減衰つきの和） + つながり（熱い概念に結ばれた数） + 質（OCR の CONF が高い・〓 が少ない）`

- Noesis が P1 の取得順と jobs の発行に使う。
- 需要は、ControlDeck が検索のたびに「引いた文書の ident」を送る。既存の `/jobs/complete` に載せず、`POST /knowledge/demand` を 1 本足す。
- 利用者が本を指定すれば、すぐ最高の優先度になる（画面の「この本を深く読む」）。

### 4.2 予算（既定値・設定で変える）

- **NDL への通信**
  - 直列で、1 件ごとに 3 秒以上空ける。
  - 1 日に P1 は 300 冊（約 420MB）まで。評価の段では 100 冊。
  - 429 か 5xx が来たら、指数で待って上限は 30 分。3 回続いたらその日は止める。
  - User-Agent は汎用名の `Noesis-fetcher/<版>`（連絡先は入れない）。
- **PC の処理**: 利用者の前景を優先し、既存の analysis と同じく空いているときだけ動かす。P3 は 1 冊あたりのトークンの上限つき。

### 4.3 区分（判定シート）

| 権利区分 | 区分 | 本文 | AI | 理由 |
|---|---|---|---|---|
| 保護期間満了（インターネット公開） | public | 持つ | allowed（クラウドも可） | PDM。出典と「加工した旨」を表示 |
| 許諾・裁定 | public（書誌だけ） | 持たない（store_fulltext=False） | 書誌だけ allowed | 本文の再利用の条件が資料ごとに違う。読むときは NDL の画面へのリンク |
| 送信・館内 | 対象外 | — | — | 取りに行けない |

- ControlDeck: 判定シートに新しい種類 `public_domain` を足す（CLASSIFY に行・why・basis）。`intake.KIND_RULES` にも行を足し、`test_policy_sheet` の一致の試験を通す。
- Noesis: 同じ規則を Noesis の判定にも足す（同じ表の試験）。

### 4.4 ページの画像

- 画面で原本を見るとき、ControlDeck は Noesis の `GET /knowledge/books/{pid}/page/{koma}` を呼ぶ。
- Noesis は置き場に無ければ IIIF から 1 枚取り、置き場に溜める（connector の Ctx の礼儀を通す）。
- 置き場の上限を持ち、LRU で消す（原本はいつでも取り直せる）。P4 も同じ口を使う。

## 5. 使う側（AI アシスタント・調査・CLI・OpenCode）

| 使い手 | いま | 足すもの | ルート |
|---|---|---|---|
| 串刺し検索（画面・`GET /api/v1/search`） | federated が Noesis を問う | 分野 `books` を対象に入れ、結果に pid・コマ・章を出す。**問い合わせの新旧字体を寄せる** | `search-unified`（既存） |
| AI アシスタント | `search_knowledge` | 結果に「概念の札」（定義・関連・根拠の本）を足す | 既存（caller を足すだけ） |
| **Deep Research** | 手元の Knowledge を引かない | 調査の道具に `knowledge_search`（unified_search と同じ関数）を足す | 既存の `search-unified` に caller を足す |
| MCP（OpenCode・Claude Code） | `knowledge_search`・`noesis_*` | `atlas_browse`（分野 → 概念 → 本）・`atlas_concept`（概念の札と根拠） | 既存の `mcp-knowledge` に道具を足す |
| **CLI** | 無い | `./deck.sh knowledge search "<問い>" [--field 電気] [--json]`・`./deck.sh atlas tree / concept <名> / book <PID>` | CLI は backend の同じ関数を呼ぶ（新しいルートなし） |

- **OpenCode の開発調査**とは、作業場の OpenCode が MCP の `atlas_*` と `knowledge_search` で、原理・設計の手法を根拠（本・ページ）つきで引くこと。結果は件数と最大 5 行に絞る（Code Mode の決まり）。

## 6. 画面（Fable が設計・Claude が磨く）

- **Knowledge に「体系」タブ**（探す・**体系**・資料・入れる）。
  - 分野 → 概念 → 本・章 → ページ（原文と画像を並べる）を、2 手以内でたどれるようにする。
  - 概念の札に載せるもの: 定義（エッセンス・根拠つき）・上位と下位・関連・この概念を扱う本の順位・時代の分布。
- **資料の詳細**（LibraryDocument）は既存のものを使う。本の目次・ページの画像・出典の表示（PDM の表記）を足す。
- **Noesis の取得先の画面**: connector `ndl_catalog` と `ndl_text` のカードに、分野の選択（チェック）・初期の処理の段・予算を出す。既定で見せるのは進み具合（P0〜P5 の冊数）だけ。
- エキスパートで開くもの: 処理の列・OCR の質（CONF・〓 の率）・埋め込みの設定・作り直し・負荷。
- 完了の定義: 320px と 1280px、ダークとライト、エキスパートの切と入を実画面で確かめる。

## 7. 進め方（班と波）

| 班 | 担い手 | 受け持ち |
|---|---|---|
| 司令塔 | Opus | 計画・契約（表と API）・判定シート・ルートマップ・レビュー・関門・本番・評価 |
| 画面 | **Fable** | 体系タブ・本の詳細・Noesis の connector のカードの設計と見本（設計の文書＋動く見本） |
| Noesis | Sonnet | connector（ndl_catalog・ndl_text）・汎用の cursor・分野 books・原本の置き場・体系の表と API・jobs の文書の種類 |
| ControlDeck | Sonnet | 判定シートの種類・layouttext の変換・atlas_worker（P2・P3）・使う側（Deep Research・MCP・CLI）・体系タブの実装 |

- **波 1（並行）**
  - Fable: 画面の設計。
  - Noesis 班: P0 と P1 と表。
  - ControlDeck 班: 判定シート・変換・正規化・Deep Research と CLI の検索。
  - 互いに依存しないよう、契約（§3.3 の表と §10 の API）は Opus が先に決める。
- **波 2**: atlas_worker の P2・P3、体系の API、体系タブの実装。**評価 100 冊**。
- **波 3**: P4・P5、論文・特許・規格との結び、**評価 1,000 冊 → 10,000 冊**。

## 8. 評価と関門（AGENTS「効果と処理時間を測る」）

| 段 | 冊数 | 測るもの | 合格の目安 |
|---|---|---|---|
| E1 | 100（電気・機械・材料から） | 取得の時間と NDL の応答・1 冊の容量・P2 と P3 の時間（1 冊あたり）・QNAP の CPU と IO | 1 冊の P1 が 10 秒以内・QNAP の load が上がりすぎない |
| E1 | 同上 | 検索の正しさ: 本から作った 50 問（手元の LLM で問いを作り、答えの本とページを正解にする）で、上位 10 件に正解のページが入る割合を、**新旧字体の寄せの前後**で比べる | 寄せで向上を確認してから入れる |
| E1 | 同上 | 概念の抽出: 30 冊の抜き取りを Opus が原文と照らす（誤り率） | 誤り率 20% 以下の種類だけ確定。超えたら未確認のまま |
| E2 | 1,000 | 同上＋優先度の効き・ディスクの伸び・写しの追いつき | — |
| E3 | 10,000 | 同上＋検索の P95・FTS の大きさ | — |

- **NDL への継続利用の連絡**は、connector の設定のチェック `contact_registered`（既定は切）で表す。切のうちは本文の取得が累計 1,000 冊で止まり、理由を出す。入なら止めない。連絡したかどうかはコードや文書に書かない（使う人ごとに違うため・2026-12-11 利用者）。礼儀（直列・3 秒・1 日の予算）はどちらでも同じ。

## 9. 調査の記録

- NDL サーチ API の案内（申請・頻度）: https://ndlsearch.ndl.go.jp/help/api
- 次世代デジタルライブラリーの API: https://lab.ndl.go.jp/service/tsugidigi/apiinfo/
- 構造化テキストの提供開始: https://lab.ndl.go.jp/news/2025/2025-08-26/
- オープンデータセット: https://www.ndl.go.jp/jp/dlib/standards/opendataset/index.html
- Web NDL Authorities のダウンロード: https://id.ndl.go.jp/information/download/
- ndlocr-lite（CC BY 4.0・CPU で可）: https://github.com/ndl-lab/ndlocr-lite（今回は NDL の OCR 済みの本文を使うので要らない）
- 実測（2026-12-11）は次の 3 つ。
  - `dataset_202602_t_internet_01.tsv` の分布。
  - PID 953452 は全文 API で 403。
  - PID 1025358 の layouttext と fulltext の形式。

## 10. 契約（波 1 で両班が合わせる口）

**Noesis が出す（連携の鍵・ControlDeck だけ）**
- `GET  /api/v1/atlas/taxonomy?scheme=field` … 分野の木（件数つき）
- `GET  /api/v1/atlas/fields/{code}/concepts?limit=` … 分野の概念（本の数の順）
- `GET  /api/v1/atlas/concepts/{id}` … 概念の札（上位・下位・関連・根拠の本と断片）
- `GET  /api/v1/atlas/books?field=&q=&stage=&cursor=` … 本の一覧（段・分類つき）
- `GET  /api/v1/knowledge/books/{pid}/page/{koma}` … ページの画像（置き場 → 無ければ IIIF）
- `POST /api/v1/knowledge/demand` … 引かれた文書（ident の列・どこから）
- `POST /api/v1/atlas/mentions`・`POST /api/v1/atlas/classes` … PC が P3・P5 の結果を書き戻す（冪等・版つき）
- jobs の種類 `atlas.p2`・`atlas.p3`・`atlas.p4`・`atlas.p5`。対象は `doc:books:<ident>`。

**文書の形（分野 books）**
- ident は `ndl:<PID>`。
- meta の中身:
  ```
  {
    source: "ndl", pid, title, volume, authors[], publisher, year,
    ndc, ndc9, ndlc, ndlsh[], rights, access,
    stage: "P0".."P5", text_format: "layouttext/1" | "fulltext/1",
    ocr: { conf_mean, geta_ratio },
    toc: [{ title, koma, level }],
    attribution: "出典: 国立国会図書館デジタルコレクション（編集・加工済み）"
  }
  ```
- チャンクの locator は `{ pid, koma, lines: [[x, y, w, h], ...], heading }`。

## 11. どの本も体系へ・選別・後から変換・現代語（2026-12-11 利用者の追加）

利用者は次の 5 点を求めた。
- NDL 以外の本（Knowledge の資料 › 本で入れた PDF・EPUB など）も、自動で体系立てて知識を整理できないか。
- 取り込むときに冒頭を要約し、学術的に関係の無いものを判断する。不要な知識を取り込まない。
- 後から取り込める。既に取り込み済みのデータも知識へ変換できる。
- 知識はできるだけ原文で持つ。
- ただし日本語は現代語に統一する。

### 11.1 1 本の流れ（出どころを問わない）

- 段 P2 以降（atlas_worker）は「本の出どころ」の差し込み口を 2 つ持ち、その後の処理は同じにする。
  - **Noesis の本**（NDL）: jobs を借りる。
  - **ControlDeck の本**（資料集 books・ほかの資料集の本や長い文書）: 手元の台帳から引く。台帳の形は既存の translate_queue と同じ（状態・再開・前景への道譲り）。
- **区分は文書から派生のすべて（要約・概念との結び・エッセンス・関係）へ引き継ぐ**。
  - 買った本（book は機密・local_only）は手元の LLM だけで処理する。
  - その結果は金庫の分野（Noesis の vault）か ControlDeck の中に置き、公開の体系には混ぜない。
  - 体系の画面と道具は、読む人の鍵の範囲でだけ出す。
  - そのために `knowledge_mentions` に `sensitivity`・`ai_use` を持たせ、atlas の API は鍵の範囲で絞る。
- 同じ概念には、公開の本と手元の本の両方から結べる。ただし手元の本の根拠は、範囲の外には「件数」すら出さない。

### 11.2 選別（P1.5 triage）— 冒頭の要約と、学術的な関係の判断

- **いつ**: 本文が手に入った直後で、重い段（P2 の埋め込み・P3 の抽出）の前。
  - NDL の本: P1 の後。
  - 手元の本: 取り込みの直後。
- **何を読むか**: 書誌（題・分類・件名）・目次・冒頭（序文と最初の章の初めの数コマ。上限は約 6,000 字）。全文は読まない。
- **出すもの**
  - 冒頭の要約（3〜5 文）。
  - 判定（**取り込む／保留／取り込まない**）と理由。
  - 主な分野。
  - 知識の種類の見込み（原理・方法・データ・設計・実験・歴史・法規）。
- **判断の基準**: 原理・方法・データ・設計・実験などの学術・技術の知識を含むかどうか。
  - 含まないものの例: 社史・沿革・名簿・宣伝の型録・写真帖・行事の記録・数字だけの事業報告・読み物・小説。
  - 迷うものは「保留」にして、人が決める。
- **安い前段**: 書誌の規則（題に「写真帖」「沿革」「名簿」「記念」を含む・分類が 540.9 の事業誌など）で先に「保留」へ寄せる。規則は語を 1 つずつ足し継がず、種類の表として持つ。LLM の判定を省けるのは、規則で「取り込む」と決まる明らかなものだけにする。
- **取り込まない本**は、書誌・冒頭の要約・判定の理由・本文の置き場（NDL の本は原本の ZIP）だけを残す。チャンク・埋め込み・概念・エッセンスは作らない。画面の「取り込む」でいつでも流れに戻せる。
- **測る**: 100 冊で、判定を Opus が書誌と冒頭を読んで照らし、誤って捨てた率と誤って入れた率を出す。誤って捨てた率が 5% を超えたら、閾値を「保留」寄りにする。
- 担い手は手元の LLM（ControlDeck のゲートウェイ）。NDL の本（公開・AI 可）は、手元が混んでいればクラウドの安いモデルも使える。手元の本は手元だけ。

### 11.3 後から取り込む・既にあるデータを知識へ

- **後から**: 本は「書誌だけ」「本文あり・未変換」の段で止めておける。画面の「知識に変換」（本ごと）と、エキスパートの「まとめて変換」（分野・資料集ごと）で流れに乗せる。
- **既にあるデータ**: `./deck.sh atlas backfill [--collection books|<名前>] [--kind book] [--dry-run]` と画面のボタンで、既存の文書を台帳へ積む。
  - 選別（11.2）から通す。
  - 段ごとの版（doc_stages・`extract_ver` など）で、済んだ段は飛ばし、版が古い段だけを作り直す（既存の rebuild --changed-only と同じ考え）。
  - NDL の本も、置き場の原本から P1 をやり直せる。NDL へ取り直しには行かない。

### 11.4 原文で持つ・現代語に統一する

- **L0（原文）は一字も変えずに持つ**。読みの誤り（〓）もそのまま残す。表示の切り替えの「原文」はこれを出す。
- **現代語の層を 1 つ持ち、知識（L2 以上）はこの層で書く**。
  1. **表記の現代化（規則・機械的・意味を変えない）**: 対象は次の 5 つ。L0 のチャンクと一対一に持ち、どの字がどう変わったかを戻せる形で持つ。
     - 旧字体 → 新字体
     - 歴史的仮名遣い → 現代仮名遣い（ゐ→い・ゑ→え・やうに→ように・せう→しょう など。語ごとの辞書ではなく仮名の並びの規則で）
     - カタカナ交じり文 → ひらがな交じり文（送り仮名と助詞のカタカナだけ。外来語は残す）
     - 踊り字
     - 空白
  2. **文法の現代化（文語 → 口語）は LLM**: 文語の文（なり・たり・べし・ず・せしむ などが多い文）を検出したときだけ行う。条件は次の 3 つ。
     - 専門語・数値・記号・式を変えない。
     - 現代語の文と原文の文を並べて持つ。
     - basis は model_inference とする。
     - 検証: 数値・式・専門語（体系の概念の名前）が原文と現代語の文で一致しない訳は捨て、表記の現代化だけを使う。
- **知識の項目**（エッセンス・概念の定義・関係の根拠）の持ち方:
  - 本文は現代語の層の文。
  - 根拠に `quote`（L0 の原文そのまま）と `quote_modern`（現代語の層の同じ範囲）の両方を付ける。
  - 照合（一字一句）は `quote` と L0 で行う（既存の essence と同じ）。
- 検索は現代語の層で引き、結果には原文の場所（本・コマ・行）を付ける。AI へ渡すのは現代語の層の文と、原文の場所。

### 11.5 段の表（§4 の差し替え）

| 段 | 中身 |
|---|---|
| P0 | 書誌（NDL は一括 TSV、手元の本は取り込みの書誌） |
| P1 | 本文（NDL は layouttext。手元の本は reader の読み取り） |
| **P1.5** | **選別**（冒頭の要約・判定。取り込まない本はここで止まる） |
| P2 | 分割・**現代語の層**・埋め込み |
| P3 | 概念・エッセンス（現代語で書き、原文の引用つき） |
| P4 | 数式・図 |
| P5 | 名寄せ・相互の検証・論文・特許・規格との結び |

## 12. 知識の鮮度と妥当性（2026-12-11 利用者の追加・調査済み・評価で採否を決める）

### 12.0 依頼と進め方

利用者は次のことを求めた。
- 古い知識の鮮度を管理する。新しい知識を上位に出す。
- 明らかにおかしい知識はマスキングする。誤った知識を抽出しない。
- Wikipedia などで鮮度を検証できないか検討する。
- 手法は Web とコミュニティで調べ、複数を選んで評価してから採る。

調査のうち、一次情報で確かめたのは次の 3 点。
- Wikidata の rank の仕様（Help:Ranking）
- Wikimedia の User-Agent の方針
- jawiki のダンプの大きさ

論文の数値は二次情報のため、採否は数値に頼らず、E1 の実測で決める。

### 12.1 手本にする形: Wikidata の rank と qualifier ＋ 主張と根拠の 2 表

Wikidata の扱いは次のとおり。
- rank は preferred・normal・deprecated の 3 値。
- deprecated は誤りか古い値で、既定の検索に出さないが消さない。理由は reason for deprecated rank（P2241）に持つ。
- 過去に正しかった値は deprecated にせず、start time・end time（P580・P582）で期間を持つ。

この区別（**「誤り」と「当時は正しかった」を分ける**）をそのまま採る。主張（claim）と根拠（evidence）は 1 対多にし、根拠には支持か反対かを持たせる。PROV・Nanopublication は、考え方（処理の記録・主張と出どころの分離）だけを借り、RDF は使わない。

```
知識の項目（L2 以上）
  status: confirmed | unverified | outdated | disputed | wrong   ← wrong だけ既定で隠す
  rank:   preferred | normal | deprecated                         ← Wikidata と同じ意味
  as_of: 本の刊行年（「この本の時点の記述」として抽出する）
  valid_from, valid_to, superseded_by（項目・規格番号・Wikidata の QID）
  reason: legacy_unit | superseded_standard | ocr_suspect | contradicted | wiki_mismatch | rule | human
  confidence: 規則で合成する（LLM の自己申告は使わない）
  evidence_count, independent_book_count（同じ著者・出版社・版は独立に数えない）
  checks: [{method, result, date, model, version}]
根拠
  claim_id, kind (quote | other_book | wiki | standard), stance (support | contradict), ref, quote, date
```

### 12.2 候補の手法（E1 で比べる）

| 記号 | 手法 | LLM の呼び出し | 手元だけ | 弱点 |
|---|---|---|---|---|
| A | 引用の一字一句の照合（既存の essence と同じ） | 0 | 可 | OCR の誤り・意味の誤読は残る |
| B | 規則による古さの検出: 旧単位（kgf・cal・馬力・c.g.s.・mho など）、旧い規格の番号（JES・JEC・旧 JIS）、刊行年。単位と規格は種類が限られるので表で持つ | 0 | 可 | 表の整備 |
| C | 自己一貫性: 数値・定義の項目だけ 3 回抽出し、一致したものだけ残す | 該当項目 × 3 | 可 | 同じ誤りを繰り返す |
| D | NLI（含意判定）: 引用から主張が言えるかを、小型の判定モデルで見る | 0（小型モデル） | 可 | 日本語・数値・否定に弱い。100 件で精度を測ってから |
| E | 複数の本での裏付け: 埋め込みの近傍で、ほかの本の同じ主張を探し、支持か反対かを数える | 小 | 可 | 引き写しは独立でない |
| F | Wikipedia・Wikidata との照合: 「現行と違う」を **要確認（disputed）** の候補に出すだけ。確定や誤りの根拠にはしない | 概念ごとに少し | 可（ダンプ） | 対応付けの誤り・Wikipedia の誤り |
| （外す） | Chain-of-Verification（同じモデルの自己検証は誤りを共有しやすい）・LLM-as-judge だけで確定・Nanopub/PROV の完全な採用・誤りの自動の削除 | — | — | — |

- **確定（confirmed）にする条件の案**: A が一致し、B の印が無く、次のどちらかを満たすもの。どちらも満たさなければ unverified のまま。
  - E で独立の本が 2 冊以上支持している
  - （C か D が通り、反対の根拠が無い）
- **古い（outdated）**: B の印がある。または、より新しい資料（新しい本・論文・規格・現行の資料）に、同じ概念の違う値がある。「当時は正しかった」として rank を normal にし、valid_to と superseded_by を持つ。
- **誤り（wrong）**: A が不一致（引用が原文に無い）か、OCR の疑い（〓 の率が高い・数値の桁が崩れている）か、複数の独立の本が反対している。既定では隠すが、切り替えで見られる。理由と、決めたのが規則・検証・人のどれかを残す。

### 12.3 Wikipedia・Wikidata の使い方

- **API を常用しない**。Wikimedia の User-Agent の方針は、すべての要求に連絡先（メール・利用者ページ・外部のサイトの URL のどれか）を含む User-Agent を求めている。連絡先が無いと予告なく遮断されうる。
  - https://foundation.wikimedia.org/wiki/Policy:User-Agent_policy
  - https://www.mediawiki.org/wiki/Wikimedia_APIs/Access_policy
- **主はダンプ**（jawiki の pages-articles は約 4.8GB・月 2 回前後の更新。ほかに、言語間リンクと sitelinks の小さな SQL ダンプで QID を引く）。取得は利用者の了承を得てから行う（外部からの取得）。
- 少量の問い合わせが要るときの案: 連絡先をリポジトリの URL（個人情報を含まない「外部のサイトの URL」）にした User-Agent。採るなら利用者に確認する。
- Wikipedia の結果は、確定にも誤りにも使わない。**要確認の候補を出す**ためだけに使う。CC BY-SA なので、内部での利用にとどめる。

### 12.4 並べ方と見せ方

- 並べる順: 状態（confirmed > unverified > outdated > disputed）→ 新しさ（as_of の新しい順。新しい本・論文・規格を上に）→ 裏付けの数。
- outdated・disputed は警告の札（「古い記述（1935 年時点）」「現行と違う可能性」）を付けて見せ、新しい項目があればそちらへのリンクを出す。
- wrong は既定で隠し、「隠した項目 n 件」を押すと理由つきで見られる。
- 古い本の価値は当時の記述にもあるので、outdated は隠さない。

### 12.5 評価（E1 に入れる）

- 20 冊 × 30 項目 = 600 項目を層別に抜く（年代 × 分野 × OCR の質）。各項目に 2 つの正解を付ける: 「本の記述に忠実か」「今も妥当か」。
  - 正解は Opus が原文と現行の資料で付ける。公開の本は、検索つきの審判（抽出と別のモデル）を 2 人目にする。
  - 利用者には、判定が割れた項目だけを見てもらう。
- 比べる構成: 抽出だけ → +A+B → +C → +D → +E → +F。各段で次を並べる。
  - **誤って確定にした率**（最重要）
  - 誤って隠した率
  - 古さの検出の再現率と適合率
  - 1 冊あたりの時間と LLM の呼び出し数
- 採る条件: 誤って確定にした率を下げる効果が、時間の増え分に見合うもの（AGENTS「効果と処理時間を測る」）。
- 先に入れるもの: 呼び出し 0 の A・B と、12.1 の形（後で変えるのが一番高い）。C・D・E・F は E1 の数字を見て決める。
