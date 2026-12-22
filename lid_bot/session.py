"""Question rounds (learn, review, mock exam), kept free of Telegram code so they are easy to test.

The real test: 33 questions (30 general + 3 from your federal state), 60 minutes.
17 correct answers are needed for naturalisation (Einbürgerungstest);
15 are enough for the certificate of the orientation course (Leben in Deutschland).
"""

from __future__ import annotations

import random
import secrets
import time
from dataclasses import dataclass, field

from .catalog import Catalog

EXAM_GENERAL = 30
EXAM_STATE = 3
ROUND_SIZE = EXAM_GENERAL + EXAM_STATE
EXAM_SECONDS = 60 * 60
PASS_NATURALISATION = 17
PASS_ORIENTATION = 15

LEARN, REVIEW, EXAM = "learn", "review", "exam"


@dataclass
class Session:
    """One round of questions.

    learn/review: German + English, feedback after every answer, no time limit.
    exam: German only, no feedback until the end, 60 minutes.
    """

    question_ids: list[str]
    started_at: float
    duration: int | None = EXAM_SECONDS      # seconds; None = no time limit
    answers: dict[int, int] = field(default_factory=dict)  # position -> chosen index
    finished: bool = False
    scored: bool = False   # the summary was already sent
    # Defaults below keep sessions pickled by older versions loadable (they were all exams).
    kind: str = EXAM
    sid: str = ""          # id in button data, so buttons of an older round do nothing
    state: str = ""

    @property
    def total(self) -> int:
        return len(self.question_ids)

    @property
    def position(self) -> int:
        """Index of the next unanswered question (== total when all are answered)."""
        return len(self.answers)

    @property
    def is_exam(self) -> bool:
        return self.kind == EXAM

    def deadline(self) -> float | None:
        return None if self.duration is None else self.started_at + self.duration

    def remaining(self, now: float | None = None) -> int | None:
        if self.duration is None:
            return None
        now = time.time() if now is None else now
        return max(0, int(self.started_at + self.duration - now))

    def timed_out(self, now: float | None = None) -> bool:
        return self.remaining(now) == 0

    def active(self, now: float | None = None) -> bool:
        return not self.finished and not self.timed_out(now)

    def answer(self, position: int, choice: int, now: float | None = None) -> bool:
        """Record an answer. Returns False if it was ignored (stale button, time up, done)."""
        if not self.active(now):
            return False
        if position != self.position or not 0 <= choice <= 3:
            return False
        self.answers[position] = choice
        if self.position == self.total:
            self.finished = True
        return True

    def correct_so_far(self, cat: Catalog) -> tuple[int, int]:
        right = sum(1 for pos, choice in self.answers.items()
                    if cat.by_id(self.question_ids[pos]).correct == choice)
        return right, len(self.answers) - right


def _new_sid() -> str:
    return secrets.token_hex(3)


def pick_round(cat: Catalog, state: str, rng: random.Random) -> list[str]:
    """30 random general + 3 random state questions, shuffled, like the real test."""
    ids = rng.sample([q.id for q in cat.general], EXAM_GENERAL)
    ids += rng.sample([q.id for q in cat.states[state]], EXAM_STATE)
    rng.shuffle(ids)
    return ids


def new_exam(cat: Catalog, state: str, rng: random.Random | None = None,
             now: float | None = None) -> Session:
    return Session(question_ids=pick_round(cat, state, rng or random.Random()),
                   started_at=time.time() if now is None else now,
                   duration=EXAM_SECONDS, kind=EXAM, sid=_new_sid(), state=state)


REVIEW_SHARE = 0.7   # at most this share of a learn round is repetition; the rest is new


def _pick_part(ids: list[str], k: int, cards: dict, now: float, rng: random.Random) -> list[str]:
    """k questions from ids: due ones first (weakest first), then unseen, then any.

    Due questions fill at most REVIEW_SHARE of the slots while unseen questions remain,
    so a learner keeps moving through the catalogue and does not only repeat.
    """
    due = sorted((q for q in ids if q in cards and cards[q].due <= now),
                 key=lambda q: (cards[q].box, cards[q].due))
    unseen = [q for q in ids if q not in cards]
    rng.shuffle(unseen)
    later = sorted((q for q in ids if q in cards and cards[q].due > now),
                   key=lambda q: cards[q].due)   # soonest due first

    n_due = min(len(due), max(1, round(k * REVIEW_SHARE)) if unseen else k)
    picked = due[:n_due]
    picked += unseen[: k - len(picked)]
    for rest in (due[n_due:], later):
        picked += rest[: k - len(picked)]
    return picked


def pick_learn_round(cat: Catalog, state: str, cards: dict, now: float,
                     rng: random.Random) -> list[str]:
    ids = _pick_part([q.id for q in cat.general], EXAM_GENERAL, cards, now, rng)
    ids += _pick_part([q.id for q in cat.states[state]], EXAM_STATE, cards, now, rng)
    rng.shuffle(ids)
    return ids


def new_learn(cat: Catalog, state: str, rng: random.Random | None = None,
              now: float | None = None, cards: dict | None = None) -> Session:
    """A learn round. With cards (spaced-repetition state), due questions come first."""
    rng = rng or random.Random()
    now = time.time() if now is None else now
    return Session(question_ids=pick_learn_round(cat, state, cards or {}, now, rng),
                   started_at=now,
                   duration=None, kind=LEARN, sid=_new_sid(), state=state)


def new_review(wrong_ids: list[str], state: str, rng: random.Random | None = None,
               now: float | None = None) -> Session:
    ids = list(wrong_ids)
    (rng or random.Random()).shuffle(ids)
    return Session(question_ids=ids[:ROUND_SIZE],
                   started_at=time.time() if now is None else now,
                   duration=None, kind=REVIEW, sid=_new_sid(), state=state)


@dataclass(frozen=True)
class Result:
    correct: int
    answered: int
    total: int
    wrong: list[tuple[str, int | None]]   # (question id, chosen index or None if unanswered)

    @property
    def wrong_count(self) -> int:
        return self.answered - self.correct

    @property
    def unanswered(self) -> int:
        return self.total - self.answered

    @property
    def wrong_ids(self) -> list[str]:
        return [qid for qid, _ in self.wrong]

    @property
    def passed_naturalisation(self) -> bool:
        return self.correct >= PASS_NATURALISATION

    @property
    def passed_orientation(self) -> bool:
        return self.correct >= PASS_ORIENTATION


def score(cat: Catalog, session: Session) -> Result:
    """Unanswered questions count as wrong, as in the real test."""
    correct = 0
    wrong: list[tuple[str, int | None]] = []
    for pos, qid in enumerate(session.question_ids):
        chosen = session.answers.get(pos)
        if chosen == cat.by_id(qid).correct:
            correct += 1
        else:
            wrong.append((qid, chosen))
    return Result(correct, len(session.answers), session.total, wrong)


def format_time(seconds: int) -> str:
    return f"{seconds // 60:02d}:{seconds % 60:02d}"
