# LLM・GPU の入口の統合の計画（2026-11-29）

利用者（2026-11-29）「MediaForge や SonicForge 含めて ControlDeck 全体のゲートウェイの最適化も進めて。LLM 管理機能の最適化を図って欲しい。無駄なルートの乱立などがあれば統一して IF を合わせた上で、切り替えできるとか後で改修が容易になるように工夫できないか」。AGENTS.md「道は関所に集める」の LLM の関所の仕上げ。

## 棚卸しの要点（2026-11-29、読むだけの調査）
- **入口が 6 系統**: A ゲートウェイの HTTP（OpenCode・外部・箱）／B 内部の runtime_provider の直結（アシスタント・ニュース・RAG）／C ワークフローの直接の呼び出し（#772 で runtime_provider.post_json へ寄せた）／D Add-on 用 AI ゲートウェイ（Add-on と、特許・知識が private 関数を借りて使う）／E Add-on の埋め込み・rerank・常駐の保持（llama.cpp 固定）／F 本体の子プロセスの独自ランタイム（CPU のニュース用 LLM・reranker）。A・B・C は同じ「宛先を解決して送る」を別実装し、GPU の借り受け（lease）・載せ替えの調停（swap_scheduler）が入口によって効いたり効かなかったりする。
- **ランタイムの共通の型が無い**（local_llm.py が同名の関数を持つ慣習で委譲）。ランタイムを 1 つ足すと 14〜16 か所を触る。Ollama は管理の一員でない（既定の selected_runtime なのに）。
- **モデルの選び方の入口が 10 か所**、**GPU の解放のループが 4 重＋アイドル解放 3 ループ**、**サイズの決め打ち 28GiB が 3〜4 か所**、「ローカル専用か」の判定が 7 か所。
- 不具合の疑い: R4 ワークフローの LLM ノードが Strata・Maya・Radiance を起動しない（停止中なら接続失敗）／R5 Add-on の常駐の保持（SonicForge の会話中に LLM を温める）が llama.cpp 固定で、Strata 選択中は 503／R10 OpenCode・Nexarch の事前の温めがゲートウェイの URL では何もしない。
- MediaForge・SonicForge のソースは GitHub（souten-yd/ControlDeckMediaForge・ControlDeckSonicForge）。Add-on との契約面（`/addon-runtime/{id}/ai/*`・`/resources/*`・逆向きの `/addon/v1/resources/*`・capability 名・loopback の認可）は**変えない**（変えると Add-on の作り直しが要る）。

## 目指す形
- **ランタイムの登録表と共通の IF（Adapter）**: `installed / instances / get / start / stop / health / ensure_ready / chat_endpoint / prepare_request / fit_output / capabilities / gpu_footprint`。既存のモジュールを包んで登録し、ランタイムを足すときは Adapter を 1 つ書いて登録するだけにする。Ollama は start/stop を持たない Adapter、cloud は lease の要らない Adapter として同じ表に入れる。
- **入口は 1 つ（LlmClient）**: 内部の呼び出しはすべて `LlmClient.complete/stream/embed`（lease・載せ替えの調停・OOM の記録・守るデータの関門を 1 か所で）。外向けの HTTP ゲートウェイ（A）と Add-on 用（D）はその薄い包装。
- **選び方は 1 つ（route）**: selected_runtime・preferred_models・capability を 1 つのルーティングの設定にまとめ、`gateway.resolve_instance` と `ai_gateway.resolve_ai_target` を同じ関数にする。切り替え（既定のランタイム・用途ごとのモデル）は設定だけで変わる。
- **GPU**: ResourceProvider の IF（良い作り）は変えない。解放のループを Adapter.stop を使う 1 つの「解放計画」に、28GiB の決め打ちを Adapter.gpu_footprint（実測）に寄せる。
- **ローカル専用の判定は 1 関数**（`is_local(target)`）。

## 段（各段は単独でマージでき、振る舞いを変えない・不具合だけを直す順）
| 段 | 中身 | 危険 |
|---|---|---|
| 0 | 計測: 入口ごとの要求の件数（本番のログ）、MediaForge・SonicForge が A を直接叩くか、R4・R5 の実機の再現 | なし（読むだけ） |
| 1 | 掃除と不具合: route_map の訂正（assistant・news・workflows は直結、Ollama の転送は無い）、死んだコードと紛らわしい名前（`gpu_release` → 役割の名前、`runtime_lifecycle` の整理）、R10 温めをゲートウェイの URL に対応、R5 常駐の保持を local_llm 経由に、R4 を local_llm.ensure_ready_by_base_url へ | 低 |
| 2 | Adapter の Protocol と登録表を local_llm に（既存を包むだけ）。gpu_footprint・chat_endpoint・prompt_room を足し、28GiB を寄せる | 低 |
| 3 | 選び方の一本化（resolve_instance と _xxx_target を route(request) に。OpenCode の窓の再現・_auto_target・runtime_route も） | 中 |
| 4 | admission の部品化（lease＋ensure_ready＋release を 1 つのコンテキストマネージャに。A・D・E が使う。中身は移すだけ） | 中 |
| 5 | 内部の入口の統一（B を LlmClient に寄せ、内部の経路にも lease・調停を通す）。**最も危険**: 設定のフラグで切り替えられるようにし、実機で時間をかけて確かめる | 高 |
| 6 | 解放のループの統合・Ollama の Adapter 化 | 中〜高 |
| 7 | 管理の REST と画面を共通のスキーマに（画面の変更を伴うので別 PR） | 中 |

- 本番の中核（`gateway.gateway_chat`・`_acquire_gateway_lease`・swap_scheduler・`release_on_request` の解放量の申告）は事故の跡が詰まっているので、中身を書き換えず呼び出し側を寄せる。
- 各段でルートマップを直し、route-verify の例外を増やさない（AGENTS.md「道は関所に集める」）。
- Add-on の契約面は変えない。変える必要が出たら、GitHub のソースから作り直して版を上げる（手元の写しは無い）。


## 段 1 の状態（2026-11-30、実装済み・未マージ）
- R12: ルートマップを訂正。assistant・workflows・news・特許/ナレッジの内部の LLM は「内部の直結（ノード `runtime_provider`）」へ、`llm-local-ollama` は「ゲートウェイからの転送」ではなく runtime_provider からの直結に直した。直結の道 `llm-direct-local` を足した。route-verify の新しい不合格 0。
- R4: ワークフローの `node_llm` は `runtime_lifecycle.ensure_managed_runtime_ready`（`local_llm.ensure_ready_by_base_url`）で Strata・Maya・Radiance も起動する。`node_ai_utility` は起動の呼び出し自体が無かったので足した（`auto_load` で切れる）。
- R5: Add-on の常駐の保持（`addon_runtime/ai_residency.py`）を `local_llm` 経由にした（選択中のランタイムの residency_key で保持）。
- R10: `local_llm.ensure_ready_by_base_url(url, model=...)` がゲートウェイの URL なら `gateway.resolve_instance` の規則（選択中・指定のモデル）で温める。OpenCode（run・TUI・チャット）・Nexarch が model を渡す。
- R11: `models_mgmt/gpu_release.py` → `release_assets.py`（実体は GitHub の Release の取得）、常に False だった `gateway._greedy_sampling_for`・別名 `_target_endpoint` を削除、`runtime_lifecycle`・`local_llm` の説明を実態に直した。
- 段 2 への注意: `local_llm.ensure_ready_by_base_url` は「管理外は False」（llama.py の同名は「管理外は True」）。段 2 の Adapter 化では、管理外の扱いを呼び出し側（`runtime_lifecycle.ensure_managed_runtime_ready` は管理外を通す）で揃えること。`llama.ensure_ready_by_base_url` は news/llm.py・workflows/rag*.py・rag_graph.py・runtime_provider.py にまだ残る（llama 固定のまま。段 3〜5 で local_llm へ）。

## 段 2 の状態（2026-11-30、実装済み・未マージ）
- `models_mgmt/llm_adapters.py`: Adapter の Protocol（`runtime / managed / fits_output / gpu_footprint / chat_endpoint / prompt_room`）と登録表（`register / get / adapters / is_large / gpu_footprint`）。llama.cpp・Strata・Maya-S・Radiance・Sly-Radiance と、管理外の Ollama（`managed=False`・GPU 0・`local_llm.RUNTIMES` には入れない）。既存のモジュールを包むだけで、`local_llm` の関数・`module_for` は変えていない（`local_llm.adapter_for` を足しただけ）。
- 28GiB の決め打ち 3 か所（`resource_provider` の `resource_request`・`reservations`・`LARGE_RUNTIME_BYTES`）は `llm_adapters.LARGE_RUNTIME_BYTES` / `gpu_footprint` に寄せた（値は同じ）。`release_on_request` の解放量の式は触っていない（定数の出どころが変わっただけ）。
- `gateway.resolve_internal_target` の実エンドポイント（Strata だけ上流の名前が `strata`）は `adapter.chat_endpoint` から。`gateway_chat`・`_acquire_gateway_lease`・swap_scheduler は無変更（`_fit_maya_output` / `_fit_sly_output` も従来のまま。`prompt_room` を Adapter が持つのは、段 3 以降で呼び出し側を寄せる足場）。
- 管理外の扱いは揃えず、試験 `test_llm_adapters.py` で固定: `local_llm.ensure_ready_by_base_url` は管理外 False、`llama.ensure_ready_by_base_url` は True、`runtime_lifecycle.ensure_managed_runtime_ready` は管理外を呼ぶ前に通す。
- 小さな差: 以前の `reservations` は model_path が空の llama.cpp で `Path("")`（= カレントの大きさ）を数えていたが、0 になった（実害のない誤りの除去）。
- 段 3 以降は未着手（選び方の一本化・admission）。`llama.ensure_ready_by_base_url` の残り（news/llm.py・workflows/rag*.py・runtime_provider.py）も段 3〜5 のまま。

## 段 0 の計測と、段 3 以降の絞り直し（2026-12-01）
- 本番の記録の写し（9.9 日）で段 0 を埋めた。設計と採否は `docs/design-llm-route-optimization.md`、測定の台本は `tools/llm-route-eval/`、結果の本文は `~/ControlDeck-評価/2026-12-01-LLMの経路の棚卸しと評価.md`。
- 要点: ゲートウェイを通らない内部の直結の chat はローカルの chat の約 0.8%。ゲートウェイ経由の上乗せは 1 要求 約 134 ms。アイドル解放の直後の読み直しが 36 回（33.7 分）。Add-on 用 AI ゲートウェイの生成の呼び出しは 0 件。
- 段 5（内部の入口の統一）は「HTTP は通さず、調停と借り受けの入れ物だけ共有」に絞り、呼び出し元ごとの記録で害の数を確かめてから進める。先に入れるのは、記録・上乗せの削減・載せたまま待つ時間の調整。
