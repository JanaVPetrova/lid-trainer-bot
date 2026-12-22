"""Drive the real handlers through python-telegram-bot with a fake Bot API.

No network: every Bot API call goes to FakeRequest, which records it and
answers like Telegram would.
"""

import asyncio
import itertools
from html import escape
import json
import time

import pytest
from telegram import Update
from telegram.request import BaseRequest

from lid_bot.bot import build_app

USER = {"id": 42, "is_bot": False, "first_name": "Test"}
CHAT = {"id": 42, "type": "private"}
BOT = {"id": 1, "is_bot": True, "first_name": "LiD", "username": "lid_test_bot"}


class FakeRequest(BaseRequest):
    def __init__(self):
        self.calls: list[tuple[str, dict]] = []
        self._ids = itertools.count(100)
        self.fail: set[str] = set()   # methods that answer like Telegram's 400 Bad Request
        self.fail_once: set[str] = set()   # the same, for the next call only (not recorded)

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
        if name in self.fail_once:
            self.fail_once.discard(name)
            name in self.fail or self.calls.pop()
            return 400, json.dumps({"ok": False, "error_code": 400,
                                    "description": "Bad Request: test failure"}).encode()
        if name in self.fail:
            return 400, json.dumps({"ok": False, "error_code": 400,
                                    "description": "Bad Request: test failure"}).encode()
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


def summary_text(req):
    """The end-of-round summary, which may span several messages."""
    texts = [p["text"] for p in req.sent()]
    start = max(i for i, t in enumerate(texts) if "finished</b>" in t or "beendet</b>" in t)
    return "\n\n".join(texts[start:])


def keyboard(params):
    return params["reply_markup"]["inline_keyboard"]


def questions(req):
    """sendMessage calls that carry answer buttons."""
    return [p for p in req.sent() if p.get("reply_markup") and
            keyboard(p)[0][0]["callback_data"].startswith("a:")]


async def answer_all(app, req, send, right_until):
    s = app.user_data[42]["session"]
    cat = app.bot_data["catalog"]
    for pos, qid in enumerate(list(s.question_ids)):
        right = cat.by_id(qid).correct
        choice = right if pos < right_until else (right + 1) % 4
        await send(press(f"a:{s.sid}:{pos}:{choice}"))
    return s


async def test_learn_round_is_33_bilingual_questions_with_answer_buttons(bot):
    app, req, send = bot
    await send(press("st:BE"))
    await send(command("/learn"))
    s = app.user_data[42]["session"]
    assert s.kind == "learn" and s.total == 33
    assert sum(q.startswith("BE-") for q in s.question_ids) == 3
    first = questions(req)[-1]
    q = app.bot_data["catalog"].by_id(s.question_ids[0])
    assert "📘 <b>Learn</b> · 1/33" in first["text"]
    assert "🇬🇧" in first["text"] and escape(q.en.question) in first["text"]   # no toggle
    rows = keyboard(first)
    assert [b["text"] for b in rows[0]] == ["1", "2", "3", "4"]   # numbers only, one row
    assert rows[0][0]["callback_data"] == f"a:{s.sid}:0:0"
    assert len(rows) == 2 and rows[1][0]["text"] == "⏹ Stop"
    assert rows[1][0]["callback_data"] == f"x:{s.sid}"


async def test_learn_feedback_then_next_question(bot):
    app, req, send = bot
    await send(press("st:BE"))
    await send(command("/learn"))
    s = app.user_data[42]["session"]
    q = app.bot_data["catalog"].by_id(s.question_ids[0])
    await send(press(f"a:{s.sid}:0:{(q.correct + 1) % 4}"))
    edits = req.sent("editMessageText")
    assert "❌ <b>Falsch.</b>" in edits[-1]["text"]
    assert "reply_markup" not in edits[-1]                 # buttons gone after answering
    nxt = questions(req)[-1]
    assert "2/33" in nxt["text"] and "✅ 0 · ❌ 1" in nxt["text"]
    await send(press(f"a:{s.sid}:0:0"))                   # old button again: ignored
    assert len(s.answers) == 1


async def test_full_learn_round_ends_with_statistics(bot):
    app, req, send = bot
    await send(press("st:BE"))
    await send(command("/learn"))
    await answer_all(app, req, send, right_until=25)
    text = summary_text(req)
    assert "🏁 <b>Round finished</b>" in text
    assert "✅ Right       <b>25</b>" in text and "❌ Wrong       <b>8</b>" in text
    assert "🟩" in text and "76%" in text and "Bestanden" in text
    assert "<b>8.</b>" in text and "/review" in text


async def test_mistakes_come_back_in_the_next_round(bot):
    app, req, send = bot
    await send(press("st:BE"))
    await send(command("/learn"))
    s = app.user_data[42]["session"]
    cat = app.bot_data["catalog"]
    q = cat.by_id(s.question_ids[0])
    await send(press(f"a:{s.sid}:0:{(q.correct + 1) % 4}"))
    assert "comes back in your next round" in req.sent("editMessageText")[-1]["text"]
    q1 = cat.by_id(s.question_ids[1])
    await send(press(f"a:{s.sid}:1:{q1.correct}"))
    assert "Next time: tomorrow" in req.sent("editMessageText")[-1]["text"]
    for _ in range(5):                                     # every new round repeats it
        await send(command("/learn"))
        nxt = app.user_data[42]["session"]
        assert q.id in nxt.question_ids and q1.id not in nxt.question_ids
    assert "1 to repeat" in req.sent()[-2]["text"]


async def test_failed_feedback_edit_still_sends_the_next_question(bot):
    app, req, send = bot
    await send(press("st:BE"))
    await send(command("/learn"))
    s = app.user_data[42]["session"]
    q = app.bot_data["catalog"].by_id(s.question_ids[0])
    req.fail.add("editMessageText")
    await send(press(f"a:{s.sid}:0:{(q.correct + 1) % 4}"))
    toasts = [p["text"] for n, p in req.calls if n == "answerCallbackQuery"]
    assert toasts[-1] == "❌ Falsch"                       # the button stops spinning
    assert "2/33" in questions(req)[-1]["text"]           # and the round goes on


async def test_failed_save_still_sends_the_next_question(bot, monkeypatch):
    app, req, send = bot
    await send(press("st:BE"))
    await send(command("/learn"))
    s = app.user_data[42]["session"]
    q = app.bot_data["catalog"].by_id(s.question_ids[0])

    def broken(*a, **k):
        raise RuntimeError("disk full")
    monkeypatch.setattr(app.bot_data["storage"], "record", broken)
    await send(press(f"a:{s.sid}:0:{(q.correct + 1) % 4}"))
    assert "❌ <b>Falsch.</b>" in req.sent("editMessageText")[-1]["text"]
    assert "2/33" in questions(req)[-1]["text"]


async def test_unexpected_error_is_shown_to_the_user(bot):
    app, req, send = bot
    await send(press("st:BE"))
    await send(command("/learn"))
    s = app.user_data[42]["session"]
    q = app.bot_data["catalog"].by_id(s.question_ids[0])
    req.fail_once.add("sendMessage")                       # the next question cannot be sent
    await send(press(f"a:{s.sid}:0:{q.correct}"))
    await asyncio.sleep(0.05)                              # error handlers may run as tasks
    assert "Something went wrong" in req.sent()[-1]["text"]
    assert "Test failure" in req.sent()[-1]["text"]


async def test_stop_button_ends_learn_round(bot):
    app, req, send = bot
    await send(press("st:BE"))
    await send(command("/learn"))
    s = app.user_data[42]["session"]
    q = app.bot_data["catalog"].by_id(s.question_ids[0])
    await send(press(f"a:{s.sid}:0:{q.correct}"))
    await send(press(f"x:{s.sid}"))
    text = summary_text(req)
    assert "Stopped" in text and "✅ Right       <b>1</b>" in text
    assert "Not answered  <b>32</b>" in text
    n = len(req.sent())
    await send(press(f"x:{s.sid}"))                       # second tap: nothing more
    assert len(req.sent()) == n


async def test_stop_command_ends_learn_round(bot):
    app, req, send = bot
    await send(press("st:BE"))
    await send(command("/learn"))
    await send(command("/stop"))
    assert "Stopped" in req.sent()[-1]["text"]
    await send(command("/stop"))
    assert "Nothing is running" in req.sent()[-1]["text"]


async def test_random_is_gone(bot):
    app, req, send = bot
    handlers = [h for group in app.handlers.values() for h in group]
    commands = {c for h in handlers for c in getattr(h, "commands", ())}
    assert "random" not in commands
    assert {"learn", "review", "exam", "stop"} <= commands
    from lid_bot.bot import MENU, set_menu
    assert "random" not in {c for c, _ in MENU} and {c for c, _ in MENU} <= commands | {"help"}
    await set_menu(app)
    menu = req.sent("setMyCommands")[-1]["commands"]
    assert [c["command"] for c in menu] == [c for c, _ in MENU]


async def test_picture_question_sends_photo(bot):
    app, req, send = bot
    await send(press("st:BE"))
    await send(command("/learn"))
    s = app.user_data[42]["session"]
    s.question_ids[0] = "BE-1"                             # the coat of arms
    s.answers.clear()
    await send(command("/learn"))                         # new round...
    s = app.user_data[42]["session"]
    s.question_ids[1] = "BE-1"
    q0 = app.bot_data["catalog"].by_id(s.question_ids[0])
    await send(press(f"a:{s.sid}:0:{q0.correct}"))         # ...next question is BE-1
    assert req.sent("sendPhoto"), "expected the coat-of-arms picture"
    assert "Welches Wappen gehört zum Bundesland Berlin?" in questions(req)[-1]["text"]


async def test_review_round_of_wrong_answers(bot):
    app, req, send = bot
    await send(press("st:BE"))
    await send(command("/review"))
    assert "Nothing to repeat" in req.sent()[-1]["text"]
    await send(command("/learn"))
    await answer_all(app, req, send, right_until=30)       # 3 wrong
    await send(command("/review"))
    s = app.user_data[42]["session"]
    assert s.kind == "review" and s.total == 3
    assert "🔁 <b>Review</b> · 1/3" in questions(req)[-1]["text"]
    await answer_all(app, req, send, right_until=3)
    assert "🏁 <b>Review finished</b>" in req.sent()[-1]["text"]
    await send(command("/review"))
    assert "Nothing to repeat" in req.sent()[-1]["text"]


async def test_exam_is_german_only_with_answer_buttons(bot):
    app, req, send = bot
    await send(press("st:BE"))
    await send(command("/exam"))
    s = app.user_data[42]["session"]
    assert s.kind == "exam" and s.total == 33
    assert sum(q.startswith("BE-") for q in s.question_ids) == 3
    first = questions(req)[-1]
    assert "📝 <b>Prüfung</b> · Frage 1/33" in first["text"]
    assert "🇬🇧" not in first["text"]
    q = app.bot_data["catalog"].by_id(s.question_ids[0])
    assert escape(q.en.question) not in first["text"]
    rows = keyboard(first)
    assert [b["text"] for b in rows[0]] == ["1", "2", "3", "4"]
    assert rows[1][0]["text"] == "⏹ Stop"
    for a in q.de.answers:                                 # answers are in the message
        assert escape(a) in first["text"]
    await send(press(f"a:{s.sid}:0:1"))
    assert "Richtig" not in req.last_text() and "Falsch" not in req.last_text()
    assert "➡️ 2️⃣" in req.sent("editMessageText")[-1]["text"]


async def test_full_mock_exam(bot):
    app, req, send = bot
    await send(press("st:BE"))
    await send(command("/exam"))
    await answer_all(app, req, send, right_until=20)
    text = summary_text(req)
    assert "📝 <b>Prüfung beendet</b>" in text and "Bestanden" in text
    assert "✅ Right       <b>20</b>" in text
    s = app.bot_data["storage"].stats(42, {q.id for q in app.bot_data["catalog"].pool("BE")}, 17)
    assert s.exams == 1 and s.best == 20


async def test_exam_blocks_learn_and_times_out(bot):
    app, req, send = bot
    await send(press("st:BE"))
    await send(command("/exam"))
    s = app.user_data[42]["session"]
    await send(press(f"a:{s.sid}:0:1"))
    await send(press(f"a:{s.sid}:0:2"))                   # same question again: ignored
    assert s.answers == {0: 1}
    await send(command("/learn"))
    assert "mock exam is running" in req.sent()[-1]["text"]
    s.started_at -= 3601                                   # an hour later
    await send(press(f"a:{s.sid}:1:0"))
    text = summary_text(req)
    assert "Time is up" in text and "Not answered  <b>32</b>" in text


async def test_stop_button_ends_exam(bot):
    app, req, send = bot
    await send(press("st:BE"))
    await send(command("/exam"))
    s = app.user_data[42]["session"]
    await send(press(f"x:{s.sid}"))
    assert "Stopped" in summary_text(req) and s.scored
    stats = app.bot_data["storage"].stats(42, {"g1"}, 17)
    assert stats.exams == 0                                # a stopped exam is not counted


async def test_stop_exam_and_testcenter(bot):
    app, req, send = bot
    await send(press("st:BE"))
    await send(command("/exam"))
    await send(command("/stop"))
    assert "Stopped" in summary_text(req)
    await send(command("/testcenter"))
    assert "oet.bamf.de" in req.sent()[-1]["text"]


async def test_buttons_from_the_old_version_are_answered(bot):
    app, req, send = bot
    await send(press("p:seq:g1:3"))
    await send(press("e:0:1"))
    toasts = [p for n, p in req.calls if n == "answerCallbackQuery"]
    assert len(toasts) == 2 and "no longer active" in toasts[0]["text"]
