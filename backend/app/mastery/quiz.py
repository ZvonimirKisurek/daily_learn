"""Review quiz: which question a card shows, what the browser may see, and marking an answer (pure functions).

A card's cached quiz holds one item of each kind (schemas.RecallQuizItem). The variant shown rotates with every review of
the card, offset per card so a round of new cards still mixes kinds; a card you miss comes back as a different kind.
Nothing that reveals the answer leaves the server before you answer: match's right column is shuffled (deterministically
per card and variant, so marking can undo it) and `answers` / `accepted` stay here.
"""
from __future__ import annotations

import random
import re
import unicodedata
from difflib import SequenceMatcher
from uuid import UUID

from app.curriculum.schemas import QUIZ_KINDS, QUIZ_VERSION


def normalise(quiz: dict) -> dict:
    """Items in display order, tagged with the shape version (old caches are regenerated, see queries.cached_quiz)."""
    order = {k: i for i, k in enumerate(QUIZ_KINDS)}
    return {"v": QUIZ_VERSION, "items": sorted(quiz["items"], key=lambda it: order[it["kind"]])}


def variant_for(card_id: UUID, reviews: int, n: int) -> int:
    """Rotates with every review of the card (offset per card, so a round of new cards still mixes kinds)."""
    return (card_id.int + reviews) % n


def match_perm(card_id: UUID, variant: int, n: int) -> list[int]:
    """perm[j] = the original right index shown at position j. Never the identity (that would give the answer away)."""
    perm = list(range(n))
    random.Random(f"{card_id}:{variant}").shuffle(perm)
    if perm == list(range(n)):
        perm = perm[1:] + perm[:1]
    return perm


def public(item: dict, card_id: UUID, variant: int) -> dict:
    out = {"variant": variant, "kind": item["kind"], "question": item["question"], "options": item["options"], "right": []}
    if item["kind"] == "match":
        out["right"] = [item["right"][i] for i in match_perm(card_id, variant, len(item["right"]))]
    return out


def _clean(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    s = re.sub(r"\b(the|a|an)\b", " ", s)
    return " ".join(s.split())


def text_matches(text: str, accepted: list[str]) -> bool:
    """Lenient on case, punctuation, articles and small typos; strict on the word itself."""
    t = _clean(text)
    if not t:
        return False
    for a in map(_clean, accepted):
        if not a:
            continue
        if t == a or (len(a) >= 4 and SequenceMatcher(None, t, a).ratio() >= 0.85):
            return True
        if len(a) >= 4 and re.search(rf"\b{re.escape(a)}\b", t) and len(t.split()) <= len(a.split()) + 3:
            return True  # "it is overfitting" for "overfitting"
    return False


class BadAnswer(ValueError):
    pass


def mark(item: dict, card_id: UUID, variant: int, choices: list[int], text: str) -> tuple[bool | None, list[int], str]:
    """(correct, answers to show, a short log line). correct is None for a written answer that needs the AI to judge.

    answers: mcq/true_false/multi -> right option indices; match -> for each left item, its right item's SHOWN position.
    """
    kind, n = item["kind"], len(item["options"])
    if kind in ("mcq", "true_false"):
        if len(choices) != 1 or not 0 <= choices[0] < n:
            raise BadAnswer("pick one option")
        return choices[0] in item["answers"], item["answers"], item["options"][choices[0]]
    if kind == "multi":
        if not choices or len(set(choices)) != len(choices) or not all(0 <= c < n for c in choices):
            raise BadAnswer("pick at least one option, each once")
        return set(choices) == set(item["answers"]), item["answers"], "; ".join(item["options"][c] for c in sorted(choices))
    if kind == "match":
        perm = match_perm(card_id, variant, n)
        shown = [perm.index(i) for i in range(n)]  # left i's right item is shown at position shown[i]
        if len(choices) != n or sorted(choices) != list(range(n)):
            raise BadAnswer("connect every item exactly once")
        hits = sum(c == s for c, s in zip(choices, shown))
        return hits == n, shown, f"matched {hits}/{n}"
    if kind == "write":
        if len(text.strip()) < 1:
            raise BadAnswer("write your answer")
        return (True if text_matches(text, item["accepted"]) else None), [], text.strip()[:200]
    raise BadAnswer(f"unknown kind {kind}")
