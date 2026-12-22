"""The index: every chunk of the corpus in one DuckDB file, with what it was built from (spec §3, §4).

The file is rebuilt whole by `python -m retrieval.build_index`; it is never edited and never committed.
"""

from __future__ import annotations

import os
from collections.abc import Iterable
from dataclasses import astuple, fields
from pathlib import Path

import duckdb

from retrieval.chunker import CHUNKER_VERSION, DEFAULT_MAX_CHARS, Chunk, chunk_file
from retrieval.corpus import CorpusConfig, is_forbidden, read_corpus

DEFAULT_INDEX = Path("data") / "index.duckdb"

SCHEMA = """
create table meta (key varchar primary key, value varchar not null);
create table chunks (
    id varchar primary key,
    path varchar not null,
    kind varchar not null,
    anchor varchar not null,
    context varchar not null,
    part integer not null,
    parts integer not null,
    start_line integer not null,
    end_line integer not null,
    text varchar not null
);
"""


class IndexBuildError(Exception):
    """The chunks cannot be stored as an index."""


def chunk_corpus(repo: str | Path, config: CorpusConfig, max_chars: int = DEFAULT_MAX_CHARS) -> list[Chunk]:
    chunks: list[Chunk] = []
    for source in read_corpus(repo, config):
        chunks += chunk_file(source.path, source.text, max_chars)
    return chunks


def check_chunks(chunks: Iterable[Chunk]) -> None:
    """Refuse an index that would break a rule: a forbidden path, or two chunks with one id."""
    seen: set[str] = set()
    for chunk in chunks:
        if is_forbidden(chunk.path):
            raise IndexBuildError(f"{chunk.path} is under a directory that must never be indexed")
        if chunk.id in seen:
            raise IndexBuildError(f"two chunks share the id {chunk.id}")
        seen.add(chunk.id)


def write_index(path: str | Path, chunks: list[Chunk], meta: dict[str, str]) -> Path:
    """Write the index to `path`, replacing any earlier one only once the new file is complete."""
    check_chunks(chunks)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.unlink(missing_ok=True)
    con = duckdb.connect(str(tmp))
    try:
        con.execute(SCHEMA)
        con.executemany("insert into meta values (?, ?)", sorted(meta.items()))
        if chunks:
            marks = ", ".join("?" for _ in fields(Chunk))
            con.executemany(f"insert into chunks values ({marks})", [astuple(c) for c in chunks])  # noqa: S608
    finally:
        con.close()
    os.replace(tmp, path)
    return path


def build_index(
    repo: str | Path,
    config: CorpusConfig,
    out: str | Path = DEFAULT_INDEX,
    max_chars: int = DEFAULT_MAX_CHARS,
) -> tuple[Path, list[Chunk]]:
    chunks = chunk_corpus(repo, config, max_chars)
    meta = {
        "source_repo": config.repo,
        "source_commit": config.commit,
        "chunker_version": CHUNKER_VERSION,
        "max_chars": str(max_chars),
    }
    return write_index(out, chunks, meta), chunks


def read_meta(path: str | Path) -> dict[str, str]:
    con = duckdb.connect(str(path), read_only=True)
    try:
        return dict(con.execute("select key, value from meta order by key").fetchall())
    finally:
        con.close()


def read_chunks(path: str | Path) -> list[Chunk]:
    con = duckdb.connect(str(path), read_only=True)
    try:
        rows = con.execute("select * from chunks order by path, start_line, part").fetchall()
    finally:
        con.close()
    return [Chunk(*row) for row in rows]
