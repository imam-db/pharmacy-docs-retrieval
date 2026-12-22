"""Cut documents into chunks along their own structure (spec §4).

A chunk is something a person can open: one Markdown section, one dbt model in a YAML file,
one SQL file. Anything longer than `max_chars` is cut further, on blank lines where it can,
and its parts keep the same anchor with a part number.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import yaml

CHUNKER_VERSION = "1"
DEFAULT_MAX_CHARS = 1800  # about 450 tokens of prose; the embedding model reads 512 tokens at most

# Top-level keys of a dbt properties file whose items are each one thing with a name.
DBT_LIST_KEYS = ("models", "sources", "seeds", "snapshots", "macros", "exposures", "metrics")


@dataclass(frozen=True)
class Chunk:
    id: str  # path, then "#anchor" for a section or a named item, then "~n" for part n of several
    path: str
    kind: str  # markdown | dbt | yaml | sql
    anchor: str  # heading slug or item name; "" for a whole file or the text before the first heading
    context: str  # one line that says where this is: "docs/adr/0004-….md › Decision"
    part: int  # 1-based
    parts: int
    start_line: int  # 1-based, inclusive
    end_line: int
    text: str


# ---------------------------------------------------------------- splitting long pieces


def _blocks(lines: list[str]) -> list[tuple[int, int]]:
    """Runs of non-blank lines as (start, end), end exclusive; blank lines stay with the run before."""
    blocks: list[tuple[int, int]] = []
    start: int | None = None
    for i, line in enumerate(lines):
        if line.strip():
            if start is None:
                start = i
        elif start is not None and i + 1 < len(lines) and lines[i + 1].strip():
            blocks.append((start, i + 1))
            start = None
    if start is not None:
        blocks.append((start, len(lines)))
    return blocks


def split_long(lines: list[str], max_chars: int) -> list[tuple[int, int]]:
    """Cut `lines` into pieces of at most `max_chars` characters, as (start, end) indexes, end exclusive.

    Pieces break on blank lines when they can. A single block longer than the limit breaks on
    line ends. A single line longer than the limit is kept whole: lines are never cut.
    """

    def size(a: int, b: int) -> int:
        return sum(len(line) + 1 for line in lines[a:b])

    units: list[tuple[int, int]] = []
    for a, b in _blocks(lines):
        if size(a, b) <= max_chars:
            units.append((a, b))
        else:
            units.extend((i, i + 1) for i in range(a, b))

    pieces: list[tuple[int, int]] = []
    for a, b in units:
        if pieces and size(pieces[-1][0], b) <= max_chars and pieces[-1][1] == a:
            pieces[-1] = (pieces[-1][0], b)
        else:
            pieces.append((a, b))
    return pieces


def _emit(
    *, path: str, kind: str, anchor: str, context: str, lines: list[str], first_line: int, max_chars: int
) -> list[Chunk]:
    """Chunks for one structural unit whose text is `lines`, starting at 1-based line `first_line`."""
    while lines and not lines[-1].strip():
        lines = lines[:-1]
    lead = 0
    while lead < len(lines) and not lines[lead].strip():
        lead += 1
    lines, first_line = lines[lead:], first_line + lead
    if not lines:
        return []
    pieces = split_long(lines, max_chars)
    base = f"{path}#{anchor}" if anchor else path
    chunks = []
    for n, (a, b) in enumerate(pieces, start=1):
        body = lines[a:b]
        while body and not body[-1].strip():
            body = body[:-1]
        chunks.append(
            Chunk(
                id=base if len(pieces) == 1 else f"{base}~{n}",
                path=path,
                kind=kind,
                anchor=anchor,
                context=context if len(pieces) == 1 else f"{context} (part {n} of {len(pieces)})",
                part=n,
                parts=len(pieces),
                start_line=first_line + a,
                end_line=first_line + a + len(body) - 1,
                text="\n".join(body),
            )
        )
    return chunks


# ---------------------------------------------------------------- Markdown

_HEADING = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")


def plain_title(title: str) -> str:
    """A heading as a reader sees it: without link targets, code ticks and emphasis marks."""
    title = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", title)
    title = re.sub(r"[`*]", "", title)
    return title.strip()


def slugify(title: str) -> str:
    """The anchor GitHub gives a heading: lower case, punctuation dropped, spaces to hyphens."""
    text = plain_title(title).lower()
    text = re.sub(r"[^\w\- ]", "", text)
    return text.replace(" ", "-")


def chunk_markdown(path: str, text: str, max_chars: int = DEFAULT_MAX_CHARS) -> list[Chunk]:
    """One chunk per section: a heading and the text under it, up to the next heading of any level."""
    lines = text.split("\n")
    headings: list[tuple[int, int, str]] = []  # (line index, level, title)
    fence: str | None = None
    for i, line in enumerate(lines):
        mark = _FENCE.match(line)
        if mark:
            token = mark.group(1)
            if fence is None:
                fence = token[0] * 3
            elif token.startswith(fence):
                fence = None
            continue
        if fence is None:
            found = _HEADING.match(line)
            if found:
                headings.append((i, len(found.group(1)), found.group(2)))

    chunks: list[Chunk] = []
    first = headings[0][0] if headings else len(lines)
    chunks += _emit(
        path=path,
        kind="markdown",
        anchor="",
        context=path,
        lines=lines[:first],
        first_line=1,
        max_chars=max_chars,
    )

    seen: dict[str, int] = {}
    trail: list[tuple[int, str]] = []  # the headings above the current one
    for n, (start, level, title) in enumerate(headings):
        end = headings[n + 1][0] if n + 1 < len(headings) else len(lines)
        slug = slugify(title)
        count = seen.get(slug, 0)
        seen[slug] = count + 1
        anchor = slug if count == 0 else f"{slug}-{count}"

        trail = [(lv, t) for lv, t in trail if lv < level] + [(level, plain_title(title))]
        context = " › ".join([path, *(t for _, t in trail)])

        if not any(line.strip() for line in lines[start + 1 : end]):
            continue  # a heading with nothing under it but its subsections
        chunks += _emit(
            path=path,
            kind="markdown",
            anchor=anchor,
            context=context,
            lines=lines[start:end],
            first_line=start + 1,
            max_chars=max_chars,
        )
    return chunks


# ---------------------------------------------------------------- YAML (dbt properties files)


def _item_start(lines: list[str], item: yaml.Node) -> int:
    """The line index of a list item's dash. The node itself starts at its first key, after the dash."""
    start = item.start_mark.line
    while start > 0 and "-" not in lines[start][: item.start_mark.column]:
        start -= 1
    return start


def chunk_yaml(path: str, text: str, max_chars: int = DEFAULT_MAX_CHARS) -> list[Chunk]:
    """One chunk per named item of a dbt properties file (a model, a source, a seed).

    A YAML file of any other shape is one chunk. The text is the file's own lines, comments included.
    """
    lines = text.split("\n")
    whole = _emit(
        path=path, kind="yaml", anchor="", context=path, lines=lines, first_line=1, max_chars=max_chars
    )
    try:
        root = yaml.compose(text)
    except yaml.YAMLError:
        return whole
    if not isinstance(root, yaml.MappingNode):
        return whole

    chunks: list[Chunk] = []
    for key_node, value_node in root.value:
        key = getattr(key_node, "value", None)
        if key not in DBT_LIST_KEYS or not isinstance(value_node, yaml.SequenceNode):
            continue
        items = [item for item in value_node.value if isinstance(item, yaml.MappingNode)]
        starts = [_item_start(lines, item) for item in items]
        after = value_node.end_mark.line + (1 if value_node.end_mark.column > 0 else 0)
        for n, item in enumerate(items):
            name = next(
                (
                    v.value
                    for k, v in item.value
                    if getattr(k, "value", None) == "name" and isinstance(v, yaml.ScalarNode)
                ),
                None,
            )
            if not name:
                continue
            start = starts[n]
            end = starts[n + 1] if n + 1 < len(items) else after
            chunks += _emit(
                path=path,
                kind="dbt",
                anchor=str(name),
                context=f"{path} › {key[:-1]} {name}",
                lines=lines[start:end],
                first_line=start + 1,
                max_chars=max_chars,
            )
    return chunks or whole


# ---------------------------------------------------------------- SQL


def chunk_sql(path: str, text: str, max_chars: int = DEFAULT_MAX_CHARS) -> list[Chunk]:
    """One chunk per file, with its leading comment; long files are cut on blank lines."""
    return _emit(
        path=path,
        kind="sql",
        anchor="",
        context=path,
        lines=text.split("\n"),
        first_line=1,
        max_chars=max_chars,
    )


# ---------------------------------------------------------------- dispatch

CHUNKERS = {".md": chunk_markdown, ".yml": chunk_yaml, ".yaml": chunk_yaml, ".sql": chunk_sql}


def chunk_file(path: str, text: str, max_chars: int = DEFAULT_MAX_CHARS) -> list[Chunk]:
    for suffix, chunker in CHUNKERS.items():
        if path.lower().endswith(suffix):
            return chunker(path, text, max_chars)
    raise ValueError(f"no chunker for {path}")
