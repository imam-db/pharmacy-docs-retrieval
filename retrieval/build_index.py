"""Build the index from the pinned commit of the warehouse repository.

uv run python -m retrieval.build_index [--repo ../pharmacy-warehouse] [--out data/index.duckdb]
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

from retrieval.chunker import DEFAULT_MAX_CHARS
from retrieval.corpus import CONFIG_PATH, CorpusError, load_config
from retrieval.index import DEFAULT_INDEX, IndexBuildError, build_index

DEFAULT_REPO = Path(__file__).resolve().parent.parent.parent / "pharmacy-warehouse"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--repo", type=Path, default=DEFAULT_REPO, help="a clone of pharmacy-warehouse")
    parser.add_argument("--config", type=Path, default=CONFIG_PATH)
    parser.add_argument("--out", type=Path, default=DEFAULT_INDEX)
    parser.add_argument("--max-chars", type=int, default=DEFAULT_MAX_CHARS)
    args = parser.parse_args(argv)

    try:
        config = load_config(args.config)
        out, chunks = build_index(args.repo, config, args.out, args.max_chars)
    except (CorpusError, IndexBuildError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    files = Counter(c.path for c in chunks)
    kinds = Counter(c.kind for c in chunks)
    sizes = sorted(len(c.text) for c in chunks)
    print(f"commit   {config.commit}")
    print(f"files    {len(files)}")
    print(f"chunks   {len(chunks)}  (" + ", ".join(f"{k} {n}" for k, n in sorted(kinds.items())) + ")")
    if sizes:
        over = sum(1 for s in sizes if s > args.max_chars)
        print(f"chars    {sum(sizes)} in all; median {sizes[len(sizes) // 2]}, largest {sizes[-1]}")
        print(f"over the limit of {args.max_chars}: {over}")
    print(f"written  {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
