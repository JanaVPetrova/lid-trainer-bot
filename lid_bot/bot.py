"""Telegram handlers."""

from __future__ import annotations

import logging
import os
import time
from html import escape
from pathlib import Path

from telegram import BotCommand, InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    PersistenceInput,
    PicklePersistence,
)

from . import catalog as catalog_mod
from .catalog import DATA_DIR, STATES, Catalog
from .render import (
    exam_answered,
    exam_question,
    learn_feedback,
    learn_question,
    progress_bar,
    summary,
)
from .session import (
    EXAM_GENERAL,
    EXAM_SECONDS,
    EXAM_STATE,
    PASS_NATURALISATION,
    PASS_ORIENTATION,
    Session,
    format_time,
    new_exam,
    new_learn,
    new_review,
    score,
)
from .storage import Storage

log = logging.getLogger(__name__)

TESTCENTER_URL = "https://oet.bamf.de/ords/oetut/f?p=514:1:0"
WARN_AT = 10 * 60  # remind when 10 minutes are left

HTML = ParseMode.HTML


# -- helpers --------------------------------------------------------------

def cat(ctx: ContextTypes.DEFAULT_TYPE) -> Catalog:
    return ctx.bot_data["catalog"]


def db(ctx: ContextTypes.DEFAULT_TYPE) -> Storage:
    return ctx.bot_data["storage"]


def user_state(ctx: ContextTypes.DEFAULT_TYPE, user_id: int) -> str | None:
    return db(ctx).get_state(user_id) or ctx.bot_data.get("default_state")


def catalog_line(c: Catalog, state: str | None) -> str:
    total = len(c.general) + (len(c.states[state]) if state else 10)
    line = f"BAMF Gesamtfragenkatalog, Stand {c.stand} — {total} questions"
    if state:
        line += f" ({len(c.general)} general + 10 for {STATES[state]})"
    return line


def state_keyboard() -> InlineKeyboardMarkup:
    items = list(STATES.items())
    rows = [
        [InlineKeyboardButton(name, callback_data=f"st:{code}") for code, name in items[i:i + 2]]
        for i in range(0, len(items), 2)
    ]
    return InlineKeyboardMarkup(rows)


def answer_keyboard(s: Session) -> InlineKeyboardMarkup:
    """Number buttons 1-4 for the answers listed in the message, and a Stop button."""
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(str(i + 1), callback_data=f"a:{s.sid}:{s.position}:{i}")
         for i in range(4)],
        [InlineKeyboardButton("⏹ Stop", callback_data=f"x:{s.sid}")],
    ])


def current(ctx: ContextTypes.DEFAULT_TYPE) -> Session | None:
    # Older versions kept a running exam under "exam"; its buttons no longer work.
    ctx.user_data.pop("exam", None)
    ctx.user_data.pop("exam_state", None)
    return ctx.user_data.get("session")


async def need_state(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> str | None:
    state = user_state(ctx, update.effective_user.id)
    if state is None:
        await update.effective_message.reply_text(
            "First choose your federal state (Bundesland):", reply_markup=state_keyboard()
        )
    return state


async def send_chunks(ctx: ContextTypes.DEFAULT_TYPE, chat_id: int, text: str) -> None:
    for chunk in _chunks(text, 4000):
        await ctx.bot.send_message(chat_id, chunk, parse_mode=HTML)


def _chunks(text: str, size: int) -> list[str]:
    """Split at blank lines where possible, so a question block is not cut in half."""
    out, cur = [], ""
    for block in text.split("\n\n"):
        if cur and len(cur) + len(block) + 2 > size:
            out.append(cur)
            cur = ""
        cur = f"{cur}\n\n{block}" if cur else block
    if cur:
        out.append(cur)
    return out


# -- commands -------------------------------------------------------------

HELP = (
    "📘 /learn – a round of {n} questions ({g} general + {s} for your state) in German, "
    "the English hidden in a spoiler, with the answer after each one\n"
    "🔁 /review – a round of the questions you got wrong\n"
    "📝 /exam – mock exam: {n} questions, German only, {m} minutes\n"
    "⏹ /stop – end the current round or exam\n"
    "📊 /stats – your progress\n"
    "🗺 /state – change your federal state\n"
    "🏛 /testcenter – the official BAMF online test, for a final check\n"
    "🗑 /reset – delete your progress"
)


async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    c = cat(ctx)
    state = user_state(ctx, update.effective_user.id)
    text = (
        "<b>Leben in Deutschland – Test trainer</b>\n\n"
        f"Catalogue: {escape(catalog_line(c, state))}\n"
        f"Source: {escape(c.source_url)}\n\n"
        "Answers are in the same order as in the BAMF PDF. The English is an unofficial "
        "translation: the real test is in German only.\n\n"
        + HELP.format(n=EXAM_GENERAL + EXAM_STATE, g=EXAM_GENERAL, s=EXAM_STATE,
                      m=EXAM_SECONDS // 60)
    )
    await update.message.reply_text(text, parse_mode=HTML, disable_web_page_preview=True)
    if state is None:
        await update.message.reply_text(
            "Choose your federal state (Bundesland):", reply_markup=state_keyboard()
        )
    else:
        await update.message.reply_text(
            f"Your state: <b>{STATES[state]}</b>. Change it with /state.", parse_mode=HTML
        )


async def cmd_state(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text("Choose your federal state (Bundesland):",
                                    reply_markup=state_keyboard())


async def on_state(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    code = q.data.split(":", 1)[1]
    if code not in STATES:
        await q.answer()
        return
    db(ctx).set_state(update.effective_user.id, code)
    await q.answer(STATES[code])
    await q.edit_message_text(
        f"State set to <b>{STATES[code]}</b>.\n{escape(catalog_line(cat(ctx), code))}\n\n"
        "Start with /learn or /exam.",
        parse_mode=HTML,
    )


async def cmd_testcenter(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        "Final check: the official BAMF Online-Testcenter runs the same test in German, "
        f"with no translation.\n{TESTCENTER_URL}",
        disable_web_page_preview=True,
    )


async def cmd_stats(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    state = await need_state(update, ctx)
    if not state:
        return
    qs = cat(ctx).pool(state)
    s = db(ctx).stats(update.effective_user.id, {q.id for q in qs}, PASS_NATURALISATION)
    best = f"{s.best}/{EXAM_GENERAL + EXAM_STATE}" if s.best is not None else "–"
    await update.message.reply_text(
        f"📊 <b>{STATES[state]}</b> · {len(qs)} questions\n\n"
        f"{progress_bar(s.learned, len(qs), empty='⬜')}\n"
        f"🧠 Learned: <b>{s.learned}</b>  <i>(right 3× in a row, days apart)</i>\n"
        f"📖 Still learning: <b>{s.learning}</b>\n"
        f"🆕 Not seen yet: <b>{len(qs) - s.seen}</b>\n"
        f"🔁 Due now: <b>{s.due}</b> (/review)\n\n"
        f"📝 Mock exams: <b>{s.exams}</b> · passed: <b>{s.exams_passed}</b> · best: <b>{best}</b>",
        parse_mode=HTML,
    )


async def cmd_reset(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    db(ctx).reset(update.effective_user.id)
    await update.message.reply_text("Your progress was deleted. Your state is kept.")


# -- rounds: learn, review, exam -------------------------------------------

def _job_name(user_id: int) -> str:
    return f"exam-{user_id}"


def _cancel_jobs(ctx: ContextTypes.DEFAULT_TYPE, user_id: int) -> None:
    if ctx.job_queue is None:
        return
    for job in ctx.job_queue.get_jobs_by_name(_job_name(user_id)):
        job.schedule_removal()


async def _can_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> bool:
    """A running exam blocks new rounds; a running learn round is simply replaced."""
    s = current(ctx)
    if s and s.is_exam and s.active():
        await update.message.reply_text(
            f"📝 A mock exam is running ({s.position}/{s.total} answered, "
            f"{format_time(s.remaining())} left). Use /stop to end it first."
        )
        return False
    if s and s.is_exam and not s.scored:   # timed out while nobody was looking
        await finish(ctx, update.effective_user.id, update.effective_chat.id, timed_out=True)
    return True


async def cmd_learn(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    state = await need_state(update, ctx)
    if not state or not await _can_start(update, ctx):
        return
    c = cat(ctx)
    now = time.time()
    s = new_learn(c, state, now=now, cards=db(ctx).cards(update.effective_user.id))
    ctx.user_data["session"] = s
    due = len(db(ctx).due(update.effective_user.id, set(s.question_ids), now))
    mix = (f"{due} to repeat, {s.total - due} new or random" if due
           else f"{EXAM_GENERAL} general + {EXAM_STATE} {STATES[state]}")
    await update.message.reply_text(
        f"📘 <b>New round</b> · {s.total} questions ({mix})\n"
        "You see the answer after each question. Questions you get wrong come back "
        "more often until you know them. Tap ⏹ Stop to end the round early.",
        parse_mode=HTML,
    )
    await ask(ctx, update.effective_chat.id, s)


async def cmd_review(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    state = await need_state(update, ctx)
    if not state or not await _can_start(update, ctx):
        return
    pool = {q.id for q in cat(ctx).pool(state)}
    wrong = db(ctx).to_review(update.effective_user.id, pool)
    if not wrong:
        await update.message.reply_text(
            "🎉 Nothing to repeat right now: no mistakes and nothing due. Try /learn.")
        return
    s = new_review(wrong[:33], state)   # weakest first
    ctx.user_data["session"] = s
    more = f" (the {s.total} weakest of {len(wrong)})" if len(wrong) > s.total else ""
    await update.message.reply_text(
        f"🔁 <b>Review</b> · {s.total} questions that are due: your mistakes and "
        f"questions to repeat today{more}.",
        parse_mode=HTML,
    )
    await ask(ctx, update.effective_chat.id, s)


async def cmd_exam(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    user_id = update.effective_user.id
    state = await need_state(update, ctx)
    if not state or not await _can_start(update, ctx):
        return
    s = new_exam(cat(ctx), state)
    ctx.user_data["session"] = s
    _cancel_jobs(ctx, user_id)
    if ctx.job_queue is not None:
        data = {"user_id": user_id, "chat_id": update.effective_chat.id, "sid": s.sid}
        ctx.job_queue.run_once(on_exam_warning, EXAM_SECONDS - WARN_AT, data=data,
                               name=_job_name(user_id), user_id=user_id)
        ctx.job_queue.run_once(on_exam_timeout, EXAM_SECONDS, data=data,
                               name=_job_name(user_id), user_id=user_id)
    await update.message.reply_text(
        f"📝 <b>Prüfung – {STATES[state]}</b>\n"
        f"{s.total} Fragen ({EXAM_GENERAL} allgemein + {EXAM_STATE} {STATES[state]}), "
        f"{EXAM_SECONDS // 60} Minuten. German only, as in the real test; "
        "results at the end.\n"
        f"Pass: {PASS_NATURALISATION} correct for the Einbürgerungstest, "
        f"{PASS_ORIENTATION} for the Leben-in-Deutschland certificate. ⏹ Stop ends it.",
        parse_mode=HTML,
    )
    await ask(ctx, update.effective_chat.id, s)


async def ask(ctx: ContextTypes.DEFAULT_TYPE, chat_id: int, s: Session) -> None:
    """Send the current question of a round."""
    q = cat(ctx).by_id(s.question_ids[s.position])
    if q.image:
        with open(DATA_DIR / "images" / q.image, "rb") as f:
            await ctx.bot.send_photo(chat_id, f, caption=q.image_credit)
    if s.is_exam:
        text = exam_question(q, s)
    else:
        text = learn_question(q, s, *s.correct_so_far(cat(ctx)))
    await ctx.bot.send_message(chat_id, text, parse_mode=HTML,
                               reply_markup=answer_keyboard(s))


async def on_answer(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    cq = update.callback_query
    _, sid, pos_s, choice_s = cq.data.split(":")
    pos, choice = int(pos_s), int(choice_s)
    user_id, chat_id = update.effective_user.id, update.effective_chat.id
    s = current(ctx)
    if s is None or s.sid != sid or s.scored:
        await cq.answer("This round is over.")
        await cq.edit_message_reply_markup(None)
        return
    if s.timed_out():
        await cq.answer("⏰ Time is up.")
        await cq.edit_message_reply_markup(None)
        await finish(ctx, user_id, chat_id, timed_out=True)
        return
    if not s.answer(pos, choice):
        await cq.answer("Already answered.")
        return
    q = cat(ctx).by_id(s.question_ids[pos])
    ok = choice == q.correct
    # Acknowledge the tap first, so the button never keeps spinning, and keep going if
    # saving or editing fails: the next question must always be sent.
    await _safe(cq.answer(None if s.is_exam else "✅ Richtig!" if ok else "❌ Falsch"),
                "answering the button")
    if s.is_exam:
        await _safe(cq.edit_message_text(exam_answered(q, s, pos, choice), parse_mode=HTML),
                    "showing the exam answer")
    else:
        now = time.time()
        card = None
        try:
            card = db(ctx).record(user_id, q.id, ok, now)
        except Exception:
            log.exception("could not save the answer to %s for user %s", q.id, user_id)
        await _safe(cq.edit_message_text(learn_feedback(q, s, pos, choice, card, now),
                                         parse_mode=HTML),
                    f"showing feedback for {q.id} (choice {choice}, correct {q.correct})")
    if s.finished:
        await finish(ctx, user_id, chat_id)
    else:
        await ask(ctx, chat_id, s)


async def _safe(call, what: str) -> bool:
    """Await a Bot API call; log a failure instead of stopping the handler."""
    try:
        await call
        return True
    except Exception:
        log.exception("failed: %s", what)
        return False


async def on_error(update: object, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    """Log every unhandled error with its traceback and tell the user something went wrong."""
    log.error("error while handling an update", exc_info=ctx.error)
    if not isinstance(update, Update):
        return
    err = f"{type(ctx.error).__name__}: {ctx.error}"[:300]
    if update.callback_query:
        await _safe(update.callback_query.answer("⚠️ Something went wrong"), "error toast")
    if update.effective_chat:
        await _safe(ctx.bot.send_message(
            update.effective_chat.id,
            f"⚠️ Something went wrong. Please tell the bot's owner:\n<code>{escape(err)}</code>\n"
            "/learn or /exam starts again.",
            parse_mode=HTML,
        ), "error message")


async def on_stop_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    cq = update.callback_query
    sid = cq.data.split(":", 1)[1]
    s = current(ctx)
    await cq.answer()
    await cq.edit_message_reply_markup(None)
    if s is None or s.sid != sid or s.scored:
        return
    await finish(ctx, update.effective_user.id, update.effective_chat.id, stopped=True)


async def cmd_stop(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    s = current(ctx)
    if s is None or s.scored:
        await update.message.reply_text("Nothing is running. Start with /learn or /exam.")
        return
    await finish(ctx, update.effective_user.id, update.effective_chat.id,
                 stopped=not s.timed_out(), timed_out=s.timed_out())


async def finish(ctx: ContextTypes.DEFAULT_TYPE, user_id: int, chat_id: int,
                 timed_out: bool = False, stopped: bool = False) -> None:
    """End the current round and send its summary (once)."""
    s = current(ctx)
    if s is None or s.scored:
        return
    s.finished = True
    s.scored = True
    c = cat(ctx)
    result = score(c, s)
    used = None
    if s.is_exam:
        _cancel_jobs(ctx, user_id)
        used = min(s.duration, s.duration - s.remaining())
        # Exam answers count for /review and /stats only once the exam is over.
        for pos, qid in enumerate(s.question_ids):
            if pos in s.answers:
                db(ctx).record(user_id, qid, s.answers[pos] == c.by_id(qid).correct)
        if not stopped:
            state = s.state or user_state(ctx, user_id) or "BE"
            db(ctx).record_exam(user_id, state, result.correct, result.total, used)
    text = summary(c, s, result, stopped=stopped, timed_out=timed_out, seconds_used=used)
    await send_chunks(ctx, chat_id, text)


async def on_exam_warning(ctx: ContextTypes.DEFAULT_TYPE) -> None:
    data = ctx.job.data
    s: Session | None = ctx.application.user_data[data["user_id"]].get("session")
    if s and s.sid == data["sid"] and not s.finished:
        await ctx.bot.send_message(data["chat_id"], "⏱ Noch 10 Minuten. 10 minutes left.")


async def on_exam_timeout(ctx: ContextTypes.DEFAULT_TYPE) -> None:
    data = ctx.job.data
    s: Session | None = ctx.application.user_data[data["user_id"]].get("session")
    if s and s.sid == data["sid"] and not s.scored:
        await finish(ctx, data["user_id"], data["chat_id"], timed_out=True)


async def on_old_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    """Buttons from messages sent by an older version of the bot."""
    cq = update.callback_query
    await cq.answer("This button is no longer active. Start again with /learn or /exam.")
    await cq.edit_message_reply_markup(None)


# -- wiring ---------------------------------------------------------------

MENU = [
    ("learn", "Round of 33 questions, English in a spoiler"),
    ("review", "Practise your wrong answers"),
    ("exam", "Mock exam: 33 questions, German only, 60 min"),
    ("stop", "End the current round or exam"),
    ("stats", "Your progress"),
    ("state", "Change your federal state"),
    ("testcenter", "Official BAMF online test"),
    ("reset", "Delete your progress"),
    ("help", "What this bot does"),
]


async def set_menu(app: Application) -> None:
    """Replace the command menu in Telegram (this also drops /random from older versions)."""
    try:
        await app.bot.set_my_commands([BotCommand(c, d) for c, d in MENU])
    except Exception:   # the menu is cosmetic; never fail startup over it
        log.exception("could not set the command menu")


def build_app(token: str, catalog_path: Path | None = None, db_path: str = "lid_bot.sqlite3",
              persistence_path: str = "lid_bot.pickle", default_state: str | None = None
              ) -> Application:
    c = catalog_mod.load(catalog_path) if catalog_path else catalog_mod.load()
    if default_state and default_state not in STATES:
        raise ValueError(f"DEFAULT_STATE must be one of {', '.join(STATES)}")
    app = (
        Application.builder()
        .token(token)
        # Only user_data (running rounds) is saved. bot_data holds the catalogue
        # and the database handle and must not be overwritten from the pickle.
        .persistence(PicklePersistence(
            persistence_path,
            store_data=PersistenceInput(bot_data=False, chat_data=False, callback_data=False),
        ))
        .post_init(set_menu)
        .build()
    )
    app.bot_data["catalog"] = c
    app.bot_data["storage"] = Storage(db_path)
    app.bot_data["default_state"] = default_state

    app.add_handler(CommandHandler(["start", "help"], cmd_start))
    app.add_handler(CommandHandler("state", cmd_state))
    app.add_handler(CommandHandler("learn", cmd_learn))
    app.add_handler(CommandHandler("review", cmd_review))
    app.add_handler(CommandHandler("exam", cmd_exam))
    app.add_handler(CommandHandler("stop", cmd_stop))
    app.add_handler(CommandHandler("stats", cmd_stats))
    app.add_handler(CommandHandler("testcenter", cmd_testcenter))
    app.add_handler(CommandHandler("reset", cmd_reset))
    app.add_handler(CallbackQueryHandler(on_state, pattern=r"^st:"))
    app.add_handler(CallbackQueryHandler(on_answer, pattern=r"^a:"))
    app.add_handler(CallbackQueryHandler(on_stop_button, pattern=r"^x:"))
    app.add_handler(CallbackQueryHandler(on_old_button))
    app.add_error_handler(on_error)
    return app


def main() -> None:
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        raise SystemExit("Set TELEGRAM_BOT_TOKEN (from @BotFather).")
    app = build_app(
        token,
        db_path=os.environ.get("DB_PATH", "lid_bot.sqlite3"),
        persistence_path=os.environ.get("PERSISTENCE_PATH", "lid_bot.pickle"),
        default_state=os.environ.get("DEFAULT_STATE") or None,
    )
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
