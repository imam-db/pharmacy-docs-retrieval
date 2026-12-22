"""Is an answer right, and does it stand on what was retrieved? (spec §7, answer metrics)

Everything is checked in code, with no model as judge. The weak point is `facts_found`: it looks for
accepted spellings as plain text, so it can pass a wrong answer that happens to contain the words
and fail a right one phrased another way. A sample is read by hand and the disagreements reported.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from answer.respond import Answer
from doceval.questions import NOT_IN_DOCUMENTS, DocQuestion


def facts_found(text: str, facts: Sequence[Sequence[str]]) -> tuple[bool, ...]:
    """Per fact, whether any of its accepted spellings is in the text, ignoring case."""
    lowered = text.lower()
    return tuple(any(spelling.lower() in lowered for spelling in group) for group in facts)


@dataclass(frozen=True)
class Scored:
    question_id: str
    category: str
    answerable: bool
    abstained: bool
    facts_ok: bool  # every required fact is in the answer; always False for a question with no answer
    cited_gold: bool  # at least one cited excerpt is a gold chunk
    grounded: bool  # at least one cited excerpt was really sent
    invented: int  # cited ids that were not sent
    correct: bool  # answerable: the facts, without abstaining; otherwise: abstained
    error: str = ""  # the call failed; the question counts as not correct


def score(question: DocQuestion, answer: Answer) -> Scored:
    answerable = question.category != NOT_IN_DOCUMENTS
    gold = {chunk for group in question.gold for chunk in group}
    facts_ok = answerable and all(facts_found(answer.text, question.facts))
    correct = (facts_ok and not answer.abstained) if answerable else answer.abstained
    return Scored(
        question.id,
        question.category,
        answerable,
        answer.abstained,
        facts_ok,
        bool(gold & set(answer.cited)),
        answer.grounded,
        len(answer.invented),
        correct,
    )


def failed(question: DocQuestion, error: str) -> Scored:
    answerable = question.category != NOT_IN_DOCUMENTS
    return Scored(question.id, question.category, answerable, False, False, False, False, 0, False, error)


@dataclass(frozen=True)
class AnswerSummary:
    answerable: int
    correct: float | None  # share of answerable questions answered with the facts
    cited_gold: float | None  # share of answerable questions whose citation includes a gold chunk
    grounded: float | None  # share of answerable questions with at least one real citation
    wrongly_abstained: float | None  # share of answerable questions the model declined
    unanswerable: int
    abstained: float | None  # share of questions with no answer that the model declined
    invented_citations: int
    errors: int


def _share(flags: Sequence[bool]) -> float | None:
    return sum(flags) / len(flags) if flags else None


def summarise(scored: Sequence[Scored]) -> AnswerSummary:
    yes = [s for s in scored if s.answerable]
    no = [s for s in scored if not s.answerable]
    return AnswerSummary(
        answerable=len(yes),
        correct=_share([s.correct for s in yes]),
        cited_gold=_share([s.cited_gold for s in yes]),
        grounded=_share([s.grounded for s in yes]),
        wrongly_abstained=_share([s.abstained for s in yes]),
        unanswerable=len(no),
        abstained=_share([s.abstained for s in no]),
        invented_citations=sum(s.invented for s in scored),
        errors=sum(1 for s in scored if s.error),
    )
