# 0002. Code, docs and commit messages in English

- Status: Accepted
- Date: 2026-12-22

## Context

This repository is meant to be public, next to pharmacy-warehouse and pharmacy-sql-agent, which are English only. The documents it indexes are in English; the warehouse's data values are Indonesian.

## Decision

Everything written in this repository is in English: code, comments, prompts, docs, ADRs, the changelog and commit messages. Evaluation questions are in English. Data values stay Indonesian, as they are in the warehouse.

## Options considered

- Indonesian docs: easier for the owner, but inconsistent with the two repositories this one reads and harder for most readers.
- Questions in Indonesian over English documents: an interesting test of cross-language retrieval, but a second variable in the evaluation. Possible later as its own variant.

## Consequences

- Retrieval is measured on English questions over English documents only; nothing is claimed about other languages.
