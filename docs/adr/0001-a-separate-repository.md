# 0001. A separate repository, next to the warehouse and the agent

- Status: Accepted
- Date: 2026-12-22

## Context

Project 2 searches the documents of pharmacy-warehouse and exposes, through an MCP server, that search together with the SQL tools of pharmacy-sql-agent. It could live inside the agent repository or in its own.

The agent repository now also holds a deployed demo: every push to its `main` builds a container image and deploys a Worker.

## Decision

Project 2 lives in its own repository, `pharmacy-docs-retrieval`. The warehouse repository and the agent repository are inputs it reads; it never writes to them.

## Options considered

- Inside pharmacy-sql-agent, as new packages: the model client, the tools, the guard, the test fakes and the evaluation runner would be reused with no extra work, and the experiment that compares retrieval with the agent's variants would sit next to them. Not chosen by the owner: the repository would hold two projects under a name that describes one, and every change here would redeploy the demo unless its build were restricted.
- Inside pharmacy-warehouse: the documents are there, but that repository is about modelling, and it has no model client or evaluation code.

## Consequences

- One project per repository, each with its own history, CI and README, as with project 1 (its ADR 0001).
- Work here cannot redeploy or break the live demo.
- Code from the agent repository (the model client, the SQL tools and their guard, the scripted test model) is not simply importable: that repository is not an installable package today. How it is shared is the first open decision in the spec (§12) and gets its own ADR.
- The experiment that needs the agent and its dev questions (spec §8) depends on that same decision.
