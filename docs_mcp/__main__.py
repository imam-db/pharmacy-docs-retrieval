"""Start the MCP server over stdio. An MCP client runs this; it is not meant to be typed at.

    uv run python -m docs_mcp                      # the client starts it like this
    uv run python -m docs_mcp --check              # say what would be served, then exit

stdout carries the protocol and nothing else; everything a person should read goes to stderr.
"""

from __future__ import annotations

import argparse
import os
import sys
from contextlib import ExitStack
from pathlib import Path

from agent.guard import Warehouse
from agent.schema import load_card
from agent.tools import ToolBox

from docs_mcp.server import build_server
from retrieval.embed import FastEmbedEmbedder
from retrieval.index import DEFAULT_INDEX
from retrieval.search import METHODS, Searcher, SearchError

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_WAREHOUSE = ROOT.parent / "pharmacy-warehouse" / "data" / "pharmacy.duckdb"
WAREHOUSE_ENV = "PHARMACY_DUCKDB_PATH"


def say(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m docs_mcp", description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--index", type=Path, default=ROOT / DEFAULT_INDEX)
    parser.add_argument("--method", choices=METHODS, default="hybrid", help="bm25 needs no embedding model")
    parser.add_argument(
        "--warehouse",
        type=Path,
        default=None,
        help=f"warehouse file for the SQL tools (default: ${WAREHOUSE_ENV}, else ../pharmacy-warehouse/data)",
    )
    parser.add_argument("--no-sql", action="store_true", help="serve the document tools only")
    parser.add_argument("--check", action="store_true", help="print what would be served and exit")
    args = parser.parse_args(argv)

    if not args.index.is_file():
        say(f"error: no index at {args.index}. Build it first: uv run python -m retrieval.build_index")
        return 1

    with ExitStack() as stack:
        try:
            embedder = None if args.method == "bm25" else FastEmbedEmbedder()
            searcher = Searcher(args.index, embedder)
            if embedder is not None:
                searcher.search(args.method, "warm up", 1)  # load the model now, not during the first call
        except (SearchError, OSError, ValueError) as exc:
            say(f"error: {exc}")
            return 1

        toolbox = None
        if not args.no_sql:
            path = args.warehouse or Path(os.environ.get(WAREHOUSE_ENV) or DEFAULT_WAREHOUSE)
            if path.is_file():
                toolbox = ToolBox(stack.enter_context(Warehouse(path)), load_card())
            else:
                say(f"note: no warehouse file at {path}; serving the document tools only")

        server = build_server(searcher, toolbox, method=args.method)
        tools = "search_docs, read_chunk" + (", list_tables, describe_table, run_sql" if toolbox else "")
        say(f"pharmacy-docs: {len(searcher.chunks)} chunks, search by {args.method}; tools: {tools}")
        if args.check:
            return 0
        server.run("stdio")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
