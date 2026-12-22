"""The questions asked of the documents, and the chunks that answer them (spec §7).

`load_questions` gives one split at a time. Code that builds prompts, examples, exports or pages
asks for "dev" only: the text of a held-out question never leaves this file's caller.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml

QUESTIONS_PATH = Path(__file__).resolve().parent / "doc_questions.yml"

SPLITS = ("dev", "test")
NOT_IN_DOCUMENTS = "not_in_documents"
CATEGORIES = ("lookup", "why", "how", "paraphrase", "two_sources", NOT_IN_DOCUMENTS)


class QuestionError(Exception):
    """The question file breaks one of its rules."""


@dataclass(frozen=True)
class DocQuestion:
    id: str
    split: str
    category: str
    question: str
    # One group per thing the answer needs; each group lists every chunk verified to state it.
    gold: tuple[tuple[str, ...], ...]
    # What a correct answer must contain: every group, in any of its accepted spellings (lower case).
    facts: tuple[tuple[str, ...], ...] = ()


def _groups_of_strings(value: object) -> bool:
    return isinstance(value, list) and all(
        isinstance(g, list) and g and all(isinstance(c, str) and c.strip() for c in g) for g in value
    )


def parse_questions(raw: object) -> list[DocQuestion]:
    if not isinstance(raw, list):
        raise QuestionError("the question file must be a list")
    questions: list[DocQuestion] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            raise QuestionError("every question needs an id")
        qid = item["id"]
        if qid in seen:
            raise QuestionError(f"two questions share the id {qid}")
        seen.add(qid)
        split, category, text = item.get("split"), item.get("category"), item.get("question")
        if split not in SPLITS:
            raise QuestionError(f"{qid}: split must be one of {', '.join(SPLITS)}")
        if category not in CATEGORIES:
            raise QuestionError(f"{qid}: category must be one of {', '.join(CATEGORIES)}")
        if not isinstance(text, str) or not text.strip():
            raise QuestionError(f"{qid}: the question is empty")
        groups = item.get("gold", [])
        if not _groups_of_strings(groups):
            raise QuestionError(f"{qid}: gold must be a list of non-empty lists of chunk ids")
        if category == NOT_IN_DOCUMENTS and groups:
            raise QuestionError(f"{qid}: a question with no answer in the documents has no gold chunks")
        if category != NOT_IN_DOCUMENTS and not groups:
            raise QuestionError(f"{qid}: gold chunks are missing")
        if category == "two_sources" and len(groups) < 2:
            raise QuestionError(f"{qid}: a two-source question needs at least two groups")
        facts = item.get("facts", [])
        if not _groups_of_strings(facts):
            raise QuestionError(f"{qid}: facts must be a list of non-empty lists of spellings")
        if category == NOT_IN_DOCUMENTS and facts:
            raise QuestionError(f"{qid}: a question with no answer in the documents has no facts")
        if category != NOT_IN_DOCUMENTS and not facts:
            raise QuestionError(f"{qid}: the facts a correct answer must contain are missing")
        gold = tuple(tuple(g) for g in groups)
        spellings = tuple(tuple(s.lower() for s in group) for group in facts)
        questions.append(DocQuestion(qid, split, category, text.strip(), gold, spellings))
    return questions


def load_questions(split: str, path: str | Path = QUESTIONS_PATH) -> list[DocQuestion]:
    """The questions of one split, in file order."""
    if split not in SPLITS:
        raise QuestionError(f"split must be one of {', '.join(SPLITS)}")
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    return [q for q in parse_questions(raw) if q.split == split]


def gold_ids(path: str | Path = QUESTIONS_PATH) -> set[str]:
    """Every gold chunk id of both splits, and nothing else: no question text leaves here."""
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    return {chunk for q in parse_questions(raw) for group in q.gold for chunk in group}


def counts(path: str | Path = QUESTIONS_PATH) -> dict[tuple[str, str], int]:
    """How many questions each split has per category."""
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    table: dict[tuple[str, str], int] = {}
    for q in parse_questions(raw):
        table[(q.split, q.category)] = table.get((q.split, q.category), 0) + 1
    return table
