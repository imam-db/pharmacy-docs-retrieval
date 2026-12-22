# pharmacy-docs-retrieval

Search over the documents of [pharmacy-warehouse](https://github.com/imam-db/pharmacy-warehouse) (its ADRs, spec, dbt descriptions and SQL), answers that cite their source, and an MCP server that offers the search and the SQL tools of [pharmacy-sql-agent](https://github.com/imam-db/pharmacy-sql-agent) to any MCP client.

**Status: phases 1 to 6 of 7 are done; the results are below.** The documents are read at a pinned commit, cut into 266 chunks and indexed, and can be searched three ways: by words (BM25), by meaning (a small local embedding model) and by both merged. 42 hand-written questions with verified answers measure it, half of them held out and run once. An MCP server offers the search and the SQL tools to any client. Still open: a page on the site ([roadmap](docs/roadmap.md)).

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

## Results

One question per call, the model sees five excerpts (or none, or everything) and must answer from them, cite them, or say the documents do not hold the answer. Held-out questions, run once: 18 with an answer, 3 without. One model (`deepseek-v4.1-flash-1017`), three runs per variant, one for the whole corpus.

| What the model is given | Correct | On the development questions | Input tokens per question |
| --- | --- | --- | --- |
| R0: no documents | 0 of 54 | 0% | 88 |
| R1: five excerpts by BM25 | 45 of 54 (83%) | 94% | 1,602 |
| R2: five excerpts by embeddings | 45 of 54 (83%) | 90% | 1,593 |
| R3: five excerpts by both, merged | 45 of 54 (83%) | 100% | 1,511 |
| R4: the whole corpus | 18 of 18 (100%) | 100% | 64,328 |

What that says:

- **The model knows nothing of this project without the documents**, and says so: it declined instead of guessing in 98% of the calls.
- **Every wrong answer with retrieval is a retrieval miss.** When the right excerpt was among the five, the answer was right. When it was not, the model said the excerpts do not cover it, or answered the half it had. It did not make an answer up, on either split. So the number to improve is recall, not the answering.
- **Merging the two searches ranks better and did not answer better.** Hybrid puts the right chunk first more often (recall@1 0.67 against 0.50), but with five excerpts all three methods end at 15 of 18. BM25 misses one question the other two answer, and answers one they miss; embeddings and hybrid miss the same three.
- **Sending everything beat retrieval**, at 40 times the input. The corpus is about 64,000 tokens, small enough to fit, and then nothing can be missed. Retrieval here buys cost and room to grow, not accuracy. That is a finding about a corpus of this size.
- **The development numbers were too good**: hybrid fell from 100% to 83% on questions it had not been shaped on. This is why half the questions were held out.
- **Questions with no answer were declined** in 28 of 30 held-out calls with retrieval. One of the two is a real miss; the other is the scoring rule being stricter than a reader.

What failed, concretely: one question whose right chunk sits at rank 8 to 10, behind the five that are sent; one paraphrase that shares no word with the document and that the embedding model does not bring either; one question that needs two documents and gets one.

Limits: 18 questions, written for this project with the documents at hand, one model, one day; "correct" is a check that the required facts are in the text, read one by one only for the wrong answers and a sample of the right ones. One question is 5.6 points. Full tables, the retrieval metrics and what was not investigated: [spec, held-out results](docs/specs/docs-retrieval-mcp.md#held-out-results-phase-6).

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
