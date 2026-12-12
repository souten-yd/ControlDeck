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
| 2026-12-12 | **国会図書館は古すぎるので、知識としての構築とデータの取得をやめる。** 体系の仕組み（atlas_worker・Noesis の atlas）は残し、ほかの情報源（§13）に使う。取った本・項目は消さない（消すかは利用者が決める） |

## 2. いまの状態

- **2026-12-12: 国会図書館の構築と取得をやめた（利用者の決定）。**
  - ControlDeck の処理の係（`news.hub.atlas`）は切った。
  - Noesis の connector `ndl_catalog`・`ndl_text` は利用者が切る（ControlDeck の鍵は admin ではない）。
  - 評価 E1 は 6 冊（抽出 5・分割 2）で打ち切った。そこまでで見つけた不具合は、v0.355〜v0.358 と Noesis 0.2.22 で直した。
    - 段組の読み順
    - 選別のたまり
    - 数学への刊行年の印
    - 作り直しの口
  - 取った本（P0 約 28,000・P1 565・原本 574 件・約 95 MB）と項目は Noesis に残っている。
- 2026-12-11: Phase 0（棚卸し・NDL の調査・実データの見本）を終え、計画を書いた。
- 2026-12-11: 波 1 が完了し、両方の関門を通した。
  - ControlDeck #1046: backend は 5807 passed。route-verify と feature-map も合格。
  - Noesis #194: hub.sh check は 1503 passed。
  - Release は波 2 の評価 E1 の後に出す。
- 計画は §11〜§15 まで広がった。
  - §11 どの本も体系へ・選別・後から変換・原文と現代語の層
  - §12 鮮度と妥当性（候補 A〜F）
  - §13 情報源の見直し（主力は OSTI・NTRS・OAPEN）
  - §14 Wikipedia のダンプ（取得済み: /data2tb/archives/wikimedia/jawiki-20261201/・sha1 OK）
  - §15 重点の工学 9 分野

## 3. 作業一覧

| ID | 中身 | 担い手 | 状態 |
|---|---|---|---|
| W1-UI | 画面の設計（体系タブ・本の詳細・Noesis の connector カード）＋動く見本 | Fable | 済（docs/design-knowledge-atlas.md と動く見本） |
| W1-N | Noesis: 汎用の cursor・connector `ndl_catalog`（P0）と `ndl_text`（P1）・分野 books・原本の置き場・体系の表（taxonomy・doc_classes・knowledge_mentions）・atlas の API・jobs の文書の種類 | Sonnet | 済（Noesis #194） |
| W1-C | ControlDeck: 判定シートの種類 `public_domain`・layouttext → レイアウトの変換・本文の正規化（新旧字体・空白・〓）・Deep Research の `knowledge_search`・CLI `knowledge search` | Sonnet | 済（#1046） |
| W2-W | ControlDeck: atlas_worker（選別 P1.5・P2・P3・現代語の層・A/B・測る口・手元の本の台帳・CLI） | Sonnet | 済（#1048。評価 E1 は未） |
| W2-UI | 体系タブ・本の詳細・中継 `/api/v1/knowledge/atlas/*` | Sonnet＋Opus（磨き） | 済（#1047） |
| W-wiki-1 | §14 の 1・2 番: jawiki ダンプ → 概念の辞書（`./deck.sh wiki-concepts build|stats|push`・`backend/app/knowledge/wiki_dump.py`）。Noesis は `POST /atlas/concepts/bulk`・`GET /atlas/concepts/lookup`・表 `concept_dict`（Noesis #196）。測定は §14 の「実測」 | Sonnet | 済（本番への投入は司令塔） |
| W2-E1 | 評価 E1（国会図書館 100 冊・本物の LLM と Noesis） | Opus | 未 |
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

- 2026-12-12 Opus（E1 の 1 冊目の数字・新しい分割で）: 『初等幾何学』（1953・NDC 414）は 474 チャンクで、抽出は 1,016 秒・LLM の呼び出し 117 回。項目は 872 件で、A で落ちたのは 61 件（約 7%。直す前の 1337771 は 88%）。
  - B の印が 136 件付いていた。刊行年の規則（1960 年より前の数値・設計・法規の項目）が、「球の表面積は 4πr²」のような数学の式にもかかっていた。
  - 直し: 数学（NDC 41）は刊行年の規則の外にした（`YEAR_RULE["timeless_ndc"]`）。旧単位・旧規格の検出は、数学の本にもかける。
  - すでに付いた印: 1372292 の 136 件は、この版が入ってから外す。

- 2026-12-12 Opus（E1 の 2 つ目の詰まり）: 分割・抽出が 2.5 時間で 1 冊も回らなかった。
  - 原因: Noesis の `jobs.claim` は、種類を問わず古い仕事（Job.id の順）から貸す。選別の仕事は借りるたびにまとめて作られるので、たまった選別（457 冊）が、後から作られる分割・抽出の仕事の前にいつも並んでいた。
  - 直し（ControlDeck 側・`atlas_worker.CLAIM_ORDER`）: 抽出 → 分割 → 選別 の順に、1 種類ずつ借りる。今の Noesis のままで効く。
  - Noesis 側でも、claim の並びを段の後ろから（p3 > p2 > triage）にするのが筋。次の Noesis の版で入れる。

- 2026-12-12 Opus（E1 の 1 冊目で見つけた不具合）: 縦書きの上下 2 段組（昭和の法令集など）で、上の段と下の段の行が交互に混ざっていた。読み順を X だけで決めていたため。1337771『電気工作物規程』では、P3 の引用 210 件のうち 184 件が A の照合で落ちた。A は壊れた原文を正しく弾いていた。
  - 直し（`docextract._bands`）: どの行も通らない帯を段の切れ目にする。縦書きは上下、横書きは左右の段に分ける。横書きは、各段が行の 25% 以上・幅の 25% 以上のときだけ分ける（表を段と取り違えないため）。`SPLIT_VER` は 2 に上げた。
  - 効果: 同じ LLM の返事の引用が原文で見つかる数は、27 件から 152 件（210 件中）に増えた。
  - 確かめた範囲: P1 の 20 冊。法令集は 2 段のページが半分ほど。数学の横書きは、ほぼ全ページが 1 段のまま。3 段以上になったのは表・様式・色見本のページだけだった。
  - 残っている問題: 行の脇の小さな番号（五・十七）と、柱の題が「本文」の型で入っていて、文の途中に挟まる。
  - 本番でやること: 直しが入るまで、本番の処理の係は `atlas.triage` だけにした。入ったら kinds を戻す。1337771 は P2 から作り直す。

- 2026-12-11 Sonnet（実装）: atlas_worker を作った（`docs/implementation-status.md` の同日の節）。設定 `news.hub.atlas` は既定が切。評価 E1 は司令塔が本物の Noesis・LLM で行う。

- 2026-12-11 Opus: 波 1 の関門・PR。調査 3 本（鮮度と妥当性・海外の情報源・国会図書館の 24 冊の実測）。
- 2026-12-11 Opus: 棚卸し 3 本（ControlDeck・Noesis・NDL の調査）、実データの見本（データセットの分布・PID 1025358 の layouttext と fulltext・PID 953452 の 403）、計画、worktree 2 つ。
