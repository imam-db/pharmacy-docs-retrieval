# Changelog

Notable changes to this repository. Newest first.

| Date | PR / Commit | Change | Spec / ADR |
| --- | --- | --- | --- |
| 2026-12-22 | – | Phase 3: the question set, 42 questions in two splits of 21 with gold groups and the facts a correct answer must contain; rules in the loader; a test that no file quotes a held-out question; the evaluation checks the gold ids of both splits and searches dev only. Changed: the bge query prefix is the default for questions | [spec §7](docs/specs/docs-retrieval-mcp.md) |
| 2026-12-22 | – | Phase 2: BM25 written by hand, embeddings from the local model stored in the index, the two merged by reciprocal rank fusion, retrieval metrics, 14 seed dev questions and `python -m evals.retrieval_eval`; `python -m retrieval.search` to try a question. Fixed: the index writer failed on empty metadata. 50 tests; CI builds the index with vectors and prints the dev table | [spec §5, §7](docs/specs/docs-retrieval-mcp.md) |
| 2026-12-22 | – | The repository is public at github.com/imam-db/pharmacy-docs-retrieval; the first CI run passes and builds the same index (266 chunks from 86 files) | [roadmap](docs/roadmap.md) |
| 2026-12-22 | – | Phase 1: the corpus is read from the warehouse repository at a pinned commit (`corpus.toml`), cut into chunks along Markdown sections, dbt items and SQL files, and written to a DuckDB index by `python -m retrieval.build_index`. 32 tests, ruff, a CI workflow | [spec §3, §4](docs/specs/docs-retrieval-mcp.md) |
| 2026-12-22 | – | Decision: embeddings from a small local model (`bge-small-en-v1.5` through `fastembed`), after checking it on Windows and with DuckDB | [ADR 0004](docs/adr/0004-embeddings-from-a-small-local-model.md) |
| 2026-12-22 | – | Decision: code from pharmacy-sql-agent is used as a dependency at a pinned commit, not copied | [ADR 0003](docs/adr/0003-depend-on-the-agent-repository-at-a-pinned-commit.md) |
| 2026-12-22 | – | Repository created: draft spec for retrieval over the warehouse documents and an MCP server, roadmap, ADRs 0001 and 0002 | [spec](docs/specs/docs-retrieval-mcp.md), [ADR 0001](docs/adr/0001-a-separate-repository.md), [ADR 0002](docs/adr/0002-english-only.md) |
