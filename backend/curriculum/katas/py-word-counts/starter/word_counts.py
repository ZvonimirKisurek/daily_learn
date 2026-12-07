"""Kata: word counts and a tiny tokenizer. Replace each `raise NotImplementedError` with your code."""
from __future__ import annotations

import re  # noqa: F401  (you will need it)
from collections import Counter  # noqa: F401


def tokenize(text: str) -> list[str]:
    """Lower-case words: runs of a-z after lower-casing."""
    raise NotImplementedError


def top_words(text: str, k: int, stopwords: frozenset[str] = frozenset()) -> list[tuple[str, int]]:
    """The k most frequent words as (word, count), most frequent first, ties alphabetical, stopwords ignored."""
    raise NotImplementedError


def build_vocab(texts: list[str]) -> dict[str, int]:
    """word -> id, ids from 1 in order of first appearance across all texts."""
    raise NotImplementedError


def encode(text: str, vocab: dict[str, int]) -> list[int]:
    """The id of each word of text, 0 for unknown words."""
    raise NotImplementedError
