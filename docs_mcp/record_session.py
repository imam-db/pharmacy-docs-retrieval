"""Record one session with the server, for the site: start it over stdio and call every tool.

    uv run python -m docs_mcp.record_session

Writes `export/mcp_session.json`: the tools as a client is told about them, and a few calls with a
one-line summary of what came back. No model is involved: this script is the client. The summaries
are computed here, so the file is the same on every run against the same index and warehouse.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

from mcp import Client
from mcp.client.stdio import StdioServerParameters

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "export" / "mcp_session.json"

# A development question: held-out questions are never sent anywhere outside their one run.
QUERY = "What keeps a fact row from pointing at nothing when the buyer has no loyalty card?"

LIMITS = {
    "search_docs": "1 to 10 excerpts, a query of up to 500 characters",
    "read_chunk": "an id exactly as search returned it, never a path",
    "list_tables": "the marts schema only",
    "describe_table": "one table of the marts schema",
    "run_sql": "one SELECT on the marts schema, behind the agent's guard; rows are capped",
}


def _first_line(text: str, limit: int = 220) -> str:
    line = " ".join(text.split())
    return line if len(line) <= limit else line[: limit - 1].rstrip() + "…"


async def record() -> dict[str, Any]:
    server = StdioServerParameters(command=sys.executable, args=["-m", "docs_mcp"], cwd=str(ROOT))
    async with Client(server) as client:
        tools = [
            {
                "name": tool.name,
                "read_only": bool(tool.annotations and tool.annotations.read_only_hint),
                "description": " ".join((tool.description or "").split()),
                "limits": LIMITS[tool.name],
            }
            for tool in (await client.list_tools()).tools
        ]
        session: list[dict[str, Any]] = []

        async def call(name: str, arguments: dict[str, Any], summarise) -> Any:
            result = await client.call_tool(name, arguments)
            text = result.content[0].text
            payload = None
            if not result.is_error:
                try:
                    payload = json.loads(text)
                except json.JSONDecodeError:
                    payload = text
            summary = _first_line(text) if result.is_error else summarise(payload)
            session.append(
                {
                    "tool": name,
                    "arguments": arguments,
                    "refused": bool(result.is_error),
                    "result_summary": summary,
                }
            )
            return payload

        found = await call(
            "search_docs",
            {"query": QUERY, "k": 3},
            lambda p: "3 excerpts: " + ", ".join(hit["id"] for hit in p["results"]),
        )
        top = found["results"][0]["id"]
        await call(
            "read_chunk",
            {"id": top},
            lambda p: (
                f"lines {p['chunk']['lines']} of {p['chunk']['path']}: "
                + _first_line(p["chunk"]["text"], 140)
            ),
        )
        await call(
            "list_tables",
            {},
            lambda p: (
                f"{len(p['tables'])} tables, from {p['tables'][0]['table']} to {p['tables'][-1]['table']}"
            ),
        )
        await call(
            "describe_table",
            {"table": "dim_member"},
            lambda p: f"{p['kind']}: {p['summary']}; {len(p['columns'])} columns with types and descriptions",
        )
        await call(
            "run_sql",
            {"sql": "select count(*) as branches from marts.dim_branch"},
            lambda p: _first_line(p if isinstance(p, str) else json.dumps(p)),
        )
        await call("run_sql", {"sql": "select * from raw.sale limit 1"}, lambda p: "(not refused)")
        await call("read_chunk", {"id": "../pharmacy-sql-agent/.env"}, lambda p: "(not refused)")
        return {
            "server": client.server_info.name,
            "version": client.server_info.version,
            "transport": "stdio",
            "tools": tools,
            "session": session,
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args(argv)
    recorded = asyncio.run(asyncio.wait_for(record(), 180))
    if not all(step["refused"] for step in recorded["session"][-2:]):
        print("error: a call that must be refused was not", file=sys.stderr)
        return 1
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(recorded, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n"
    )
    print(
        f"written {args.out} ({len(recorded['tools'])} tools, {len(recorded['session'])} calls)",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
