"""知識の DB（knowledge の各 shard）へ文書を書き込む唯一の入口。

利用者の決定（2026-11-29）「ライセンス判定は入り口を統合して、その前で判定してから DB に登録する流れに。
いろんな経路でライセンス判定する経路は入れない」。

- 区分（分野・守る資料か）とライセンスの判定（standards_license.evaluate）は **この中だけ**で行う。
  本文を保存してよいか（store_fulltext）・埋め込み・LLM に使ってよいか（ai_use）は ``admit`` が決め、
  文書の付加情報（meta の license）として ``write`` が書く。後の段（ingest・埋め込み）は値に従うだけで判定しない。
- 流れ: ``admit(collection, license_input)`` → 本文の分割・埋め込み（Admission の値に従う）→ ``write(admission, ...)``。
  分割・埋め込みが要らない経路は ``intake(...)`` 1 回で両方を行う。
- 規格の分野（shard=standards）は license_input（入手経路など）が無いと admit が断る。汎用の口（資料集の文書追加・
  取り込みジョブ・PDF・グラフ・コピー・RAG ノード・一括取り込み）は license_input を持たないので、規格へは入れない。
  経路ごとに「規格なら 422」を書かない。規格は knowledge/standards.py（利用者の入力から license_input を作る）だけが入れる。
- ``store.add_document`` を呼んでよいのはこのファイルだけ（news の記事は別の設計で扱う。tests/test_knowledge_intake.py が
  入口の外からの呼び出しをコードで検出する）。
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

from app.knowledge import standards_license as sl
from app.knowledge import store

STANDARDS_SHARD = "standards"
STANDARDS_ENTRY_MESSAGE = ("規格は Knowledge › 規格 から登録してください"
                           "（購入した規格は本文の保存・AI 利用のライセンス判定を通す必要があり、汎用の口からは足せません）")

LicenseInput = sl.LicenseRecord


@dataclass(frozen=True)
class Admission:
    """入口の判定の結果。write だけがこれを受け取って DB へ書く。"""
    collection: str
    shard: str
    store_fulltext: bool = True
    ai_use: str | None = None          # None は呼び出し元の指定に従う（規格だけ判定で決まる）
    meta: dict = field(default_factory=dict)
    decision: dict | None = None


def evaluate_license(record: LicenseInput) -> sl.Decision:
    """ライセンスの判定（画面の「登録前の試算」も同じ関数。判定はここだけ）。"""
    return sl.evaluate(record)


def license_from_meta(meta: dict) -> LicenseInput | None:
    """登録済みの規格の meta から、作り直し（PDF の再取り込み）用の入力を復元する。"""
    inp = (meta or {}).get("license_input")
    std = (meta or {}).get("standard") or {}
    if not inp:
        return None
    return sl.LicenseRecord(designation=std.get("designation", ""), instrument=inp.get("instrument", "unknown"),
                            permission_ref=inp.get("permission_ref", ""), reviewer=inp.get("reviewer", ""),
                            reviewed_on=inp.get("reviewed_on", ""), storage=inp.get("storage"), ai_use=inp.get("ai_use"))


def admit(collection: str, license_input: LicenseInput | None = None) -> Admission:
    """書き込んでよいかと、保存・AI 利用の範囲を決める（同期。スレッドで呼んでもよい）。"""
    ref = store.require_collection(collection)
    if ref.shard != STANDARDS_SHARD:
        return Admission(collection=collection, shard=ref.shard)
    if license_input is None:
        raise store.KnowledgeError(STANDARDS_ENTRY_MESSAGE)
    decision = evaluate_license(license_input)
    return Admission(
        collection=collection, shard=ref.shard, store_fulltext=decision.storage == "shared_server",
        ai_use=decision.ai_use, decision=decision.to_dict(),
        meta={"license": decision.to_dict(),
              "license_input": {"instrument": license_input.instrument, "permission_ref": license_input.permission_ref,
                                "reviewer": license_input.reviewer, "reviewed_on": license_input.reviewed_on,
                                "storage": license_input.storage, "ai_use": license_input.ai_use}})


def write(admission: Admission, chunks: list[store.NewChunk], *, ai_use: str = "allowed", meta: dict | None = None,
          body: str | None = None, **kwargs) -> dict:
    """判定済みの文書を DB へ書く。保存が許されないなら本文は書かない。規格の ai_use は判定の値で上書きする。"""
    if not isinstance(admission, Admission):
        raise store.KnowledgeError("入口（intake.admit）の判定がありません")
    # 入れ物（Admission）は入口の外でも作れてしまうので、書く直前に本当の分野を確かめ直す。分野を偽った入れ物や、
    # 判定の記録の無い規格の入れ物では書かない（2026-11-29 Claude のレビュー）。
    if store.require_collection(admission.collection).shard != admission.shard:
        raise store.KnowledgeError("入口の判定と資料集の分野が合いません")
    if admission.shard == STANDARDS_SHARD and not admission.decision:
        raise store.KnowledgeError(STANDARDS_ENTRY_MESSAGE)
    if not admission.store_fulltext:
        chunks = [c for c in chunks if (c.locator or {}).get("kind") == "metadata"]   # 保存が許されない本文は書かない
        if not chunks:
            raise store.KnowledgeError("保存が許されない文書は題名などの断片だけを渡してください")
    merged = {**(meta or {}), **admission.meta}
    return store.add_document(admission.collection, chunks, ai_use=admission.ai_use or ai_use, meta=merged or None,
                              body=body if admission.store_fulltext else None, **kwargs)


def intake(collection: str, chunks: list[store.NewChunk], *, license_input: LicenseInput | None = None, **kwargs) -> dict:
    """判定して書く（分割・埋め込みの前後に判定の値が要らない経路の入口）。"""
    return write(admit(collection, license_input), chunks, **kwargs)


async def aintake(collection: str, chunks: list[store.NewChunk], **kwargs) -> dict:
    return await asyncio.to_thread(lambda: intake(collection, chunks, **kwargs))
