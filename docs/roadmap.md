# Roadmap

Technical detail: [specs/docs-retrieval-mcp.md](specs/docs-retrieval-mcp.md).

| Phase | Scope | Status |
| --- | --- | --- |
| 0 | Spec reviewed, open decisions settled, ADRs written | In progress: every open decision that blocks phase 1 is settled; the spec is still a draft the owner has not reviewed. Settled: the separate repository (ADR 0001), English only (ADR 0002) and a pinned dependency on the agent repository (ADR 0003; that repository's packaging change is merged, and installing it from git at commit `2d0e4d6` was checked), and embeddings from a small local model (ADR 0004). Open: which MCP client is the real one (phase 5), the budget cap (phase 4) |
| 1 | Corpus pin, chunker, index script, tests | Done: at warehouse commit `c2ac17d` the index holds 266 chunks from 86 files; 32 tests. The repository is public since 2026-12-22 and CI passes, including the index build from the pinned commit, which gives the same numbers on the runner |
| 2 | BM25, embeddings, fusion, retrieval metrics | Done: the three methods, the metrics and `python -m doceval.retrieval_eval`; the dev table exists on 14 seed questions (spec §5), which is enough to see the methods run and too few to rank them. 50 tests. The query prefix is left to the full dev set |
| 3 | Question set with gold chunks, dev and held-out | Done: 42 questions, 21 per split, seven per category, each with gold groups and facts; held-out gold verified without running the search methods on it. The dev table on the full dev split is in spec §7; the query prefix is the default. 51 tests |
| 4 | Answering, answer metrics, variants R0 to R4 on dev | Done. Correct on the 17 dev questions with an answer: R0 0%, R1 94%, R2 90%, R3 100% (three runs each), R4 100% (one run, 40 times the input of R3). Every miss is a retrieval miss answered with a refusal; no id was invented. Dev numbers on a small set, an upper bound (spec §6) |
| 5 | MCP server and its tests; one real client | Done. Five read-only tools over stdio on `mcp` 2.4.0, 94 tests; every tool was called from Claude Code through `.mcp.json`, with the two expected refusals (spec §9). Tried with one client only |
| 6 | Variant H; held-out run; write-up | In progress: variant H was run on the agent's 14 hard dev questions, three runs: 32 of 42, against 36 for F and 42 for D in project 1, at almost twice the tokens. The ten failures were read one by one (spec §8). Not done: the single held-out run of this repository's questions, which waits on the owner, and the write-up |
| 7 | A page or section on warehouse.vvizh.com | Not started; separate spec in that repository |
