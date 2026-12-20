"""Telegram handlers."""

from __future__ import annotations

import logging
import os
import random
from html import escape
from pathlib import Path

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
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
from .catalog import DATA_DIR, STATES, Catalog, Question
from .exam import (
    EXAM_GENERAL,
    EXAM_SECONDS,
    EXAM_STATE,
    PASS_NATURALISATION,
    PASS_ORIENTATION,
    Exam,
    format_time,
    new_exam,
    score,
)
from .render import question_text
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


def pool(ctx: ContextTypes.DEFAULT_TYPE, state: str) -> list[Question]:
    return cat(ctx).pool(state)


def catalog_line(c: Catalog, state: str | None) -> str:
    total = len(c.general) + (len(c.states[state]) if state else 10)
    line = f"BAMF Gesamtfragenkatalog, Stand {c.stand} — {total} questions"
    if state:
        line += f" ({len(c.general)} general + 10 for {STATES[state]})"
    return line


def answer_keyboard(prefix: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton(str(i + 1), callback_data=f"{prefix}:{i}") for i in range(4)]]
    )


def state_keyboard() -> InlineKeyboardMarkup:
    items = list(STATES.items())
    rows = [
        [InlineKeyboardButton(name, callback_data=f"st:{code}") for code, name in items[i:i + 2]]
        for i in range(0, len(items), 2)
    ]
    return InlineKeyboardMarkup(rows)


async def send_question(ctx: ContextTypes.DEFAULT_TYPE, chat_id: int, q: Question,
                        header: str, markup: InlineKeyboardMarkup) -> None:
    if q.image:
        with open(DATA_DIR / "images" / q.image, "rb") as f:
            await ctx.bot.send_photo(chat_id, f, caption=q.image_credit)
    await ctx.bot.send_message(chat_id, question_text(q, header), parse_mode=HTML,
                               reply_markup=markup)


async def need_state(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> str | None:
    state = user_state(ctx, update.effective_user.id)
    if state is None:
        await update.effective_message.reply_text(
            "First choose your federal state (Bundesland):", reply_markup=state_keyboard()
        )
    return state


# -- commands -------------------------------------------------------------

HELP = (
    "/learn – all questions in catalogue order\n"
    "/random – a random question\n"
    "/review – questions you got wrong\n"
    "/exam – timed mock exam: {n} questions ({g} general + {s} state), {m} minutes\n"
    "/stop – end the running mock exam\n"
    "/stats – your progress\n"
    "/state – change your federal state\n"
    "/testcenter – the official BAMF online test, for a final check in German\n"
    "/reset – delete your progress"
)


async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    c = cat(ctx)
    state = user_state(ctx, update.effective_user.id)
    text = (
        "<b>Leben in Deutschland – Test trainer</b>\n\n"
        f"Catalogue: {escape(catalog_line(c, state))}\n"
        f"Source: {escape(c.source_url)}\n\n"
        "Questions are shown in German with an English translation underneath. "
        "Answers are in the same order as in the BAMF PDF. "
        "The English is an unofficial translation: the real test is in German only.\n\n"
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
        "Start with /learn, /random or /exam.",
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
    qs = pool(ctx, state)
    s = db(ctx).stats(update.effective_user.id, {q.id for q in qs}, PASS_NATURALISATION)
    best = f"{s.best}/{EXAM_GENERAL + EXAM_STATE}" if s.best is not None else "–"
    await update.message.reply_text(
        f"<b>{STATES[state]}</b> · {len(qs)} questions\n"
        f"Answered at least once: {s.seen}/{len(qs)}\n"
        f"Right last time: {s.mastered}\n"
        f"To review: {s.to_review} (/review)\n\n"
        f"Mock exams: {s.exams}, passed: {s.exams_passed}, best: {best}",
        parse_mode=HTML,
    )


async def cmd_reset(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    db(ctx).reset(update.effective_user.id)
    await update.message.reply_text("Your progress was deleted. Your state is kept.")


# -- practice -------------------------------------------------------------

async def ask_practice(update: Update, ctx: ContextTypes.DEFAULT_TYPE, mode: str) -> None:
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id
    state = await need_state(update, ctx)
    if not state:
        return
    qs = pool(ctx, state)
    if mode == "seq":
        pos = db(ctx).next_seq(user_id) % len(qs)
        q = qs[pos]
        header = f"{pos + 1}/{len(qs)}"
    elif mode == "rev":
        ids = db(ctx).to_review(user_id, {q.id for q in qs})
        if not ids:
            await ctx.bot.send_message(chat_id, "Nothing to review. Well done!")
            return
        q = cat(ctx).by_id(ids[0])
        header = f"review · {len(ids)} left"
    else:
        q = random.choice(qs)
        header = "random"
    await send_question(ctx, chat_id, q, header, answer_keyboard(f"p:{mode}:{q.id}"))


async def cmd_learn(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    await ask_practice(update, ctx, "seq")


async def cmd_random(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    await ask_practice(update, ctx, "rnd")


async def cmd_review(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    await ask_practice(update, ctx, "rev")


async def on_practice_answer(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    cq = update.callback_query
    _, mode, qid, choice_s = cq.data.split(":")
    choice = int(choice_s)
    user_id = update.effective_user.id
    q = cat(ctx).by_id(qid)
    ok = choice == q.correct
    db(ctx).record(user_id, qid, ok)
    if mode == "seq":
        state = user_state(ctx, user_id)
        qs = pool(ctx, state) if state else []
        ids = [x.id for x in qs]
        if qid in ids:
            db(ctx).set_next_seq(user_id, ids.index(qid) + 1)
    await cq.answer("✅ Richtig! Correct!" if ok else "❌ Falsch. Wrong.")
    verdict = "✅ Richtig – correct" if ok else f"❌ Falsch – the answer is {q.correct + 1}"
    await cq.edit_message_text(
        question_text(q, verdict, reveal=q.correct, chosen=choice),
        parse_mode=HTML,
        reply_markup=InlineKeyboardMarkup(
            [[InlineKeyboardButton("Next ▶", callback_data=f"n:{mode}")]]
        ),
    )


async def on_next(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    cq = update.callback_query
    await cq.answer()
    await cq.edit_message_reply_markup(None)
    await ask_practice(update, ctx, cq.data.split(":")[1])


# -- mock exam ------------------------------------------------------------

def _job_name(user_id: int) -> str:
    return f"exam-{user_id}"


def _cancel_jobs(ctx: ContextTypes.DEFAULT_TYPE, user_id: int) -> None:
    if ctx.job_queue is None:
        return
    for job in ctx.job_queue.get_jobs_by_name(_job_name(user_id)):
        job.schedule_removal()


async def cmd_exam(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    user_id = update.effective_user.id
    state = await need_state(update, ctx)
    if not state:
        return
    running: Exam | None = ctx.user_data.get("exam")
    if running and not running.finished and not running.timed_out():
        await update.message.reply_text(
            f"A mock exam is running ({running.position}/{running.total} answered, "
            f"{format_time(running.remaining())} left). Use /stop to end it first."
        )
        return
    if running and not running.scored:
        await finish_exam(ctx, user_id, update.effective_chat.id, timed_out=True)
    exam = new_exam(cat(ctx), state)
    ctx.user_data["exam"] = exam
    ctx.user_data["exam_state"] = state
    _cancel_jobs(ctx, user_id)
    if ctx.job_queue is not None:
        data = {"user_id": user_id, "chat_id": update.effective_chat.id}
        ctx.job_queue.run_once(on_exam_warning, EXAM_SECONDS - WARN_AT, data=data,
                               name=_job_name(user_id), user_id=user_id)
        ctx.job_queue.run_once(on_exam_timeout, EXAM_SECONDS, data=data,
                               name=_job_name(user_id), user_id=user_id)
    await update.message.reply_text(
        f"<b>Mock exam – {STATES[state]}</b>\n"
        f"{exam.total} questions ({EXAM_GENERAL} general + {EXAM_STATE} {STATES[state]}), "
        f"{EXAM_SECONDS // 60} minutes. Answers are shown at the end.\n"
        f"Pass: {PASS_NATURALISATION} correct for the Einbürgerungstest, "
        f"{PASS_ORIENTATION} for the Leben-in-Deutschland certificate.",
        parse_mode=HTML,
    )
    await ask_exam(ctx, update.effective_chat.id, exam)


async def ask_exam(ctx: ContextTypes.DEFAULT_TYPE, chat_id: int, exam: Exam) -> None:
    pos = exam.position
    q = cat(ctx).by_id(exam.question_ids[pos])
    header = f"Frage {pos + 1}/{exam.total} · ⏱ {format_time(exam.remaining())}"
    await send_question(ctx, chat_id, q, header, answer_keyboard(f"e:{pos}"))


async def on_exam_answer(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    cq = update.callback_query
    _, pos_s, choice_s = cq.data.split(":")
    pos, choice = int(pos_s), int(choice_s)
    exam: Exam | None = ctx.user_data.get("exam")
    if exam is None or exam.finished:
        await cq.answer("This exam is over.")
        await cq.edit_message_reply_markup(None)
        return
    if exam.timed_out():
        await cq.answer("Time is up.")
        await finish_exam(ctx, update.effective_user.id, update.effective_chat.id, timed_out=True)
        return
    if not exam.answer(pos, choice):
        await cq.answer("Already answered.")
        return
    await cq.answer()
    q = cat(ctx).by_id(exam.question_ids[pos])
    await cq.edit_message_text(
        question_text(q, f"Frage {pos + 1}/{exam.total} · your answer: {choice + 1}"),
        parse_mode=HTML,
    )
    if exam.finished:
        await finish_exam(ctx, update.effective_user.id, update.effective_chat.id)
    else:
        await ask_exam(ctx, update.effective_chat.id, exam)


async def cmd_stop(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    exam: Exam | None = ctx.user_data.get("exam")
    if exam is None or exam.finished:
        await update.message.reply_text("No mock exam is running.")
        return
    await finish_exam(ctx, update.effective_user.id, update.effective_chat.id, stopped=True)


async def finish_exam(ctx: ContextTypes.DEFAULT_TYPE, user_id: int, chat_id: int,
                      timed_out: bool = False, stopped: bool = False) -> None:
    exam: Exam | None = ctx.user_data.get("exam")
    if exam is None or exam.scored:
        return
    exam.finished = True
    exam.scored = True
    _cancel_jobs(ctx, user_id)
    c = cat(ctx)
    result = score(c, exam)
    used = min(exam.duration, exam.duration - exam.remaining())
    state = ctx.user_data.get("exam_state") or user_state(ctx, user_id) or "BE"
    for pos, qid in enumerate(exam.question_ids):
        if pos in exam.answers:
            db(ctx).record(user_id, qid, exam.answers[pos] == c.by_id(qid).correct)
    if not stopped:
        db(ctx).record_exam(user_id, state, result.correct, result.total, used)

    reason = " (time is up)" if timed_out else " (stopped)" if stopped else ""
    verdict = (
        "✅ Bestanden – passed (Einbürgerungstest)" if result.passed_naturalisation
        else "🟡 Enough for the Leben-in-Deutschland certificate, not for naturalisation"
        if result.passed_orientation
        else "❌ Nicht bestanden – not passed"
    )
    lines = [
        f"<b>Result{reason}: {result.correct}/{result.total}</b>",
        verdict,
        f"Answered: {result.answered}/{result.total} · time used: {format_time(used)}",
    ]
    if result.wrong_ids:
        lines += ["", "<b>Wrong or unanswered:</b>"]
        for qid in result.wrong_ids:
            q = c.by_id(qid)
            pos = exam.question_ids.index(qid)
            yours = exam.answers.get(pos)
            yours_s = str(yours + 1) if yours is not None else "–"
            lines.append(
                f"• {escape(q.label)}: {escape(q.de.question)}\n"
                f"   your answer: {yours_s} · right: {q.correct + 1}. "
                f"{escape(q.de.answers[q.correct])}"
            )
        lines += ["", "They are now in /review."]
    text = "\n".join(lines)
    for chunk in _chunks(text, 4000):
        await ctx.bot.send_message(chat_id, chunk, parse_mode=HTML)


def _chunks(text: str, size: int) -> list[str]:
    out, cur = [], ""
    for line in text.split("\n"):
        if len(cur) + len(line) + 1 > size:
            out.append(cur)
            cur = ""
        cur += line + "\n"
    if cur:
        out.append(cur)
    return out


async def on_exam_warning(ctx: ContextTypes.DEFAULT_TYPE) -> None:
    data = ctx.job.data
    exam: Exam | None = ctx.application.user_data[data["user_id"]].get("exam")
    if exam and not exam.finished:
        await ctx.bot.send_message(data["chat_id"], "⏱ 10 minutes left.")


async def on_exam_timeout(ctx: ContextTypes.DEFAULT_TYPE) -> None:
    data = ctx.job.data
    exam: Exam | None = ctx.application.user_data[data["user_id"]].get("exam")
    if exam and not exam.finished:
        await finish_exam(ctx, data["user_id"], data["chat_id"], timed_out=True)


# -- wiring ---------------------------------------------------------------

def build_app(token: str, catalog_path: Path | None = None, db_path: str = "lid_bot.sqlite3",
              persistence_path: str = "lid_bot.pickle", default_state: str | None = None
              ) -> Application:
    c = catalog_mod.load(catalog_path) if catalog_path else catalog_mod.load()
    if default_state and default_state not in STATES:
        raise ValueError(f"DEFAULT_STATE must be one of {', '.join(STATES)}")
    app = (
        Application.builder()
        .token(token)
        # Only user_data (running mock exams) is saved. bot_data holds the catalogue
        # and the database handle and must not be overwritten from the pickle.
        .persistence(PicklePersistence(
            persistence_path,
            store_data=PersistenceInput(bot_data=False, chat_data=False, callback_data=False),
        ))
        .build()
    )
    app.bot_data["catalog"] = c
    app.bot_data["storage"] = Storage(db_path)
    app.bot_data["default_state"] = default_state

    app.add_handler(CommandHandler(["start", "help"], cmd_start))
    app.add_handler(CommandHandler("state", cmd_state))
    app.add_handler(CommandHandler("learn", cmd_learn))
    app.add_handler(CommandHandler("random", cmd_random))
    app.add_handler(CommandHandler("review", cmd_review))
    app.add_handler(CommandHandler("exam", cmd_exam))
    app.add_handler(CommandHandler("stop", cmd_stop))
    app.add_handler(CommandHandler("stats", cmd_stats))
    app.add_handler(CommandHandler("testcenter", cmd_testcenter))
    app.add_handler(CommandHandler("reset", cmd_reset))
    app.add_handler(CallbackQueryHandler(on_state, pattern=r"^st:"))
    app.add_handler(CallbackQueryHandler(on_practice_answer, pattern=r"^p:"))
    app.add_handler(CallbackQueryHandler(on_next, pattern=r"^n:"))
    app.add_handler(CallbackQueryHandler(on_exam_answer, pattern=r"^e:"))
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
