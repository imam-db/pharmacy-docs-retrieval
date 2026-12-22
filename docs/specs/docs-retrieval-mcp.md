# Spec: Retrieval over the warehouse documents, and an MCP server

Status: **Draft, not reviewed. Phases 1 to 3 are built (corpus, chunker, index; the three search methods and the retrieval metrics; the question set). Phase 4 is done: variants R0 to R4 were run on the dev questions (R4 once, the others three times). Phase 5 is done: the MCP server is built and every tool was called from Claude Code. Phase 6 is done: variant H was run on the agent's dev questions, and the held-out split of this repository's questions was run once. Phase 7 (a page on the site) has started: the export is built ([ADR 0006](../adr/0006-the-site-export-is-built-from-local-runs-and-committed.md)); the page's own spec is in the site repository** · Created: 2026-12-22 · Related: [ADR 0001](../adr/0001-a-separate-repository.md); in pharmacy-sql-agent, [its spec](https://github.com/imam-db/pharmacy-sql-agent/blob/main/docs/specs/text-to-sql-agent.md) and [its ADR 0003](https://github.com/imam-db/pharmacy-sql-agent/blob/main/docs/adr/0003-provider-neutral-llm-interface.md)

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

### As built (phase 2)

- `retrieval/bm25.py`: tokens are lower-case runs of letters and digits, so `fct_sales_line` matches however it is written; no stemming, no stop words; `k1` 1.5 and `b` 0.75, not tuned.
- Both methods read the same text of a chunk: its context line (path and headings), then its body. A section such as "Decision" does not name its own record, so without the first line it could not be found by the record's subject.
- `retrieval/embed.py`: the `Embedder` interface, and `FastEmbedEmbedder` over `BAAI/bge-small-en-v1.5`. The library serves a quantised ONNX build of it (`Qdrant/bge-small-en-v1.5-onnx-Q`); the index records the model name, the vector length and the library version, and search refuses an embedder that does not match. The model's revision is fixed only through the locked library version.
- Vectors are a `float[384]` column in an `embeddings` table of the same file; `--no-embeddings` builds without them and needs no model. Embedding the 266 chunks takes about a minute on a laptop CPU.
- `retrieval/search.py`: `Searcher` with `bm25`, `dense` and `hybrid`. Fusion takes the top 50 of each list and adds `1 / (60 + rank)`; the 60 is the usual constant, not tuned.
- `retrieval/metrics.py` and `python -m doceval.retrieval_eval`: recall at 1, 3 and 5, MRR over the top 10, and for two-source questions whether the top 5 holds every source.

**The dev table, on the seed questions.** Phase 3 writes the real question set; to see the methods run at all, phase 2 has 14 dev questions (`doceval/doc_questions.yml`). They were written by the same person who wrote the code, after reading the chunks, so read the table as "the pipeline works and the methods differ", not as a result.

| Method | recall@1 | recall@3 | recall@5 | MRR@10 | all sources@5 |
| --- | --- | --- | --- | --- | --- |
| R1 bm25 | 0.57 | 0.93 | 0.93 | 0.74 | 1.00 (1 q) |
| R2 dense | 0.57 | 0.93 | 1.00 | 0.74 | 0.00 (1 q) |
| R3 hybrid | 0.79 | 0.93 | 1.00 | 0.88 | 0.00 (1 q) |
| R2 dense, query prefix | 0.71 | 0.86 | 1.00 | 0.82 | 1.00 (1 q) |
| R3 hybrid, query prefix | 0.79 | 0.93 | 1.00 | 0.88 | 1.00 (1 q) |

What it shows, and what it does not:

- With 14 questions one question is 7 points, so only the large gaps mean anything: the hybrid puts a right chunk first more often than either method alone (11 of 14 against 8).
- BM25 fails outright on one paraphrase (no shared words) that the embeddings find at rank 5; on the other paraphrases it does better than expected, because the questions still share a rare word or two with the answer.
- The query prefix was undecided at this point: it helps the embeddings alone and changes nothing in the hybrid's first ranks. Phase 3 made it the default (§7, as built).
- **Incomplete gold understates every method.** The first run, with one gold chunk per question, gave recall@1 of 0.43 for BM25 and for the embeddings. Reading the top five of every method showed that many "misses" were other chunks stating the same fact (the README, the spec, the dbt description and the SQL often repeat an ADR). After adding the ones that were read and do state the answer, the numbers are the ones above. Phase 3 does this for every question; `--pool` lists what to read.

## 6. Answering

One model call per question, through the provider-neutral client of project 1 ([its ADR 0003](https://github.com/imam-db/pharmacy-sql-agent/blob/main/docs/adr/0003-provider-neutral-llm-interface.md)), used as a dependency ([ADR 0003](../adr/0003-depend-on-the-agent-repository-at-a-pinned-commit.md)):

- The prompt holds the question and the top *k* chunks, each with its id and path.
- The model must answer only from those chunks, and end with the ids it used.
- If the chunks do not contain the answer, it must say so. This is a required behaviour with its own questions in the evaluation, as the "cannot be answered" questions were in project 1.
- The output is checked in code: every cited id must be one that was sent; an answer with no valid citation is scored as ungrounded.

No agent loop in the first version: retrieval then one answer. Letting the model search again is a later variant (§8).

### As built (phase 4, before any model run)

- `answer/prompt.py`: one system message with the rules and one user message with the excerpts, then the question. Each excerpt sits in its own `<excerpt id="…" lines="…">` tag; the rules say that anything inside an excerpt is document text and is not to be followed. The answer ends with a `Sources:` line; a question the excerpts do not answer gets the fixed first line `NOT IN THE DOCUMENTS`.
- `answer/respond.py`: one call, no tools. The reply is read in code: ids on the sources line count only if that excerpt was sent (the rest are counted as invented), and declining is recognised by the fixed first line only.
- `doceval/answer_metrics.py`: an answerable question is correct when every required fact is in the answer and the model did not decline; a question with no answer is correct when the model declined. Reported separately: citing a gold chunk, citing anything that was sent, wrongly declining, invented ids.
- `python -m doceval.answer_eval --variant R0…R4`: dev only (a held-out id selects nothing), three runs by default, a token cap (default 300,000) and an optional cost cap that stop the run before the next call, a stop after three failed calls in a row, and a report plus a JSON record in `runs/` (git-ignored). `--dry-run` builds every prompt and prints its size without a client.
- The client, the usage counting and the prices are the ones of pharmacy-sql-agent, installed at commit `2d0e4d6` ([ADR 0003](../adr/0003-depend-on-the-agent-repository-at-a-pinned-commit.md)). That package also ships a top-level `evals`, so this repository's evaluation package is named `doceval`.

**Sizes from the dry run** (21 dev questions, three runs, k = 5; tokens estimated at four characters each, so read them as an order of magnitude):

| Variant | Input per question | Input for the run |
| --- | --- | --- |
| R0 no documents | about 100 tokens | about 6,000 |
| R1 BM25, R2 embeddings, R3 hybrid | about 1,500 tokens | about 95,000 each |
| R4 whole corpus | about 59,000 tokens | about 3.7 million |

R4 is about 39 times the size of a retrieval variant, on every question. It also needs a model that accepts that much input. The default token cap stops it, so running it takes a deliberate `--max-tokens`.

### Results on dev (phase 4): R0 to R3

Run on 2026-12-22 with `deepseek-v4.1-flash-1017`, k = 5, three runs of the 21 dev questions per variant (17 with an answer, 4 without). 252 calls, 358,528 tokens, 0.06 in the currency of the configured prices. Nothing was run on a held-out question.

| Variant | Correct | Correct per run | Cites gold | Wrongly declined | Declined, no answer | Invented ids | Input tokens | Output tokens | Seconds | Cost of the run |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| R0 no documents | 0% | 0/17, 0/17, 0/17 | 0% | 98% | 100% | 0 | 113 | 106 | 2.2 | 0.0051 |
| R1 BM25 | 94% | 16/17, 16/17, 16/17 | 94% | 6% | 100% | 0 | 1626 | 206 | 3.1 | 0.0193 |
| R2 embeddings | 90% | 16/17, 15/17, 15/17 | 90% | 10% | 100% | 0 | 1649 | 203 | 3.0 | 0.0189 |
| R3 hybrid | 100% | 17/17, 17/17, 17/17 | 100% | 0% | 100% | 0 | 1613 | 171 | 2.6 | 0.0168 |

Tokens and seconds are per call. The table is printed by `python -m doceval.rescore` from the saved records.

**What the answers show**, read one by one and not only counted:

- **Every wrong answer is a retrieval miss, and every one of them is a refusal.** R1 fails the paraphrase question (dev-12) in all three runs: BM25 does not bring the chunk, and the model says the excerpts do not cover it. R2 fails dev-16 in all three runs and dev-17 in two: the embedding search does not bring the analysis chunk. In none of these did the model make an answer up.
- **Hybrid search fixes both kinds of miss**, which is what the retrieval table of phase 3 predicted (recall@5 of 1.00 for R3 against 0.94 for R1).
- **Without documents the model knows none of this.** R0 declines 62 of 63 times, which is the honest answer there, so "wrongly declined" means little for that row. The one exception is a guess at dev-12 that is plausible and wrong.
- **The four questions with no answer were declined every time by every variant**, including the two that have related material nearby.
- **No excerpt id was invented** in 252 calls.

**The first scoring was wrong in 10 of 252 answers, and reading the answers is what found it.** The model followed the rules and still varied the form: it wrote `NOT IN DOCUMENTS` without the article (7 times), put `Sources:` at the end of a sentence instead of on its own line (once), and added `lines 1-31` after a real id, which was counted as invented ids (twice). `answer/respond.py` now reads all three, with tests taken from these replies, and the saved runs were scored again without calling the model. Two of the ten changed a headline number: R3 went from 98% to 100% citing gold, R2 from 8% to 10% wrongly declined. The numbers above are after the fix.

**Limits of this table.**

- Seventeen questions with an answer. One question is six points; the difference between R1 and R3 is one question, the same one in every run.
- These are the dev questions: their gold was completed by reading what these same search methods returned, and the prompt and the reader were written with them in view. 100% here is an upper bound, not an estimate. The held-out run of phase 6 is the estimate.
- One model, one prompt, k = 5. Nothing was tuned, so nothing is known yet about a smaller k or a weaker model.
- "Correct" means the required facts appear in the text and the model did not decline. I read all the R3 answers of one run against the documents and found no answer that had the words and was still wrong, but that is one run of one variant.

### Results on dev (phase 4): R4, the whole corpus

One run of the 21 dev questions, same model, same day. One run and not three because of its size: 1,355,945 tokens for 21 calls.

| Variant | Correct | Correct per run | Cites gold | Wrongly declined | Declined, no answer | Invented ids | Input tokens | Output tokens | Seconds | Cost of the run |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| R4 whole corpus | 100% | 17/17 | 100% | 0% | 100% | 0 | 64353 | 215 | 3.9 | 0.0643 |

- **It answers as well as hybrid search on these questions**, and it has no retrieval step that can miss. It also declined all four questions with no answer, with the whole corpus in front of it.
- **It reads 40 times as much to do so**: 64,353 input tokens per question against 1,613 for R3. The dry run estimated 59,000; the real count is 9% higher.
- **The cost of this run is not the cost of R4.** The corpus is the same prefix in every call, and the provider billed most calls at its cached-input price: a call cost either about 0.0097 or about 0.0003. Without the cache the run would be about 0.20, twelve times one R3 run of 21 calls (0.0168 for 63). The cache only helps while the same corpus is asked many questions in a short time, and a corpus that outgrows the model's input limit cannot be sent at all.
- So on this corpus and this model, the reason to retrieve is cost and growth, not accuracy. That is a finding about a 236,000-character corpus, not about retrieval in general.
- One run, so nothing is known about its variation between runs.

## 7. Evaluation

Two things are measured separately, because a wrong answer can come from either.

**The question set** (`doceval/doc_questions.yml`), about 40 questions written by hand, each with the chunks that answer it and the facts a correct answer must contain. Gold is a list of groups: one group per thing the answer needs, listing every chunk verified to state it; a two-source question has two groups:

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

### As built (phase 3): the question set

`doceval/doc_questions.yml` holds 42 questions, 21 in each split, seven per category:

| Category | dev | held-out |
| --- | --- | --- |
| Lookup | 4 | 3 |
| Why | 3 | 4 |
| How | 3 | 4 |
| Paraphrase | 4 | 3 |
| Two sources | 3 | 4 |
| Not in the documents | 4 | 3 |

- Every question with an answer has its gold groups and its facts (accepted spellings, compared in lower case). The loader refuses a question that breaks a rule, and a test keeps the two splits within one question of each other in every category.
- **How gold was verified.** Dev: by reading, then by reading every top-five chunk of every method that was not yet gold (`--pool`) and adding the ones that state the answer. Held-out: by reading, and by plain regular-expression search over all chunks for the answer's key terms. The search methods have never been run on a held-out question, so nothing about them could leak into choices made on dev. The cost: held-out gold may miss a chunk a method would have surfaced, which would understate every method alike. After the single held-out run in phase 6, its misses are read the same way and reported, without changing any method.
- **The questions with no answer** were chosen near real topics (a member tier exists, its discount percentage is not stated; purchase orders exist, who approves them is not). Each was checked by regular-expression search; the dev ones also by reading what the methods return for them.
- A test fails if any tracked text file other than the question file quotes a held-out question.
- The evaluation command checks that the gold ids of both splits exist in the index, by id only; it searches dev questions only.

**Limits, stated now and again with the results.** The questions were written by the same person who built the methods, after reading the documents, so they lean towards what the documents say plainly. 17 dev questions have gold chunks (the other four have no answer): one question is 6 points. The paraphrases are the author's idea of other words, not real users' words.

**The dev table on the full dev split** (17 questions with gold; warehouse commit `c2ac17d`, chunker 1):

| Method | recall@1 | recall@3 | recall@5 | MRR@10 | all sources@5 |
| --- | --- | --- | --- | --- | --- |
| R1 bm25 | 0.65 | 0.94 | 0.94 | 0.78 | 1.00 (3 q) |
| R2 dense | 0.53 | 0.94 | 1.00 | 0.72 | 0.00 (3 q) |
| R3 hybrid | 0.76 | 0.94 | 1.00 | 0.87 | 0.67 (3 q) |
| R2 dense, query prefix | 0.65 | 0.88 | 1.00 | 0.79 | 0.33 (3 q) |
| R3 hybrid, query prefix | 0.76 | 0.94 | 1.00 | 0.87 | 1.00 (3 q) |

- The hybrid still puts a right chunk first most often (13 of 17, against 11 for BM25 and 9 for the embeddings without the prefix), and every method has a right chunk in the top five for all or all but one question. On this corpus the top five is nearly saturated; the differences are in the first rank and in two-source questions.
- BM25 is a strong baseline here: the documents and the questions share exact names (`fct_stock_daily`, `valid_to`), which is what it is good at. The embeddings alone never found both sources of a two-source question in the top five without the prefix.
- **The query prefix is now the default.** With it the hybrid is the same on every single-source measure and finds both sources for all three two-source questions instead of two. That is one question, so the decision rests on the model authors' advice not being contradicted. It applies to questions only, so changing it needs no rebuilt index.

### Held-out results (phase 6)

Run once on 2026-12-22 at commit `1640ee6`, with `deepseek-v4.1-flash-1017`, the prompt, the reader and k = 5 exactly as they stood after the dev runs. The 21 held-out questions: 18 with an answer, 3 without. Each run is one entry in `doceval/heldout_ledger.json` ([ADR 0005](../adr/0005-the-held-out-split-is-run-once-and-recorded.md)). Nothing was changed and run again; scoring the saved answers again with the current rules changes none of them.

**Retrieval** (18 questions with gold chunks), with the dev numbers next to them:

| Method | recall@1 | recall@3 | recall@5 | MRR@10 | all sources@5 | recall@5 on dev |
| --- | --- | --- | --- | --- | --- | --- |
| R1 bm25 | 0.50 | 0.78 | 0.83 | 0.65 | 0.50 (4 q) | 0.94 |
| R2 dense | 0.50 | 0.78 | 0.89 | 0.65 | 0.75 (4 q) | 1.00 |
| R3 hybrid | 0.72 | 0.89 | 0.89 | 0.81 | 0.75 (4 q) | 1.00 |
| R2 dense, query prefix | 0.61 | 0.83 | 0.83 | 0.72 | 0.75 (4 q) | 1.00 |
| R3 hybrid, query prefix (what the answers use) | 0.67 | 0.89 | 0.89 | 0.78 | 0.75 (4 q) | 1.00 |

**Answers**, three runs each (R4 one run), with the dev numbers next to them:

| Variant | Correct | Per run | Cites gold | Wrongly declined | Declined, no answer | Invented ids | Input tokens per call | Correct on dev |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| R0 no documents | 0% | 0, 0, 0 of 18 | 0% | 98% | 100% | 0 | 88 | 0% |
| R1 BM25 | 83% | 15, 15, 15 | 83% | 17% | 89% | 0 | 1,602 | 94% |
| R2 embeddings | 83% | 15, 15, 15 | 83% | 13% | 89% | 0 | 1,593 | 90% |
| R3 hybrid | 83% | 15, 15, 15 | 89% | 9% | 100% | 0 | 1,511 | 100% |
| R4 whole corpus | 100% | 18 of 18 | 100% | 0% | 100% | 1 | 64,328 | 100% |

The five answer runs took 1.67 million tokens and cost 0.046 at the configured prices, most of it cached input.

**What the held-out run shows.**

- **The dev numbers were optimistic, as §6 said they would be.** Hybrid search went from 100% to 83%, and from recall@5 of 1.00 to 0.89. Two of 18 questions is the whole difference in retrieval; on a set this small that is the size of the effect and of the noise at once.
- **Hybrid search did not beat BM25 or embeddings on answers**: all three are 15 of 18 in every run. BM25 fails one question the other two answer and answers one they fail; embeddings and hybrid fail the same three. Hybrid's advantage on dev (one question) did not carry over. Its better ranking (recall@1 of 0.67 to 0.72 against 0.50) is real and did not matter with five excerpts.
- **Every wrong answer of R1 to R3 is a retrieval miss, again.** The three questions R3 loses in all three runs: the gold chunk is at rank 8 to 10, behind the five that are sent; the gold chunk is found by no method at all (a paraphrase with no word in common and an embedding that does not bring it either); and one of two needed sources is missing. In the first two the model said the excerpts do not cover it. In the third it answered the half it had and said the other half was not given. It never made an answer up.
- **The whole corpus in the prompt answered all 18**, the three above included. On this corpus retrieval is not only no more accurate than sending everything, as on dev: on held-out questions it is less accurate. What it buys is 40 times less input.
- **Refusing when there is no answer held, with two exceptions in 30 calls.** One (R2, one run of three) is a real miss: the model answered from nearby material instead of declining. The other (R1, one run) is the scoring rule, not the model: it declined, but put the fixed line after an opening sentence and not first, and the reader looks at the first line only. Read by a person, R1 declined 9 of 9. The rule was not changed after the fact; both readings are given here.
- **One invented id in R4** is the model correcting itself inside the sources line ("…? no — …"). The corrected id is real.

**Limits.**

- 18 questions with an answer, one model, one day. One question is 5.6 points.
- The questions were written by the same author who built the search and after reading the documents, so they are closer to the documents' wording than a stranger's questions would be. The one paraphrase no method finds suggests real users would see more misses, not fewer.
- "Correct" is a text match on required facts, read by a person only for the answers scored wrong and a sample of those scored right on dev.
- Output tokens per call are about a third of the dev runs of the same morning (about 70 against about 200) with the same prompt and model name. The answers read the same; the cause is not known and was not investigated.

## 8. The experiment that connects to project 1

Project 1's best variant put the documentation of all 12 tables in the prompt. One more variant asks whether retrieval can replace that:

- **Variant H**: the agent gets table and column names only, plus a `search_docs` tool over the dbt descriptions and the domain notes.
- Compared with D (everything in the prompt) and F (no documentation) on accuracy, tool calls and tokens.
- **Run on the dev splits only**; a test fails if a held-out question of the agent's sets is loaded here. Both held-out splits of project 1 are used up; running a new variant on them would be tuning on the test set. The result is reported as a dev-only number.

Expected, and to be reported either way: H lands between F and D and saves few tokens, because the schema is small. The value of the experiment is the measured answer to "at what size would this change", not a win.

### As built (phase 6, before any model run)

- `doceval/agent_h.py`: `DocsToolBox` is a subclass of the agent's `ToolBox` that adds one tool, `search_docs` (hybrid search, 3 excerpts by default, 5 at most). Everything else, the guard included, is inherited. The prompt is the agent's own for names and types only, plus a paragraph that says the documentation is not in the prompt and when to search.
- **H is F plus retrieval.** The card is stripped as in the agent's variant F and the hand-written domain notes are left out.
- **A difference from the plan above: the search covers the warehouse's documents only.** The plan said "the dbt descriptions and the domain notes". The domain notes are a text in the agent repository, not a document of the warehouse, and the index holds the warehouse only (§3). So H tests whether the warehouse's own documents can stand in for the notes. One note has no counterpart there: that "today" is the last day with data. A question that depends on it is expected to fail in H as it does in F.
- `python -m doceval.agent_eval --variant H|D|F`: the agent's hard set by default, dev split only, three runs, token and cost caps, traces and a report in `runs/`. D and F go through the agent's own `evals.run.run_eval`, so they are the variants project 1 measured. Every path into a run passes `only_dev`, which refuses a question of another split; a held-out id selects nothing.
- Held-out commands for this repository's own questions: `--split test --held-out` on `doceval.retrieval_eval` and `doceval.answer_eval`, once per name, whole, recorded in `doceval/heldout_ledger.json` ([ADR 0005](../adr/0005-the-held-out-split-is-run-once-and-recorded.md)).

**Sizes, from the dry run and from project 1's saved dev runs** (hard set, 14 dev questions, same model):

| Variant | System prompt | Tools | Earlier dev result | Tokens per question | Tool calls |
| --- | --- | --- | --- | --- | --- |
| D, everything in the prompt | about 3,000 tokens | 3 | 42 of 42 | about 17,700 | 3.6 |
| F, names and types | about 1,100 tokens | 4 | 36 of 42 | about 17,300 | 6.1 |
| H, names and types plus search | about 1,300 tokens | 5 | not run | – | – |

The prompt D carries is 1,700 tokens larger than H's, out of about 17,500 a question costs, because every turn sends the whole conversation again. So H cannot save much; what it can show is whether search recovers the six answers F loses. Each search adds up to about 1,400 tokens to every later turn of that question, so H may well cost more than D.

**A check without a model**: five rules the agent needs were searched for in the real index. Four bring the dbt description or the model that states the rule into the top three (voided sales, the -1 date key, the stock snapshot, the central warehouse). The fifth, which month "last month" is, brings nothing useful, as expected.

### Results on dev (phase 6): variant H

Run on 2026-12-22 with `deepseek-v4.1-flash-1017`: the 14 dev questions of the agent's hard set, three runs, hybrid search. 42 questions, 1.31 million tokens, 0.065. D and F are project 1's saved dev runs of 2026-12-21 with the same model and the same questions; they were not run again.

| Variant | Correct | Per run | Tool calls per question | … of which searches | Tokens per question |
| --- | --- | --- | --- | --- | --- |
| D, everything in the prompt | 42 of 42 | 14, 14, 14 | 3.6 | – | about 17,700 |
| F, names and types | 36 of 42 | 12, 13, 11 | 6.1 | – | about 17,300 |
| **H, names and types plus search** | **32 of 42** | 9, 12, 11 | 6.8 | 2.9 | about 31,200 |

**H is worse than F and costs almost twice as much.** The expectation in this section was that H would land between F and D. It did not: giving the agent a search tool lost four answers against giving it nothing. The differences of one or two answers between runs are within run-to-run variation, as project 1 found; what stands is that H is not better than F and is far from D.

**What search did help.** One question about a history table went from 1 of 3 in F to 3 of 3 in H, and one about the stock snapshot from 0 of 3 to 1 of 3. In both the agent searched for the table and read its dbt description.

**The ten wrong answers, read one by one in the traces:**

| How it went wrong | Answers | What happened |
| --- | --- | --- |
| Searches used up the tool calls | 3 | The agent has 8 tool calls a question and searches count. It searched three or four times, some for a convention that is written nowhere ("what is this month"), and reached the cap before its final query |
| A retrieved document supplied a rule the question did not ask for | 3 | The same question in all three runs. Search returned the warehouse's own supplier-performance analysis, which leaves out the opening-stock orders of December 2024. The agent adopted that exclusion and said so in its assumptions. The gold query does not exclude them |
| Right number, answer query not in the asked form | 2 | The agent stated the right percentage in its text, but its final query returned the two monthly totals, or seven columns, where the gold is one number |
| The rule is not in the documents | 1 | "Last month" taken as December and not November. That rule is one of the agent's hand-written notes; the warehouse's documents do not state it, as expected |
| A reasoning mistake unrelated to search | 1 | Two complete weeks counted where there are three |

**What this says, and what it does not.**

- **The documents were found; that was not the problem.** No failure came from a search that returned nothing relevant about a table. Retrieval quality, as measured in phase 3, is not what limits H.
- **Search competes with the work for a fixed budget.** Three failures are the tool-call cap, which was set in project 1 for an agent that had no search tool. H was run with the same cap on purpose, so that only one thing differs from F. A higher cap would likely recover some of these, at a higher cost still; that was not tried.
- **Retrieved text is not neutral.** The three answers lost to the analysis document are the most instructive result here: the excerpt was relevant, correct, and about a different question. In D the documentation in the prompt is the table and column descriptions, written to be general. A search over everything also returns documents that record one analyst's choices.
- **On a schema this small, putting the documentation in the prompt wins on every measure**: D is more accurate, uses about half the tokens and half the tool calls. This is the measured answer to "at what size would this change": not at 12 tables and about 3,000 tokens of documentation.
- Limits: 14 questions, one model, one prompt for the search tool, written once and not tuned. D and F were measured a day earlier. A better instruction for when to search, or search restricted to the dbt descriptions, might change the picture; neither was tried, and trying them on these same questions would be tuning on them.

Not done: nothing was run on a held-out question.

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

### As built (phase 5)

- `docs_mcp/server.py` builds the server with the official Python SDK, `mcp` 2.4.0. Its API was read from the installed package: version 2 renamed `FastMCP` to `MCPServer` and has one `Client` class that connects in process, over stdio or over HTTP.
- `python -m docs_mcp` serves it over stdio. stdout carries the protocol only; the one-line summary and every error go to stderr. `--check` prints the summary and exits.
- The five tools are as in the table above. All are marked read-only. Each returns one JSON text block; a failure comes back with `is_error` set and a message the client can read.
- **The SQL tools are optional at start.** Without a warehouse file (`--warehouse`, else `PHARMACY_DUCKDB_PATH`, else `../pharmacy-warehouse/data/pharmacy.duckdb`) the server says so on stderr and offers the two document tools only, so a client never sees a tool it cannot call.
- **Limits**: `k` is clamped to 1 to 10; a query over 500 characters, an id over 300, a table name over 100 and a statement over 10,000 are refused before anything runs. The row limit and timeout of `run_sql` are the agent's.
- `read_chunk` looks the id up in the list of chunks read from the index. No path is built or opened from it; `../../.env`, an absolute path and a real file name all get the same "no excerpt has that id".
- One request runs at a time (a lock), because the index and the warehouse are each one DuckDB connection.
- The embedding model is loaded at start, not at the first call. Connecting took about 5 seconds on the laptop; a search after that 0.07 seconds.

**Tests** (23, in `tests/test_mcp.py`): the in-process client lists and calls every tool; limits; seven ids that are paths; a document that says to ignore instructions and drop a table is returned as text and the table is still there; six statements the agent's guard must refuse (a write, the `raw` schema, two statements, reading a file, attaching a file, an insert); and one test that starts the server as a real process and calls all five tools over stdio.

**Called by hand over stdio on the real index and warehouse** (hybrid search, 266 chunks, protocol version 2026-07-28), with the SDK's client in a separate process:

| Call | Came back |
| --- | --- |
| `search_docs`, the dev paraphrase question, k = 3 | 3 excerpts in 0.07 s; the gold chunk `fct_sales_line.sql~1` at rank 2 |
| `read_chunk` on the first id | the chunk, with the excerpt before and after it in the same file |
| `list_tables` | the 12 marts tables with kind and summary |
| `describe_table`, `dim_member` | columns, descriptions and sampled values |
| `run_sql`, a count of branches | one row, 9 |
| `run_sql` on `raw.sale` | error: only the marts schema may be queried |
| `read_chunk` with a path to an `.env` file | error: no excerpt has that id |

**Called from a client written elsewhere: Claude Code** (CLI version 2.1.334 on the laptop; the session ran in the desktop app, whose bundled version may differ), on 2026-12-22. The server was registered through `.mcp.json` and approved by the owner; the session called the tools as its own MCP tools, not through a script.

| Call | Came back |
| --- | --- |
| `search_docs`, "Below how many days of remaining shelf life is a batch flagged as short-dated?", k = 3 | 3 excerpts by hybrid search, all three naming the 210-day limit: `_dimensions.yml#dim_batch` (lines 128-146), `dim_batch.sql` (1-32), `analysis/README.md#2-expiry-losses-per-supplier` (35-39) |
| `read_chunk` on the first id | the chunk; previous `…#dim_supplier`, next `…#dim_date` |
| `list_tables` | 12 tables |
| `describe_table`, `dim_member` | its columns, among them `member_key`, `member_tier`, `valid_from`, `is_current` |
| `run_sql`, a count of branches | 9 |
| `run_sql` on `raw.sale` | error: only the marts schema may be queried |
| `read_chunk` with a path to an `.env` file | error: no excerpt has that id |

All seven came back as expected. One thing the SDK's client did not show: at the start of the session the server was still connecting (it loads the embedding model first, about 5 seconds), and the session's first look for the tools found none; the second found all five. A client that looks once and gives up would miss them.

What this does not show: one client, one machine, Windows. No other client (Claude Desktop, an editor) was tried.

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
| 2 | BM25, embeddings, fusion, retrieval metrics | the dev retrieval table for R1 to R3 exists. **Done**, on 14 seed questions (§5, as built) |
| 3 | Question set with gold chunks, dev and held-out | every question has verified gold chunks; unanswerable ones were checked by search. **Done**: 42 questions (§7, as built) |
| 4 | Answering, answer metrics, variants R0 to R4 on dev | the dev table exists with tokens and cost. **Done** (§6, results on dev) |
| 5 | MCP server and its tests; one real client | every tool was called from a real client. **Done**: called from Claude Code (§9, as built) |
| 6 | Variant H (§8); held-out run; write-up | README section with results, failures and limits. **Done**: variant H on dev (§8, results), the held-out run (§7, held-out results), the write-up in the README |
| 7 | A page or section on warehouse.vvizh.com | separate spec in that repo (`docs/specs/retrieval-page.md`). Built here: `export/retrieval.json` and the commands that write it (ADR 0006) |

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
