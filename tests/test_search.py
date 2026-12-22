import math
from pathlib import Path

import duckdb
import pytest

from doceval import retrieval_eval
from doceval.questions import (
    CATEGORIES,
    QUESTIONS_PATH,
    QuestionError,
    counts,
    gold_ids,
    load_questions,
    parse_questions,
)
from retrieval.bm25 import BM25, tokenize
from retrieval.chunker import Chunk
from retrieval.index import IndexBuildError, read_meta, search_text, write_index
from retrieval.metrics import Judged, all_at, first_gold_rank, hit_at, reciprocal_rank, summarise
from retrieval.search import Searcher, SearchError, rrf
from tests.fakes import WordHashEmbedder

# ---------------------------------------------------------------- BM25


def test_tokenize_splits_names_the_same_way_however_they_are_written():
    assert tokenize("`fct_sales_line`, per WIB-date!") == ["fct", "sales", "line", "per", "wib", "date"]
    assert tokenize("fct sales line") == tokenize("FCT_SALES_LINE")
    assert tokenize("") == []


def test_bm25_puts_the_text_with_the_rare_word_first():
    texts = ["the stock of the branch", "the price of the product", "the expiry of the batch"]
    index = BM25(texts)
    assert index.search("the expiry", 3)[0][0] == 2
    assert index.idf("expiry") > index.idf("the") > 0


def test_bm25_holds_back_a_long_text_and_rewards_repetition_less_and_less():
    short = "expiry date"
    long = "expiry date " + "and many other words about something else " * 20
    assert BM25([long, short, "x"]).search("expiry", 2)[0][0] == 1

    # Length normalisation is switched off to look at repetition alone.
    flat = BM25(["expiry", "expiry expiry", "expiry expiry expiry expiry", "other", "more"], b=0.0)
    scores = flat.scores("expiry")
    one, two, four = scores[0], scores[1], scores[2]
    assert set(scores) == {0, 1, 2}
    assert one < two < four
    assert (two - one) > (four - two) / 2  # each further repeat adds less than the one before


def test_bm25_returns_nothing_for_unknown_words_and_breaks_ties_by_position():
    index = BM25(["same words", "same words", "other"])
    assert index.search("absent", 5) == []
    assert [position for position, _ in index.search("same", 5)] == [0, 1]
    assert BM25([]).search("anything", 5) == []


# ---------------------------------------------------------------- fusion and metrics


def test_rrf_prefers_what_both_lists_agree_on_and_is_stable():
    merged = rrf([["a", "b", "c"], ["c", "a", "d"]])
    assert [item for item, _ in merged] == ["a", "c", "b", "d"]
    assert math.isclose(merged[0][1], 1 / 61 + 1 / 62)
    assert [item for item, _ in rrf([["y"], ["x"]])] == ["x", "y"]  # equal scores: by id
    assert rrf([]) == []


def test_metrics_on_one_ranked_list():
    ranked = ["a", "b", "c", "d"]
    one_group = (("c", "z"),)
    assert first_gold_rank(ranked, one_group) == 3
    assert not hit_at(ranked, one_group, 2) and hit_at(ranked, one_group, 3)
    assert reciprocal_rank(ranked, one_group) == pytest.approx(1 / 3)
    assert reciprocal_rank(ranked, (("z",),)) == 0.0

    two_groups = (("a", "z"), ("d",))
    assert hit_at(ranked, two_groups, 1)
    assert not all_at(ranked, two_groups, 3) and all_at(ranked, two_groups, 4)


def test_summary_averages_over_questions_and_reports_two_source_questions_apart():
    judged = [
        Judged(("a", "b"), (("a",),)),
        Judged(("x", "b"), (("b",),)),
        Judged(("x", "y"), (("q",),)),
        Judged(("a", "b"), (("a",), ("z",))),
    ]
    summary = summarise(judged)
    assert summary.questions == 4
    assert summary.recall == {1: 0.5, 3: 0.75, 5: 0.75}
    assert summary.mrr == pytest.approx((1 + 0.5 + 0 + 1) / 4)
    assert summary.needs_all == 1 and summary.all_found == 0.0
    assert summarise(judged[:3]).all_found is None
    with pytest.raises(ValueError):
        summarise([])


# ---------------------------------------------------------------- the index with vectors, and search


def chunk(name: str, text: str, context: str = "") -> Chunk:
    path = f"docs/{name}.md"
    return Chunk(path, path, "markdown", "", context or path, 1, 1, 1, 2, text)


CHUNKS = [
    chunk("expiry", "Batches near their expiry date are flagged as short-dated."),
    chunk("keys", "Surrogate keys are md5 hashes of the natural key."),
    chunk("tills", "Offline tills sync their sales late.", context="docs/tills.md › Morning report"),
    chunk("time", "Business dates use the WIB time zone."),
]


@pytest.fixture
def index(tmp_path: Path) -> Path:
    fake = WordHashEmbedder()
    vectors = fake.embed_documents([search_text(c) for c in CHUNKS])
    meta = {"embedding_model": fake.name, "embedding_dim": str(fake.dim)}
    return write_index(tmp_path / "index.duckdb", CHUNKS, meta, vectors)


def test_index_stores_one_vector_per_chunk(index):
    con = duckdb.connect(str(index), read_only=True)
    try:
        rows = con.execute("select id, len(vector) from embeddings order by id").fetchall()
    finally:
        con.close()
    assert rows == [(c.id, 64) for c in sorted(CHUNKS, key=lambda c: c.id)]
    assert read_meta(index)["embedding_model"] == "fake-word-hash"


def test_index_refuses_vectors_that_do_not_match_the_chunks(tmp_path):
    out = tmp_path / "index.duckdb"
    with pytest.raises(IndexBuildError, match="one to one"):
        write_index(out, CHUNKS, {}, [[0.0, 1.0]])
    with pytest.raises(IndexBuildError, match="one to one"):
        write_index(out, CHUNKS[:2], {}, [[0.0, 1.0], [1.0]])
    assert not out.exists()


def test_the_three_methods_find_the_chunk_that_shares_the_words(index):
    searcher = Searcher(index, WordHashEmbedder())
    for method in ("bm25", "dense", "hybrid"):
        hits = searcher.search(method, "what are surrogate keys hashes of", 3)
        assert hits[0].id == "docs/keys.md", method
        assert [h.rank for h in hits] == list(range(1, len(hits) + 1))
    with pytest.raises(SearchError, match="unknown method"):
        searcher.search("magic", "x", 1)


def test_search_sees_where_a_chunk_is_not_only_what_it_says(index):
    # "morning report" is only in the chunk's context line.
    assert Searcher(index).bm25("morning report", 1)[0].id == "docs/tills.md"


def test_dense_search_needs_an_embedder_and_the_model_the_index_was_built_with(index, tmp_path):
    with pytest.raises(SearchError, match="needs an embedder"):
        Searcher(index).dense("anything", 1)
    with pytest.raises(SearchError, match="rebuild the index"):
        Searcher(index, WordHashEmbedder(name="another-model"))
    with pytest.raises(SearchError, match="rebuild the index"):
        Searcher(index, WordHashEmbedder(dim=32))

    bare = write_index(tmp_path / "bare.duckdb", CHUNKS, {})
    assert Searcher(bare).bm25("expiry", 1)[0].id == "docs/expiry.md"
    with pytest.raises(SearchError, match="without vectors"):
        Searcher(bare, WordHashEmbedder())
    with pytest.raises(SearchError, match="no index"):
        Searcher(tmp_path / "absent.duckdb")


# ---------------------------------------------------------------- the questions


def question(**changes) -> dict:
    values = {
        "id": "q1",
        "split": "dev",
        "category": "lookup",
        "question": "What?",
        "gold": [["a.md"]],
        "facts": [["Forty", "40"]],
    }
    return {**values, **changes}


def test_question_rules():
    parsed = parse_questions([question()])[0]
    assert parsed.gold == (("a.md",),)
    assert parsed.facts == (("forty", "40"),)  # spellings are compared in lower case
    assert parse_questions([question(category="not_in_documents", gold=[], facts=[])])[0].gold == ()
    bad = [
        ([question(), question()], "share the id"),
        ([question(split="train")], "split must be"),
        ([question(category="trivia")], "category must be"),
        ([question(question="  ")], "empty"),
        ([question(gold=[])], "missing"),
        ([question(gold=["a.md"])], "list of non-empty lists"),
        ([question(gold=[[]])], "list of non-empty lists"),
        ([question(category="not_in_documents", facts=[])], "has no gold"),
        ([question(category="not_in_documents", gold=[])], "has no facts"),
        ([question(facts=[])], "facts a correct answer must contain"),
        ([question(facts=["40"])], "list of non-empty lists of spellings"),
        ([question(facts=[[" "]])], "list of non-empty lists of spellings"),
        ([question(category="two_sources")], "at least two groups"),
        ({"id": "q1"}, "must be a list"),
    ]
    for raw, message in bad:
        with pytest.raises(QuestionError, match=message):
            parse_questions(raw)


def test_loading_gives_one_split_only(tmp_path):
    path = tmp_path / "q.yml"
    path.write_text(
        "- {id: a, split: dev, category: lookup, question: Dev one, gold: [[x.md]], facts: [[one]]}\n"
        "- {id: b, split: test, category: lookup, question: Held out, gold: [[y.md]], facts: [[two]]}\n",
        encoding="utf-8",
    )
    assert [q.id for q in load_questions("dev", path)] == ["a"]
    assert [q.id for q in load_questions("test", path)] == ["b"]
    with pytest.raises(QuestionError):
        load_questions("all", path)
    assert gold_ids(path) == {"x.md", "y.md"}
    assert counts(path) == {("dev", "lookup"): 1, ("test", "lookup"): 1}


def test_the_committed_questions_are_valid_and_the_two_splits_are_alike():
    dev, test = load_questions("dev"), load_questions("test")
    both = dev + test
    assert len(both) >= 40
    assert abs(len(dev) - len(test)) <= 2
    assert len({q.question.lower() for q in both}) == len(both)
    assert all(q.id.startswith(q.split + "-") for q in both)
    table = counts()
    for category in CATEGORIES:
        in_dev, in_test = table.get(("dev", category), 0), table.get(("test", category), 0)
        assert in_dev >= 3 and in_test >= 3, category
        assert abs(in_dev - in_test) <= 1, category
    assert QUESTIONS_PATH.name == "doc_questions.yml"


def test_no_held_out_question_is_quoted_outside_the_question_file():
    """The rule of spec §7, checked on every tracked text file of this repository."""
    root = QUESTIONS_PATH.parent.parent
    held_out = [q.question for q in load_questions("test")]
    for path in root.rglob("*"):
        # `runs` is git-ignored: the record of a held-out run holds the questions it asked, and stays local.
        skip = {".git", ".venv", "data", "models", "runs", "__pycache__", ".pytest_cache", ".ruff_cache"}
        if not path.is_file() or skip & set(path.relative_to(root).parts) or path == QUESTIONS_PATH:
            continue
        if path.suffix not in {".md", ".py", ".yml", ".yaml", ".toml", ".txt", ".json"}:
            continue
        text = " ".join(path.read_text(encoding="utf-8", errors="replace").split())
        for question in held_out:
            assert " ".join(question.split()) not in text, f"{path.name} quotes a held-out question"


# ---------------------------------------------------------------- the evaluation command

QUESTIONS = """
- id: a
  split: dev
  category: lookup
  question: What are surrogate keys hashes of?
  gold: [[docs/keys.md]]
  facts: [[md5]]
- id: b
  split: dev
  category: two_sources
  question: Which time zone do business dates use, and when do offline tills sync?
  gold: [[docs/time.md], [docs/tills.md]]
  facts: [[wib], [late]]
- id: c
  split: dev
  category: not_in_documents
  question: Who founded the pharmacy?
- id: d
  split: test
  category: lookup
  question: A held-out question that must never be printed?
  gold: [[docs/expiry.md]]
  facts: [[expiry]]
"""


def test_evaluation_prints_a_table_for_every_method_from_the_dev_questions_only(index, tmp_path, capsys):
    path = tmp_path / "q.yml"
    path.write_text(QUESTIONS, encoding="utf-8")
    fakes = (WordHashEmbedder(), WordHashEmbedder(query_prefix="search: "))
    code = retrieval_eval.main(
        ["--index", str(index), "--questions", str(path), "--details", "--pool"], fakes
    )
    printed = capsys.readouterr().out
    assert code == 0
    assert "2 dev questions with gold chunks" in printed
    for name in ("R1 bm25", "R2 dense", "R3 hybrid", "R2 dense, query prefix", "R3 hybrid, query prefix"):
        assert f"| {name} |" in printed
    assert "| R1 bm25 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 (1 q) |" in printed
    assert "held-out" not in printed and "| d |" not in printed and "| c |" not in printed


def test_evaluation_runs_with_bm25_alone_and_refuses_gold_that_is_not_in_the_index(index, tmp_path, capsys):
    path = tmp_path / "q.yml"
    path.write_text(QUESTIONS, encoding="utf-8")
    assert retrieval_eval.main(["--index", str(index), "--questions", str(path), "--no-dense"]) == 0
    assert "R2 dense" not in capsys.readouterr().out

    for known in ("docs/keys.md", "docs/expiry.md"):  # a dev question's gold, then a held-out one's
        path.write_text(QUESTIONS.replace(known, "docs/gone.md"), encoding="utf-8")
        assert retrieval_eval.main(["--index", str(index), "--questions", str(path), "--no-dense"]) == 1
        captured = capsys.readouterr()
        assert "docs/gone.md" in captured.err
        assert "held-out" not in captured.err + captured.out
