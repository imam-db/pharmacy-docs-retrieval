"""The corpus: which files are indexed, read from git at one pinned commit (spec §3).

Files come from `git show <commit>:<path>`, never from the working tree, so the same
`corpus.toml` always gives the same documents whatever the checkout looks like.
"""

from __future__ import annotations

import re
import subprocess
import tomllib
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

CONFIG_PATH = Path(__file__).resolve().parent.parent / "corpus.toml"

# Evaluation questions and their answers must never reach a prompt. This is a rule in code,
# not a line of configuration: no include pattern can bring such a path in.
FORBIDDEN_DIRS = frozenset({"evals"})


class CorpusError(Exception):
    """The corpus cannot be read as configured."""


@dataclass(frozen=True)
class CorpusConfig:
    repo: str
    commit: str
    include: tuple[str, ...]
    exclude: tuple[str, ...]


@dataclass(frozen=True)
class SourceFile:
    path: str  # POSIX path inside the repository
    text: str


def load_config(path: str | Path = CONFIG_PATH) -> CorpusConfig:
    raw = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    commit = str(raw.get("commit", ""))
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise CorpusError("corpus.toml: `commit` must be a full 40-character commit id")
    include = tuple(raw.get("include", ()))
    if not include:
        raise CorpusError("corpus.toml: `include` is empty")
    return CorpusConfig(
        repo=str(raw.get("repo", "")),
        commit=commit,
        include=include,
        exclude=tuple(raw.get("exclude", ())),
    )


def glob_to_regex(pattern: str) -> re.Pattern[str]:
    """`*` stays inside one directory, `**/` crosses any number of them, a trailing `**` takes the rest."""
    out: list[str] = []
    i = 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append(r"(?:[^/]+/)*")
            i += 3
        elif pattern.startswith("**", i):
            out.append(r".*")
            i += 2
        elif pattern[i] == "*":
            out.append(r"[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append(r"[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("".join(out))


def is_forbidden(path: str) -> bool:
    return any(part.lower() in FORBIDDEN_DIRS for part in path.split("/")[:-1])


def select_paths(paths: list[str], config: CorpusConfig) -> list[str]:
    include = [glob_to_regex(p) for p in config.include]
    exclude = [glob_to_regex(p) for p in config.exclude]
    chosen = [
        path
        for path in paths
        if any(rx.fullmatch(path) for rx in include)
        and not any(rx.fullmatch(path) for rx in exclude)
        and not is_forbidden(path)
    ]
    return sorted(chosen)


def _git(repo: Path, *args: str) -> bytes:
    try:
        done = subprocess.run(  # noqa: S603 - fixed program, arguments are not shell-interpreted
            ["git", "-C", str(repo), *args],  # noqa: S607
            capture_output=True,
            check=False,
        )
    except FileNotFoundError as exc:
        raise CorpusError("git is not installed or not on PATH") from exc
    if done.returncode != 0:
        message = done.stderr.decode("utf-8", "replace").strip().splitlines()
        raise CorpusError(f"git {args[0]} failed: {message[-1] if message else 'no message'}")
    return done.stdout


def list_paths(repo: Path, commit: str) -> list[str]:
    """Every file tracked at `commit`."""
    if not (repo / ".git").exists():
        raise CorpusError(f"{repo} is not a git repository")
    _git(repo, "cat-file", "-e", f"{commit}^{{commit}}")  # a clear error if the commit is not there
    out = _git(repo, "ls-tree", "-r", "--name-only", "-z", commit)
    return [p for p in out.decode("utf-8").split("\0") if p]


def read_corpus(repo: str | Path, config: CorpusConfig) -> Iterator[SourceFile]:
    """The selected files at the pinned commit, in path order."""
    repo = Path(repo)
    for path in select_paths(list_paths(repo, config.commit), config):
        raw = _git(repo, "show", f"{config.commit}:{path}")
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise CorpusError(f"{path} is not UTF-8 text") from exc
        yield SourceFile(path=path, text=text.replace("\r\n", "\n"))
