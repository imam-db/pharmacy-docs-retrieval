"""Run the text-to-SQL agent of project 1 as variant H, D or F on its dev questions (spec §8).

    uv run python -m doceval.agent_eval --variant H --dry-run          # no model: sizes only
    uv run --env-file .env python -m doceval.agent_eval --variant H    # calls the model: costs money

H is the agent with names and types only plus a `search_docs` tool (doceval/agent_h.py). D and F are
the agent's own variants, run by the agent's own evaluation code, for a comparison made on the same
day with the same model.

Only the dev split of the agent's question sets can be run here. Both of its held-out splits were
used up in project 1; a new variant run on them would be tuned on the test set.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from collections.abc import Callable, Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any

from agent.__main__ import prices_from_env
from agent.guard import Warehouse
from agent.llm import LLMClient, LLMError, OpenAICompatClient
from agent.loop import MAX_TOOL_CALLS, TOKEN_BUDGET, run_agent
from agent.prompts import build_system_prompt
from agent.schema import load_card
from agent.tools import ToolBox
from agent.trace import write_trace
from agent.usage import Prices, Usage
from evals.questions import SETS, Question
from evals.questions import load_questions as load_agent_questions
from evals.run import SCORING_MAX_ROWS, SQL_ERRORS, EvalRun, Record, grade, load_variant, run_eval

from doceval.agent_h import SEARCH_TOOL, DocsToolBox, build_h_prompt, h_card
from retrieval.embed import Embedder
from retrieval.index import DEFAULT_INDEX
from retrieval.search import Searcher, SearchError

VARIANTS = ("H", "D", "F")
DEV = "dev"
DEFAULT_SET = "hard"  # the first set could not tell the agent's variants apart (project 1)
DEFAULT_RUNS = 3
DEFAULT_MAX_TOKENS = 1_500_000
CHARS_PER_TOKEN = 4
RUNS_DIR = Path("runs")
# The agent package has a default too, but installed as a dependency it points inside the environment.
DEFAULT_DB = Path(__file__).resolve().parent.parent.parent / "pharmacy-warehouse" / "data" / "pharmacy.duckdb"


class SplitError(Exception):
    pass


def only_dev(questions: Sequence[Question]) -> list[Question]:
    """Refuse anything that is not a dev question. Every run below goes through here."""
    held_out = sorted(q.id for q in questions if q.split != DEV)
    if held_out:
        raise SplitError(
            f"{len(held_out)} question(s) are not in the dev split. The agent's held-out questions "
            "are never run in this repository."
        )
    return list(questions)


def dev_questions(
    set_name: str, ids: Sequence[str] | None = None, limit: int | None = None
) -> list[Question]:
    """The dev questions of one of the agent's sets. A held-out id selects nothing."""
    questions = [q for q in load_agent_questions(SETS[set_name]) if q.split == DEV]
    if ids:
        questions = [q for q in questions if q.id in set(ids)]
    if limit:
        questions = questions[:limit]
    return only_dev(questions)


def run_h(
    questions: Sequence[Question],
    *,
    client: LLMClient,
    db_path: Path,
    card: dict[str, Any],
    searcher: Searcher,
    method: str = "hybrid",
    prices: Prices | None = None,
    traces_dir: Path | None = None,
    max_total_tokens: int | None = None,
    max_cost: float | None = None,
    on_record: Callable[[Record], None] | None = None,
    searches: dict[str, int] | None = None,
) -> EvalRun:
    """One pass of variant H. The shape of `evals.run.run_eval`, with the toolbox and prompt of H."""
    questions = only_dev(questions)
    result = EvalRun()
    spent = Usage()
    settings = {"variant": "H", "search": method, "warehouse_commit": card["warehouse"]["commit"]}
    with (
        Warehouse(db_path) as warehouse,
        Warehouse(db_path, max_rows=SCORING_MAX_ROWS, timeout=60.0) as scoring,
    ):
        toolbox = DocsToolBox(warehouse, h_card(card), searcher, method=method)
        system_prompt = build_h_prompt(card, max_rows=warehouse.max_rows)
        for index, question in enumerate(questions):
            if max_total_tokens is not None and spent.total_tokens >= max_total_tokens:
                result.stopped_early = f"token cap of {max_total_tokens} reached"
            elif max_cost is not None and prices is not None and prices.cost(spent) >= max_cost:
                result.stopped_early = f"cost cap of {max_cost} reached"
            if result.stopped_early:
                result.skipped = len(questions) - index
                break

            toolbox.searches = 0
            started_at = dt.datetime.now(dt.UTC)
            run = run_agent(
                question.question,
                client=client,
                toolbox=toolbox,
                system_prompt=system_prompt,
                max_tool_calls=MAX_TOOL_CALLS,
                token_budget=TOKEN_BUDGET,
            )
            spent = spent + run.usage
            correct, reason = grade(question, run, scoring)
            trace = None
            if traces_dir is not None:
                trace = write_trace(
                    run,
                    traces_dir,
                    started_at=started_at,
                    prices=prices,
                    settings={**settings, "question_id": question.id},
                ).name
            steps = [step for turn in run.turns for step in turn.tool_steps]
            if searches is not None:
                searches[question.id] = sum(step.name == SEARCH_TOOL and not step.error for step in steps)
            record = Record(
                id=question.id,
                category=question.category,
                split=question.split,
                tags=question.tags,
                correct=correct,
                reason=reason,
                stop_reason=run.stop_reason,
                turns=len(run.turns),
                tool_calls=run.tool_calls,
                sql_errors=sum(step.error in SQL_ERRORS for step in steps),
                usage=run.usage,
                seconds=run.seconds,
                cost=None if prices is None else prices.cost(run.usage),
                agent_sql=run.answer.sql if run.answer else None,
                cannot_answer=bool(run.answer and run.answer.cannot_answer),
                trace=trace,
            )
            result.records.append(record)
            if on_record:
                on_record(record)
    return result


def run_variant(
    variant: str,
    questions: Sequence[Question],
    *,
    runs: int,
    client: LLMClient,
    db_path: Path,
    card: dict[str, Any],
    searcher: Searcher | None = None,
    method: str = "hybrid",
    prices: Prices | None = None,
    traces_dir: Path | None = None,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    max_cost: float | None = None,
    on_record: Callable[[int, Record], None] | None = None,
) -> tuple[list[dict[str, Any]], str]:
    """Every dev question `runs` times. Returns one row per question and run, and why it stopped early."""
    questions = only_dev(questions)
    rows: list[dict[str, Any]] = []
    spent_tokens, spent_cost = 0, 0.0
    for number in range(1, runs + 1):
        left = max_tokens - spent_tokens
        cost_left = None if max_cost is None else max_cost - spent_cost
        if left <= 0 or (cost_left is not None and cost_left <= 0):
            return rows, f"cap reached before run {number}"
        searches: dict[str, int] = {}
        common = {
            "client": client,
            "db_path": db_path,
            "card": card,
            "prices": prices,
            "traces_dir": traces_dir,
            "max_total_tokens": left,
            "max_cost": cost_left,
            "on_record": (lambda record, n=number: on_record(n, record)) if on_record else None,
        }
        if variant == "H":
            if searcher is None:
                raise ValueError("variant H needs a searcher")
            outcome = run_h(questions, searcher=searcher, method=method, searches=searches, **common)
        else:
            outcome = run_eval(list(questions), variant=load_variant(variant), **common)
        for record in outcome.records:
            rows.append({"run": number, "searches": searches.get(record.id, 0), **asdict(record)})
            spent_tokens += record.usage.total_tokens
            spent_cost += record.cost or 0.0
        if outcome.stopped_early:
            return rows, f"{outcome.stopped_early} in run {number}; {outcome.skipped} questions not run"
    return rows, ""


def summarise_rows(rows: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(rows) or 1
    per_run: dict[int, list[bool]] = {}
    for row in rows:
        per_run.setdefault(row["run"], []).append(row["correct"])
    usage = [row["usage"] for row in rows]
    costs = [row["cost"] for row in rows if row["cost"] is not None]
    with_errors = [row for row in rows if row["sql_errors"]]
    return {
        "questions_run": len(rows),
        "correct": sum(row["correct"] for row in rows),
        "correct_per_run": {run: f"{sum(flags)}/{len(flags)}" for run, flags in sorted(per_run.items())},
        "mean_tool_calls": sum(row["tool_calls"] for row in rows) / n,
        "mean_searches": sum(row["searches"] for row in rows) / n,
        "questions_with_sql_error": len(with_errors),
        "mean_input_tokens": sum(u["input_tokens"] for u in usage) / n,
        "mean_output_tokens": sum(u["output_tokens"] for u in usage) / n,
        "mean_seconds": sum(row["seconds"] for row in rows) / n,
        "cost_total": sum(costs) if costs else None,
        "stop_reasons": {
            reason: sum(row["stop_reason"] == reason for row in rows)
            for reason in sorted({row["stop_reason"] for row in rows})
        },
    }


def render_report(meta: dict[str, Any], summary: dict[str, Any], rows: list[dict[str, Any]]) -> str:
    cost = "–" if summary["cost_total"] is None else f"{summary['cost_total']:.4f}"
    lines = [
        f"# Agent, variant {meta['variant']}, {meta['set']} set, dev split",
        "",
        " · ".join(f"{key}: {value}" for key, value in meta.items()),
        "",
        "| Measure | Value |",
        "| --- | --- |",
        f"| Correct | {summary['correct']} of {summary['questions_run']} |",
        f"| Correct per run | {', '.join(summary['correct_per_run'].values())} |",
        f"| Tool calls per question | {summary['mean_tool_calls']:.1f} |",
        f"| … of which search_docs | {summary['mean_searches']:.1f} |",
        f"| Questions with an SQL error | {summary['questions_with_sql_error']} |",
        f"| Input tokens per question | {summary['mean_input_tokens']:.0f} |",
        f"| Output tokens per question | {summary['mean_output_tokens']:.0f} |",
        f"| Seconds per question | {summary['mean_seconds']:.1f} |",
        f"| Cost of the run | {cost} |",
        f"| Stop reasons | {summary['stop_reasons']} |",
        "",
        "| Run | Question | Category | Correct | Tool calls | Searches | SQL errors | Tokens | Why wrong |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in rows:
        tokens = row["usage"]["input_tokens"] + row["usage"]["output_tokens"]
        cells = [
            row["run"],
            row["id"],
            row["category"],
            "yes" if row["correct"] else "no",
            row["tool_calls"],
            row["searches"],
            row["sql_errors"],
            tokens,
            row["reason"].replace("|", "/")[:120],
        ]
        lines.append("| " + " | ".join(str(c) for c in cells) + " |")
    return "\n".join(lines) + "\n"


def prompt_sizes(card: dict[str, Any]) -> dict[str, dict[str, int]]:
    """What each variant sends before the first question, with no model call."""
    sizes = {}
    for name in VARIANTS:
        if name == "H":
            prompt = build_h_prompt(card)
            tools = [*(spec.name for spec in ToolBox.specs(_SpecsOnly(describe=True))), SEARCH_TOOL]
        else:
            variant = load_variant(name)
            shown = card if variant.documentation else h_card(card)
            prompt = build_system_prompt(
                shown,
                domain_notes=variant.domain_notes,
                detail="keys" if variant.describe_table else "full",
            )
            tools = [spec.name for spec in ToolBox.specs(_SpecsOnly(describe=variant.describe_table))]
        sizes[name] = {
            "system_prompt_chars": len(prompt),
            "estimated_system_prompt_tokens": len(prompt) // CHARS_PER_TOKEN,
            "tools": len(tools),
        }
    return sizes


class _SpecsOnly:
    """Enough of a toolbox to list its tools without opening a warehouse."""

    def __init__(self, describe: bool) -> None:
        self.describe = describe

    specs = ToolBox.specs


def main(
    argv: list[str] | None = None,
    *,
    client: LLMClient | None = None,
    embedder: Embedder | None = None,
    env: dict[str, str] | None = None,
) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m doceval.agent_eval", description=(__doc__ or "").splitlines()[0]
    )
    parser.add_argument("--variant", required=True, choices=VARIANTS)
    parser.add_argument("--set", choices=sorted(SETS), default=DEFAULT_SET, dest="question_set")
    parser.add_argument("--runs", type=int, default=DEFAULT_RUNS)
    parser.add_argument("--ids", nargs="+", help="run only these dev question ids")
    parser.add_argument("--limit", type=int, help="run only the first N dev questions")
    parser.add_argument(
        "--max-tokens", type=int, default=DEFAULT_MAX_TOKENS, help="stop after this many tokens"
    )
    parser.add_argument(
        "--max-cost", type=float, help="stop after this cost (needs prices in the environment)"
    )
    parser.add_argument("--dry-run", action="store_true", help="no model call: print what would be sent")
    parser.add_argument("--method", choices=("bm25", "dense", "hybrid"), default="hybrid", help="search of H")
    parser.add_argument("--db", type=Path)
    parser.add_argument("--index", type=Path, default=DEFAULT_INDEX)
    parser.add_argument("--out-dir", type=Path, default=RUNS_DIR)
    args = parser.parse_args(argv)
    env = dict(os.environ) if env is None else env

    try:
        questions = dev_questions(args.question_set, args.ids, args.limit)
        if not questions:
            raise SplitError("no dev question matches")
        card = load_card()
        if args.dry_run:
            print(f"dry run: nothing was sent to a model. {len(questions)} dev questions, {args.runs} runs")
            for name, sizes in prompt_sizes(card).items():
                print(f"  {name}: " + ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in sizes.items()))
            return 0

        db_path = args.db or Path(env.get("PHARMACY_DUCKDB_PATH") or DEFAULT_DB)
        if not db_path.is_file():
            raise SplitError(f"warehouse file not found: {db_path}")
        searcher = None
        if args.variant == "H":
            if args.method != "bm25" and embedder is None:
                from retrieval.embed import FastEmbedEmbedder

                embedder = FastEmbedEmbedder()
            searcher = Searcher(args.index, embedder if args.method != "bm25" else None)
        if client is None:
            client = OpenAICompatClient.from_env(env)
            prices = prices_from_env(env)
        else:
            prices = None
        if args.max_cost is not None and prices is None:
            raise SplitError("--max-cost needs LLM_PRICE_INPUT and LLM_PRICE_OUTPUT in the environment")
    except (SplitError, SearchError, LLMError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    stamp = dt.datetime.now(dt.UTC).strftime("%Y%m%dT%H%M%SZ")
    name = f"agent-{args.variant}-{args.question_set}-dev-{stamp}"

    def progress(run: int, record: Record) -> None:
        mark = "ok " if record.correct else "no "
        print(f"  run {run} {record.id} {mark} {record.tool_calls} calls, {record.usage.total_tokens} tokens")

    rows, stopped = run_variant(
        args.variant,
        questions,
        runs=args.runs,
        client=client,
        db_path=db_path,
        card=card,
        searcher=searcher,
        method=args.method,
        prices=prices,
        traces_dir=args.out_dir / name,
        max_tokens=args.max_tokens,
        max_cost=args.max_cost,
        on_record=progress,
    )
    summary = summarise_rows(rows)
    meta = {
        "variant": args.variant,
        "set": args.question_set,
        "model": client.model,
        "runs": args.runs,
        "questions": len(questions),
        "search": args.method if args.variant == "H" else "–",
        "warehouse commit": card["warehouse"]["commit"][:7],
        "at": stamp,
    }
    if stopped:
        meta["stopped early"] = stopped
    report = render_report(meta, summary, rows)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    base = args.out_dir / name
    base.with_suffix(".md").write_text(report, encoding="utf-8", newline="\n")
    payload = {"meta": meta, "summary": summary, "records": rows}
    base.with_suffix(".json").write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(report.split("| Run |")[0])
    print(f"written {base.with_suffix('.md')} and .json")
    return 2 if stopped else 0


if __name__ == "__main__":
    raise SystemExit(main())
