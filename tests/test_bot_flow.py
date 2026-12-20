"""Drive the real handlers through python-telegram-bot with a fake Bot API.

No network: every Bot API call goes to FakeRequest, which records it and
answers like Telegram would.
"""

import itertools
import json
import time

import pytest
from telegram import Update
from telegram.request import BaseRequest

from lid_bot.bot import build_app
from lid_bot.exam import Exam

USER = {"id": 42, "is_bot": False, "first_name": "Test"}
CHAT = {"id": 42, "type": "private"}
BOT = {"id": 1, "is_bot": True, "first_name": "LiD", "username": "lid_test_bot"}


class FakeRequest(BaseRequest):
    def __init__(self):
        self.calls: list[tuple[str, dict]] = []
        self._ids = itertools.count(100)

    async def initialize(self):
        pass

    async def shutdown(self):
        pass

    @property
    def read_timeout(self):
        return 1

    async def do_request(self, url, method, request_data=None, **kwargs):
        name = url.rsplit("/", 1)[-1]
        params = dict(request_data.parameters) if request_data else {}
        self.calls.append((name, params))
        if name == "getMe":
            result = BOT
        elif name in ("sendMessage", "sendPhoto", "editMessageText", "editMessageReplyMarkup"):
            result = {"message_id": next(self._ids), "date": int(time.time()),
                      "chat": CHAT, "from": BOT, "text": params.get("text", "")}
        else:
            result = True
        return 200, json.dumps({"ok": True, "result": result}).encode()

    def sent(self, method="sendMessage"):
        return [p for n, p in self.calls if n == method]

    def last_text(self):
        return [p.get("text", "") for n, p in self.calls
                if n in ("sendMessage", "editMessageText")][-1]

    def last_keyboard(self):
        for n, p in reversed(self.calls):
            if n == "sendMessage" and p.get("reply_markup"):
                return p["reply_markup"]["inline_keyboard"]
        raise AssertionError("no keyboard sent")


_update_ids = itertools.count(1)


def command(text):
    return {"update_id": next(_update_ids), "message": {
        "message_id": next(_update_ids), "date": int(time.time()), "chat": CHAT, "from": USER,
        "text": text, "entities": [{"type": "bot_command", "offset": 0,
                                    "length": len(text.split()[0])}]}}


def press(data):
    return {"update_id": next(_update_ids), "callback_query": {
        "id": str(next(_update_ids)), "from": USER, "chat_instance": "x", "data": data,
        "message": {"message_id": 7, "date": int(time.time()), "chat": CHAT, "from": BOT,
                    "text": "q"}}}


@pytest.fixture
async def bot(tmp_path):
    req = FakeRequest()
    app = build_app("123:TEST", db_path=str(tmp_path / "db.sqlite3"),
                    persistence_path=str(tmp_path / "p.pickle"))
    app.bot._request = (req, req)  # both the normal and the getUpdates request
    await app.initialize()

    async def send(raw):
        await app.process_update(Update.de_json(raw, app.bot))

    yield app, req, send
    await app.shutdown()


async def test_start_shows_catalogue_date_and_asks_for_state(bot):
    app, req, send = bot
    await send(command("/start"))
    texts = [p["text"] for p in req.sent()]
    assert any("Stand 07.05.2025" in t for t in texts)
    assert any("Choose your federal state" in t for t in texts)
    buttons = [b["callback_data"] for row in req.last_keyboard() for b in row]
    assert len(buttons) == 16 and "st:BE" in buttons


async def test_choose_berlin_then_310_questions(bot):
    app, req, send = bot
    await send(press("st:BE"))
    assert "Berlin" in req.last_text()
    assert "310 questions (300 general + 10 for Berlin)" in req.last_text()
    await send(command("/start"))
    assert any("310 questions" in p["text"] for p in req.sent())


async def test_state_is_configurable(bot):
    app, req, send = bot
    await send(press("st:BE"))
    await send(press("st:HH"))
    assert app.bot_data["storage"].get_state(42) == "HH"
    assert "Hamburg" in req.last_text()


async def test_learn_answers_and_feedback(bot):
    app, req, send = bot
    await send(press("st:BE"))
    await send(command("/learn"))
    text = req.sent()[-1]["text"]
    assert "Aufgabe 1" in text and "1/310" in text
    assert "🇩🇪" in text and "🇬🇧" in text     # both languages, no toggle
    await send(press("p:seq:g1:3"))            # correct: Meinungsfreiheit
    assert "Richtig" in req.last_text()
    await send(press("p:seq:g1:0"))
    assert "Falsch" in req.last_text() and "the answer is 4" in req.last_text()
    await send(press("n:seq"))
    assert "Aufgabe 2" in req.sent()[-1]["text"]


async def test_picture_question_sends_photo(bot):
    app, req, send = bot
    await send(press("st:BE"))
    app.bot_data["storage"].set_next_seq(42, 300)  # BE-1, the coat of arms
    await send(command("/learn"))
    assert req.sent("sendPhoto"), "expected the coat-of-arms picture"
    assert "Welches Wappen gehört zum Bundesland Berlin?" in req.sent()[-1]["text"]


async def test_review_lists_wrong_answers(bot):
    app, req, send = bot
    await send(press("st:BE"))
    await send(press("p:rnd:g6:0"))   # wrong
    await send(command("/review"))
    assert "Aufgabe 6" in req.sent()[-1]["text"]
    await send(press("p:rev:g6:3"))   # right now
    await send(command("/review"))
    assert "Nothing to review" in req.sent()[-1]["text"]


async def test_full_mock_exam(bot):
    app, req, send = bot
    await send(press("st:BE"))
    await send(command("/exam"))
    exam: Exam = app.user_data[42]["exam"]
    assert exam.total == 33
    assert sum(q.startswith("BE-") for q in exam.question_ids) == 3
    assert "Frage 1/33" in req.sent()[-1]["text"] and "⏱ 60:00" in req.sent()[-1]["text"] \
        or "⏱ 59:5" in req.sent()[-1]["text"]
    cat = app.bot_data["catalog"]
    for pos, qid in enumerate(exam.question_ids):
        right = cat.by_id(qid).correct
        await send(press(f"e:{pos}:{right if pos < 20 else (right + 1) % 4}"))
    result = [p["text"] for p in req.sent() if p["text"].startswith("<b>Result")]
    assert result and "20/33" in result[0] and "Bestanden" in result[0]
    s = app.bot_data["storage"].stats(42, {q.id for q in cat.pool("BE")}, 17)
    assert s.exams == 1 and s.best == 20


async def test_exam_ignores_double_press_and_times_out(bot):
    app, req, send = bot
    await send(press("st:BE"))
    await send(command("/exam"))
    await send(press("e:0:1"))
    await send(press("e:0:2"))   # same question again: ignored
    exam: Exam = app.user_data[42]["exam"]
    assert exam.answers == {0: 1}
    exam.started_at -= 3601      # an hour later
    await send(press("e:1:0"))
    result = [p["text"] for p in req.sent() if p["text"].startswith("<b>Result")]
    assert result and "time is up" in result[0] and "Answered: 1/33" in result[0]


async def test_stop_and_testcenter(bot):
    app, req, send = bot
    await send(press("st:BE"))
    await send(command("/exam"))
    await send(command("/stop"))
    assert any("stopped" in p["text"] for p in req.sent())
    await send(command("/testcenter"))
    assert "oet.bamf.de" in req.sent()[-1]["text"]
