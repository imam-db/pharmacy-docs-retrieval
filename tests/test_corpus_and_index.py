import subprocess
from pathlib import Path

import pytest

from retrieval.build_index import main
from retrieval.chunker import Chunk
from retrieval.corpus import (
    CONFIG_PATH,
    CorpusConfig,
    CorpusError,
    glob_to_regex,
    is_forbidden,
    load_config,
    read_corpus,
    select_paths,
)
from retrieval.index import IndexBuildError, build_index, read_chunks, read_meta, write_index
from retrieval.search import Searcher
from tests.fakes import WordHashEmbedder

FILES = {
    "README.md": "# Warehouse\n\nA star schema.\n",
    "CLAUDE.md": "# Instructions\n\nFor an assistant.\n",
    "docs/adr/0001-stack.md": "# 0001. Stack\n\n## Decision\n\nDuckDB and dbt.\n",
    "warehouse/models/marts/_dims.yml": "version: 2\n\nmodels:\n  - name: dim_date\n    description: Days.\n",
    "warehouse/models/marts/dim_date.sql": "-- One row per day.\nselect 1\n",
    "analysis/results/01.md": "# Result\n\n| a |\n",
    "evals/questions.md": "# Held out\n\nA question that is never indexed.\n",
    "docs/evals/notes.md": "# Notes\n\nAlso never indexed.\n",
    "data/big.csv": "a,b\n1,2\n",
}


def git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=test", "-c", "user.email=test@example.invalid", *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "warehouse"
    for name, text in FILES.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "first")
    return root


def config_for(repo: Path, **changes) -> CorpusConfig:
    values = {
        "repo": "https://example.invalid/warehouse",
        "commit": git(repo, "rev-parse", "HEAD"),
        "include": (
            "*.md",
            "docs/**/*.md",
            "warehouse/**/*.sql",
            "warehouse/**/*.yml",
            "evals/**",
            "**/*.md",
        ),
        "exclude": ("CLAUDE.md", "analysis/results/**"),
    }
    return CorpusConfig(**{**values, **changes})


def test_glob_star_stays_in_one_directory_and_double_star_crosses():
    assert glob_to_regex("*.md").fullmatch("README.md")
    assert not glob_to_regex("*.md").fullmatch("docs/README.md")
    assert glob_to_regex("docs/**/*.md").fullmatch("docs/README.md")
    assert glob_to_regex("docs/**/*.md").fullmatch("docs/adr/0001-x.md")
    assert not glob_to_regex("docs/**/*.md").fullmatch("docs/adr/0001-x.sql")
    assert glob_to_regex("analysis/results/**").fullmatch("analysis/results/a/b.md")
    assert not glob_to_regex("a.b").fullmatch("aXb")


def test_paths_under_an_evals_directory_are_forbidden_at_any_depth():
    assert is_forbidden("evals/questions.yml")
    assert is_forbidden("docs/evals/notes.md")
    assert is_forbidden("x/Evals/y.md")
    assert not is_forbidden("docs/evals.md")
    assert not is_forbidden("docs/evaluation/notes.md")


def test_select_applies_include_then_exclude_then_the_forbidden_rule(repo):
    config = config_for(repo)
    assert select_paths(sorted(FILES), config) == [
        "README.md",
        "docs/adr/0001-stack.md",
        "warehouse/models/marts/_dims.yml",
        "warehouse/models/marts/dim_date.sql",
    ]


def test_no_include_pattern_can_bring_in_an_evals_path(repo):
    config = config_for(repo, include=("**",), exclude=())
    chosen = select_paths(sorted(FILES), config)
    assert "data/big.csv" in chosen
    assert not [p for p in chosen if "evals" in p.split("/")]


def test_corpus_is_read_from_the_pinned_commit_not_the_working_tree(repo):
    config = config_for(repo)
    (repo / "README.md").write_text("# Warehouse\n\nEdited and not committed.\n", encoding="utf-8")
    (repo / "docs" / "new.md").write_text("# New\n\nNot committed.\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "second")

    files = {f.path: f.text for f in read_corpus(repo, config)}
    assert files["README.md"] == "# Warehouse\n\nA star schema.\n"
    assert "docs/new.md" not in files

    later = {f.path: f.text for f in read_corpus(repo, config_for(repo))}
    assert "Edited" in later["README.md"] and "docs/new.md" in later


def test_unknown_commit_and_missing_repository_are_clear_errors(repo, tmp_path):
    with pytest.raises(CorpusError, match="cat-file"):
        list(read_corpus(repo, config_for(repo, commit="0" * 40)))
    with pytest.raises(CorpusError, match="not a git repository"):
        list(read_corpus(tmp_path / "nowhere", config_for(repo)))


def test_index_holds_the_chunks_and_what_they_were_built_from(repo, tmp_path):
    config = config_for(repo)
    out, chunks = build_index(repo, config, tmp_path / "out" / "index.duckdb")
    assert [c.id for c in chunks] == [
        "README.md#warehouse",
        "docs/adr/0001-stack.md#decision",
        "warehouse/models/marts/_dims.yml#dim_date",
        "warehouse/models/marts/dim_date.sql",
    ]
    assert read_chunks(out) == chunks
    meta = read_meta(out)
    assert meta["source_commit"] == config.commit
    assert meta["source_repo"] == config.repo
    assert set(meta) == {"source_repo", "source_commit", "chunker_version", "max_chars"}


def test_building_twice_gives_the_same_chunks(repo, tmp_path):
    config = config_for(repo)
    first, _ = build_index(repo, config, tmp_path / "a.duckdb")
    second, _ = build_index(repo, config, tmp_path / "a.duckdb")
    assert read_chunks(first) == read_chunks(second)
    assert not (tmp_path / "a.duckdb.tmp").exists()


def test_building_with_an_embedder_stores_vectors_and_names_the_model(repo, tmp_path):
    fake = WordHashEmbedder()
    out, chunks = build_index(
        repo, config_for(repo), tmp_path / "v.duckdb", embedder=fake, embedding_library="fake 1"
    )
    meta = read_meta(out)
    assert (meta["embedding_model"], meta["embedding_dim"], meta["embedding_library"]) == (
        fake.name,
        "64",
        "fake 1",
    )
    hits = Searcher(out, fake).dense("DuckDB and dbt", 1)
    assert hits[0].id == "docs/adr/0001-stack.md#decision"
    assert "embedding_model" not in read_meta(build_index(repo, config_for(repo), tmp_path / "n.duckdb")[0])


def chunk(**changes) -> Chunk:
    values = {
        "id": "a.md#x",
        "path": "a.md",
        "kind": "markdown",
        "anchor": "x",
        "context": "a.md › X",
        "part": 1,
        "parts": 1,
        "start_line": 1,
        "end_line": 2,
        "text": "# X\n\ntext",
    }
    return Chunk(**{**values, **changes})


def test_index_refuses_a_chunk_from_an_evals_path_and_keeps_the_old_file(tmp_path):
    out = tmp_path / "index.duckdb"
    write_index(out, [chunk()], {"k": "v"})
    with pytest.raises(IndexBuildError, match="never be indexed"):
        write_index(out, [chunk(id="evals/q.md#x", path="evals/q.md")], {"k": "v"})
    assert [c.id for c in read_chunks(out)] == ["a.md#x"]


def test_index_refuses_two_chunks_with_one_id(tmp_path):
    with pytest.raises(IndexBuildError, match="share the id"):
        write_index(tmp_path / "index.duckdb", [chunk(), chunk()], {})


def test_command_builds_and_reports(repo, tmp_path, capsys):
    config_file = tmp_path / "corpus.toml"
    config_file.write_text(
        f'repo = "x"\ncommit = "{git(repo, "rev-parse", "HEAD")}"\n'
        'include = ["*.md"]\nexclude = ["CLAUDE.md"]\n',
        encoding="utf-8",
    )
    out = tmp_path / "index.duckdb"
    args = ["--repo", str(repo), "--config", str(config_file), "--out", str(out), "--no-embeddings"]
    assert main(args) == 0
    printed = capsys.readouterr().out
    assert "files    1" in printed and "chunks   1" in printed
    assert [c.path for c in read_chunks(out)] == ["README.md"]


def test_command_fails_cleanly_on_a_bad_commit(repo, tmp_path, capsys):
    config_file = tmp_path / "corpus.toml"
    config_file.write_text(f'repo = "x"\ncommit = "{"0" * 40}"\ninclude = ["*.md"]\n', encoding="utf-8")
    args = ["--repo", str(repo), "--config", str(config_file), "--out", str(tmp_path / "i.duckdb")]
    assert main([*args, "--no-embeddings"]) == 1
    assert "error:" in capsys.readouterr().err
    assert not (tmp_path / "i.duckdb").exists()


def test_config_needs_a_full_commit_id_and_an_include_list(tmp_path):
    short = tmp_path / "short.toml"
    short.write_text('commit = "abc123"\ninclude = ["*.md"]\n', encoding="utf-8")
    with pytest.raises(CorpusError, match="40-character"):
        load_config(short)
    empty = tmp_path / "empty.toml"
    empty.write_text(f'commit = "{"a" * 40}"\ninclude = []\n', encoding="utf-8")
    with pytest.raises(CorpusError, match="include"):
        load_config(empty)


def test_the_committed_config_is_valid_and_names_no_evals_path():
    config = load_config(CONFIG_PATH)
    assert config.repo.endswith("/pharmacy-warehouse")
    assert not [p for p in config.include if "evals" in p]
