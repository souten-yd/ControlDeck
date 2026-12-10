# 引き継ぎ — 技術の体系（Knowledge Atlas・国会図書館の技術図書）

計画: `docs/PLAN-knowledge-atlas.md`（事実・形・段・契約 §10）。画面の設計: `docs/design-knowledge-atlas.md`（Fable・波 1 で作成）。
Noesis 側の PR: souten-yd/Noesis の `feat/ndl-books`（worktree `/data1tb/ControlDeck/wt-noesis-ndl`）。
この文書は、進捗が動いたら同じ PR の中で更新する（AGENTS.md「引き継ぎ資料の決まり」）。

## 1. 利用者の決定（時系列）

| 日付 | 決定 |
|---|---|
| 2026-12-11 | 国会図書館の技術図書から、分野ごとに体系立てて知識を抽出する。AI アシスタント・調査・CLI・OpenCode の開発調査で使えるように作り直す。Fable を含むチームを Opus が組織し、並行で進める。品質は使いやすい UI/UX |
| 2026-12-11 | 連絡したかどうかはコードに記録しない（別の人が使うと困る）。設定のチェックにする |
| 2026-12-11 | 貼られた構想を採る: ControlDeck と Noesis の 2 リポジトリで完結、新しい DB 製品は入れない、資料の体系と知識の体系を分ける、L0〜L4、P0〜P5、評価は 100 → 1,000 → 10,000 冊 |

## 2. いまの状態

- 2026-12-11: Phase 0（棚卸し・NDL の調査・実データの見本）を終え、計画を書いた。波 1 に着手。

## 3. 作業一覧

| ID | 中身 | 担い手 | 状態 |
|---|---|---|---|
| W1-UI | 画面の設計（体系タブ・本の詳細・Noesis の connector カード）＋動く見本 | Fable | 着手 |
| W1-N | Noesis: 汎用の cursor・connector `ndl_catalog`（P0）と `ndl_text`（P1）・分野 books・原本の置き場・体系の表（taxonomy・doc_classes・knowledge_mentions）・atlas の API・jobs の文書の種類 | Sonnet | 着手 |
| W1-C | ControlDeck: 判定シートの種類 `public_domain`・layouttext → レイアウトの変換・本文の正規化（新旧字体・空白・〓）・Deep Research の `knowledge_search`・CLI `knowledge search` | Sonnet | 着手 |
| W2 | atlas_worker の P2・P3、体系の API の読み手、体系タブの実装、評価 E1（100 冊） | — | 未 |
| W3 | P4（数式・図）・P5（名寄せ・論文・特許・規格との結び）、評価 E2・E3 | — | 未 |

## 4. 守ること

- **NDL へ取りに行くのは Noesis の connector だけ**。直列で、1 件ごとに 3 秒以上空け、1 日の予算を守る。User-Agent に連絡先を入れない。
- 試験は `backend/tests/fixtures/ndl/` の見本を使い、ネットへ出ない。
- 継続利用の連絡は connector の設定のチェック `contact_registered`（既定は切。切なら 1,000 冊で止まる）。連絡したかどうかはコードや文書に書かない。本番の設定は導入のときに司令塔がチェックする。
- NDC の分類表の文言は写さない（日本図書館協会の著作物）。記号だけを持ち、分野の名前は自分たちで書く。
- 出典の表示「国立国会図書館デジタルコレクション（編集・加工済み）」を、本の詳細と AI の回答の根拠に出す。

## 5. 未決

- 1,000 冊より先へ進むのは、評価 E1 の数字を見て決める。

## 6. 作業記録

- 2026-12-11 Opus: 棚卸し 3 本（ControlDeck・Noesis・NDL の調査）、実データの見本（データセットの分布・PID 1025358 の layouttext と fulltext・PID 953452 の 403）、計画、worktree 2 つ。
