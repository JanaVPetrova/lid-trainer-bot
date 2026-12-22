import json
from html import escape
import random

import pytest

from lid_bot import catalog
from lid_bot.catalog import STATES
from lid_bot.render import (
    exam_question,
    learn_feedback,
    learn_question,
    progress_bar,
    summary,
)
from lid_bot.session import (
    EXAM_GENERAL,
    EXAM_SECONDS,
    EXAM_STATE,
    format_time,
    new_exam,
    new_learn,
    new_review,
    score,
)
from lid_bot.storage import Storage


@pytest.fixture(scope="module")
def cat():
    return catalog.load()


def test_catalogue_is_the_2025_one_with_310_per_state(cat):
    assert cat.stand == "07.05.2025"
    assert len(cat.general) == 300
    assert set(cat.states) == set(STATES)
    for code in STATES:
        assert len(cat.pool(code)) == 310


def test_every_question_has_english_and_an_answer(cat):
    for code in STATES:
        for q in cat.pool(code):
            assert q.en is not None, q.id
            assert len(q.en.answers) == 4
            assert 0 <= q.correct <= 3


def test_known_answers(cat):
    # a few answers checked by hand against the catalogue
    assert cat.by_id("g6").de.answers[cat.by_id("g6").correct] == "Grundgesetz"
    assert cat.by_id("g59").correct == 3          # vor etwa 1700 Jahren
    assert cat.by_id("BE-9").de.answers[cat.by_id("BE-9").correct].startswith("Regierende")
    assert cat.by_id("BE-1").correct == 3         # Berlin bear is Bild 4
    assert cat.by_id("BE-1").image == "BE-1.jpg"


def test_answer_order_is_the_pdf_order(cat):
    q = cat.by_id("g1")
    assert q.de.answers == (
        "hier Religionsfreiheit gilt.",
        "die Menschen Steuern zahlen.",
        "die Menschen das Wahlrecht haben.",
        "hier Meinungsfreiheit gilt.",
    )


def test_learn_shows_german_and_english_together(cat):
    s = new_learn(cat, "BE", random.Random(0), now=0)
    s.question_ids[0] = "g1"
    q = cat.by_id("g1")
    text = learn_question(q, s, 0, 0)
    assert "📘 <b>Learn</b> · 1/33" in text
    assert q.de.question in text and q.en.question in text
    for de, en in zip(q.de.answers, q.en.answers):
        assert de in text and en in text


def test_learn_feedback_marks_right_and_wrong(cat):
    s = new_learn(cat, "BE", random.Random(0), now=0)
    q = cat.by_id("g1")
    wrong = learn_feedback(q, s, 0, chosen=0)
    assert "✅ <b>hier Meinungsfreiheit gilt.</b>" in wrong
    assert "❌ <s>hier Religionsfreiheit gilt.</s>" in wrong
    assert "Falsch" in wrong
    assert "Richtig" in learn_feedback(q, s, 0, chosen=3)


def test_exam_is_german_only(cat):
    s = new_exam(cat, "BE", random.Random(0), now=0)
    q = cat.by_id(s.question_ids[0])
    text = exam_question(q, s, now=0)
    assert "⏱ 60:00" in text and "Frage 1/33" in text
    assert "🇬🇧" not in text and escape(q.en.question) not in text


def test_exam_lists_all_answers_with_blank_lines(cat):
    s = new_exam(cat, "BE", random.Random(0), now=0)
    q = cat.by_id("g6")
    text = exam_question(q, s, now=0)
    for i, a in enumerate(q.de.answers):
        assert f"{'1️⃣2️⃣3️⃣4️⃣'[i * 3:i * 3 + 3]} {escape(a)}" in text
    assert f"{escape(q.de.answers[0])}\n\n2️⃣" in text


def test_learn_has_blank_line_between_options(cat):
    s = new_learn(cat, "BE", random.Random(0), now=0)
    q = cat.by_id("g1")
    text = learn_question(q, s, 0, 0)
    assert f"{escape(q.de.answers[0])}\n\n2️⃣ {escape(q.de.answers[1])}" in text


def test_learn_hides_english_in_a_spoiler_below_the_german(cat):
    s = new_learn(cat, "BE", random.Random(0), now=0)
    q = cat.by_id("g1")
    for text in (learn_question(q, s, 0, 0), learn_feedback(q, s, 0, 1)):
        de_end = text.index(escape(q.de.answers[3]))
        spoiler = text.index("<tg-spoiler>")
        assert de_end < spoiler < text.index("</tg-spoiler>")
        hidden = text[spoiler:text.index("</tg-spoiler>")]
        assert escape(q.en.question) in hidden
        assert all(escape(a) in hidden for a in q.en.answers)
        assert escape(q.en.question) not in text[:spoiler]


def test_render_escapes_html(cat):
    s = new_learn(cat, "BE", random.Random(0), now=0)
    text = learn_question(cat.by_id("g13"), s, 0, 0)   # contains quotes
    for tag in ("<b>", "</b>", "<i>", "</i>", "<tg-spoiler>", "</tg-spoiler>"):
        text = text.replace(tag, "")
    assert "<" not in text


def test_progress_bar():
    assert progress_bar(0, 0) == "⬜" * 10
    assert progress_bar(25, 33) == "🟩" * 8 + "🟥" * 2
    assert progress_bar(33, 33) == "🟩" * 10


def test_learn_summary(cat):
    s = new_learn(cat, "BE", random.Random(6), now=0)
    for pos, qid in enumerate(s.question_ids):
        right = cat.by_id(qid).correct
        s.answer(pos, right if pos < 30 else (right + 1) % 4, now=1)
    text = summary(cat, s, score(cat, s))
    assert "🏁 <b>Round finished</b>" in text
    assert "✅ Right       <b>30</b>" in text and "❌ Wrong       <b>3</b>" in text
    assert "91%" in text and "Bestanden" in text
    assert text.count("<b>1.</b>") == 1 and "<b>3.</b>" in text and "<b>4.</b>" not in text
    assert "/review" in text


def test_stopped_learn_summary_counts_answered_only(cat):
    s = new_learn(cat, "BE", random.Random(7), now=0)
    for pos in range(4):
        s.answer(pos, cat.by_id(s.question_ids[pos]).correct, now=1)
    text = summary(cat, s, score(cat, s), stopped=True)
    assert "Stopped" in text and "100%" in text
    assert "Not answered  <b>29</b>" in text
    assert "Your mistakes" not in text         # unanswered questions are not listed
    assert "Bestanden" not in text             # no pass verdict for a partial round


def test_exam_summary(cat):
    s = new_exam(cat, "BE", random.Random(8), now=0)
    for pos in range(10):
        s.answer(pos, cat.by_id(s.question_ids[pos]).correct, now=1)
    text = summary(cat, s, score(cat, s), timed_out=True, seconds_used=3600)
    assert "Time is up" in text and "10/33" in text and "Nicht bestanden" in text
    assert "⏱ Time: 60:00 of 60:00" in text
    assert "Not answered  <b>23</b>" in text
    assert "Your mistakes" not in text      # nothing was answered wrong


def test_review_round(cat):
    s = new_review(["g1", "g2", "BE-3"], "BE", random.Random(0), now=0)
    assert sorted(s.question_ids) == ["BE-3", "g1", "g2"] and s.duration is None
    big = new_review([q.id for q in cat.general], "BE", random.Random(0), now=0)
    assert big.total == 33


def test_old_pickled_exam_still_loads(cat):
    """The deployed version pickled lid_bot.exam.Exam without kind/sid/state."""
    import pickle

    from lid_bot import session as session_mod
    s = new_exam(cat, "BE", random.Random(9), now=0)
    for name in ("kind", "sid", "state"):
        del s.__dict__[name]
    cls = session_mod.Session
    cls.__module__, cls.__qualname__ = "lid_bot.exam", "Exam"
    try:
        data = pickle.dumps({"exam": s})
    finally:
        cls.__module__, cls.__qualname__ = "lid_bot.session", "Session"
    assert b"lid_bot.exam" in data
    old = pickle.loads(data)["exam"]
    assert isinstance(old, session_mod.Session)
    assert old.kind == "exam" and old.sid == "" and old.total == 33


@pytest.mark.parametrize("state", ["BE", "BY", "HB"])
def test_exam_is_30_general_plus_3_state(cat, state):
    exam = new_exam(cat, state, random.Random(1), now=0)
    assert exam.total == EXAM_GENERAL + EXAM_STATE == 33
    ids = exam.question_ids
    assert len(set(ids)) == 33
    assert sum(1 for i in ids if i.startswith("g")) == 30
    assert sum(1 for i in ids if i.startswith(f"{state}-")) == 3
    assert exam.duration == EXAM_SECONDS == 3600


def test_exam_timer(cat):
    exam = new_exam(cat, "BE", random.Random(2), now=1000)
    assert exam.remaining(now=1000) == 3600
    assert format_time(exam.remaining(now=1000 + 61)) == "58:59"
    assert exam.answer(0, 1, now=1000 + 3599)
    assert exam.timed_out(now=1000 + 3600)
    assert not exam.answer(1, 1, now=1000 + 3600)   # too late


def test_exam_rejects_stale_and_double_answers(cat):
    exam = new_exam(cat, "BE", random.Random(3), now=0)
    assert exam.answer(0, 2, now=1)
    assert not exam.answer(0, 3, now=2)   # already answered
    assert not exam.answer(5, 0, now=2)   # not the current question
    assert exam.answers == {0: 2}


def test_scoring_and_pass_marks(cat):
    exam = new_exam(cat, "BE", random.Random(4), now=0)
    for pos, qid in enumerate(exam.question_ids):
        right = cat.by_id(qid).correct
        choice = right if pos < 17 else (right + 1) % 4
        exam.answer(pos, choice, now=1)
    assert exam.finished
    r = score(cat, exam)
    assert (r.correct, r.total) == (17, 33)
    assert r.passed_naturalisation and r.passed_orientation
    assert len(r.wrong_ids) == 16


def test_unanswered_counts_as_wrong(cat):
    exam = new_exam(cat, "BE", random.Random(5), now=0)
    for pos in range(15):
        exam.answer(pos, cat.by_id(exam.question_ids[pos]).correct, now=1)
    r = score(cat, exam)
    assert r.correct == 15 and r.answered == 15
    assert r.passed_orientation and not r.passed_naturalisation


def test_storage(tmp_path):
    db = Storage(tmp_path / "t.sqlite3")
    assert db.get_state(1) is None
    db.set_state(1, "BE")
    db.set_state(1, "HH")
    assert db.get_state(1) == "HH"
    db.record(1, "g1", False)
    db.record(1, "g2", True)
    db.record(1, "g2", False)
    db.record(1, "g3", True)
    assert set(db.to_review(1, {"g1", "g2", "g3"})) == {"g1", "g2"}
    db.record_exam(1, "HH", 20, 33, 1200)
    db.record_exam(1, "HH", 12, 33, 3600)
    s = db.stats(1, {"g1", "g2", "g3"}, 17)
    assert (s.seen, s.learned, s.learning, s.due) == (3, 0, 3, 2)
    assert (s.exams, s.exams_passed, s.best) == (2, 1, 20)
    db.reset(1)
    assert db.stats(1, {"g1"}, 17).seen == 0
    assert db.get_state(1) == "HH"


def test_spaced_repetition_schedule(tmp_path):
    from lid_bot.storage import DAY, LEARNED_BOX
    db = Storage(tmp_path / "t.sqlite3")
    t = 1_000_000.0
    c = db.record(1, "g1", True, now=t)
    assert (c.box, c.due) == (1, t + DAY)
    c = db.record(1, "g1", True, now=t + 60)            # not due yet: no change
    assert (c.box, c.due) == (1, t + DAY)
    c = db.record(1, "g1", True, now=t + DAY)
    assert (c.box, c.due) == (2, t + 4 * DAY)
    c = db.record(1, "g1", True, now=t + 4 * DAY)
    assert c.box == LEARNED_BOX
    assert db.stats(1, {"g1"}, 17, now=t + 4 * DAY).learned == 1
    c = db.record(1, "g1", False, now=t + 5 * DAY)      # a mistake starts it over
    assert (c.box, c.due) == (0, t + 5 * DAY)
    assert db.due(1, {"g1"}, now=t + 5 * DAY) == ["g1"]
    for i in range(10):                                   # the box stops at 5
        db.record(1, "g2", True, now=t + i * 40 * DAY)
    assert db.cards(1)["g2"].box == 5


def test_due_order_is_weakest_first(tmp_path):
    db = Storage(tmp_path / "t.sqlite3")
    t = 1_000_000.0
    db.record(1, "g1", True, now=t)                       # box 1, due t+1d
    db.record(1, "g2", False, now=t + 10)                 # box 0
    db.record(1, "g3", False, now=t + 5)                  # box 0, wrong earlier
    assert db.due(1, {"g1", "g2", "g3"}, now=t + 20) == ["g3", "g2"]
    assert db.due(1, {"g1", "g2", "g3"}, now=t + 2 * 86400) == ["g3", "g2", "g1"]


def test_old_database_is_migrated(tmp_path):
    import sqlite3
    path = tmp_path / "old.sqlite3"
    con = sqlite3.connect(path)
    con.executescript("""
        CREATE TABLE attempts (user_id INTEGER NOT NULL, qid TEXT NOT NULL,
            right INTEGER NOT NULL DEFAULT 0, wrong INTEGER NOT NULL DEFAULT 0,
            last_ok INTEGER NOT NULL, PRIMARY KEY (user_id, qid));
        INSERT INTO attempts VALUES (1, 'g1', 1, 0, 1), (1, 'g2', 0, 2, 0);
    """)
    con.commit()
    con.close()
    db = Storage(path)
    cards = db.cards(1)
    assert (cards["g1"].box, cards["g2"].box) == (1, 0)
    assert db.due(1, {"g1", "g2"}) == ["g2", "g1"]


def test_learn_round_prefers_due_questions(cat):
    from lid_bot.storage import Card
    t = 1_000_000.0
    wrong = {f"g{i}": Card(f"g{i}", 0, t - 1) for i in range(1, 41)}   # 40 mistakes
    later = {f"g{i}": Card(f"g{i}", 4, t + 9e6) for i in range(41, 51)}
    cards = {**wrong, **later, "BE-1": Card("BE-1", 0, t - 1)}
    s = new_learn(cat, "BE", random.Random(0), now=t, cards=cards)
    general = [q for q in s.question_ids if q.startswith("g")]
    state = [q for q in s.question_ids if q.startswith("BE-")]
    assert len(general) == 30 and len(state) == 3 and len(set(s.question_ids)) == 33
    assert sum(q in wrong for q in general) == 21          # 70% repetition...
    assert not any(q in later for q in general)            # ...the rest new, not "later"
    assert "BE-1" in state
    # Everything seen: the round is filled with due questions, then the soonest due.
    all_seen = {q.id: Card(q.id, 0 if i < 5 else 2, t - 1 if i < 5 else t + i)
                for i, q in enumerate(cat.general)}
    s = new_learn(cat, "BE", random.Random(0), now=t, cards=all_seen)
    general = set(q for q in s.question_ids if q.startswith("g"))
    assert {q.id for q in cat.general[:30]} == general


def test_questions_json_is_reproducible_shape():
    raw = json.loads(catalog.DEFAULT_CATALOG.read_text(encoding="utf-8"))
    assert raw["source"]["stand"] == "07.05.2025"
    assert "bamf.de" in raw["source"]["url"]
