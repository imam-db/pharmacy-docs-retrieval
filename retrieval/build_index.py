"""Build the index from the pinned commit of the warehouse repository.

uv run python -m retrieval.build_index [--repo ../pharmacy-warehouse] [--out data/index.duckdb]

Every chunk also gets a vector from the local embedding model (downloaded once, into `models/`);
`--no-embeddings` leaves that out and needs no model.
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

from retrieval.chunker import DEFAULT_MAX_CHARS
from retrieval.corpus import CONFIG_PATH, CorpusError, load_config
from retrieval.embed import DEFAULT_MODEL, FastEmbedEmbedder, library_version
from retrieval.index import DEFAULT_INDEX, IndexBuildError, build_index

DEFAULT_REPO = Path(__file__).resolve().parent.parent.parent / "pharmacy-warehouse"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--repo", type=Path, default=DEFAULT_REPO, help="a clone of pharmacy-warehouse")
    parser.add_argument("--config", type=Path, default=CONFIG_PATH)
    parser.add_argument("--out", type=Path, default=DEFAULT_INDEX)
    parser.add_argument("--max-chars", type=int, default=DEFAULT_MAX_CHARS)
    parser.add_argument("--model", default=DEFAULT_MODEL, help="the embedding model")
    parser.add_argument("--no-embeddings", action="store_true", help="chunks only, no vectors, no model")
    args = parser.parse_args(argv)

    try:
        config = load_config(args.config)
        embedder = None if args.no_embeddings else FastEmbedEmbedder(args.model)
        library = "" if embedder is None else library_version()
        out, chunks = build_index(args.repo, config, args.out, args.max_chars, embedder, library)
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
    if embedder is None:
        print("vectors  none (--no-embeddings)")
    else:
        print(f"vectors  {len(chunks)} of {embedder.dim} numbers from {embedder.name} ({library})")
    print(f"written  {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
