"""Lexical search: BM25 written out by hand (spec §5, method R1).

A chunk scores high for a question when it holds the question's words, more so when those words are
rare in the corpus, and less so when the chunk is long. Nothing here knows what a word means.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Sequence

# How fast a repeated word stops adding to the score, and how strongly long chunks are held back.
# The usual defaults; they are not tuned.
K1 = 1.5
B = 0.75

_WORD = re.compile(r"[a-z0-9]+")


def tokenize(text: str) -> list[str]:
    """Lower-case runs of letters and digits.

    `fct_sales_line` becomes `fct`, `sales`, `line`, in a chunk and in a question alike, so a name
    matches whether it is written with underscores, backticks or spaces. No stemming and no stop
    words: rare words already outweigh common ones through the idf.
    """
    return _WORD.findall(text.lower())


class BM25:
    """An inverted index over the texts it is given; `search` returns positions in that list."""

    def __init__(self, texts: Sequence[str], k1: float = K1, b: float = B) -> None:
        self.k1 = k1
        self.b = b
        self.size = len(texts)
        self.lengths: list[int] = []
        # term -> [(position of the text, how often the term is in it)]
        self.postings: dict[str, list[tuple[int, int]]] = {}
        for position, text in enumerate(texts):
            counts = Counter(tokenize(text))
            self.lengths.append(sum(counts.values()))
            for term, count in counts.items():
                self.postings.setdefault(term, []).append((position, count))
        self.mean_length = sum(self.lengths) / self.size if self.size else 0.0

    def idf(self, term: str) -> float:
        """Rare terms weigh more. The `1 +` keeps the weight above zero for a term in most texts."""
        found_in = len(self.postings.get(term, ()))
        return math.log(1 + (self.size - found_in + 0.5) / (found_in + 0.5))

    def scores(self, query: str) -> dict[int, float]:
        """The score of every text that shares at least one term with the query."""
        totals: dict[int, float] = {}
        for term in set(tokenize(query)):
            postings = self.postings.get(term)
            if not postings:
                continue
            weight = self.idf(term)
            for position, count in postings:
                length = self.lengths[position] / self.mean_length if self.mean_length else 0.0
                saturated = count * (self.k1 + 1) / (count + self.k1 * (1 - self.b + self.b * length))
                totals[position] = totals.get(position, 0.0) + weight * saturated
        return totals

    def search(self, query: str, k: int) -> list[tuple[int, float]]:
        """The best `k` texts, best first; ties go to the earlier text so the order is stable."""
        ranked = sorted(self.scores(query).items(), key=lambda item: (-item[1], item[0]))
        return ranked[:k]
