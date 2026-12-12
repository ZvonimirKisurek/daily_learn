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


CLOSE = 0.75  # score of a written answer that is similar to, not the same as, an accepted one (passes, graded "hard")
PASS = {"multi": 0.75, "write": CLOSE}  # multi: share of options handled right; every other kind needs a perfect 1.0


def _prefix(a: str, b: str) -> int:
    n = 0
    for x, y in zip(a, b):
        if x != y:
            break
        n += 1
    return n


def text_score(text: str, accepted: list[str]) -> float | None:
    """1.0 = an accepted answer (ignoring case, punctuation, articles, small typos); CLOSE = similar (a looser typo, another
    form of the same word, the key word inside a phrase); None = not recognised, let the AI judge the meaning."""
    t = _clean(text)
    if not t:
        return None
    best = None
    for a in map(_clean, accepted):
        if not a:
            continue
        ratio = SequenceMatcher(None, t, a).ratio()
        if t == a or (len(a) >= 4 and ratio >= 0.85):
            return 1.0
        if len(a) >= 4 and re.search(rf"\b{re.escape(a)}\b", t) and len(t.split()) <= len(a.split()) + 3:
            return 1.0  # "it is overfitting" for "overfitting"
        words = [w for w in a.split() if len(w) >= 5]
        if (len(a) >= 4 and ratio >= 0.7) or any(_prefix(w, u) >= max(5, int(0.6 * len(w))) for w in words for u in t.split()):
            best = CLOSE  # "regularize" for "regularization", "gradient" for "gradient descent"
    return best


def text_matches(text: str, accepted: list[str]) -> bool:
    return text_score(text, accepted) == 1.0


class BadAnswer(ValueError):
    pass


def passed(kind: str, score: float) -> bool:
    return score >= PASS.get(kind, 1.0) - 1e-9


def grade_for(kind: str, score: float) -> int:
    """Perfect = good (3); passed but not perfect = hard (2); otherwise again (1)."""
    return 3 if score >= 1.0 else 2 if passed(kind, score) else 1


def mark(item: dict, card_id: UUID, variant: int, choices: list[int], text: str) -> tuple[float | None, list[int], str]:
    """(score 0-1, answers to show, a short log line). score is None for a written answer that needs the AI to judge.

    answers: mcq/true_false/multi -> right option indices; match -> for each left item, its right item's SHOWN position.
    multi scores the share of options handled right (picked if right, left out if wrong), so 3 of 4 = 0.75 passes.
    """
    kind, n = item["kind"], len(item["options"])
    if kind in ("mcq", "true_false"):
        if len(choices) != 1 or not 0 <= choices[0] < n:
            raise BadAnswer("pick one option")
        return float(choices[0] in item["answers"]), item["answers"], item["options"][choices[0]]
    if kind == "multi":
        if not choices or len(set(choices)) != len(choices) or not all(0 <= c < n for c in choices):
            raise BadAnswer("pick at least one option, each once")
        right = set(item["answers"])
        score = sum((i in choices) == (i in right) for i in range(n)) / n
        return score, item["answers"], "; ".join(item["options"][c] for c in sorted(choices))
    if kind == "match":
        perm = match_perm(card_id, variant, n)
        shown = [perm.index(i) for i in range(n)]  # left i's right item is shown at position shown[i]
        if len(choices) != n or sorted(choices) != list(range(n)):
            raise BadAnswer("connect every item exactly once")
        hits = sum(c == s for c, s in zip(choices, shown))
        return hits / n, shown, f"matched {hits}/{n}"
    if kind == "write":
        if len(text.strip()) < 1:
            raise BadAnswer("write your answer")
        return text_score(text, item["accepted"]), [], text.strip()[:200]
    raise BadAnswer(f"unknown kind {kind}")
