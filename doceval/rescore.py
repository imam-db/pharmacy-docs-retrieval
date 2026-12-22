"""Score saved answer runs again with the current rules, and print one table for all of them.

    uv run python -m doceval.rescore runs/answers-R1-dev-….json runs/answers-R3-dev-….json

No model is called: the replies are read from the JSON records that `doceval.answer_eval` wrote.
This is how a fix to the reading of a reply reaches runs that were already paid for, and how the
dev table of several variants is made.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from answer.respond import parse_reply
from doceval.answer_metrics import AnswerSummary, Scored, failed, score, summarise
from doceval.questions import QUESTIONS_PATH, QuestionError, load_questions
from retrieval.index import DEFAULT_INDEX, read_chunks

SENDS_EVERYTHING = "R4"


def rescore_records(records: list[dict], questions: dict, every_id: list[str] | None) -> list[Scored]:
    scored = []
    for record in records:
        question = questions.get(record["question_id"])
        if question is None:
            raise QuestionError(f"{record['question_id']} is not in the question file")
        if record["scored"].get("error"):
            scored.append(failed(question, record["scored"]["error"]))
            continue
        sent = every_id if every_id is not None else record["sent"]
        scored.append(score(question, parse_reply(record["answer"], sent)))
    return scored


def _pct(value: float | None) -> str:
    return "–" if value is None else f"{100 * value:.0f}%"


def row(meta: dict, records: list[dict], scored: list[Scored], summary: AnswerSummary) -> list[str]:
    calls = len(records) or 1
    per_run: dict[int, list[bool]] = {}
    for record, one in zip(records, scored, strict=True):
        if one.answerable:
            per_run.setdefault(record["run"], []).append(one.correct)
    runs = ", ".join(f"{sum(flags)}/{len(flags)}" for _, flags in sorted(per_run.items()))
    costs = [r["cost"] for r in records if r.get("cost") is not None]
    return [
        str(meta["variant"]),
        _pct(summary.correct),
        runs,
        _pct(summary.cited_gold),
        _pct(summary.wrongly_abstained),
        _pct(summary.abstained),
        str(summary.invented_citations),
        str(sum(r["input_tokens"] for r in records) // calls),
        str(sum(r["output_tokens"] for r in records) // calls),
        f"{sum(r['seconds'] for r in records) / calls:.1f}",
        f"{sum(costs):.4f}" if costs else "–",
    ]


HEAD = [
    "Variant",
    "Correct",
    "Correct per run",
    "Cites gold",
    "Wrongly declined",
    "Declined, no answer",
    "Invented ids",
    "Input tokens",
    "Output tokens",
    "Seconds",
    "Cost of the run",
]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m doceval.rescore", description=(__doc__ or "").splitlines()[0]
    )
    parser.add_argument("files", nargs="+", type=Path, help="JSON records written by doceval.answer_eval")
    parser.add_argument("--questions", type=Path, default=QUESTIONS_PATH)
    parser.add_argument(
        "--index", type=Path, default=DEFAULT_INDEX, help="needed for a run that sent every chunk"
    )
    parser.add_argument(
        "--changes", action="store_true", help="list the answers whose score differs from the record"
    )
    args = parser.parse_args(argv)

    try:
        # Scoring a saved answer again runs no search and no model, so both splits may be read.
        questions = {q.id: q for split in ("dev", "test") for q in load_questions(split, args.questions)}
        rows, changed = [], []
        for path in args.files:
            data = json.loads(path.read_text(encoding="utf-8"))
            every_id = None
            if data["meta"]["variant"] == SENDS_EVERYTHING:
                every_id = [c.id for c in read_chunks(args.index)]
            scored = rescore_records(data["records"], questions, every_id)
            rows.append(row(data["meta"], data["records"], scored, summarise(scored)))
            for record, now in zip(data["records"], scored, strict=True):
                before = record["scored"]
                if (before["correct"], before["abstained"], before["cited_gold"], before["invented"]) != (
                    now.correct,
                    now.abstained,
                    now.cited_gold,
                    now.invented,
                ):
                    changed.append(f"{data['meta']['variant']} {record['question_id']} run {record['run']}")
    except (QuestionError, OSError, KeyError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print("| " + " | ".join(HEAD) + " |")
    print("| " + " | ".join(["---"] * len(HEAD)) + " |")
    for cells in rows:
        print("| " + " | ".join(cells) + " |")
    if args.changes:
        print(f"\n{len(changed)} answers are scored differently from their record:")
        for line in changed:
            print("  " + line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
