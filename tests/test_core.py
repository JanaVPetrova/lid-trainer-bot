import json
import random

import pytest

from lid_bot import catalog
from lid_bot.catalog import STATES
from lid_bot.exam import (
    EXAM_GENERAL,
    EXAM_SECONDS,
    EXAM_STATE,
    format_time,
    new_exam,
    score,
)
from lid_bot.render import question_text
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


def test_render_shows_german_and_english_together(cat):
    q = cat.by_id("g1")
    text = question_text(q, "1/33")
    assert "🇩🇪" in text and "🇬🇧" in text
    for de, en in zip(q.de.answers, q.en.answers):
        assert de in text and en in text
    revealed = question_text(q, reveal=3, chosen=0)
    assert "✅  hier Meinungsfreiheit gilt." in revealed
    assert "❌  hier Religionsfreiheit gilt." in revealed


def test_render_escapes_html(cat):
    q = cat.by_id("g13")  # contains quotes
    assert "<" not in question_text(q).replace("<b>", "").replace("</b>", "") \
        .replace("<i>", "").replace("</i>", "")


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
    assert (s.seen, s.mastered, s.to_review) == (3, 1, 2)
    assert (s.exams, s.exams_passed, s.best) == (2, 1, 20)
    db.reset(1)
    assert db.stats(1, {"g1"}, 17).seen == 0
    assert db.get_state(1) == "HH"


def test_questions_json_is_reproducible_shape():
    raw = json.loads(catalog.DEFAULT_CATALOG.read_text(encoding="utf-8"))
    assert raw["source"]["stand"] == "07.05.2025"
    assert "bamf.de" in raw["source"]["url"]
