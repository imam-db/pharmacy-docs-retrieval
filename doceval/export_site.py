"""Build `export/retrieval.json`, the one file the site reads (warehouse.vvizh.com/pharmacy/retrieval/).

    uv run python -m doceval.export_site            # build it from the runs on this machine
    uv run python -m doceval.export_site --check    # check the committed file, no runs needed
    uv run python -m doceval.export_site --pin      # write export/sources.yml from the newest runs

The runs live in `runs/`, which is git-ignored and must stay so: the record of a held-out run holds
the questions it asked. So the export can only be built where the runs are, from the files named in
`export/sources.yml` with their SHA-256, and the committed export is the published record.

What leaves this repository through the export: numbers, ids, development questions with their
excerpts and answers, and notes written by hand. Never the text of a held-out question; `check`
refuses a file that has one. Nothing here calls a model or runs a search.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import duckdb
import yaml

from answer.respond import parse_reply
from doceval.questions import CATEGORIES, NOT_IN_DOCUMENTS, QUESTIONS_PATH, load_questions

ROOT = Path(__file__).resolve().parent.parent
EXPORT = ROOT / "export"
RUNS = ROOT / "runs"
INDEX = ROOT / "data" / "index.duckdb"
OUT = EXPORT / "retrieval.json"

SCHEMA_VERSION = "1.0"
ANSWER_VARIANTS = ("R0", "R1", "R2", "R3", "R4")
RETRIEVAL_VARIANTS = ("R1", "R2", "R3")
SPLITS = ("dev", "test")
# The retrieval columns the answer runs use: plain BM25, and the query prefix for the other two.
USED_FOR_ANSWERS = {"R1": "R1", "R2": "R2p", "R3": "R3p"}
CAUSES = (
    "not_retrieved",
    "ranked_below_k",
    "one_of_two_sources",
    "scoring_rule",
    "answered_instead_of_declining",
)
OUTCOMES = ("correct", "declined", "wrong")
EXCERPT_CHARS = 600
_SOURCES_LINE = re.compile(r"\n?\s*Sources:.*\Z", re.S | re.I)


class ExportError(Exception):
    """The export cannot be built, or the file is not what the site may publish."""


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _yaml(path: Path) -> Any:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------- the runs


def newest(runs: Path, pattern: str) -> Path:
    found = sorted(runs.glob(pattern))
    if not found:
        raise ExportError(f"no run matches {pattern} in {runs}")
    return found[-1]


def pin(runs: Path = RUNS) -> dict[str, Any]:
    """The newest complete run of every cell, with its hash. Written once; reviewed in the diff."""
    answers = {}
    for split in SPLITS:
        for variant in ANSWER_VARIANTS:
            path = newest(runs, f"answers-{variant}-{split}-*.json")
            answers[f"{variant}-{split}"] = {"file": path.name, "sha256": sha256(path)}
    agent = newest(runs, "agent-H-hard-dev-*.json")
    return {"answers": answers, "agent_h": {"file": agent.name, "sha256": sha256(agent)}}


def load_run(entry: dict[str, str], runs: Path) -> dict[str, Any]:
    path = runs / entry["file"]
    if not path.is_file():
        raise ExportError(f"{entry['file']} is not in {runs}; the export is built where the runs are")
    if sha256(path) != entry["sha256"]:
        raise ExportError(f"{entry['file']} is not the file that export/sources.yml names (hash differs)")
    return _json(path)


def rescored(run: dict[str, Any], questions: dict[str, Any], every_id: list[str]) -> dict[str, Any]:
    """The run with every answer read again by today's rules, as `doceval.rescore` reads it.

    The first development runs were scored before the reader was made lenient about form, and a
    saved record keeps the score of its day. The published tables are the rescored ones.
    """
    from doceval.rescore import SENDS_EVERYTHING, rescore_records

    everything = every_id if run["meta"]["variant"] == SENDS_EVERYTHING else None
    scores = rescore_records(run["records"], questions, everything)
    records = []
    for record, score in zip(run["records"], scores, strict=True):
        sent = every_id if everything is not None else record["sent"]
        cited = list(parse_reply(record["answer"], sent).cited) if not score.error else []
        records.append({**record, "scored": dataclasses.asdict(score), "cited": cited})
    return {**run, "records": records}


# ---------------------------------------------------------------- answers


def answer_cell(run: dict[str, Any], split: str, variant: str) -> dict[str, Any]:
    meta, records = run["meta"], run["records"]
    # The first development runs were saved before the split was written into the run: go by the ids.
    if meta["variant"] != variant or not all(r["question_id"].startswith(f"{split}-") for r in records):
        raise ExportError(
            f"the run named for {variant} {split} is not a {variant} run of the {split} questions"
        )
    with_answer = [r for r in records if r["scored"]["answerable"]]
    without = [r for r in records if not r["scored"]["answerable"]]
    per_run = Counter(r["run"] for r in with_answer if r["scored"]["correct"])
    by_category: dict[str, dict[str, int]] = {}
    for record in records:
        cell = by_category.setdefault(record["scored"]["category"], {"total": 0, "correct": 0})
        cell["total"] += 1
        cell["correct"] += int(record["scored"]["correct"])
    misses = Counter(r["question_id"] for r in records if not r["scored"]["correct"])
    correct = sum(1 for r in with_answer if r["scored"]["correct"])
    calls = len(records)
    return {
        "split": split,
        "variant": variant,
        "runs": meta["runs"],
        "answerable": len({r["question_id"] for r in with_answer}),
        "unanswerable": len({r["question_id"] for r in without}),
        "correct_per_run": [per_run.get(n, 0) for n in range(1, meta["runs"] + 1)],
        "correct": correct,
        "answers": len(with_answer),
        "accuracy": round(correct / len(with_answer), 4),
        "cites_gold": sum(1 for r in with_answer if r["scored"]["cited_gold"]),
        "wrongly_declined": sum(1 for r in with_answer if r["scored"]["abstained"]),
        "no_answer_calls": len(without),
        "declined_no_answer": sum(1 for r in without if r["scored"]["abstained"]),
        "invented_ids": sum(int(r["scored"]["invented"]) for r in records),
        "failed_calls": sum(1 for r in records if r["scored"]["error"]),
        "by_category": {c: by_category[c] for c in CATEGORIES if c in by_category},
        "misses": dict(sorted(misses.items())),
        "mean_input_tokens": round(sum(r["input_tokens"] for r in records) / calls),
        "mean_output_tokens": round(sum(r["output_tokens"] for r in records) / calls),
        "mean_seconds": round(sum(r["seconds"] for r in records) / calls, 1),
        "tokens": sum(r["input_tokens"] + r["output_tokens"] for r in records),
    }


# ---------------------------------------------------------------- retrieval


def _recall(ranks: list[int | None], k: int) -> float:
    return round(sum(1 for r in ranks if r is not None and r <= k) / len(ranks), 2)


def retrieval_cells(results: dict[str, Any], methods: list[dict[str, str]]) -> list[dict[str, Any]]:
    """The printed tables as cells, checked against the per-question ranks printed with them."""
    columns: list[str] = results["columns"]
    used = set(USED_FOR_ANSWERS.values())
    cells = []
    for split in SPLITS:
        table = results[split]
        if len(table["ranks"]) != table["questions"]:
            raise ExportError(
                f"retrieval {split}: {len(table['ranks'])} rows of ranks, {table['questions']} questions"
            )
        for position, column in enumerate(columns):
            summary = table["summary"][column]
            ranks = [row[position] for row in table["ranks"].values()]
            mrr = round(sum(1 / r for r in ranks if r is not None) / len(ranks), 2)
            computed = {
                "recall_at_1": _recall(ranks, 1),
                "recall_at_3": _recall(ranks, 3),
                "recall_at_5": _recall(ranks, 5),
            }
            for key, value in computed.items():
                if abs(value - summary[key]) > 0.011:
                    raise ExportError(
                        f"retrieval {split} {column}: {key} is {summary[key]}, the ranks give {value}"
                    )
            if abs(mrr - summary["mrr_at_10"]) > 0.011:
                raise ExportError(
                    f"retrieval {split} {column}: MRR is {summary['mrr_at_10']}, the ranks give {mrr}"
                )
            pairs = table["two_source_questions"]
            method = column.removesuffix("p")
            if method not in {m["name"] for m in methods}:
                raise ExportError(f"retrieval: {method} is not a method in notes.yml")
            cells.append(
                {
                    "split": split,
                    "method": method,
                    "query_prefix": column.endswith("p"),
                    "used_for_answers": column in used,
                    "questions": table["questions"],
                    **{k: summary[k] for k in ("recall_at_1", "recall_at_3", "recall_at_5", "mrr_at_10")},
                    "all_sources_at_5": {
                        "questions": pairs,
                        "found": round(summary["all_sources_at_5"] * pairs),
                    },
                    "ranks": {ident: row[position] for ident, row in table["ranks"].items()},
                }
            )
    return cells


# ---------------------------------------------------------------- corpus and examples


def read_corpus(index: Path) -> tuple[dict[str, Any], dict[str, dict[str, Any]], dict[str, str]]:
    with duckdb.connect(str(index), read_only=True) as con:
        meta = dict(con.execute("select key, value from meta").fetchall())
        rows = con.execute(
            "select id, path, kind, start_line, end_line, text from chunks order by id"
        ).fetchall()
    chunks = {r[0]: {"path": r[1], "kind": r[2], "lines": f"{r[3]}-{r[4]}", "text": r[5]} for r in rows}
    kinds: dict[str, dict[str, Any]] = {}
    for chunk in chunks.values():
        cell = kinds.setdefault(chunk["kind"], {"paths": set(), "chunks": 0})
        cell["paths"].add(chunk["path"])
        cell["chunks"] += 1
    corpus = {
        "repo": meta["source_repo"],
        "files": len({c["path"] for c in chunks.values()}),
        "chunks": len(chunks),
        "characters": sum(len(c["text"]) for c in chunks.values()),
        "by_kind": [
            {"kind": k, "files": len(v["paths"]), "chunks": v["chunks"]} for k, v in sorted(kinds.items())
        ],
    }
    return corpus, chunks, meta


def example(
    note: dict[str, str], runs: dict[str, dict[str, Any]], chunks: dict[str, dict[str, Any]], dev
) -> dict[str, Any]:
    ident = note["id"]
    question_id = note.get("question", ident)
    if question_id not in dev:
        raise ExportError(f"example {ident}: {question_id} is not a development question")
    question = dev[question_id]
    variant = note["variant"]
    record = next(
        (r for r in runs[f"{variant}-dev"]["records"] if r["question_id"] == question_id and r["run"] == 1),
        None,
    )
    if record is None:
        raise ExportError(f"example {ident}: run 1 of {variant} has no answer to {question_id}")
    gold = {g for group in question.gold for g in group}
    excerpts = []
    for rank, chunk_id in enumerate(record["sent"], start=1):
        chunk = chunks[chunk_id]
        text = chunk["text"].strip()
        cut = len(text) > EXCERPT_CHARS
        excerpts.append(
            {
                "rank": rank,
                "id": chunk_id,
                "gold": chunk_id in gold,
                "lines": chunk["lines"],
                "text": text[:EXCERPT_CHARS].rstrip() + "…" if cut else text,
                "truncated": cut,
            }
        )
    scored = record["scored"]
    outcome = "correct" if scored["correct"] else "declined" if scored["abstained"] else "wrong"
    return {
        "id": ident,
        "title": note["title"],
        "why": note["why"],
        "variant": variant,
        "outcome": outcome,
        "declined": bool(scored["abstained"]),
        "question": question.question,
        "category": question.category,
        "excerpts": excerpts,
        "answer": _SOURCES_LINE.sub("", record["answer"]).strip(),
        "cited": list(record["cited"]),
    }


# ---------------------------------------------------------------- the agent experiment


def agent_experiment(run: dict[str, Any], notes: dict[str, Any]) -> dict[str, Any]:
    meta, summary = run["meta"], run["summary"]
    per_run = [int(summary["correct_per_run"][str(n)].split("/")[0]) for n in range(1, meta["runs"] + 1)]
    answers = summary["questions_run"]
    h = {
        "name": "H",
        "label": notes["h_label"],
        "measured_here": True,
        "evaluated_on": f"{meta['at'][:4]}-{meta['at'][4:6]}-{meta['at'][6:8]}",
        "correct_per_run": per_run,
        "correct": summary["correct"],
        "answers": answers,
        "mean_tool_calls": round(summary["mean_tool_calls"], 2),
        "mean_searches": round(summary["mean_searches"], 2),
        "mean_tokens_per_question": round(summary["mean_input_tokens"] + summary["mean_output_tokens"]),
    }
    if sum(per_run) != h["correct"]:
        raise ExportError("variant H: the runs do not add up to its total")
    others = [
        {
            "name": o["name"],
            "label": o["label"],
            "measured_here": False,
            "evaluated_on": str(o["evaluated_on"]),
            "correct_per_run": o["correct_per_run"],
            "correct": sum(o["correct_per_run"]),
            "answers": o["answers"],
            "mean_tool_calls": o["mean_tool_calls"],
            "mean_tokens_per_question": o["mean_tokens_per_question"],
        }
        for o in notes["others"]
    ]
    causes = notes["failure_causes"]
    if sum(c["answers"] for c in causes) != answers - h["correct"]:
        raise ExportError("variant H: the failure causes do not add up to its wrong answers")
    from agent.loop import MAX_TOOL_CALLS  # the cap the run was made with

    return {
        "set": meta["set"],
        "split": "dev",
        "questions": meta["questions"],
        "runs": meta["runs"],
        "search": meta["search"],
        "max_tool_calls": MAX_TOOL_CALLS,
        "warehouse_commit": meta["warehouse commit"],
        "stop_reasons": summary["stop_reasons"],
        "variants": [*others, h],
        "failure_causes": causes,
    }


# ---------------------------------------------------------------- build and check


def build(
    sources: dict[str, Any],
    notes: dict[str, Any],
    retrieval_results: dict[str, Any],
    mcp: dict[str, Any],
    *,
    runs: Path = RUNS,
    index: Path = INDEX,
    questions: Path = QUESTIONS_PATH,
) -> dict[str, Any]:
    corpus, chunks, index_meta = read_corpus(index)
    every = {q.id: q for split in SPLITS for q in load_questions(split, questions)}
    loaded = {
        key: rescored(load_run(entry, runs), every, list(chunks)) for key, entry in sources["answers"].items()
    }
    cells = [answer_cell(loaded[f"{v}-{s}"], s, v) for s in SPLITS for v in ANSWER_VARIANTS]
    models = {run["meta"]["model"] for run in loaded.values()}
    # k means something only where excerpts are retrieved: R0 sends none and R4 sends all.
    ks = {run["meta"]["k"] for key, run in loaded.items() if key.split("-")[0] in RETRIEVAL_VARIANTS}
    if len(models) != 1 or len(ks) != 1:
        raise ExportError(
            f"the runs do not share one model and one k: {sorted(models)}, {sorted(map(str, ks))}"
        )

    dev = {q.id: q for q in load_questions("dev", questions)}
    split_counts = {}
    for split in SPLITS:
        asked = load_questions(split, questions)
        without = sum(1 for q in asked if q.category == NOT_IN_DOCUMENTS)
        split_counts[split] = {"answerable": len(asked) - without, "unanswerable": without}

    causes = []
    for cell in cells:
        if cell["split"] != "test" or cell["variant"] not in RETRIEVAL_VARIANTS:
            continue
        noted = notes["miss_causes"].get(cell["variant"], {})
        if set(noted) != set(cell["misses"]):
            raise ExportError(
                f"{cell['variant']}: notes.yml gives causes for {sorted(noted)}, "
                f"the run missed {sorted(cell['misses'])}"
            )
        for question_id, wrong in cell["misses"].items():
            causes.append(
                {
                    "split": "test",
                    "variant": cell["variant"],
                    "question_id": question_id,
                    "category": next(
                        c for c, _ in _categories(loaded[f"{cell['variant']}-test"], question_id)
                    ),
                    "wrong_calls": wrong,
                    "cause": noted[question_id]["cause"],
                    "note": noted[question_id]["note"],
                }
            )

    agent_run = load_run(sources["agent_h"], runs)
    export = {
        "schema_version": SCHEMA_VERSION,
        "evaluated_on": str(notes["evaluated_on"]),
        "evaluated_at_commit": str(notes["evaluated_at_commit"]),
        "model": models.pop(),
        "embedding_model": index_meta["embedding_model"],
        "warehouse_commit": index_meta["source_commit"],
        "k": ks.pop(),
        "corpus": corpus,
        "question_set": {
            "questions": sum(sum(c.values()) for c in split_counts.values()),
            **split_counts,
            "categories": list(CATEGORIES),
        },
        "methods": notes["methods"],
        "variants": notes["variants"],
        "retrieval": retrieval_cells(retrieval_results, notes["methods"]),
        "answers": cells,
        "miss_causes": causes,
        "agent_experiment": agent_experiment(agent_run, notes["agent_experiment"]),
        "examples": [example(note, loaded, chunks, dev) for note in notes["examples"]],
        "mcp": mcp,
        "limits": notes["limits"],
    }
    check(export, questions)
    return export


def _categories(run: dict[str, Any], question_id: str):
    for record in run["records"]:
        if record["question_id"] == question_id:
            yield record["scored"]["category"], record


def check(export: dict[str, Any], questions: Path = QUESTIONS_PATH) -> None:
    """What must hold for the file the site publishes. Needs the question file, not the runs."""
    if export.get("schema_version") != SCHEMA_VERSION:
        raise ExportError(f"schema_version is {export.get('schema_version')!r}, expected {SCHEMA_VERSION!r}")
    text = " ".join(json.dumps(export, ensure_ascii=False).split())
    for question in load_questions("test", questions):
        if " ".join(question.question.split()) in text:
            raise ExportError(f"the export quotes held-out question {question.id}")
    dev = {q.id: q.question for q in load_questions("dev", questions)}
    seen = set()
    for item in export["examples"]:
        if not item["id"].startswith("dev-") or item["question"] not in dev.values():
            raise ExportError(f"example {item['id']} is not a development question")
        if item["id"] in seen:
            raise ExportError(f"example {item['id']} appears twice")
        seen.add(item["id"])
        if item["outcome"] not in OUTCOMES:
            raise ExportError(f"example {item['id']}: outcome {item['outcome']!r}")
    cells = {(c["split"], c["variant"]) for c in export["answers"]}
    if cells != {(s, v) for s in SPLITS for v in ANSWER_VARIANTS} or len(cells) != len(export["answers"]):
        raise ExportError("answers: one cell per split and variant is expected")
    for cell in export["answers"]:
        name = f"{cell['variant']} {cell['split']}"
        if cell["correct"] != sum(cell["correct_per_run"]) or len(cell["correct_per_run"]) != cell["runs"]:
            raise ExportError(f"{name}: correct is not the sum of its runs")
        if cell["answers"] != cell["answerable"] * cell["runs"]:
            raise ExportError(f"{name}: answers is not questions times runs")
        if abs(cell["accuracy"] - cell["correct"] / cell["answers"]) > 1e-4:
            raise ExportError(f"{name}: accuracy is not correct over answers")
        if cell["split"] == "test" and cell["variant"] in RETRIEVAL_VARIANTS:
            noted = {
                c["question_id"]
                for c in export["miss_causes"]
                if (c["split"], c["variant"]) == ("test", cell["variant"])
            }
            if noted != set(cell["misses"]):
                raise ExportError(f"{name}: every miss needs a cause, and only misses have one")
    for cause in export["miss_causes"]:
        if cause["cause"] not in CAUSES:
            raise ExportError(f"miss cause {cause['cause']!r} is not one of {CAUSES}")
    for split in SPLITS:
        for method in RETRIEVAL_VARIANTS:
            used = [
                c
                for c in export["retrieval"]
                if (c["split"], c["method"]) == (split, method) and c["used_for_answers"]
            ]
            if len(used) != 1:
                raise ExportError(f"retrieval {method} {split}: exactly one cell is the one the answers use")
    experiment = export["agent_experiment"]
    h = next(v for v in experiment["variants"] if v["name"] == "H")
    if sum(c["answers"] for c in experiment["failure_causes"]) != h["answers"] - h["correct"]:
        raise ExportError("variant H: the failure causes do not add up to its wrong answers")


def dump(export: dict[str, Any]) -> str:
    return json.dumps(export, indent=2, ensure_ascii=False) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="check the committed file; needs no runs")
    parser.add_argument("--pin", action="store_true", help="write export/sources.yml from the newest runs")
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args(argv)
    try:
        if args.check:
            check(_json(args.out))
            print(f"{args.out.name} holds", file=sys.stderr)
            return 0
        if args.pin:
            header = (
                "# The runs the export is built from. Written by `python -m doceval.export_site --pin`.\n"
            )
            (EXPORT / "sources.yml").write_text(
                header + yaml.safe_dump(pin(), sort_keys=False), encoding="utf-8", newline="\n"
            )
            print("written export/sources.yml", file=sys.stderr)
            return 0
        export = build(
            _yaml(EXPORT / "sources.yml"),
            _yaml(EXPORT / "notes.yml"),
            _yaml(EXPORT / "retrieval_results.yml"),
            _json(EXPORT / "mcp_session.json"),
        )
    except (ExportError, OSError, KeyError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    args.out.write_text(dump(export), encoding="utf-8", newline="\n")
    print(
        f"written {args.out} ({len(export['examples'])} examples, {len(export['miss_causes'])} miss causes)",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
