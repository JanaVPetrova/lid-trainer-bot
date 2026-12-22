"""Per-user settings and progress in SQLite.

Progress uses spaced repetition (Leitner boxes). Every question a user has answered sits
in a box from 0 to MAX_BOX. A wrong answer puts it back in box 0 and makes it due at once,
so it comes back in the next round. A right answer to a due question moves it up one box
and makes it due again after INTERVALS[box]: 1, 3, 7, 14, then 30 days. A right answer
before the question is due changes nothing. A question in box LEARNED_BOX or higher was
answered right three times in a row, days apart, and counts as learned.
"""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id   INTEGER PRIMARY KEY,
    state     TEXT,
    next_seq  INTEGER NOT NULL DEFAULT 0   -- unused since rounds replaced sequential /learn
);
CREATE TABLE IF NOT EXISTS attempts (
    user_id   INTEGER NOT NULL,
    qid       TEXT    NOT NULL,
    right     INTEGER NOT NULL DEFAULT 0,
    wrong     INTEGER NOT NULL DEFAULT 0,
    last_ok   INTEGER NOT NULL,
    box       INTEGER NOT NULL DEFAULT 0,
    due       REAL    NOT NULL DEFAULT 0,   -- unix time when it should be asked again
    PRIMARY KEY (user_id, qid)
);
CREATE TABLE IF NOT EXISTS exams (
    user_id   INTEGER NOT NULL,
    taken_at  REAL    NOT NULL,
    state     TEXT    NOT NULL,
    correct   INTEGER NOT NULL,
    total     INTEGER NOT NULL,
    seconds   INTEGER NOT NULL
);
"""


DAY = 24 * 60 * 60
INTERVALS = {1: 1 * DAY, 2: 3 * DAY, 3: 7 * DAY, 4: 14 * DAY, 5: 30 * DAY}
MAX_BOX = max(INTERVALS)
LEARNED_BOX = 3


@dataclass(frozen=True)
class Card:
    qid: str
    box: int
    due: float


@dataclass(frozen=True)
class Stats:
    seen: int
    learned: int         # box >= LEARNED_BOX
    learning: int        # seen, not learned yet
    due: int             # seen and due now
    exams: int
    exams_passed: int    # >= 17 correct
    best: int | None


class Storage:
    def __init__(self, path: str | Path):
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.executescript(SCHEMA)
        self._migrate()

    def _migrate(self) -> None:
        """Databases made before spaced repetition have no box/due columns."""
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(attempts)")}
        if "box" not in cols:
            with self.db:
                self.db.execute("ALTER TABLE attempts ADD COLUMN box INTEGER NOT NULL DEFAULT 0")
                self.db.execute("ALTER TABLE attempts ADD COLUMN due REAL NOT NULL DEFAULT 0")
                # Right last time: box 1. Everything is due, so it gets scheduled from here.
                self.db.execute("UPDATE attempts SET box = last_ok")

    def close(self) -> None:
        self.db.close()

    # -- settings ---------------------------------------------------------

    def _ensure(self, user_id: int) -> None:
        self.db.execute("INSERT OR IGNORE INTO users (user_id) VALUES (?)", (user_id,))

    def get_state(self, user_id: int) -> str | None:
        row = self.db.execute("SELECT state FROM users WHERE user_id = ?", (user_id,)).fetchone()
        return row[0] if row else None

    def set_state(self, user_id: int, state: str) -> None:
        with self.db:
            self._ensure(user_id)
            self.db.execute("UPDATE users SET state = ? WHERE user_id = ?", (state, user_id))

    # -- progress ---------------------------------------------------------

    def record(self, user_id: int, qid: str, ok: bool, now: float | None = None) -> Card:
        """Store an answer and reschedule the question. Returns its new box and due time."""
        now = time.time() if now is None else now
        row = self.db.execute("SELECT box, due FROM attempts WHERE user_id = ? AND qid = ?",
                              (user_id, qid)).fetchone()
        box, due = row if row else (0, 0.0)
        if not ok:
            box, due = 0, now
        elif row is None or due <= now:
            box = min(box + 1, MAX_BOX)
            due = now + INTERVALS[box]
        with self.db:
            self.db.execute(
                """INSERT INTO attempts (user_id, qid, right, wrong, last_ok, box, due)
                   VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT (user_id, qid) DO UPDATE SET
                     right = right + excluded.right,
                     wrong = wrong + excluded.wrong,
                     last_ok = excluded.last_ok,
                     box = excluded.box,
                     due = excluded.due""",
                (user_id, qid, int(ok), int(not ok), int(ok), box, due),
            )
        return Card(qid, box, due)

    def cards(self, user_id: int) -> dict[str, Card]:
        rows = self.db.execute("SELECT qid, box, due FROM attempts WHERE user_id = ?",
                               (user_id,)).fetchall()
        return {qid: Card(qid, box, due) for qid, box, due in rows}

    def due(self, user_id: int, qids: set[str], now: float | None = None) -> list[str]:
        """Questions due for repetition: lowest box (weakest) first, then most overdue."""
        now = time.time() if now is None else now
        cards = [c for c in self.cards(user_id).values() if c.qid in qids and c.due <= now]
        return [c.qid for c in sorted(cards, key=lambda c: (c.box, c.due))]

    def to_review(self, user_id: int, qids: set[str], now: float | None = None) -> list[str]:
        return self.due(user_id, qids, now)

    def record_exam(self, user_id: int, state: str, correct: int, total: int, seconds: int) -> None:
        with self.db:
            self.db.execute(
                "INSERT INTO exams VALUES (?, ?, ?, ?, ?, ?)",
                (user_id, time.time(), state, correct, total, seconds),
            )

    def stats(self, user_id: int, qids: set[str], pass_mark: int,
              now: float | None = None) -> Stats:
        now = time.time() if now is None else now
        cards = [c for c in self.cards(user_id).values() if c.qid in qids]
        learned = sum(1 for c in cards if c.box >= LEARNED_BOX)
        ex = self.db.execute(
            "SELECT COUNT(*), SUM(correct >= ?), MAX(correct) FROM exams WHERE user_id = ?",
            (pass_mark, user_id),
        ).fetchone()
        return Stats(
            seen=len(cards),
            learned=learned,
            learning=len(cards) - learned,
            due=sum(1 for c in cards if c.due <= now),
            exams=ex[0] or 0,
            exams_passed=ex[1] or 0,
            best=ex[2],
        )

    def reset(self, user_id: int) -> None:
        with self.db:
            self.db.execute("DELETE FROM attempts WHERE user_id = ?", (user_id,))
            self.db.execute("DELETE FROM exams WHERE user_id = ?", (user_id,))
