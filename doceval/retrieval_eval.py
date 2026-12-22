"""Measure the retrieval methods on the dev questions (spec §7). No model call, no key, no cost.

uv run python -m doceval.retrieval_eval [--index data/index.duckdb] [--details] [--pool]

The dev split is the default. The held-out split is run once, at the end (spec §11, phase 6), with
`--split test --held-out`; the run is recorded in doceval/heldout_ledger.json and refused a second time.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from doceval.heldout import LEDGER, HeldOutError, check_request, claim
from doceval.questions import (
    NOT_IN_DOCUMENTS,
    QUESTIONS_PATH,
    DocQuestion,
    QuestionError,
    gold_ids,
    load_questions,
)
from retrieval.embed import BGE_QUERY_PREFIX, Embedder
from retrieval.index import DEFAULT_INDEX
from retrieval.metrics import DEPTH, KS, Judged, Summary, first_gold_rank, summarise
from retrieval.search import Searcher, SearchError

Rank = Callable[[str], list[str]]


def variants(index: Path, plain: Embedder | None, prefixed: Embedder | None) -> dict[str, Rank]:
    """Every way of ranking that is compared, by the name it has in the table."""
    lexical = Searcher(index)
    ways: dict[str, Rank] = {"R1 bm25": lambda q: [h.id for h in lexical.bm25(q, DEPTH)]}
    for label, embedder in (("", plain), (", query prefix", prefixed)):
        if embedder is None:
            continue
        searcher = Searcher(index, embedder)
        ways[f"R2 dense{label}"] = lambda q, s=searcher: [h.id for h in s.dense(q, DEPTH)]
        ways[f"R3 hybrid{label}"] = lambda q, s=searcher: [h.id for h in s.hybrid(q, DEPTH)]
    return ways


def check_gold(wanted: set[str], known: set[str]) -> None:
    """A gold id that is not in the index would silently count as never found."""
    missing = sorted(wanted - known)
    if missing:
        raise QuestionError("gold chunks that are not in this index: " + ", ".join(missing))


def run(questions: Sequence[DocQuestion], rank: Rank) -> list[Judged]:
    return [Judged(tuple(rank(q.question)), q.gold) for q in questions]


def table(results: dict[str, Summary]) -> str:
    head = ["Method"] + [f"recall@{k}" for k in KS] + [f"MRR@{DEPTH}", f"all sources@{max(KS)}"]
    lines = ["| " + " | ".join(head) + " |", "| " + " | ".join(["---"] * len(head)) + " |"]
    for name, s in results.items():
        both = "–" if s.all_found is None else f"{s.all_found:.2f} ({s.needs_all} q)"
        cells = [name] + [f"{s.recall[k]:.2f}" for k in KS] + [f"{s.mrr:.2f}", both]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def details(questions: Sequence[DocQuestion], judged: dict[str, list[Judged]]) -> str:
    """Per question, the rank of the first gold chunk under every method; `-` if below the depth."""
    lines = ["| Question | Category | " + " | ".join(judged) + " |"]
    lines.append("| " + " | ".join(["---"] * (len(judged) + 2)) + " |")
    for i, q in enumerate(questions):
        ranks = [first_gold_rank(rows[i].ranked, q.gold) for rows in judged.values()]
        lines.append(f"| {q.id} | {q.category} | " + " | ".join(str(r or "-") for r in ranks) + " |")
    return "\n".join(lines)


def pool(questions: Sequence[DocQuestion], judged: dict[str, list[Judged]], top: int = 5) -> str:
    """Chunks some method ranks in the top few that are not gold: read these to complete the gold."""
    lines: list[str] = []
    for i, q in enumerate(questions):
        gold = {c for group in q.gold for c in group}
        seen: dict[str, list[str]] = {}
        for name, rows in judged.items():
            for rank, chunk_id in enumerate(rows[i].ranked[:top], 1):
                if chunk_id not in gold:
                    seen.setdefault(chunk_id, []).append(f"{name.split()[0]}:{rank}")
        lines.append(f"{q.id}")
        lines += [f"    {chunk_id}  ({', '.join(where)})" for chunk_id, where in seen.items()]
    return "\n".join(lines)


def main(
    argv: list[str] | None = None, embedders: tuple[Embedder | None, Embedder | None] | None = None
) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--index", type=Path, default=DEFAULT_INDEX)
    parser.add_argument("--questions", type=Path, default=QUESTIONS_PATH)
    parser.add_argument("--details", action="store_true", help="the first gold rank of every question")
    parser.add_argument("--pool", action="store_true", help="top chunks that are not gold, to be read")
    parser.add_argument("--no-dense", action="store_true", help="BM25 only; needs no model")
    parser.add_argument("--split", choices=("dev", "test"), default="dev")
    parser.add_argument("--held-out", action="store_true", help="confirm the single held-out run")
    parser.add_argument("--ledger", type=Path, default=LEDGER, help="where held-out runs are recorded")
    args = parser.parse_args(argv)

    try:
        # --pool lists chunks to add to the gold: that is tuning, and the held-out gold is not tuned.
        check_request(args.split, args.held_out, partial=False, peeking="--pool" if args.pool else "")
        questions = [q for q in load_questions(args.split, args.questions) if q.category != NOT_IN_DOCUMENTS]
        if embedders is None:
            if args.no_dense:
                embedders = (None, None)
            else:
                from retrieval.embed import FastEmbedEmbedder

                embedders = (
                    FastEmbedEmbedder(query_prefix=""),
                    FastEmbedEmbedder(query_prefix=BGE_QUERY_PREFIX),
                )
        ways = variants(args.index, *embedders)
        check_gold(gold_ids(args.questions), set(Searcher(args.index).by_id))
        if args.held_out:
            claim("retrieval", args.ledger, methods=", ".join(ways))
        judged = {name: run(questions, rank) for name, rank in ways.items()}
    except (QuestionError, SearchError, HeldOutError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print(f"{len(questions)} {args.split} questions with gold chunks, index {args.index}\n")
    print(table({name: summarise(rows) for name, rows in judged.items()}))
    if args.details:
        print("\n" + details(questions, judged))
    if args.pool:
        print("\n" + pool(questions, judged))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
