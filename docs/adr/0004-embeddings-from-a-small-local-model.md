# 0004. Embeddings from a small local model

- Status: Accepted
- Date: 2026-12-22

## Context

Retrieval by meaning needs every chunk and every question turned into a vector by the same model. That model can run on the machine or behind a provider's API. The corpus is a few hundred chunks, about 60,000 tokens, so the price of an API is close to nothing either way; the difference is elsewhere.

The model provider used for answers in project 1 was not confirmed to offer embeddings, so the API route would likely mean a second account and key.

## Decision

Embeddings come from a small model run locally through the `fastembed` library (ONNX Runtime, no PyTorch). The first model is `BAAI/bge-small-en-v1.5`, 384 dimensions.

The model name is configuration, and it is stored in the index and recorded with every result: vectors from different models cannot be compared, so a change of model means a rebuilt index.

Code that needs vectors depends on a small `Embedder` interface, not on the library. Tests use a deterministic fake.

## What was checked before deciding (2026-12-22, Windows 11, Python 3.12, CPU only)

- `fastembed` 0.10.0 installs from wheels, with `onnxruntime` 1.32.0; the environment with DuckDB is about 185 MB.
- The model downloads once (about 65 MB) and loads; 300 short texts embed in under 3 seconds.
- Vectors are 384 `float32` values, already normalised to length 1.
- A paraphrased question ranked its matching sentence first of three (cosine 0.67 against 0.53 and 0.50). The scores sit close together, so the ranking is what is used, never a fixed threshold.
- DuckDB 2.0.1 stores them as `FLOAT[384]` and ranks them with `array_cosine_similarity`, with the same scores as NumPy.

Not checked: quality on the real corpus (that is what the evaluation is for), the query prefix this model family recommends, and behaviour on the CI runner.

## Options considered

- An embeddings API (OpenAI-compatible `/embeddings`, or another provider): the smallest dependency and nothing to download, but a key in CI or skipped tests there, a second provider to depend on, and results that a reader cannot reproduce without an account.
- `sentence-transformers`: the best-known library, but it brings PyTorch, far larger than this project needs.
- Ollama: convenient on a laptop, a separate program to install, and awkward in CI.
- A larger or multilingual model: not needed for English questions over English documents (ADR 0002); possible later as a variant.

## Consequences

- No key and no cost for building the index or measuring retrieval, so both can run in CI and anyone who clones the repository can repeat them.
- A first run needs the network once, to download the model. CI caches it; the unit tests never need it.
- The model is downloaded from its publisher at run time. Its name and revision are pinned so the index is reproducible.
- On Windows the download cache warns that it cannot create symlinks; it falls back to copies and works.
- Answering still calls a model provider and still costs money (the spec's §6 and §7).
