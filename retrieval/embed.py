"""Turning text into vectors (spec §5, method R2; ADR 0004).

Everything else depends on the small `Embedder` interface, never on the library, so tests run with a
fake and the model can be changed in one place. Vectors from different models cannot be compared:
the index records which model made its vectors, and search refuses any other.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

DEFAULT_MODEL = "BAAI/bge-small-en-v1.5"
DEFAULT_CACHE = Path("models")

# The instruction the authors of the bge models give for short questions searched against longer
# passages. It goes in front of the question only, never the chunks, so one index serves both ways.
# It is the default: on the dev questions it never made the merged search worse and found one more
# two-source pair (spec §7, as built). That is the authors' advice not contradicted, not a proof.
BGE_QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


class Embedder(Protocol):
    name: str
    dim: int

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


class FastEmbedEmbedder:
    """A local ONNX model through `fastembed`. The first use downloads it into `cache_dir`."""

    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        query_prefix: str = BGE_QUERY_PREFIX,
        cache_dir: str | Path | None = None,
    ) -> None:
        # Imported here: only code that really embeds pays for loading ONNX Runtime.
        from fastembed import TextEmbedding

        cache = cache_dir or os.environ.get("FASTEMBED_CACHE_PATH") or DEFAULT_CACHE
        self.name = model
        self.query_prefix = query_prefix
        self._model = TextEmbedding(model_name=model, cache_dir=str(cache))
        self.dim = len(self.embed_query("dimension probe"))

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return [vector.tolist() for vector in self._model.embed(list(texts))]

    def embed_query(self, text: str) -> list[float]:
        return next(iter(self._model.embed([self.query_prefix + text]))).tolist()


def library_version() -> str:
    from importlib.metadata import version

    return f"fastembed {version('fastembed')}"
