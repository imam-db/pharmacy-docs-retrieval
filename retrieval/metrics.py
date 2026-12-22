"""How good a ranked list is, given the chunks that answer the question (spec §7, retrieval metrics).

No model is called here. A question's gold is a list of groups. Each group is one thing the answer
needs, with every chunk a person verified to state it; an ordinary question has one group, a
two-source question has two. Finding any chunk of a group finds that group.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

KS = (1, 3, 5)
DEPTH = 10  # how far down a list is looked at; a gold chunk below this counts as not found


Groups = Sequence[Sequence[str]]


def first_gold_rank(ranked: Sequence[str], gold: Groups) -> int | None:
    """The 1-based rank of the first chunk that belongs to any group, or None."""
    wanted = {item for group in gold for item in group}
    for rank, item in enumerate(ranked, start=1):
        if item in wanted:
            return rank
    return None


def hit_at(ranked: Sequence[str], gold: Groups, k: int) -> bool:
    """Is at least one gold chunk in the top `k`?"""
    return first_gold_rank(ranked[:k], gold) is not None


def all_at(ranked: Sequence[str], gold: Groups, k: int) -> bool:
    """Does the top `k` hold a chunk of every group? The measure for a two-source question."""
    top = set(ranked[:k])
    return all(top & set(group) for group in gold)


def reciprocal_rank(ranked: Sequence[str], gold: Groups) -> float:
    """1 for a gold chunk at rank 1, 1/2 at rank 2, and so on; 0 if none is in the list."""
    rank = first_gold_rank(ranked, gold)
    return 0.0 if rank is None else 1.0 / rank


@dataclass(frozen=True)
class Judged:
    """One question's ranked list with what it was judged against."""

    ranked: tuple[str, ...]
    gold: tuple[tuple[str, ...], ...]

    @property
    def needs_all(self) -> bool:
        return len(self.gold) > 1


@dataclass(frozen=True)
class Summary:
    questions: int
    recall: dict[int, float]  # k -> share of questions with a gold chunk in the top k
    mrr: float
    needs_all: int  # how many questions have more than one group
    all_found: float | None  # share of those with every group in the top 5; None if there are none


def summarise(judged: Sequence[Judged], ks: Sequence[int] = KS) -> Summary:
    if not judged:
        raise ValueError("no questions to summarise")
    n = len(judged)
    recall = {k: sum(hit_at(j.ranked, j.gold, k) for j in judged) / n for k in ks}
    mrr = sum(reciprocal_rank(j.ranked[:DEPTH], j.gold) for j in judged) / n
    multi = [j for j in judged if j.needs_all]
    all_found = sum(all_at(j.ranked, j.gold, max(ks)) for j in multi) / len(multi) if multi else None
    return Summary(n, recall, mrr, len(multi), all_found)
