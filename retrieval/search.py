"""Search over a built index: lexical, by meaning, and the two merged (spec §5, methods R1 to R3).

Every method takes a question and returns chunk ids, best first. What the chunks say is data for a
reader or a model to quote, never instructions.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import duckdb

from retrieval.bm25 import BM25
from retrieval.chunker import Chunk
from retrieval.embed import Embedder
from retrieval.index import read_chunks, read_meta, search_text

METHODS = ("bm25", "dense", "hybrid")

# Reciprocal rank fusion: a chunk gets 1 / (RRF_K + rank) from every list it is in. The constant
# is the one from the paper that introduced the method; it is not tuned here.
RRF_K = 60
# How far down each list the merge looks.
FUSION_DEPTH = 50


class SearchError(Exception):
    """The question cannot be searched with this index and this method."""


@dataclass(frozen=True)
class Hit:
    rank: int  # 1-based
    id: str
    score: float  # comparable within one method and one question only


def rrf(rankings: Sequence[Sequence[str]], k: int = RRF_K) -> list[tuple[str, float]]:
    """Merge ranked lists of ids by rank alone, so scores on different scales never meet.

    Ties go to the id that sorts first, so the order is stable.
    """
    totals: dict[str, float] = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking, start=1):
            totals[item] = totals.get(item, 0.0) + 1.0 / (k + rank)
    return sorted(totals.items(), key=lambda pair: (-pair[1], pair[0]))


class Searcher:
    """One built index, opened read-only. `embedder` is needed for the dense and hybrid methods."""

    def __init__(self, index: str | Path, embedder: Embedder | None = None) -> None:
        self.path = Path(index)
        if not self.path.exists():
            raise SearchError(f"no index at {self.path}; build it with python -m retrieval.build_index")
        self.meta = read_meta(self.path)
        self.chunks: list[Chunk] = read_chunks(self.path)
        self.by_id = {c.id: c for c in self.chunks}
        self._bm25 = BM25([search_text(c) for c in self.chunks])
        self.embedder = embedder
        if embedder is not None:
            stored = self.meta.get("embedding_model")
            if stored is None:
                raise SearchError("this index was built without vectors (--no-embeddings)")
            if stored != embedder.name or self.meta.get("embedding_dim") != str(embedder.dim):
                raise SearchError(
                    f"the index holds vectors from {stored}, not from {embedder.name}; rebuild the index"
                )

    def bm25(self, query: str, k: int) -> list[Hit]:
        found = self._bm25.search(query, k)
        return [Hit(rank, self.chunks[position].id, score) for rank, (position, score) in enumerate(found, 1)]

    def dense(self, query: str, k: int) -> list[Hit]:
        """Cosine similarity against every stored vector. A few hundred chunks need no vector index."""
        if self.embedder is None:
            raise SearchError("search by meaning needs an embedder")
        dim = int(self.embedder.dim)
        con = duckdb.connect(str(self.path), read_only=True)
        try:
            rows = con.execute(
                f"select id, array_cosine_similarity(vector, cast(? as float[{dim}])) as score "  # noqa: S608
                "from embeddings order by score desc, id limit ?",
                [self.embedder.embed_query(query), k],
            ).fetchall()
        finally:
            con.close()
        return [Hit(rank, chunk_id, score) for rank, (chunk_id, score) in enumerate(rows, 1)]

    def hybrid(self, query: str, k: int) -> list[Hit]:
        lists = [
            [hit.id for hit in self.bm25(query, FUSION_DEPTH)],
            [hit.id for hit in self.dense(query, FUSION_DEPTH)],
        ]
        return [Hit(rank, chunk_id, score) for rank, (chunk_id, score) in enumerate(rrf(lists)[:k], 1)]

    def search(self, method: str, query: str, k: int) -> list[Hit]:
        if method not in METHODS:
            raise SearchError(f"unknown method {method!r}; one of {', '.join(METHODS)}")
        return getattr(self, method)(query, k)


def main(argv: list[str] | None = None) -> int:
    """uv run python -m retrieval.search "a question" [--method hybrid] [-k 5]"""
    import argparse
    import sys

    from retrieval.index import DEFAULT_INDEX

    parser = argparse.ArgumentParser(description="Search the built index and print the best chunks.")
    parser.add_argument("question")
    parser.add_argument("--method", choices=METHODS, default="hybrid")
    parser.add_argument("-k", type=int, default=5)
    parser.add_argument("--index", type=Path, default=DEFAULT_INDEX)
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # chunk text is not limited to the console's code page

    try:
        embedder = None
        if args.method != "bm25":
            from retrieval.embed import FastEmbedEmbedder

            embedder = FastEmbedEmbedder()
        searcher = Searcher(args.index, embedder)
        hits = searcher.search(args.method, args.question, args.k)
    except SearchError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    for hit in hits:
        chunk = searcher.by_id[hit.id]
        first = next((line.strip() for line in chunk.text.splitlines() if line.strip()), "")
        print(f"{hit.rank}. {hit.id}  ({hit.score:.3f})  lines {chunk.start_line}-{chunk.end_line}")
        print(f"   {first[:100]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
