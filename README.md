# pharmacy-docs-retrieval

Search over the documents of [pharmacy-warehouse](https://github.com/imam-db/pharmacy-warehouse) (its ADRs, spec, dbt descriptions and SQL), answers that cite their source, and an MCP server that offers the search and the SQL tools of [pharmacy-sql-agent](https://github.com/imam-db/pharmacy-sql-agent) to any MCP client.

**Status: phase 1 of 7.** The documents can be read at a pinned commit, cut into chunks and written to an index. Search, answers and the MCP server are not built yet.

```
uv sync
uv run python -m retrieval.build_index --repo ../pharmacy-warehouse
uv run pytest
```

- What it will be and how it will be measured: [docs/specs/docs-retrieval-mcp.md](docs/specs/docs-retrieval-mcp.md)
- Plan and status: [docs/roadmap.md](docs/roadmap.md)
- Why decisions were made: [docs/adr/](docs/adr/README.md)

This is the second of three study projects. The first is the text-to-SQL agent, with its evaluation and a live demo at [warehouse.vvizh.com/pharmacy/agent/](https://warehouse.vvizh.com/pharmacy/agent/).
