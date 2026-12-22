"""The export for the site: what the committed file must hold, and what the builder refuses."""

import copy
import json

import pytest
import yaml

from doceval import export_site
from doceval.export_site import ExportError, answer_cell, check, load_run, retrieval_cells, sha256
from doceval.questions import load_questions


@pytest.fixture(scope="module")
def committed() -> dict:
    return json.loads(export_site.OUT.read_text(encoding="utf-8"))


def test_the_committed_export_holds_and_is_what_the_site_expects(committed):
    check(committed)
    assert committed["schema_version"] == "1.0"
    assert {(c["split"], c["variant"]) for c in committed["answers"]} == {
        (s, v) for s in ("dev", "test") for v in ("R0", "R1", "R2", "R3", "R4")
    }
    assert len(committed["mcp"]["tools"]) == 5 and all(t["read_only"] for t in committed["mcp"]["tools"])
    assert [s["refused"] for s in committed["mcp"]["session"]][-2:] == [True, True]


def test_no_held_out_question_and_no_held_out_answer_is_in_the_export(committed):
    text = json.dumps(committed, ensure_ascii=False)
    for question in load_questions("test"):
        assert question.question not in text
    # The only free text about a question is in the examples, and those are development questions.
    assert all(e["id"].startswith("dev-") for e in committed["examples"])
    dev = {q.question for q in load_questions("dev")}
    assert all(e["question"] in dev for e in committed["examples"])
    for cell in committed["answers"]:
        assert set(cell) & {"question", "answer", "records"} == set()


def test_a_held_out_question_in_the_file_is_refused(committed):
    broken = copy.deepcopy(committed)
    broken["limits"].append(load_questions("test")[0].question)
    with pytest.raises(ExportError, match="quotes held-out question"):
        check(broken)


def test_an_example_must_be_a_development_question(committed):
    broken = copy.deepcopy(committed)
    broken["examples"][0]["id"] = "test-01"
    with pytest.raises(ExportError, match="not a development question"):
        check(broken)


def test_every_held_out_miss_needs_a_cause_and_the_sums_must_hold(committed):
    broken = copy.deepcopy(committed)
    broken["miss_causes"] = [c for c in broken["miss_causes"] if c["variant"] != "R3"][:]
    with pytest.raises(ExportError, match="every miss needs a cause"):
        check(broken)

    broken = copy.deepcopy(committed)
    broken["answers"][1]["correct"] += 1
    with pytest.raises(ExportError, match="not the sum of its runs"):
        check(broken)

    broken = copy.deepcopy(committed)
    broken["agent_experiment"]["failure_causes"][0]["answers"] += 1
    with pytest.raises(ExportError, match="do not add up"):
        check(broken)


def test_a_run_is_taken_only_when_it_is_the_file_that_was_pinned(tmp_path):
    run = tmp_path / "answers-R1-dev-x.json"
    run.write_text('{"meta": {}, "records": []}', encoding="utf-8")
    entry = {"file": run.name, "sha256": sha256(run)}
    assert load_run(entry, tmp_path) == {"meta": {}, "records": []}
    run.write_text('{"meta": {}, "records": [1]}', encoding="utf-8")
    with pytest.raises(ExportError, match="hash differs"):
        load_run(entry, tmp_path)
    with pytest.raises(ExportError, match="built where the runs are"):
        load_run({"file": "absent.json", "sha256": "0"}, tmp_path)


def test_the_copied_retrieval_tables_agree_with_the_ranks_copied_with_them():
    results = yaml.safe_load((export_site.EXPORT / "retrieval_results.yml").read_text(encoding="utf-8"))
    methods = [{"name": n} for n in ("R1", "R2", "R3")]
    cells = retrieval_cells(results, methods)
    assert len(cells) == 10
    used = [(c["split"], c["method"], c["query_prefix"]) for c in cells if c["used_for_answers"]]
    assert used == [(s, m, m != "R1") for s in ("dev", "test") for m in ("R1", "R2", "R3")]

    wrong = copy.deepcopy(results)
    wrong["test"]["summary"]["R3p"]["recall_at_5"] = 0.94
    with pytest.raises(ExportError, match="the ranks give 0.89"):
        retrieval_cells(wrong, methods)


def _record(run, question_id, category, *, correct, abstained=False, answerable=True):
    scored = {
        "question_id": question_id,
        "category": category,
        "answerable": answerable,
        "abstained": abstained,
        "facts_ok": correct and answerable,
        "cited_gold": correct and answerable,
        "grounded": correct and answerable,
        "invented": 0,
        "correct": correct,
        "error": "",
    }
    return {
        "run": run,
        "question_id": question_id,
        "scored": scored,
        "input_tokens": 100,
        "output_tokens": 10,
        "seconds": 1.0,
    }


def test_an_answer_cell_counts_questions_with_and_without_an_answer_apart():
    records = [
        _record(1, "dev-01", "lookup", correct=True),
        _record(1, "dev-02", "why", correct=False, abstained=True),
        _record(1, "dev-18", "not_in_documents", correct=True, abstained=True, answerable=False),
        _record(2, "dev-01", "lookup", correct=True),
        _record(2, "dev-02", "why", correct=True),
        _record(2, "dev-18", "not_in_documents", correct=False, answerable=False),
    ]
    cell = answer_cell({"meta": {"variant": "R1", "runs": 2}, "records": records}, "dev", "R1")
    assert (cell["correct_per_run"], cell["correct"], cell["answers"], cell["accuracy"]) == (
        [1, 2],
        3,
        4,
        0.75,
    )
    assert (cell["wrongly_declined"], cell["no_answer_calls"], cell["declined_no_answer"]) == (1, 2, 1)
    assert cell["misses"] == {"dev-02": 1, "dev-18": 1}
    assert cell["by_category"]["not_in_documents"] == {"total": 2, "correct": 1}
    assert cell["tokens"] == 660

    with pytest.raises(ExportError, match="not a R1 run of the test questions"):
        answer_cell({"meta": {"variant": "R1", "runs": 2}, "records": records}, "test", "R1")
