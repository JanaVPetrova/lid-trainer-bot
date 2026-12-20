"""Per-user settings and progress in SQLite."""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id   INTEGER PRIMARY KEY,
    state     TEXT,
    next_seq  INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS attempts (
    user_id   INTEGER NOT NULL,
    qid       TEXT    NOT NULL,
    right     INTEGER NOT NULL DEFAULT 0,
    wrong     INTEGER NOT NULL DEFAULT 0,
    last_ok   INTEGER NOT NULL,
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


@dataclass(frozen=True)
class Stats:
    seen: int
    mastered: int        # last answer was right
    to_review: int       # last answer was wrong
    exams: int
    exams_passed: int    # >= 17 correct
    best: int | None


class Storage:
    def __init__(self, path: str | Path):
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.executescript(SCHEMA)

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

    def next_seq(self, user_id: int) -> int:
        row = self.db.execute("SELECT next_seq FROM users WHERE user_id = ?", (user_id,)).fetchone()
        return row[0] if row else 0

    def set_next_seq(self, user_id: int, pos: int) -> None:
        with self.db:
            self._ensure(user_id)
            self.db.execute("UPDATE users SET next_seq = ? WHERE user_id = ?", (pos, user_id))

    # -- progress ---------------------------------------------------------

    def record(self, user_id: int, qid: str, ok: bool) -> None:
        with self.db:
            self.db.execute(
                """INSERT INTO attempts (user_id, qid, right, wrong, last_ok)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT (user_id, qid) DO UPDATE SET
                     right = right + excluded.right,
                     wrong = wrong + excluded.wrong,
                     last_ok = excluded.last_ok""",
                (user_id, qid, int(ok), int(not ok), int(ok)),
            )

    def to_review(self, user_id: int, qids: set[str]) -> list[str]:
        rows = self.db.execute(
            "SELECT qid FROM attempts WHERE user_id = ? AND last_ok = 0 ORDER BY wrong DESC",
            (user_id,),
        ).fetchall()
        return [r[0] for r in rows if r[0] in qids]

    def record_exam(self, user_id: int, state: str, correct: int, total: int, seconds: int) -> None:
        with self.db:
            self.db.execute(
                "INSERT INTO exams VALUES (?, ?, ?, ?, ?, ?)",
                (user_id, time.time(), state, correct, total, seconds),
            )

    def stats(self, user_id: int, qids: set[str], pass_mark: int) -> Stats:
        rows = self.db.execute(
            "SELECT qid, last_ok FROM attempts WHERE user_id = ?", (user_id,)
        ).fetchall()
        rows = [r for r in rows if r[0] in qids]
        ex = self.db.execute(
            "SELECT COUNT(*), SUM(correct >= ?), MAX(correct) FROM exams WHERE user_id = ?",
            (pass_mark, user_id),
        ).fetchone()
        return Stats(
            seen=len(rows),
            mastered=sum(1 for r in rows if r[1]),
            to_review=sum(1 for r in rows if not r[1]),
            exams=ex[0] or 0,
            exams_passed=ex[1] or 0,
            best=ex[2],
        )

    def reset(self, user_id: int) -> None:
        with self.db:
            self.db.execute("DELETE FROM attempts WHERE user_id = ?", (user_id,))
            self.db.execute("DELETE FROM exams WHERE user_id = ?", (user_id,))
            self.db.execute("UPDATE users SET next_seq = 0 WHERE user_id = ?", (user_id,))
