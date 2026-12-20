"""Hands-free lessons: the chapter as audio, and the reading quiz answered one question at a time by voice.

  GET  /api/tasks/{id}/audio/script   the words the voice reads (the browser's own voice uses this when server audio is off)
  POST /api/tasks/{id}/audio/prepare  make the MP3 now if it is not stored yet (the first Listen; 20-60 s), then report it
  GET  /api/tasks/{id}/audio          the stored MP3 (made first if missing)
  POST /api/tasks/{id}/quiz/check     is THIS answer right? Like the page's quiz: a wrong answer is named wrong, the right
                                      option is not revealed. Nothing is recorded; passing still goes through POST /quiz.
"""
from __future__ import annotations

import asyncio
from typing import Literal
from uuid import UUID

import openai
from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from app.api.deps import Cfg, Conn, Pool, require_token
from app.curriculum import speech
from app.curriculum.errors import LLMBudgetExceeded

router = APIRouter(prefix="/api", dependencies=[Depends(require_token)])
_locks: dict[UUID, asyncio.Lock] = {}  # one generation per task at a time (a browser may ask twice while the first runs)


class ScriptOut(BaseModel):
    kind: Literal["reading", "insight"]
    title: str
    text: str
    chars: int
    server_audio: bool  # a natural voice MP3 can be made (TTS on and an OpenAI key set)
    ready: bool         # ...and is already stored for this exact text


class PrepareOut(BaseModel):
    ready: bool
    bytes: int


class CheckIn(BaseModel):
    question: int = Field(ge=0, le=39)
    answer: int = Field(ge=0, le=9)


class CheckOut(BaseModel):
    correct: bool
    explanation: str | None  # only when correct


def _server_audio(cfg) -> bool:
    return bool(cfg.tts_enabled and cfg.openai_api_key)


async def _script(conn, task_id: UUID) -> dict:
    row = await (await conn.execute(
        """select t.kind, t.reading_content, (t.quiz is not null) as has_quiz, b.payload from daily_tasks t
           join daily_briefings b on b.id = t.briefing_id where t.id = %s""", (task_id,))).fetchone()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "task not found")
    p = row["payload"]
    if row["kind"] == "reading" and row["reading_content"]:
        r = p["morning_reading"]
        return {"kind": "reading", "title": r.get("chapter_title") or "Chapter", "text": speech.chapter_script(r, row["reading_content"], row["has_quiz"])}
    m = p.get("market_insight") or {}
    if row["kind"] == "insight" and m.get("body") and not m.get("memo"):
        return {"kind": "insight", "title": m.get("headline") or "Essay", "text": speech.essay_script(m)}
    raise HTTPException(status.HTTP_404_NOT_FOUND, "this task has nothing to read aloud")


async def _stored(conn, task_id: UUID, h: str) -> bytes | None:
    row = await (await conn.execute("select mp3 from lesson_audio where task_id=%s and text_hash=%s", (task_id, h))).fetchone()
    return bytes(row["mp3"]) if row else None


async def _ensure_audio(pool, cfg, task_id: UUID) -> bytes:
    if not _server_audio(cfg):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "server audio is off (TTS_ENABLED or OPENAI_API_KEY); use the browser voice")
    lock = _locks.setdefault(task_id, asyncio.Lock())
    async with lock:
        async with pool.connection() as conn:
            s = await _script(conn, task_id)
            h = speech.text_hash(s["text"], cfg.tts_model, cfg.tts_voice)
            mp3 = await _stored(conn, task_id, h)
        if mp3:
            return mp3
        try:
            mp3 = await run_in_threadpool(speech.synthesize, s["text"], cfg)
        except LLMBudgetExceeded as exc:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, f"AI budget reached: {exc}") from None
        except openai.OpenAIError as exc:
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"text-to-speech failed ({exc.__class__.__name__}); the browser voice can read it instead") from None
        async with pool.connection() as conn:
            await conn.execute(
                """insert into lesson_audio (task_id, text_hash, model, voice, chars, mp3) values (%s,%s,%s,%s,%s,%s)
                   on conflict (task_id) do update set text_hash=excluded.text_hash, model=excluded.model, voice=excluded.voice,
                     chars=excluded.chars, mp3=excluded.mp3, created_at=now()""",
                (task_id, h, cfg.tts_model, cfg.tts_voice, len(s["text"]), mp3))
        return mp3


@router.get("/tasks/{task_id}/audio/script", response_model=ScriptOut)
async def audio_script(task_id: UUID, conn: Conn, cfg: Cfg):
    s = await _script(conn, task_id)
    ready = _server_audio(cfg) and await _stored(conn, task_id, speech.text_hash(s["text"], cfg.tts_model, cfg.tts_voice)) is not None
    return {**s, "chars": len(s["text"]), "server_audio": _server_audio(cfg), "ready": ready}


@router.post("/tasks/{task_id}/audio/prepare", response_model=PrepareOut)
async def audio_prepare(task_id: UUID, pool: Pool, cfg: Cfg):
    mp3 = await _ensure_audio(pool, cfg, task_id)
    return {"ready": True, "bytes": len(mp3)}


@router.get("/tasks/{task_id}/audio", response_class=Response, responses={200: {"content": {"audio/mpeg": {}}}})
async def audio(task_id: UUID, pool: Pool, cfg: Cfg):
    mp3 = await _ensure_audio(pool, cfg, task_id)
    return Response(mp3, media_type="audio/mpeg", headers={"Cache-Control": "private, max-age=86400"})


@router.post("/tasks/{task_id}/quiz/check", response_model=CheckOut)
async def quiz_check(task_id: UUID, body: CheckIn, conn: Conn):
    row = await (await conn.execute("select kind, quiz from daily_tasks where id=%s", (task_id,))).fetchone()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "task not found")
    if row["kind"] != "reading" or not row["quiz"]:
        raise HTTPException(status.HTTP_409_CONFLICT, "this task has no quiz")
    qs = row["quiz"]
    if body.question >= len(qs) or body.answer >= len(qs[body.question]["options"]):
        raise HTTPException(422, "no such question or option")
    q = qs[body.question]
    ok = body.answer == q["answer"]
    return {"correct": ok, "explanation": q.get("explanation") if ok else None}
