# 0003. Depend on the agent repository at a pinned commit

- Status: Accepted
- Date: 2026-12-22

## Context

This project needs code that already exists in pharmacy-sql-agent: the provider-neutral model client, the SQL tools with the guard in front of them, and the development questions for the experiment in the spec (§8). This repository is separate from that one (ADR 0001), and that repository was not installable.

## Decision

pharmacy-sql-agent becomes installable from git (its ADR 0007), and this project depends on it at one pinned commit. The pin is written in `pyproject.toml` and recorded with every reported result.

Nothing from that repository is copied here.

## Options considered

- Copy the model client (one small file) and leave the rest: no change in the agent repository, but the MCP server would offer search only, the experiment in §8 could not run, and two copies of the client would drift.
- Import by path from the sibling folder: works on one laptop, not in CI.
- Copy the guard as well: rejected outright. A guard that exists twice is a guard that gets fixed once.

## Consequences

- One guard, one set of adversarial tests, in one place.
- A result here names the agent it was measured with, by commit.
- Changes in the agent arrive only when the pin is moved, and moving it can break this project; the tests here are what finds out.
- The agent's scripted test model is not in its package. This project writes its own against the `LLMClient` interface.
- The agent's package ships its question files, including the held-out split. Only the development split may be loaded here, and a test enforces it.
- Until the agent repository's change is merged, this decision cannot be acted on.
