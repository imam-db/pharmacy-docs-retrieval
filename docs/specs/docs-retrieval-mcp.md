# Spec: Retrieval over the warehouse documents, and an MCP server

Status: **Draft, not reviewed. Phase 1 is built (corpus, chunker, index); nothing else is** · Created: 2026-12-22 · Related: [ADR 0001](../adr/0001-a-separate-repository.md); in pharmacy-sql-agent, [its spec](https://github.com/imam-db/pharmacy-sql-agent/blob/main/docs/specs/text-to-sql-agent.md) and [its ADR 0003](https://github.com/imam-db/pharmacy-sql-agent/blob/main/docs/adr/0003-provider-neutral-llm-interface.md)

This is project 2 of three. Project 1 (the text-to-SQL agent, in [pharmacy-sql-agent](https://github.com/imam-db/pharmacy-sql-agent)) answers questions about the *data*. This one answers questions about *how the warehouse is built and why*, from its documents, and then offers both abilities to any MCP client.

## 1. Goal

1. **Retrieval**: given a question, find the passages of the warehouse's documents that answer it, and measure how often the right passage is found.
2. **Grounded answers**: answer from the retrieved passages only, name the file each claim comes from, and say "the documents do not say" when they do not.
3. **An MCP server** that exposes document search and the existing SQL tools, so a client that was not written here can use them.

What it is for, as study: chunking, lexical and embedding search, measuring retrieval separately from answering, citations and abstention, and the MCP protocol from the server side.

What it is not: a replacement for putting the schema in the prompt. Project 1 found that the whole schema in the prompt was the best variant ([§7 of its spec](https://github.com/imam-db/pharmacy-sql-agent/blob/main/docs/specs/text-to-sql-agent.md#7-evaluation)), and 12 tables are too few for retrieval to beat that. §8 tests this once and reports whatever comes out.

## 2. Why retrieval fits here, and where it does not

The numbers below were counted in `pharmacy-warehouse` on 2026-12-22 and are to be recounted when the corpus is pinned (§3).

| Kind | Files | Size |
| --- | --- | --- |
| Markdown: README, architecture, ERD, star schema, spec, 7 ADRs, changelog | about 20 | about 100 KB |
| dbt YAML: model and column descriptions, tests | about 10 | about 30 KB |
| SQL: staging, intermediate and mart models, macros, tests, analyses | about 60 | about 100 KB |

Together that is roughly 230 KB, on the order of 60,000 tokens. That is the useful size for this project:

- too large to send with every question (project 1 spent about 19,000 tokens per hard question in total);
- small enough to send whole *once per question as a baseline*, so retrieval can be compared with "no retrieval, everything in the prompt" on accuracy and on cost;
- small enough that no vector database is needed, which keeps the moving parts few.

The honest limit: with a few hundred chunks, most retrieval methods will look good. The evaluation therefore includes questions built to separate them (§7): wording that differs from the documents, answers spread over two files, and questions the documents do not answer.

## 3. Corpus

- Source: the `pharmacy-warehouse` repository at **one pinned commit**, recorded in the index. The index is rebuilt by a script; it is never edited by hand.
- Included: Markdown under the repo root and `docs/`, dbt YAML and SQL under `warehouse/`, SQL under `analysis/` and `oltp/`. The exact patterns are in `corpus.toml`.
- Excluded: data files, query results (`analysis/results/`), lock files, CI configuration, connection settings, the empty ADR template, the repository's `CLAUDE.md` (instructions to a coding assistant, not a description of the warehouse), and anything not tracked by git.
- **Never indexed: the agent repository, and any `evals/` directory, there or here.** The held-out questions and their gold SQL must not reach a prompt (the rule from project 1). The indexer takes an explicit list of source roots inside the warehouse repository and has a test that fails if a path outside them, or under an `evals/` directory, appears in the index.
- The documents are the repository owner's own, already public. Retrieved text is still treated as data: see §9.

## 4. Chunking

By structure, not by character count, so a citation points at something a person can open:

| Source | One chunk is | Identified by |
| --- | --- | --- |
| Markdown | one section (a heading and its text, without its subsections) | path + heading anchor |
| dbt YAML | one model or source, with its columns and tests | path + model name |
| SQL | one file, with its leading comment | path |

Each chunk stores: an id, the path, the anchor or name, the line range, the commit, the text, and a short context line that is put in front of the text when it is embedded ("ADR 0004 › Decision"). Sections longer than a limit are split on paragraphs and keep the same anchor with a part number.

Chunk size and the context line are two of the things varied in §7.

### As built (phase 1)

- `corpus.toml` pins the commit and lists the include and exclude patterns. Files are read with `git show <commit>:<path>`, never from the working tree, so an edited or newer checkout gives the same index.
- The rule against `evals/` is in code, not in the configuration: no include pattern can select a path under a directory of that name, and the index writer refuses such a chunk a second time.
- A chunk id is the path, then `#anchor` for a section or a named item, then `~n` for part n of several. Anchors follow GitHub's heading slugs, with `-1`, `-2` for repeats, so an id can be turned into a link.
- The limit is 1,800 characters, chosen because the embedding model reads at most 512 tokens; whether that is the right size is for §7 to show. Long pieces are cut on blank lines, then on line ends, never inside a line.
- A heading with nothing under it but subsections gives no chunk; its title is kept in the context line of the sections below it.
- The index is `data/index.duckdb`: a `chunks` table and a `meta` table with the source commit, the chunker version and the limit. It is written to a temporary file and swapped in, so a failed build leaves the old index in place.
- At the pinned commit `c2ac17d`: 86 files, 266 chunks (127 Markdown sections, 40 dbt items, 98 pieces of SQL, 1 other YAML), about 212,000 characters, median chunk 652 characters. `oltp/schema.sql` is the longest file, at 13 parts.
- Known weakness: SQL is cut on blank lines, not on statements or CTEs, so a part of a long model can start in the middle of a query. It is measured before it is changed.

## 5. Retrieval methods compared

| Id | Method | Purpose |
| --- | --- | --- |
| R0 | No documents at all | shows what the model invents without them |
| R1 | Lexical (BM25) | the baseline every other method must beat |
| R2 | Embeddings, cosine similarity | meaning without shared words |
| R3 | Hybrid: R1 and R2 merged by reciprocal rank fusion | the usual production answer |
| R4 | Whole corpus in the prompt | upper bound on recall, and the cost to compare against |

- BM25 is written by hand (a short function over tokenised chunks), for the same reason the agent loop was: to see what it does.
- Embeddings come from a small local model ([ADR 0004](../adr/0004-embeddings-from-a-small-local-model.md)) and are stored as a `FLOAT[384]` column in a DuckDB file next to the chunks; search is a brute-force scan with `array_cosine_similarity` (checked on DuckDB 2.0.1). A few hundred chunks do not need an index.
- Whether questions get the query prefix this model family recommends is tried on the dev split in phase 2.
- A reranker is out of scope for the first version (§13).

## 6. Answering

One model call per question, through the provider-neutral client of project 1 ([its ADR 0003](https://github.com/imam-db/pharmacy-sql-agent/blob/main/docs/adr/0003-provider-neutral-llm-interface.md)), used as a dependency ([ADR 0003](../adr/0003-depend-on-the-agent-repository-at-a-pinned-commit.md)):

- The prompt holds the question and the top *k* chunks, each with its id and path.
- The model must answer only from those chunks, and end with the ids it used.
- If the chunks do not contain the answer, it must say so. This is a required behaviour with its own questions in the evaluation, as the "cannot be answered" questions were in project 1.
- The output is checked in code: every cited id must be one that was sent; an answer with no valid citation is scored as ungrounded.

No agent loop in the first version: retrieval then one answer. Letting the model search again is a later variant (§8).

## 7. Evaluation

Two things are measured separately, because a wrong answer can come from either.

**The question set** (`evals/doc_questions.yml`), about 40 questions written by hand, each with the chunk or chunks that answer it and the facts a correct answer must contain:

| Category | Example of the kind | What it tests |
| --- | --- | --- |
| Lookup | a threshold or convention stated in one place | basic retrieval |
| Why | the reason behind a modelling decision (an ADR) | finding decisions, not definitions |
| How | what a model's SQL does | code as a document |
| Paraphrase | a lookup asked in words the documents do not use | embeddings against lexical |
| Two sources | an answer that needs two files | top *k* and chunking |
| Not in the documents | a plausible question with no answer there | abstention |

Split into dev and held-out, as in project 1: methods and prompts are tuned on dev only, and the held-out half is run once at the end. Held-out question text never appears in prompts, examples, exports or pages.

**Retrieval metrics** (no model call, free, runs in CI): recall at *k* (is a gold chunk in the top *k*, for *k* of 1, 3 and 5), mean reciprocal rank, and for two-source questions whether both were found.

**Answer metrics** (model calls, budget-capped as in project 1):

- required facts present, checked in code (numbers, names, short phrases; several accepted spellings where needed);
- citation correct: at least one cited chunk is a gold chunk;
- abstention: on "not in the documents" questions, the answer declines; on the others, it does not;
- tokens and seconds per question.

No LLM judge in the first version. A sample of answers is read by hand and the disagreements with the code checks are reported, because fact matching by string is the weakest part of this design.

Three runs per variant at temperature 0, and the limits stated with the results: about 20 held-out questions will show an ordering, not effect sizes.

## 8. The experiment that connects to project 1

Project 1's best variant put the documentation of all 12 tables in the prompt. One more variant asks whether retrieval can replace that:

- **Variant H**: the agent gets table and column names only, plus a `search_docs` tool over the dbt descriptions and the domain notes.
- Compared with D (everything in the prompt) and F (no documentation) on accuracy, tool calls and tokens.
- **Run on the dev splits only**; a test fails if a held-out question of the agent's sets is loaded here. Both held-out splits of project 1 are used up; running a new variant on them would be tuning on the test set. The result is reported as a dev-only number.

Expected, and to be reported either way: H lands between F and D and saves few tokens, because the schema is small. The value of the experiment is the measured answer to "at what size would this change", not a win.

## 9. MCP server

A server over **stdio**, started by the client as a local process. No network transport in the first version, so nothing new is exposed to the internet and the live demo is unchanged.

| Tool | Does |
| --- | --- |
| `search_docs(query, k)` | returns chunk ids, paths, anchors and text from the index |
| `read_chunk(id)` | returns one chunk and its neighbours |
| `list_tables()` | as in the agent |
| `describe_table(name)` | as in the agent |
| `run_sql(sql)` | as in the agent, behind the same guard, row limit and timeout |

- The SQL tools are the agent's `ToolBox`, used as it is and not written a second time, so the guard and its tests stay in one place. They come from the pinned dependency ([ADR 0003](../adr/0003-depend-on-the-agent-repository-at-a-pinned-commit.md)).
- `read_chunk` takes an id from the index, never a file path, so a client cannot ask for arbitrary files.
- Tool results are data. Text inside a document that looks like an instruction is returned as text and nothing more; the server takes no action on it. The answering prompt in §6 says the same to the model.
- The MCP library is the official Python SDK; its current API is to be read from its documentation when this phase starts, not written from memory.
- Tested two ways: an in-process client in pytest that lists the tools and calls each one, and by hand from one real MCP client, with what was asked and what came back recorded in the README.

## 10. Testing

- Chunker: fixed small Markdown, YAML and SQL inputs with expected chunks, anchors and line ranges.
- Index: built from a fixture corpus in a temporary directory; the `evals/` exclusion test (§3).
- BM25 and fusion: hand-computed rankings on a tiny corpus.
- Embeddings: a fake embedder in tests (deterministic vectors), so the tests need no model and no network.
- Answering: a scripted model in place of a provider, as in project 1; citation validation; abstention handling.
- MCP: the in-process client above.
- Retrieval metrics on the real index run in CI, with the model cached; they need no key ([ADR 0004](../adr/0004-embeddings-from-a-small-local-model.md)).

## 11. Phases and done criteria

| Phase | Scope | Done when |
| --- | --- | --- |
| 0 | This spec reviewed, open decisions settled, ADRs written | the decisions in §12 each have an ADR |
| 1 | Corpus pin, chunker, index script, tests | the index builds from the pinned commit and the chunk count is recorded. **Done** (§4, as built) |
| 2 | BM25, embeddings, fusion, retrieval metrics | the dev retrieval table for R1 to R3 exists |
| 3 | Question set with gold chunks, dev and held-out | every question has verified gold chunks; unanswerable ones were checked by search |
| 4 | Answering, answer metrics, variants R0 to R4 on dev | the dev table exists with tokens and cost |
| 5 | MCP server and its tests; one real client | every tool was called from a real client |
| 6 | Variant H (§8); held-out run; write-up | README section with results, failures and limits |
| 7 | A page or section on warehouse.vvizh.com | separate spec in that repo, after phase 6 |

Each phase updates `CHANGELOG.md` and the roadmap.

## 12. Open decisions

Each becomes an ADR when settled.

| Decision | Recommendation | Why |
| --- | --- | --- |
| ~~Where the code lives~~ | settled: its own repository ([ADR 0001](../adr/0001-a-separate-repository.md)) | one project per repository; work here cannot redeploy the demo |
| ~~How code from the agent repository is used here~~ | settled: a dependency on pharmacy-sql-agent at a pinned commit ([ADR 0003](../adr/0003-depend-on-the-agent-repository-at-a-pinned-commit.md)) | one guard; a pin that says which agent was measured. The scripted test model is not in that package and is written here |
| ~~Where embeddings come from~~ | settled: a small local model, `BAAI/bge-small-en-v1.5` through `fastembed` ([ADR 0004](../adr/0004-embeddings-from-a-small-local-model.md)) | no key, no cost, repeatable by anyone; checked on Windows before deciding |
| Which MCP client is the "real client" | whichever the owner already uses | the protocol is the point, not the client |
| Whether the SQL tools belong in the MCP server from the start | yes | they exist and are tested; a server with only search would not show tools of two kinds |
| Budget cap for the answer runs | set in phase 4 from the measured tokens of R4, the most expensive variant | R4 sends the whole corpus on every question |

## 13. Out of scope (for now)

- A reranker, query rewriting, and multi-step search by the model
- An LLM judge for answers
- A network transport for the MCP server, authentication, and adding search to the live demo
- Indexing anything outside `pharmacy-warehouse` (the site, the agent repository, this repository's own documents)
- Keeping the index fresh automatically when the warehouse repository changes
