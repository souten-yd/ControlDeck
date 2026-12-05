"""機器との会話の本体: 録音 → 音声認識 → アシスタント → 読み上げ（区切りごと）。

守り（docs/design-companion-stopwatch.md）:
- 会話は機器ごとの 1 つ（持ち主の会話一覧に「機器: 名前」で出る）。機器は他の会話を読めない・選べない。
- 機器の会話は **道具・資料検索・Web・OpenCode を使わない**直接の LLM 呼び出し（chat_router._llm）。守る資料（規格・未公開特許）へ
  触れる道が無い。行き先は security/offline.local_target でローカルの LLM に限る（クラウドへは出ない。機器からは変えられない）。
- 秘密の印が付いた会話も機器へ返し、続けてよい（利用者 2026-12-05「ウォッチコンパニオンは秘密情報を渡していい。ローカル、私が使うだけなので」）。
  ただし行き先は上のとおり手元の LLM だけ（クラウドへは出ない・機器から変えられない）。守る資料を AI に渡す扱いは判定シートの決まりのまま
  （機器の会話は資料を引かないので、判定シートの外の道は増えない）。
- 音声は 16 kHz・16 bit・1 ch。認識と合成は既存の ASR・TTS（設定の選択に従う）。録音はディスクに残さない
  （ASR の一時フォルダは処理後に消える）。
"""
from __future__ import annotations

import asyncio
import io
import json
import logging
import re
import shutil
import time
import uuid
import wave
from datetime import datetime

from fastapi import HTTPException, UploadFile
from sqlalchemy import select
from starlette.datastructures import Headers

from app.database import SessionLocal
from app.models import ChatMessage, CompanionDevice, Conversation, utcnow

logger = logging.getLogger("control_deck.companion")

MAX_PCM_BYTES = 16000 * 2 * 30      # 録音は 30 秒まで
MIN_PCM_BYTES = 16000 * 2 // 4      # 0.25 秒より短いものは声として扱わない
SAMPLE_RATE = 16000
SPEECH_RATE = 24000                 # 機器へ返す読み上げ（16 bit・1 ch）
MAX_REPLY_CHARS = 400
MAX_CHUNKS = 8
CHUNK_CHARS = 60
HISTORY_TURNS = 6
TURN_TTL = 600.0
MAX_TURNS = 24

SYSTEM_PROMPT = (
    "あなたは ControlDeck の AI アシスタントです。利用者の腕時計型の小さな機器から、声で話しかけられています。"
    "返事は声で読み上げられ、丸い小さな画面にも出ます。日本語で、短く（3 文以内・200 字以内）、"
    "結論から答えてください。Markdown・箇条書き・記号・絵文字は使わず、話し言葉の文だけにします。"
    "分からないことは分からないと言ってください。機器からはファイルや設定は触れません。"
)

_JA = re.compile(r"[぀-ヿ㐀-鿿]")
_SENTENCE_END = re.compile(r"(?<=[。！？!?\n])|(?<=[.])\s+")
_locks: dict[str, asyncio.Lock] = {}
_turns: dict[str, dict] = {}        # 返事の読み上げの区切り（メモリだけ。10 分で捨てる）


# ---------------------------------------------------------------- 音声


def to_wav(body: bytes, content_type: str) -> bytes:
    """機器が送る録音（WAV か生の PCM s16le 16 kHz mono）を、認識へ渡せる WAV にする。"""
    if len(body) > MAX_PCM_BYTES + 4096:
        raise HTTPException(status_code=413, detail="録音は 30 秒までです")
    if body[:4] == b"RIFF":
        try:
            with wave.open(io.BytesIO(body), "rb") as w:
                if (w.getnchannels(), w.getsampwidth()) != (1, 2) or w.getframerate() not in (16000, 24000, 44100, 48000):
                    raise HTTPException(status_code=422, detail="録音は 16 bit・モノラルの WAV にしてください")
                if w.getnframes() * 2 > MAX_PCM_BYTES * 3:
                    raise HTTPException(status_code=413, detail="録音は 30 秒までです")
        except wave.Error as exc:
            raise HTTPException(status_code=422, detail="WAV を読めません") from exc
        return body
    if len(body) < MIN_PCM_BYTES:
        raise HTTPException(status_code=422, detail="録音が短すぎます")
    if len(body) % 2:
        body = body[:-1]
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(body)
    return out.getvalue()


async def transcribe(wav: bytes) -> dict:
    from app.workflows import asr

    upload = UploadFile(file=io.BytesIO(wav), filename="companion.wav", headers=Headers({"content-type": "audio/wav"}))
    return await asr.transcribe(audio=upload, user=None)  # type: ignore[arg-type]  # Depends は呼び出し側で済んでいる


def split_sentences(text: str) -> list[str]:
    """読み上げの区切り。文の終わりで切り、短いものは前へ寄せ、長いものは句点・読点で切る。"""
    pieces = [p.strip() for p in _SENTENCE_END.split(text) if p and p.strip()]
    out: list[str] = []
    for piece in pieces:
        while len(piece) > CHUNK_CHARS * 1.5:
            cut = max(piece.rfind(c, 0, CHUNK_CHARS + 20) for c in "、，,")
            cut = cut + 1 if cut > 10 else CHUNK_CHARS
            out.append(piece[:cut])
            piece = piece[cut:].strip()
        if piece:
            out.append(piece)
    merged: list[str] = []
    for piece in out:
        if merged and len(merged[-1]) + len(piece) <= CHUNK_CHARS:
            merged[-1] += piece
        else:
            merged.append(piece)
    return merged[:MAX_CHUNKS]


def clean_reply(text: str) -> str:
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    text = re.sub(r"```.*?```", "", text, flags=re.S)
    text = re.sub(r"[*_`#>]+", "", text)
    text = re.sub(r"\n{2,}", "\n", text).strip()
    return text[:MAX_REPLY_CHARS]


def tts_ready() -> bool:
    from app.speech import supertonic

    return supertonic.ready()


async def synthesize_pcm(text: str) -> bytes:
    """区切り 1 つを 24 kHz・16 bit・モノラルの生 PCM にする（機器がそのまま鳴らす）。"""
    from app.speech import settings, supertonic

    chosen = settings.load()
    lang = str(chosen["tts_language"])
    if lang == "auto":
        lang = "ja" if _JA.search(text) else "en"
    try:
        wav = await supertonic.synthesize(text, voice=str(chosen["tts_voice"]), lang=lang,
                                          speed=float(chosen["tts_speed"]), steps=int(chosen["tts_steps"]))
    except (ValueError, supertonic.SupertonicError) as exc:
        raise HTTPException(status_code=502, detail="音声合成に失敗しました") from exc
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise HTTPException(status_code=503, detail="音声変換に必要な ffmpeg がありません")
    process = await asyncio.create_subprocess_exec(
        ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-i", "pipe:0", "-ar", str(SPEECH_RATE), "-ac", "1",
        "-f", "s16le", "pipe:1", stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, _ = await asyncio.wait_for(process.communicate(wav), timeout=30)
    except TimeoutError:
        process.kill()
        await process.wait()
        raise HTTPException(status_code=504, detail="音声変換が時間内に終わりませんでした") from None
    if process.returncode != 0 or not out:
        raise HTTPException(status_code=502, detail="音声変換に失敗しました")
    return out


# ---------------------------------------------------------------- 会話


def _meta(device_id: str) -> str:
    return json.dumps({"source": "companion", "device_id": device_id}, ensure_ascii=False)


def _is_device_message(m: ChatMessage, device_id: str) -> bool:
    try:
        meta = json.loads(m.meta_json or "{}")
    except json.JSONDecodeError:
        return False
    return meta.get("source") == "companion" and meta.get("device_id") == device_id


def prepare(device_id: str, user_id: int, name: str) -> tuple[str, list[dict]]:
    """機器の会話と、直近の履歴（この機器が話した分だけ）。アーカイブ・削除された会話は使わず新しく作る（秘密の印は問わない）。"""
    with SessionLocal() as db:
        device = db.get(CompanionDevice, device_id)
        conv = db.get(Conversation, device.conversation_id) if device and device.conversation_id else None
        if conv is None or conv.owner_user_id != user_id or conv.archived_at is not None:
            conv = Conversation(id=uuid.uuid4().hex, owner_user_id=user_id, title=f"機器: {name}"[:200])
            db.add(conv)
            if device is not None:
                device.conversation_id = conv.id
            db.commit()
            return conv.id, []
        rows = db.execute(select(ChatMessage).where(ChatMessage.conversation_id == conv.id)
                          .order_by(ChatMessage.created_at.desc()).limit(HISTORY_TURNS * 4)).scalars().all()
        mine = [m for m in reversed(rows) if _is_device_message(m, device_id) and m.status == "completed" and m.content]
        return conv.id, [{"role": m.role, "content": m.content} for m in mine[-HISTORY_TURNS * 2:]]


def save_turn(conv_id: str, device_id: str, said: str, reply: str, model: str) -> None:
    with SessionLocal() as db:
        conv = db.get(Conversation, conv_id)
        if conv is None:
            return
        db.add(ChatMessage(id=uuid.uuid4().hex, conversation_id=conv_id, role="user", content=said, status="completed",
                           meta_json=_meta(device_id)))
        db.add(ChatMessage(id=uuid.uuid4().hex, conversation_id=conv_id, role="assistant", content=reply, status="completed",
                           model=model[:128], meta_json=_meta(device_id)))
        conv.updated_at = utcnow()
        db.commit()


def history(device_id: str, user_id: int, limit: int = 6) -> list[dict]:
    """画面に出す履歴（新しい順ではなく古い順）。"""
    with SessionLocal() as db:
        device = db.get(CompanionDevice, device_id)
        if device is None or not device.conversation_id:
            return []
        conv = db.get(Conversation, device.conversation_id)
        if conv is None or conv.owner_user_id != user_id:
            return []
        rows = db.execute(select(ChatMessage).where(ChatMessage.conversation_id == conv.id)
                          .order_by(ChatMessage.created_at.desc()).limit(limit * 4)).scalars().all()
        mine = [m for m in reversed(rows) if _is_device_message(m, device_id) and m.content]
        return [{"role": m.role, "text": m.content[:MAX_REPLY_CHARS]} for m in mine[-limit * 2:]]


async def answer(said: str, past: list[dict]) -> tuple[str, str]:
    """ローカルの LLM に直接聞く（道具なし）。返事の文とモデル名を返す。"""
    from app.models_mgmt import gateway
    from app.security import offline
    from app.workflows.chat_router import _llm

    try:
        base_url, model = await asyncio.to_thread(offline.local_target, gateway.base_url(), gateway.AUTO_MODEL)
    except offline.LocalModelUnavailable as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    now = datetime.now().strftime("%Y年%m月%d日 %H:%M")
    messages = [{"role": "system", "content": SYSTEM_PROMPT + f"\nいまの日時: {now}"}, *past,
                {"role": "user", "content": said}]
    text = await _llm(messages, base_url, model, "", temperature=0.5, max_tokens=512, disable_thinking=True,
                      timeout_seconds=120)
    reply = clean_reply(text)
    if not reply:
        raise HTTPException(status_code=502, detail="返事を作れませんでした")
    return reply, model


def lock_for(device_id: str) -> asyncio.Lock:
    return _locks.setdefault(device_id, asyncio.Lock())


async def turn(device_id: str, user_id: int, name: str, said: str) -> dict:
    """1 回のやり取り（文字になった発言 → 返事と読み上げの区切り）。同じ機器の同時の発言は順番に処理する。"""
    async with lock_for(device_id):
        conv_id, past = await asyncio.to_thread(prepare, device_id, user_id, name)
        reply, model = await answer(said, past)
        await asyncio.to_thread(save_turn, conv_id, device_id, said, reply, model)
    chunks = split_sentences(reply) if await asyncio.to_thread(tts_ready) else []
    turn_id = register_turn(device_id, chunks)
    return {"turn": turn_id, "said": said, "reply": reply, "chunks": len(chunks), "sample_rate": SPEECH_RATE,
            "speech": bool(chunks)}


# ---------------------------------------------------------------- 読み上げの区切り


def register_turn(device_id: str, chunks: list[str]) -> str:
    now = time.monotonic()
    for key in [k for k, v in _turns.items() if now - v["at"] > TURN_TTL]:
        _turns.pop(key, None)
    while len(_turns) >= MAX_TURNS:
        _turns.pop(min(_turns, key=lambda k: _turns[k]["at"]), None)
    turn_id = uuid.uuid4().hex[:16]
    _turns[turn_id] = {"device": device_id, "chunks": chunks, "at": now, "audio": {}, "tasks": {}}
    return turn_id


def _start(entry: dict, index: int) -> asyncio.Task | None:
    if index >= len(entry["chunks"]):
        return None
    task = entry["tasks"].get(index)
    if task is None:
        task = asyncio.get_running_loop().create_task(synthesize_pcm(entry["chunks"][index]))
        entry["tasks"][index] = task
    return task


async def speech_chunk(device_id: str, turn_id: str, index: int) -> bytes:
    entry = _turns.get(turn_id)
    if entry is None or entry["device"] != device_id:
        raise HTTPException(status_code=404, detail="その返事の読み上げはもうありません")
    if not 0 <= index < len(entry["chunks"]):
        raise HTTPException(status_code=404, detail="読み上げの区切りがありません")
    task = _start(entry, index)
    _start(entry, index + 1)        # 次の区切りを先に作っておく（機器が鳴らしている間に合成する）
    assert task is not None
    return await task
