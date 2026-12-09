"""Kata: word counts and a tiny tokenizer. Reported broken: find the bug."""
from __future__ import annotations

import re
from collections import Counter


def tokenize(text: str) -> list[str]:
    return re.findall(r"[a-z]+", text.lower())


def top_words(text: str, k: int, stopwords: frozenset[str] = frozenset()) -> list[tuple[str, int]]:
    counts = Counter(w for w in tokenize(text) if w not in stopwords)
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:k]


def build_vocab(texts: list[str]) -> dict[str, int]:
    vocab: dict[str, int] = {}
    for text in texts:
        for word in tokenize(text):
            if word not in vocab:
                vocab[word] = len(vocab)
    return vocab


def encode(text: str, vocab: dict[str, int]) -> list[int]:
    return [vocab.get(word, 0) for word in tokenize(text)]
