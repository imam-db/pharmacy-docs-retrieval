"""Stand-ins for what the tests must not load: here, the embedding model."""

from __future__ import annotations

import math
import zlib
from collections.abc import Sequence

from retrieval.bm25 import tokenize


class WordHashEmbedder:
    """Deterministic vectors: every word adds one to a slot chosen by its checksum.

    Texts that share words get similar vectors, which is all the tests need. It knows nothing of
    meaning, so no test here says anything about how good the real model is.
    """

    def __init__(self, name: str = "fake-word-hash", dim: int = 64, query_prefix: str = "") -> None:
        self.name = name
        self.dim = dim
        self.query_prefix = query_prefix

    def _vector(self, text: str) -> list[float]:
        slots = [0.0] * self.dim
        for word in tokenize(text):
            slots[zlib.crc32(word.encode()) % self.dim] += 1.0
        length = math.sqrt(sum(v * v for v in slots)) or 1.0
        return [v / length for v in slots]

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._vector(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vector(self.query_prefix + text)


class ScriptedModel:
    """A model that replies what a function says, and remembers what it was asked.

    `reply` gets the messages and returns the text, or raises to play a failing provider.
    """

    model = "scripted"

    def __init__(self, reply, input_tokens: int = 100, output_tokens: int = 20) -> None:
        self._reply = reply
        self._usage = (input_tokens, output_tokens)
        self.calls: list[tuple[list, list]] = []

    def complete(self, messages, tools):
        from agent.llm import Reply
        from agent.usage import Usage

        self.calls.append((messages, tools))
        return Reply(content=self._reply(messages), usage=Usage(*self._usage))
