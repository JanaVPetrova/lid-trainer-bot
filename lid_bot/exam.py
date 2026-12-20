"""Mock exam logic, kept free of Telegram code so it can be tested on its own.

The real test: 33 questions (30 general + 3 from your federal state), 60 minutes.
17 correct answers are needed for naturalisation (Einbürgerungstest);
15 are enough for the certificate of the orientation course (Leben in Deutschland).
"""

from __future__ import annotations

import random
import time
from dataclasses import dataclass, field

from .catalog import Catalog

EXAM_GENERAL = 30
EXAM_STATE = 3
EXAM_SECONDS = 60 * 60
PASS_NATURALISATION = 17
PASS_ORIENTATION = 15


@dataclass
class Exam:
    question_ids: list[str]
    started_at: float
    duration: int = EXAM_SECONDS
    answers: dict[int, int] = field(default_factory=dict)  # position -> chosen index
    finished: bool = False
    scored: bool = False   # results were already sent

    @property
    def total(self) -> int:
        return len(self.question_ids)

    @property
    def position(self) -> int:
        """Index of the next unanswered question (== total when all are answered)."""
        return len(self.answers)

    def deadline(self) -> float:
        return self.started_at + self.duration

    def remaining(self, now: float | None = None) -> int:
        now = time.time() if now is None else now
        return max(0, int(self.deadline() - now))

    def timed_out(self, now: float | None = None) -> bool:
        return self.remaining(now) == 0

    def answer(self, position: int, choice: int, now: float | None = None) -> bool:
        """Record an answer. Returns False if it was ignored (stale button, time up, done)."""
        if self.finished or self.timed_out(now):
            return False
        if position != self.position or not 0 <= choice <= 3:
            return False
        self.answers[position] = choice
        if self.position == self.total:
            self.finished = True
        return True


def new_exam(cat: Catalog, state: str, rng: random.Random | None = None,
             now: float | None = None) -> Exam:
    rng = rng or random.Random()
    general = rng.sample([q.id for q in cat.general], EXAM_GENERAL)
    state_qs = rng.sample([q.id for q in cat.states[state]], EXAM_STATE)
    ids = general + state_qs
    rng.shuffle(ids)
    return Exam(question_ids=ids, started_at=time.time() if now is None else now)


@dataclass(frozen=True)
class Result:
    correct: int
    answered: int
    total: int
    wrong_ids: list[str]

    @property
    def passed_naturalisation(self) -> bool:
        return self.correct >= PASS_NATURALISATION

    @property
    def passed_orientation(self) -> bool:
        return self.correct >= PASS_ORIENTATION


def score(cat: Catalog, exam: Exam) -> Result:
    correct = 0
    wrong: list[str] = []
    for pos, qid in enumerate(exam.question_ids):
        q = cat.by_id(qid)
        if exam.answers.get(pos) == q.correct:
            correct += 1
        else:
            wrong.append(qid)  # unanswered counts as wrong, as in the real test
    return Result(correct, len(exam.answers), exam.total, wrong)


def format_time(seconds: int) -> str:
    return f"{seconds // 60:02d}:{seconds % 60:02d}"
