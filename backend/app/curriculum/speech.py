"""Audio versions of lessons: turn a chapter (Markdown) into words a voice can read, and that text into an MP3.

Two parts, kept apart on purpose:
  * `chapter_script` is pure text work (tested without any network): code blocks, formulas and tables are not read out
    symbol by symbol, the listener is told they are on the page instead; headings become spoken section titles.
  * `synthesize` sends that text to OpenAI text-to-speech in pieces (the model takes about 2,000 tokens per request),
    in parallel, and joins the MP3 pieces (MP3 frames can simply be concatenated). Every call goes through the same
    daily spend cap and ledger as the rest of the AI use (app/curriculum/usage.py).
"""
from __future__ import annotations

import hashlib
import re
from concurrent.futures import ThreadPoolExecutor

from app.config import Settings

CODE_NOTE = "There is a code example here. You can look at it on the page later."
TABLE_NOTE = "There is a table here. You can look at it on the page later."
FORMULA = "a formula shown on the page"
MAX_CHUNK_CHARS = 3000  # ~750 tokens: well under the model's input limit, and short pieces come back faster
# ~150 spoken words a minute ~= 850 characters; OpenAI bills gpt-4o-mini-tts audio at about $0.015 a minute
# (~1,250 audio tokens a minute at $12 per million). Used only to estimate the spend for the daily cap.
AUDIO_TOKENS_PER_CHAR = 1250 / 850


def _strip_inline(text: str) -> str:
    text = re.sub(r"\$\$.+?\$\$", FORMULA, text, flags=re.DOTALL)
    text = re.sub(r"(?<!\\)\$[^$\n]+?\$", FORMULA, text)
    text = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", text)          # images: keep the alt text
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)           # links: keep the words
    text = re.sub(r"\[(A?\d+)\]", "", text)                        # citation markers like [A1]
    text = re.sub(r"`([^`]+)`", r"\1", text)                       # inline code: read the word itself
    text = re.sub(r"(\*\*|__|\*|_|~~)(?=\S)(.+?)(?<=\S)\1", r"\2", text)  # bold / italics
    text = text.replace("->", " to ").replace("=>", " gives ").replace("≈", " about ")
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r" +([.,;:!?])", r"\1", text).strip()


def _sentence(text: str) -> str:
    """End a heading or list item with a full stop so the voice pauses there."""
    text = text.rstrip()
    return text if not text or text[-1] in ".!?:;" else text + "."


def markdown_to_speech(md: str) -> str:
    """Markdown -> plain paragraphs for a voice. Unknown syntax falls through as text, which is the safe direction."""
    out: list[str] = []
    lines = md.replace("\r\n", "\n").split("\n")
    i = 0
    while i < len(lines):
        line = lines[i]
        s = line.strip()
        if s.startswith(("```", "~~~")):                            # fenced code: skip to the closing fence
            fence = s[:3]
            i += 1
            while i < len(lines) and not lines[i].strip().startswith(fence):
                i += 1
            out.append(CODE_NOTE)
        elif s.startswith("$$"):                                    # display math block
            if not (len(s) > 2 and s.endswith("$$") and s != "$$"):
                i += 1
                while i < len(lines) and "$$" not in lines[i]:
                    i += 1
            out.append(f"Here the page shows {FORMULA}.")
        elif s.startswith("|"):                                     # table: skip every row
            while i + 1 < len(lines) and lines[i + 1].strip().startswith("|"):
                i += 1
            out.append(TABLE_NOTE)
        elif re.match(r"^#{1,6}\s", s):
            out.append(_sentence(_strip_inline(s.lstrip("#").strip())))
        elif re.match(r"^(-{3,}|\*{3,}|_{3,})$", s) or not s:
            out.append("")
        else:
            s = re.sub(r"^>\s?", "", s)                              # quotes: just read them
            s = re.sub(r"^([-*+]|\d+[.)])\s+", "", s)                # list markers
            out.append(_sentence(_strip_inline(s)) if re.match(r"^([-*+]|\d+[.)])\s", line.strip()) else _strip_inline(s))
        i += 1
    text = "\n".join(out)
    text = re.sub(rf"({re.escape(CODE_NOTE)}\s*)+", CODE_NOTE + "\n", text)   # several code blocks in a row: say it once
    # join wrapped lines of one paragraph, keep blank lines as paragraph breaks
    paras = [re.sub(r"\s*\n\s*", " ", p).strip() for p in re.split(r"\n\s*\n", text)]
    return "\n\n".join(p for p in paras if p)


def chapter_script(reading: dict, content: str, has_quiz: bool) -> str:
    """What the voice says for a reading task: title, the goals, the chapter, and what comes next."""
    parts = [_sentence(reading.get("chapter_title") or "Today's chapter")]
    goals = [g for g in reading.get("learning_goals") or [] if g]
    if goals:
        parts.append("After this chapter you can: " + " ".join(_sentence(_strip_inline(g)) for g in goals))
    parts.append(markdown_to_speech(content or ""))
    src = reading.get("primary_source")
    if src and src.get("title"):
        parts.append(_sentence(f"The idea comes from {src['title']} by {src.get('authors', 'its authors')}") +
                     (" " + _sentence(f"A question to answer from memory afterwards: {src['guiding_question']}") if src.get("guiding_question") else ""))
    parts.append("That is the end of the chapter." + (" Next comes the quiz." if has_quiz else ""))
    return "\n\n".join(p for p in parts if p)


def essay_script(insight: dict) -> str:
    """The older lessons' market essay (newer lessons have a memo you write instead)."""
    parts = [_sentence(insight.get("headline") or "Market essay")]
    if insight.get("thesis"):
        parts.append("The thesis: " + _sentence(_strip_inline(insight["thesis"])))
    parts.append(markdown_to_speech(insight.get("body") or ""))
    parts.append("That is the end of the essay.")
    return "\n\n".join(p for p in parts if p)


def text_hash(text: str, model: str, voice: str) -> str:
    return hashlib.sha256(f"{model}\n{voice}\n{text}".encode()).hexdigest()


def split_chunks(text: str, limit: int = MAX_CHUNK_CHARS) -> list[str]:
    """Pieces under `limit` characters, cut at paragraph ends, else sentence ends, else spaces (never mid-word)."""
    chunks: list[str] = []
    cur = ""
    pieces: list[str] = []
    for para in text.split("\n\n"):
        if len(para) <= limit:
            pieces.append(para)
            continue
        sent = ""
        for s in re.split(r"(?<=[.!?])\s+", para):
            while len(s) > limit:                                    # one giant sentence: cut at a space
                cut = s.rfind(" ", 0, limit)
                cut = cut if cut > 0 else limit
                pieces.append(s[:cut])
                s = s[cut:].lstrip()
            if sent and len(sent) + 1 + len(s) > limit:
                pieces.append(sent)
                sent = s
            else:
                sent = f"{sent} {s}".strip()
        if sent:
            pieces.append(sent)
    for p in pieces:
        if cur and len(cur) + 2 + len(p) > limit:
            chunks.append(cur)
            cur = p
        else:
            cur = f"{cur}\n\n{p}" if cur else p
    if cur:
        chunks.append(cur)
    return chunks


def synthesize(text: str, settings: Settings, client=None, usage=None) -> bytes:
    """Text -> one MP3. Refuses (LLMBudgetExceeded) before spending when the daily cap is reached."""
    import openai

    from app.curriculum.usage import DbUsage

    usage = usage or DbUsage(settings)
    usage.check()
    client = client or openai.OpenAI(api_key=settings.openai_api_key or None, max_retries=settings.llm_sdk_retries,
                                     timeout=settings.tts_timeout_seconds)
    chunks = split_chunks(text)

    def one(chunk: str) -> bytes:
        kwargs = {"model": settings.tts_model, "voice": settings.tts_voice, "input": chunk, "response_format": "mp3"}
        if settings.tts_instructions and "tts-1" not in settings.tts_model:  # tts-1 / tts-1-hd take no instructions
            kwargs["instructions"] = settings.tts_instructions
        audio = client.audio.speech.create(**kwargs).content
        usage.record("lesson_audio", settings.tts_model, len(chunk) // 4, int(len(chunk) * AUDIO_TOKENS_PER_CHAR))
        return audio

    with ThreadPoolExecutor(max_workers=4) as pool:
        return b"".join(pool.map(one, chunks))
