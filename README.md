# pharmacy-docs-retrieval

Search over the documents of [pharmacy-warehouse](https://github.com/imam-db/pharmacy-warehouse) (its ADRs, spec, dbt descriptions and SQL), answers that cite their source, and an MCP server that offers the search and the SQL tools of [pharmacy-sql-agent](https://github.com/imam-db/pharmacy-sql-agent) to any MCP client.

**Status: phase 3 of 7.** The documents are read at a pinned commit, cut into chunks and indexed, and can be searched three ways: by words (BM25), by meaning (a small local embedding model) and by both merged. There are 42 hand-written questions with verified answers, half of them held out; retrieval is measured on the dev half ([the table](docs/specs/docs-retrieval-mcp.md#as-built-phase-3-the-question-set)). First answer results exist for the development questions only (17 with an answer): no documents 0% correct, BM25 94%, embeddings 90%, hybrid 100%, the whole corpus in the prompt 100% at 40 times the input. Every miss was a refusal, not an invented answer. These are development numbers on a small set, not the final result; the held-out run is not done. The MCP server is built and tested over stdio; see below.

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

## Does retrieval help the SQL agent? (variant H)

Project 1's best variant put the documentation of all 12 tables in the prompt. Variant H gives the agent table and column names only, plus a `search_docs` tool over the warehouse's documents. On the 14 development questions of the agent's hard set, three runs each:

| What the agent is given | Correct | Tokens per question |
| --- | --- | --- |
| D: all documentation in the prompt | 42 of 42 | about 17,700 |
| F: names and types only | 36 of 42 | about 17,300 |
| H: names and types, plus search | 32 of 42 | about 31,200 |

Search made the agent worse than giving it nothing, and almost twice as expensive. The documents were found; the failures came from elsewhere: searches used up the agent's tool calls, and one retrieved analysis document supplied a rule the question had not asked for, which the agent then applied in all three runs. On a schema this small the documentation belongs in the prompt. Development questions only, one model, D and F measured a day earlier; details and limits in the [spec, §8](docs/specs/docs-retrieval-mcp.md).

## The MCP server

`python -m docs_mcp` is an MCP server over stdio with five read-only tools: `search_docs` and `read_chunk` over the documents, and `list_tables`, `describe_table` and `run_sql` over the warehouse file, which are the tools of pharmacy-sql-agent behind its own guard. A client starts it; it is not a web service and opens no port.

It needs the index (`uv run python -m retrieval.build_index`). The SQL tools also need the warehouse file, at `../pharmacy-warehouse/data/pharmacy.duckdb` or wherever `PHARMACY_DUCKDB_PATH` points; without it the server offers the document tools only.

```
uv run python -m docs_mcp --check
```

prints what would be served and exits. Claude Code reads `.mcp.json` in this folder and offers the server, after asking, when a session is opened here. To connect another client, give it this command, with the path of this checkout:

```
uv run --directory /path/to/pharmacy-docs-retrieval python -m docs_mcp
```

Every tool was called over real stdio, in the tests and by hand on the real index ([spec §9](docs/specs/docs-retrieval-mcp.md)). It was also called from Claude Code, a client written elsewhere: all five tools answered, a query on a schema outside `marts` and a path given as a chunk id were refused. The server takes about 5 seconds to start, because it loads the embedding model first.
