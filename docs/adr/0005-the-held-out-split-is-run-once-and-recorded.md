# 0005. The held-out split is run once, whole, and recorded in a ledger

- Status: Accepted
- Date: 2026-12-22

## Context

Half of the 42 questions are held out so that the final numbers are not the numbers the prompt, the answer reader and the gold chunks were shaped on. That only holds if the held-out questions are used once. Until now the rule lived in the documents and in the fact that the commands could only load the dev split.

Phase 6 needs a command that can load the held-out split. A command that can do it once can do it twice: after a disappointing number, after a fix, "just to check". Each rerun is small and each one moves the held-out set towards being a second dev set. The first dev run of phase 4 already showed how tempting a fix is: 10 of 252 answers were scored wrongly and were scored again.

## Decision

- The held-out split is reached only with `--split test --held-out`, on `doceval.retrieval_eval` and `doceval.answer_eval`.
- A held-out run first writes its name (`retrieval`, `answers R3`, …) with the date, model and settings to `doceval/heldout_ledger.json`, which is committed with the results. A run whose name is already there is refused.
- The name is claimed before the first question is asked. A run that fails half-way has used its turn; what happened is written up.
- The run is whole: `--ids`, `--limit` and `--dry-run` are refused on the held-out split, and so is `--pool`, which exists to add chunks to the gold.
- Scoring saved answers again (`doceval.rescore`) stays allowed on both splits: it asks no model and runs no search. If the reading of a reply is changed after the held-out run, both the first and the rescored number are reported.
- The agent's own held-out questions (project 1) are never run here at all; `doceval.agent_eval` loads dev questions only and refuses anything else.

## Options considered

- Keep the rule in the documents only: the rule that costs nothing to break is the one that gets broken, and nothing would show it afterwards.
- A flag without a ledger: stops accidents, not reruns.
- Delete the held-out code after the run: the result could then not be reproduced or checked by a reader.
- A ledger outside git: the record has to travel with the numbers it vouches for.

## Consequences

- The held-out numbers in the write-up can be checked against one ledger entry each.
- A mistake in the setup of the held-out run cannot be quietly repaired. The dev runs exist to find those mistakes first; the last dev run should use the exact commands of the held-out run.
- The ledger is a file. Deleting an entry or passing another `--ledger` defeats it, and git shows the first. It is a guard against drifting, not against intent.
- Tests pass their own ledger path, so they never touch the real one.
