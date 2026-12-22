# 0006. The export for the site is built from local runs and committed as the record

- Status: Accepted
- Date: 2026-12-22

## Context

The site (warehouse.vvizh.com) shows results from a vendored copy of one JSON file that this repository exports, as it does for the agent of project 1. There, the evaluation reports are committed, so the export can be rebuilt anywhere and a test fails when the committed file is stale.

Here the runs are in `runs/`, which is git-ignored, and one kind of run must never be committed: the record of a held-out run holds the questions it asked ([ADR 0005](0005-the-held-out-split-is-run-once-and-recorded.md)). The retrieval command also prints its table and saves nothing, and the held-out split cannot be run again to save it.

## Decision

- **`export/retrieval.json` is built on the machine that holds the runs** by `python -m doceval.export_site`, from the run files named in `export/sources.yml` with their SHA-256. A run whose hash differs is refused.
- **The committed export is the published record.** CI cannot rebuild it. CI checks what it can without the runs: the file's internal sums, that every held-out miss has a cause, that examples are development questions, and that no held-out question is quoted (`--check`, and the tests).
- **Saved answers are scored again with the current rules when the export is built**, as `doceval.rescore` does, so the export agrees with the published tables and not with the score of the day a run was saved.
- **The retrieval tables are copied by hand** from the command's printed output into `export/retrieval_results.yml`, with the rank of every question. The export recomputes recall and MRR from those ranks and refuses a table that disagrees with them.
- **What no run holds is written by hand in `export/notes.yml`**: labels, the examples chosen, the cause of each miss, the limits. Held-out questions appear there by id only.

## Options considered

- **Commit the runs with the held-out question text removed:** the export could then be rebuilt in CI. Rejected for now: a second, stripped copy of every run is one more thing that can drift from the original, and the stripping code would itself be the thing guarding the held-out text.
- **Commit the runs as they are:** rejected; it publishes the held-out questions.
- **Let the site read the runs:** rejected; the site repository would need files that are not public.
- **Run retrieval again on the held-out split to save its output:** the search is deterministic, so the numbers would be the same. Rejected: the ledger exists so that "it would be the same" is never the argument for a second run.

## Consequences

- Whoever does not have the runs cannot rebuild the export, and nobody can prove from the repository alone that it matches them. The hashes in `sources.yml` say which files it was built from; that is all. The page says so in its limits.
- A transcription error in the retrieval tables is caught only as far as the ranks catch it: "all sources found" is not recomputed.
- If the runs are lost, the export stays and cannot be extended.
