"""Answer the questions of one split with one variant and score the answers (spec §6, §7).

    uv run python -m doceval.answer_eval --variant R3 --dry-run        # no model: sizes only
    uv run --env-file .env python -m doceval.answer_eval --variant R3  # calls the model: costs money

Variants: R0 no documents, R1 BM25, R2 embeddings, R3 hybrid, R4 the whole corpus in the prompt.
The dev split is the default. The held-out split is run once per variant, whole, with
`--split test --held-out`; the run is recorded in doceval/heldout_ledger.json and refused a second
time. `--max-tokens` and `--max-cost` stop the run.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

from agent.llm import LLMClient, LLMError
from agent.usage import Prices, Usage

from answer.prompt import build_messages
from answer.respond import Answer, answer_question
from doceval.answer_metrics import AnswerSummary, Scored, failed, score, summarise
from doceval.heldout import LEDGER, HeldOutError, check_request, claim
from doceval.questions import QUESTIONS_PATH, DocQuestion, QuestionError, load_questions
from retrieval.chunker import Chunk
from retrieval.embed import Embedder
from retrieval.index import DEFAULT_INDEX
from retrieval.search import Searcher, SearchError

# What each variant sends: a search method, every chunk, or nothing at all.
VARIANTS = {"R0": None, "R1": "bm25", "R2": "dense", "R3": "hybrid", "R4": "all"}
DEFAULT_K = 5
DEFAULT_RUNS = 3
DEFAULT_MAX_TOKENS = 300_000
MAX_ERRORS_IN_A_ROW = 3
CHARS_PER_TOKEN = 4  # a rough rule for the dry run only; real counts come from the provider
RUNS_DIR = Path("runs")

Retrieve = Callable[[str], list[Chunk] | None]


def retriever(variant: str, searcher: Searcher, k: int) -> Retrieve:
    way = VARIANTS[variant]
    if way is None:
        return lambda question: None
    if way == "all":
        everything = list(searcher.chunks)
        return lambda question: everything
    return lambda question: [searcher.by_id[hit.id] for hit in searcher.search(way, question, k)]


@dataclass(frozen=True)
class Record:
    run: int
    question_id: str
    question: str
    sent: tuple[str, ...]  # ids of the excerpts in the prompt; empty for R4 (all of them) and R0
    answer: str
    cited: tuple[str, ...]
    scored: Scored
    input_tokens: int
    output_tokens: int
    seconds: float
    cost: float | None


@dataclass
class Outcome:
    records: list[Record]
    spent: Usage
    stopped_early: str = ""


def run_answers(
    questions: Sequence[DocQuestion],
    retrieve: Retrieve,
    client: LLMClient,
    *,
    runs: int = DEFAULT_RUNS,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    max_cost: float | None = None,
    prices: Prices | None = None,
    list_sent: bool = True,
    progress: Callable[[Record], None] | None = None,
) -> Outcome:
    """Ask every question `runs` times. Stops before a call once a cap is reached."""
    outcome = Outcome([], Usage())
    errors_in_a_row = 0
    for run in range(1, runs + 1):
        for question in questions:
            if outcome.spent.total_tokens >= max_tokens:
                outcome.stopped_early = f"token cap of {max_tokens} reached"
            elif max_cost is not None and prices is not None and prices.cost(outcome.spent) >= max_cost:
                outcome.stopped_early = f"cost cap of {max_cost} reached"
            elif errors_in_a_row >= MAX_ERRORS_IN_A_ROW:
                outcome.stopped_early = f"{errors_in_a_row} calls failed in a row"
            if outcome.stopped_early:
                return outcome

            chunks = retrieve(question.question)
            sent = tuple(c.id for c in chunks or ()) if list_sent else ()
            try:
                answer = answer_question(client, question.question, chunks)
            except LLMError as exc:
                errors_in_a_row += 1
                answer = Answer("", "", (), (), False, False)
                scored = failed(question, str(exc)[:300])
            else:
                errors_in_a_row = 0
                scored = score(question, answer)
            outcome.spent = outcome.spent + answer.usage
            record = Record(
                run,
                question.id,
                question.question,
                sent,
                answer.raw,
                answer.cited,
                scored,
                answer.usage.input_tokens,
                answer.usage.output_tokens,
                round(answer.seconds, 2),
                None if prices is None else prices.cost(answer.usage),
            )
            outcome.records.append(record)
            if progress:
                progress(record)
    return outcome


def dry_run(questions: Sequence[DocQuestion], retrieve: Retrieve, runs: int) -> dict[str, int]:
    """The size of what would be sent, with no model call. Tokens are estimated, not counted."""
    sizes = []
    for question in questions:
        messages = build_messages(question.question, retrieve(question.question))
        sizes.append(sum(len(m.content or "") for m in messages))
    per_question = sum(sizes) // len(sizes)
    return {
        "questions": len(sizes),
        "calls": len(sizes) * runs,
        "chars_per_question": per_question,
        "largest_prompt_chars": max(sizes),
        "estimated_input_tokens_per_question": per_question // CHARS_PER_TOKEN,
        "estimated_input_tokens_for_the_run": sum(sizes) * runs // CHARS_PER_TOKEN,
    }


def _pct(value: float | None) -> str:
    return "–" if value is None else f"{100 * value:.0f}%"


def render_report(meta: dict[str, object], outcome: Outcome, summary: AnswerSummary) -> str:
    records = outcome.records
    calls = len(records) or 1
    costs = [r.cost for r in records if r.cost is not None]
    lines = [
        f"# Answers: variant {meta['variant']} on {meta['split']}",
        "",
        " · ".join(f"{key}: {value}" for key, value in meta.items()),
        "",
    ]
    if outcome.stopped_early:
        lines += [
            f"**Stopped early: {outcome.stopped_early}.** The numbers below cover {len(records)} calls.",
            "",
        ]
    lines += [
        "| Measure | Value |",
        "| --- | --- |",
        f"| Questions with an answer: correct (facts present, not declined) | {_pct(summary.correct)} |",
        f"| … citing at least one gold chunk | {_pct(summary.cited_gold)} |",
        f"| … citing at least one excerpt that was sent | {_pct(summary.grounded)} |",
        f"| … wrongly declined | {_pct(summary.wrongly_abstained)} |",
        f"| Questions with no answer: declined | {_pct(summary.abstained)} |",
        f"| Cited ids that were never sent | {summary.invented_citations} |",
        f"| Failed calls | {summary.errors} |",
        f"| Input tokens per call | {sum(r.input_tokens for r in records) // calls} |",
        f"| Output tokens per call | {sum(r.output_tokens for r in records) // calls} |",
        f"| Seconds per call | {sum(r.seconds for r in records) / calls:.1f} |",
        f"| Tokens in the run | {outcome.spent.total_tokens} |",
        f"| Cost of the run | {'–' if not costs else f'{sum(costs):.4f}'} |",
        "",
        "| Run | Question | Category | Correct | Declined | Facts | Gold cited | Error |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in records:
        s = r.scored
        cells = [
            r.run,
            r.question_id,
            s.category,
            s.correct,
            s.abstained,
            s.facts_ok,
            s.cited_gold,
            s.error or "",
        ]
        lines.append("| " + " | ".join(str(c) for c in cells) + " |")
    return "\n".join(lines) + "\n"


def main(
    argv: list[str] | None = None,
    *,
    client: LLMClient | None = None,
    embedder: Embedder | None = None,
    env: dict[str, str] | None = None,
) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m doceval.answer_eval", description=(__doc__ or "").splitlines()[0]
    )
    parser.add_argument("--variant", required=True, choices=sorted(VARIANTS))
    parser.add_argument("-k", type=int, default=DEFAULT_K, help="how many excerpts R1 to R3 send")
    parser.add_argument("--runs", type=int, default=DEFAULT_RUNS)
    parser.add_argument("--split", choices=("dev", "test"), default="dev")
    parser.add_argument("--held-out", action="store_true", help="confirm the single held-out run")
    parser.add_argument("--ledger", type=Path, default=LEDGER, help="where held-out runs are recorded")
    parser.add_argument("--ids", nargs="+", help="run only these dev question ids")
    parser.add_argument("--limit", type=int, help="run only the first N selected questions")
    parser.add_argument(
        "--max-tokens", type=int, default=DEFAULT_MAX_TOKENS, help="stop after this many tokens"
    )
    parser.add_argument(
        "--max-cost", type=float, help="stop after this cost (needs prices in the environment)"
    )
    parser.add_argument("--dry-run", action="store_true", help="no model call: print the size of the prompts")
    parser.add_argument("--index", type=Path, default=DEFAULT_INDEX)
    parser.add_argument("--questions", type=Path, default=QUESTIONS_PATH)
    parser.add_argument("--out-dir", type=Path, default=RUNS_DIR)
    args = parser.parse_args(argv)
    env = dict(os.environ) if env is None else env

    try:
        check_request(
            args.split,
            args.held_out,
            partial=bool(args.ids or args.limit),
            peeking="--dry-run" if args.dry_run else "",
        )
        questions = load_questions(args.split, args.questions)
        if args.ids:
            questions = [q for q in questions if q.id in set(args.ids)]
        if args.limit:
            questions = questions[: args.limit]
        if not questions:
            raise QuestionError(f"no {args.split} question matches")
        if VARIANTS[args.variant] in ("dense", "hybrid") and embedder is None:
            from retrieval.embed import FastEmbedEmbedder

            embedder = FastEmbedEmbedder()
        searcher = Searcher(args.index, embedder if VARIANTS[args.variant] in ("dense", "hybrid") else None)
        retrieve = retriever(args.variant, searcher, args.k)

        if args.dry_run:
            sizes = dry_run(questions, retrieve, args.runs)
            print(f"variant {args.variant}, dry run: nothing was sent to a model")
            for key, value in sizes.items():
                print(f"  {key.replace('_', ' ')}: {value}")
            return 0

        if client is None:
            from agent.__main__ import prices_from_env
            from agent.llm import OpenAICompatClient

            client = OpenAICompatClient.from_env(env)
            prices = prices_from_env(env)
        else:
            prices = None
        if args.max_cost is not None and prices is None:
            raise QuestionError("--max-cost needs LLM_PRICE_INPUT and LLM_PRICE_OUTPUT in the environment")
        if args.held_out:
            # Claimed last, when nothing but the model can still fail, and before the first question.
            claim(f"answers {args.variant}", args.ledger, model=client.model, runs=args.runs, k=args.k)
    except (QuestionError, SearchError, LLMError, HeldOutError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    def progress(record: Record) -> None:
        mark = "ok " if record.scored.correct else "no "
        tokens = f"{record.input_tokens}+{record.output_tokens}"
        print(f"  run {record.run} {record.question_id} {mark} {tokens} tokens")

    outcome = run_answers(
        questions,
        retrieve,
        client,
        runs=args.runs,
        max_tokens=args.max_tokens,
        max_cost=args.max_cost,
        prices=prices,
        list_sent=VARIANTS[args.variant] != "all",
        progress=progress,
    )
    summary = summarise([r.scored for r in outcome.records])
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    meta = {
        "variant": args.variant,
        "split": args.split,
        "model": client.model,
        "k": args.k if VARIANTS[args.variant] in ("bm25", "dense", "hybrid") else "–",
        "runs": args.runs,
        "questions": len(questions),
        "warehouse commit": searcher.meta.get("source_commit", "?")[:7],
        "chunker": searcher.meta.get("chunker_version", "?"),
        "embedding model": searcher.meta.get("embedding_model", "–"),
        "at": stamp,
    }
    report = render_report(meta, outcome, summary)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    base = args.out_dir / f"answers-{args.variant}-{args.split}-{stamp}"
    base.with_suffix(".md").write_text(report, encoding="utf-8", newline="\n")
    payload = {"meta": meta, "summary": asdict(summary), "records": [asdict(r) for r in outcome.records]}
    base.with_suffix(".json").write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(report.split("| Run |")[0])
    print(f"written {base.with_suffix('.md')} and .json")
    return 2 if outcome.stopped_early else 0


if __name__ == "__main__":
    raise SystemExit(main())
