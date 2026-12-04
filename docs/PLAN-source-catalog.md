# 情報源の目録（awesome リスト）の計画

2026-12-04 利用者「情報候補は https://github.com/sindresorhus/awesome 。情報取得の際に参考にするとか、データを抽出してデータベースに登録するとか良い方法を検討して設計して」。

## 結論

**awesome のリストを「情報源の目録」として Noesis に登録し、更新を追う。ControlDeck の DeepResearch と検索は、その目録を候補の出所として引く。** リンク先の本文は取り込まない。全文を Knowledge に入れる案と、Web 収集の出発点として巡回する案は採らない（後者は利用者が選んだ 1 リスト・1 節に限って、後で判断する）。

| 案 | 採否 | 理由 |
|---|---|---|
| (a) 目録として DB に登録（名前・URL・1 行説明・節） | **採る（核）** | 本家の約 700 リストは README 1 回の取得で済む。検索の候補・公式 URL の出所になる。 |
| (d) Noesis で更新を追い、新しい項目を知らせる | **採る** | Noesis の connector（discovery）にそのまま載る。先例は trackawesomelist.com。 |
| (e) 実行時に都度引く（保存しない） | 試験だけ | 目録の効果を測るときの比較に使う。 |
| (b) Web 収集の出発点として巡回 | 保留 | リンク先は数十万件。全件は不可。利用者が選んだ範囲だけなら可（現行の W3「利用者が指定した公開サイトだけ」の範囲）。 |
| (c) README 全文を Knowledge へ | 採らない | 埋め込みの負荷が大きい。1 行説明で効果はほぼ同じ見込み。個別リストはライセンスがまちまち。 |

## 事実（2026-12-04 調べ）

- 本家 sindresorhus/awesome: CC0-1.0。項目 703 行（`- [名前](URL) - 説明`）、大項目 約 24。最後の更新は 2026-09-02（PR の受付は一時停止中）。
- 個別のリスト: GitHub の topic `awesome-list` は約 2.1 万リポジトリ。ライセンスはまちまち（awesome-nodejs は CC0、awesome-python・awesome-selfhosted は API 上 NOASSERTION）。更新が活発なものと止まったものの差が大きい。
- 規約: awesome-lint が項目の形・目次・`-` の箇条を検査する。本家に載るリストは形がそろうので、読み取りは単純な規則で足りる。
- 取得: README は raw.githubusercontent.com から 1 本ずつ（GitHub API の回数制限の外、ETag の条件付き要求が効く）。リポジトリの情報（ライセンス・最終更新・スター）だけ GitHub API。
- 機械可読の先例: achingachris/awesome-list-for-all-awesome-lists の `awesome-repositories.json`（約 793 件・日次更新）。

## 置き場所と経路

- **正本は Noesis**（QNAP が正本・PC へ複製。`noesis-board-skills-decisions` の「Noesis を本棚と金庫に」）。新しい connector `awesome`（種類 discovery）を `backend/noesis/connectors.py` に足す。取得の予算（`daily_items`・`daily_mb`）と利用条件の記録（`connector_terms.py`）は既存の枠組みを使う。
- **ControlDeck は読むだけ**。`backend/app/knowledge/noesis_*.py` の連携経路で目録を引く。ControlDeck から GitHub へ別に取りに行く経路は作らない（ルートマップ「同じ機能に別ルートを作らない」）。
- QNAP の読み書き最小: 取得は日次でまとめ、差分だけ書く。

## 保存の形

```
awesome_lists(id, repo, title, category, description, license, stars, last_pushed, etag, status, first_seen, last_seen)
awesome_items(id, list_id, name, url, host, description, section, first_seen, last_seen, removed_at)
  FTS: name・description・section・list の title/category
```

- 保存するのは **名前・URL・1 行の説明（200 字まで）・節の見出し** だけ。README の全文は持たない（CC0 の本家も同じ扱いにして、決まりを 1 つにする）。
- リンク先は取らない。`host` は URL から出すだけ。
- 区分は公開（判定シートの `public_source`）。未公開の情報は目録の検索語にならない（目録は手元の Noesis の中で引くので、外へは出ない）。

## 取得の範囲と頻度

1. 本家の README（1 回）→ 約 700 リストを `awesome_lists` へ。
2. 各リストの README（ETag つき・1 日あたりの件数の上限つき）→ `awesome_items` へ。初回は数日に分ける。以降は週 1 回。304 の多い取得なので軽い。
3. 利用者が「追う」と印を付けたリスト（10〜30 本）は日次。新しい項目を Noesis の新着として知らせる。
4. ライセンスが CC0・CC-BY 系でないリストも、名前・URL・1 行説明だけなら載せる（事実の記録の範囲）。全文は持たない。

## 使い方（ControlDeck）

- **DeepResearch**: `DeepPlan.source_types` に `catalog` を足す。道具・ライブラリ・データセット・サービスを探す質問のとき、目録を FTS で引いて候補（名前・公式 URL・どのリストの何の節か）を出し、`github` 段・`web` 段の入力にする。出典には「awesome-xxx の節 ○○」と出す。
- **Knowledge › 探す**: 種類のタブに「目録」を足すかは、DeepResearch の評価の後に決める。

## 効果の測り方（採用の条件）

決まり「効果と処理時間を測って取り込む」に沿う。

- 技術の質問 20〜30 問（道具選び・ライブラリ探し・データセット探し）で、DeepResearch を「目録なし」「都度引く（e）」「目録（a）」の 3 通りで流す。
- 物差し: 実在する道具を挙げた率、公式 URL の正しさ、引用の正しさ、追加の時間。
- 「目録」が「なし」より良く、追加の時間が 1 割以内なら、DeepResearch の既定の source_types に入れる。

## 段階

| 段 | 内容 | 置き場 |
|---|---|---|
| S1 | Noesis の connector `awesome`・2 つの表・FTS・本家の取り込み・各リストの段階的な取り込み | Noesis |
| S2 | 「追う」印と新着の通知 | Noesis |
| S3 | ControlDeck から目録を引く口（noesis 連携）と DeepResearch の `catalog` | ControlDeck |
| S4 | 効果の評価（上の 3 通り）→ 既定に入れるかの判断 | 評価は `~/ControlDeck-評価/` |
| 後で | 利用者が選んだ 1 リスト・1 節を Web 収集で巡回（b） | 利用者の判断 |

## 未確認

- 個別リストのライセンス表記の実態、README の読み取りの失敗率、全リストの項目の合計（S1 で測る）。
