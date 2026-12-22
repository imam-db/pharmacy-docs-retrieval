# Document map

| Document | Contents |
| --- | --- |
| [../CHANGELOG.md](../CHANGELOG.md) | **What** changed, per change or PR; newest first |
| [adr/](adr/README.md) | **Why** big decisions were made |
| [specs/](specs/) | Technical detail of features, written before implementation: [retrieval and an MCP server](specs/docs-retrieval-mcp.md) (draft) |
| [roadmap.md](roadmap.md) | Plan by phase and its status |

## Workflow

1. Medium or larger features: write or update the spec in `docs/specs/` first.
2. Decisions that are hard to undo later: write a new ADR (do not edit an accepted ADR).
3. Work on a branch, update `CHANGELOG.md` in the same commit, update the status in `roadmap.md`.
