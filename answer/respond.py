"""One model call per question, and the reading of its reply (spec §6).

What the model claims is checked here, in code: an id it cites counts only if that excerpt was
really sent, and "it is not in the documents" is recognised by the agreed first line, not by tone.
"""

from __future__ import annotations

import re
import time
from collections.abc import Sequence
from dataclasses import dataclass, field

from agent.llm import LLMClient
from agent.usage import Usage

from answer.prompt import ABSTAIN, SOURCES, build_messages
from retrieval.chunker import Chunk

_SOURCES_LINE = re.compile(rf"^\s*[*_`]*{re.escape(SOURCES[:-1])}\s*[*_`]*\s*:(.*)$", re.IGNORECASE)
_WRAPPING = "`'\"[]()<>*., "


@dataclass(frozen=True)
class Answer:
    text: str  # the reply without its sources line; what the facts are looked for in
    raw: str  # the reply as the model gave it
    cited: tuple[str, ...]  # ids on the sources line that were sent
    invented: tuple[str, ...]  # ids on the sources line that were not sent
    abstained: bool  # the model said the answer is not in the documents
    has_sources_line: bool
    usage: Usage = field(default_factory=Usage)
    seconds: float = 0.0

    @property
    def grounded(self) -> bool:
        """An answer is grounded when it names at least one excerpt it was really given."""
        return bool(self.cited)


def parse_reply(content: str | None, sent_ids: Sequence[str]) -> Answer:
    raw = (content or "").strip()
    lines = raw.splitlines()
    cited_text: str | None = None
    body = lines
    for position in range(len(lines) - 1, -1, -1):  # the last sources line wins
        found = _SOURCES_LINE.match(lines[position])
        if found:
            cited_text = found.group(1)
            body = lines[:position] + lines[position + 1 :]
            break

    sent = set(sent_ids)
    cited: list[str] = []
    invented: list[str] = []
    for piece in re.split(r"[,;\s]+", cited_text or ""):
        item = piece.strip(_WRAPPING)
        if not item or item.lower() == "none":
            continue
        target = cited if item in sent else invented
        if item not in target:
            target.append(item)

    text = "\n".join(body).strip()
    first = next((line for line in body if line.strip()), "")
    abstained = ABSTAIN.lower() in first.lower()
    return Answer(text, raw, tuple(cited), tuple(invented), abstained, cited_text is not None)


def answer_question(client: LLMClient, question: str, chunks: Sequence[Chunk] | None) -> Answer:
    """Ask once. `chunks=None` sends no documents at all (variant R0)."""
    started = time.perf_counter()
    reply = client.complete(build_messages(question, chunks), [])
    seconds = time.perf_counter() - started
    parsed = parse_reply(reply.content, [c.id for c in chunks or ()])
    return Answer(
        parsed.text,
        parsed.raw,
        parsed.cited,
        parsed.invented,
        parsed.abstained,
        parsed.has_sources_line,
        reply.usage,
        seconds,
    )
