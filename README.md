# pharmacy-docs-retrieval

Search over the documents of [pharmacy-warehouse](https://github.com/imam-db/pharmacy-warehouse) (its ADRs, spec, dbt descriptions and SQL), answers that cite their source, and an MCP server that offers the search and the SQL tools of [pharmacy-sql-agent](https://github.com/imam-db/pharmacy-sql-agent) to any MCP client.

**Status: phase 3 of 7.** The documents are read at a pinned commit, cut into chunks and indexed, and can be searched three ways: by words (BM25), by meaning (a small local embedding model) and by both merged. There are 42 hand-written questions with verified answers, half of them held out; retrieval is measured on the dev half ([the table](docs/specs/docs-retrieval-mcp.md#as-built-phase-3-the-question-set)). The answering step and its scoring are written and tested with a scripted model, but no real model has been run yet, so there are no answer results. The MCP server is not built.

```
uv sync
uv run python -m retrieval.build_index --repo ../pharmacy-warehouse   # downloads a 65 MB model once
uv run python -m retrieval.search "why is the raw layer append-only"
uv run python -m doceval.retrieval_eval --details
uv run pytest
```

- What it will be and how it will be measured: [docs/specs/docs-retrieval-mcp.md](docs/specs/docs-retrieval-mcp.md)
- Plan and status: [docs/roadmap.md](docs/roadmap.md)
- Why decisions were made: [docs/adr/](docs/adr/README.md)

This is the second of three study projects. The first is the text-to-SQL agent, with its evaluation and a live demo at [warehouse.vvizh.com/pharmacy/agent/](https://warehouse.vvizh.com/pharmacy/agent/).
