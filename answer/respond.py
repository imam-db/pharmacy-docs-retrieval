"""One model call per question, and the reading of its reply (spec §6).

What the model claims is checked here, in code: an id it cites counts only if that excerpt was
really sent, and "it is not in the documents" is recognised by the agreed first line, not by tone.

The reading is lenient about form and strict about substance. The first dev runs showed a model
that follows the rules and still writes "NOT IN DOCUMENTS" without the article, puts "Sources:" at
the end of a sentence instead of on its own line, and adds `lines 1-31` after an id. None of that
changes what it claimed, so none of it may change the score.
"""

from __future__ import annotations

import re
import time
from collections.abc import Sequence
from dataclasses import dataclass, field

from agent.llm import LLMClient
from agent.usage import Usage

from answer.prompt import build_messages
from retrieval.chunker import Chunk

# "Sources:" wherever it is; the last one in the reply is the citation list.
_SOURCES = re.compile(r"[*_`]*\bsources\b[*_`]*\s*:[*_`]*", re.IGNORECASE)
_ABSTAIN = re.compile(r"\bnot in (the )?documents?\b", re.IGNORECASE)
_WRAPPING = "`'\"[]()<>*., "
_FILE_ENDING = re.compile(r"\.(md|sql|ya?ml|toml|py|txt|json)([#~].*)?$", re.IGNORECASE)


def looks_like_an_id(item: str) -> bool:
    """A path or an anchor, as opposed to a word, a number or `lines=1-31` after a real id."""
    if item.lower().startswith("lines"):
        return False
    return "/" in item or "#" in item or bool(_FILE_ENDING.search(item))


@dataclass(frozen=True)
class Answer:
    text: str  # the reply without its citation list; what the facts are looked for in
    raw: str  # the reply as the model gave it
    cited: tuple[str, ...]  # cited ids that were sent
    invented: tuple[str, ...]  # cited things shaped like an id that were not sent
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
    marks = list(_SOURCES.finditer(raw))
    if marks:
        text, cited_text = raw[: marks[-1].start()].strip(), raw[marks[-1].end() :]
    else:
        text, cited_text = raw, ""

    sent = set(sent_ids)
    cited: list[str] = []
    invented: list[str] = []
    for piece in re.split(r"[,;\s]+", cited_text):
        item = piece.strip(_WRAPPING)
        if item in sent:
            if item not in cited:
                cited.append(item)
        elif item and looks_like_an_id(item) and item not in invented:
            invented.append(item)

    first = next((line for line in text.splitlines() if line.strip()), "")
    abstained = bool(_ABSTAIN.search(first))
    return Answer(text, raw, tuple(cited), tuple(invented), abstained, bool(marks))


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
