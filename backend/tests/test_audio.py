"""Hands-free lessons: chapter -> spoken text -> MP3 (made once, stored), and the voice quiz's one-answer check."""
import psycopg
import pytest

from app.config import Settings, get_settings
from app.curriculum import speech
from tests.test_api import answer_key, client, generate_today, task_ids  # noqa: F401
from tests.test_integration_db import seed_articles


# ----------------------------------------------------------------------------------------- text for the voice (unit)
def test_markdown_becomes_plain_spoken_text():
    md = """## 1. Why vectors?

Embeddings turn **text** into numbers, see [the paper](https://x.y) [A1].
Cosine similarity is $\\cos\\theta = a \\cdot b$ and `numpy.dot` computes it.

```python
import numpy as np
print(np.dot(a, b))
```

```python
more = 1
```

| a | b |
|---|---|
| 1 | 2 |

- first point
- second point

$$
x = \\frac{1}{2}
$$
"""
    out = speech.markdown_to_speech(md)
    assert out.startswith("1. Why vectors?\n\nEmbeddings turn text into numbers, see the paper.")
    assert "**" not in out and "https" not in out and "[A1]" not in out and "`" not in out and "\\cos" not in out
    assert "numpy.dot computes it" in out and speech.FORMULA in out
    assert out.count(speech.CODE_NOTE) == 1 and "import numpy" not in out       # two code blocks in a row: said once
    assert speech.TABLE_NOTE in out and "| a |" not in out
    assert "first point. second point." in out
    assert "frac" not in out


def test_chapter_script_has_title_goals_and_what_comes_next():
    r = {"chapter_title": "Vectors", "learning_goals": ["Explain **cosine**", "Use numpy"],
         "primary_source": {"title": "Deep Learning", "authors": "Goodfellow", "guiding_question": "Why normalise?"}}
    s = speech.chapter_script(r, "Body text.", has_quiz=True)
    assert s.startswith("Vectors.\n\nAfter this chapter you can: Explain cosine. Use numpy.")
    assert "Deep Learning by Goodfellow" in s and "Why normalise?" in s and s.endswith("Next comes the quiz.")
    assert speech.chapter_script({}, "x", has_quiz=False).endswith("That is the end of the chapter.")


def test_chunks_stay_under_the_limit_and_keep_every_word():
    text = "\n\n".join(" ".join(f"word{i}-{j}." for j in range(120)) for i in range(40))
    chunks = speech.split_chunks(text, limit=500)
    assert all(len(c) <= 500 for c in chunks) and len(chunks) > 10
    assert " ".join(" ".join(chunks).split()) == " ".join(text.split())
    assert speech.split_chunks("x" * 1200, limit=500) == ["x" * 500, "x" * 500, "x" * 200]


class _Speech:
    def __init__(self):
        self.calls = []

    def create(self, **kw):
        self.calls.append(kw)
        return type("R", (), {"content": f"<{len(kw['input'])}>".encode()})()


class _Usage:
    def __init__(self):
        self.checked, self.records = 0, []

    def check(self):
        self.checked += 1

    def record(self, *a):
        self.records.append(a)


def test_synthesize_joins_pieces_in_order_and_records_spend():
    fake = type("C", (), {"audio": type("A", (), {"speech": _Speech()})()})()
    usage = _Usage()
    text = "\n\n".join("a" * 2000 for _ in range(3))
    mp3 = speech.synthesize(text, Settings(tts_model="gpt-4o-mini-tts", tts_voice="coral"), client=fake, usage=usage)
    assert mp3 == b"<2000><2000><2000>" and usage.checked == 1 and len(usage.records) == 3
    call = fake.audio.speech.calls[0]
    assert call["voice"] == "coral" and call["response_format"] == "mp3" and "instructions" in call
    fake.audio.speech.calls.clear()
    speech.synthesize("hi", Settings(tts_model="tts-1"), client=fake, usage=usage)
    assert "instructions" not in fake.audio.speech.calls[0]                       # tts-1 takes none


# ------------------------------------------------------------------------------------------------- API (integration)
@pytest.fixture
def made(monkeypatch):
    calls = []

    def fake(text, cfg, **_):
        calls.append(text)
        return b"ID3fake-mp3:" + text[:20].encode()

    monkeypatch.setattr(speech, "synthesize", fake)
    return calls


@pytest.mark.integration
async def test_audio_is_made_once_then_served_from_storage(client, db, monkeypatch, made):
    seed_articles()
    generate_today(level=1, legacy=False)
    ids = task_ids(db)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-fake")
    get_settings.cache_clear()

    s = (await client.get(f"/api/tasks/{ids['reading']}/audio/script")).json()
    assert s["kind"] == "reading" and s["server_audio"] and not s["ready"] and s["text"].endswith("Next comes the quiz.")
    assert "```" not in s["text"]
    assert (await client.post(f"/api/tasks/{ids['reading']}/audio/prepare")).json()["ready"]
    r = await client.get(f"/api/tasks/{ids['reading']}/audio")
    assert r.status_code == 200 and r.headers["content-type"] == "audio/mpeg" and r.content.startswith(b"ID3fake-mp3:")
    assert len(made) == 1 and (await client.get(f"/api/tasks/{ids['reading']}/audio/script")).json()["ready"]

    with psycopg.connect(db, autocommit=True) as c:                                 # the chapter is regenerated: new audio
        c.execute("update daily_tasks set reading_content = reading_content || ' More.' where id=%s", (ids["reading"],))
    await client.get(f"/api/tasks/{ids['reading']}/audio")
    assert len(made) == 2
    assert (await client.get(f"/api/tasks/{ids['hands_on']}/audio/script")).status_code == 404   # nothing to read aloud

    monkeypatch.setenv("TTS_ENABLED", "false")                                       # off: the browser voice reads it
    get_settings.cache_clear()
    assert not (await client.get(f"/api/tasks/{ids['reading']}/audio/script")).json()["server_audio"]
    assert (await client.post(f"/api/tasks/{ids['reading']}/audio/prepare")).status_code == 503


@pytest.mark.integration
async def test_voice_quiz_checks_one_answer_without_revealing_the_right_one(client, db):
    seed_articles()
    generate_today(level=1, legacy=False)
    ids = task_ids(db)
    key = answer_key(db)
    url = f"/api/tasks/{ids['reading']}/quiz/check"
    ok = (await client.post(url, json={"question": 0, "answer": key[0]})).json()
    assert ok["correct"] and ok["explanation"]
    bad = (await client.post(url, json={"question": 0, "answer": (key[0] + 1) % 4})).json()
    assert bad == {"correct": False, "explanation": None}
    assert (await client.post(url, json={"question": 99, "answer": 0})).status_code == 422
    assert (await client.post(url, json={"question": len(key), "answer": 0})).status_code == 422
    assert (await client.post(f"/api/tasks/{ids['hands_on']}/quiz/check", json={"question": 0, "answer": 0})).status_code == 409
    with psycopg.connect(db) as c:                                                   # checking records nothing
        assert c.execute("select quiz_attempts from daily_tasks where id=%s", (ids["reading"],)).fetchone()[0] == 0
