"""ワークフローの LLM・AI 補助ノードが、生成の前に管理中のローカルランタイムを起こす入口。

HTTP 接続失敗を待ってから推測で再試行せず、生成前にこの境界を呼ぶ。起こす先は
`local_llm.ensure_ready_by_base_url`（llama.cpp・Strata・Maya・Radiance）と、Ollama のモデルのロード。
外部の endpoint は素通しする。大型モデルの載せ替え・解放（`large_model_lifecycle`）とは別物。
"""
from __future__ import annotations

import asyncio
from urllib.parse import urlsplit

from app.models_mgmt import local_llm, ollama, provider_adapters


class RuntimeStartupError(RuntimeError):
    """管理runtimeの起動またはモデルロードに失敗した。"""


_locks: dict[str, asyncio.Lock] = {}


def _endpoint_key(base_url: str) -> tuple[str, int]:
    parsed = urlsplit(base_url.rstrip("/"))
    host = (parsed.hostname or "").lower()
    if host in {"localhost", "::1"}:
        host = "127.0.0.1"
    return host, parsed.port or (443 if parsed.scheme == "https" else 80)


async def ensure_managed_runtime_ready(base_url: str, *, timeout_seconds: float = 240) -> None:
    """base_url が管理対象のローカルランタイム（llama.cpp・Strata・Maya・Radiance）なら起動・ロードまで待つ。

    以前は llama.cpp しか見ず、停止中の Strata などは接続失敗になった（段 1・R4）。
    管理外の宛先（クラウド・Ollama・未登録のポート）は触らずに通す。
    """
    timeout = max(10.0, min(float(timeout_seconds), 600.0))
    try:
        port = urlsplit(base_url).port
        host = (urlsplit(base_url).hostname or "").lower()
    except ValueError:
        return
    if host not in {"127.0.0.1", "localhost", "::1"} or not port:
        return
    instance = await asyncio.to_thread(local_llm.instance_for_port, port)
    if instance is None:
        return
    try:
        ready = await local_llm.ensure_ready_by_base_url(base_url, timeout_seconds=int(timeout))
    except Exception as exc:
        raise RuntimeStartupError(f"{instance.get('runtime')}の自動起動に失敗しました: {exc}") from exc
    if not ready:
        raise RuntimeStartupError(f"{instance.get('runtime')}の自動起動またはモデル読み込みが時間内に完了しませんでした")


async def ensure_chat_model_ready(
    base_url: str,
    model: str,
    *,
    keep_alive: str | int | None = None,
    timeout_seconds: float = 240,
) -> dict[str, str | bool]:
    """管理対象なら起動・ロード完了まで待ち、外部endpointなら変更しない。"""
    timeout = max(10.0, min(float(timeout_seconds), 600.0))
    key = f"{base_url.rstrip('/')}::{model}"
    lock = _locks.setdefault(key, asyncio.Lock())
    async with lock:
        await ensure_managed_runtime_ready(base_url, timeout_seconds=timeout)

        try:
            is_ollama = _endpoint_key(base_url) == _endpoint_key(ollama.base_url())
        except ValueError:
            is_ollama = False
        if not is_ollama:
            return {"managed": False, "runtime": "external", "ready": True}

        try:
            # REST APIと同じadapterを通し、GPU policyと同時ロード上限を共通適用する。
            await asyncio.wait_for(provider_adapters.load_model("ollama", model, keep_alive), timeout=timeout)
        except TimeoutError as exc:
            raise RuntimeStartupError(f"Ollamaモデル「{model}」のロードが{int(timeout)}秒以内に完了しませんでした") from exc
        except provider_adapters.ProviderError as exc:
            raise RuntimeStartupError(f"Ollamaモデル「{model}」を自動ロードできませんでした: {exc}") from exc
        return {"managed": True, "runtime": "ollama", "ready": True}
