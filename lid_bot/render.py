"""Message text and button labels (Telegram HTML)."""

from __future__ import annotations

from html import escape

from .catalog import Catalog, Question
from .session import (
    EXAM,
    LEARN,
    PASS_NATURALISATION,
    PASS_ORIENTATION,
    Result,
    Session,
    format_time,
)

KEYCAPS = ("1️⃣", "2️⃣", "3️⃣", "4️⃣")
BUTTON_MAX = 40   # longer answers are cut on the button and listed in full in the message
INDENT = "      "


def button_label(index: int, text: str) -> str:
    if len(text) > BUTTON_MAX:
        text = text[: BUTTON_MAX - 1].rstrip() + "…"
    return f"{KEYCAPS[index]} {text}"


def has_long_answers(q: Question) -> bool:
    return any(len(a) > BUTTON_MAX for a in q.de.answers)


def _label(q: Question) -> str:
    return f"<i>{escape(q.label)}</i>"


def _question(q: Question, english: bool) -> list[str]:
    lines = [f"<b>{escape(q.de.question)}</b>"]
    if english and q.en:
        lines.append(f"🇬🇧 <i>{escape(q.en.question)}</i>")
    return lines


def _answers(q: Question, english: bool, marks: list[str] | None = None,
             bold: int | None = None, strike: int | None = None) -> list[str]:
    lines = []
    for i, de in enumerate(q.de.answers):
        text = escape(de)
        if i == bold:
            text = f"<b>{text}</b>"
        elif i == strike:
            text = f"<s>{text}</s>"
        lines.append(f"{(marks or KEYCAPS)[i]} {text}")
        if english and q.en:
            lines.append(f"{INDENT}<i>{escape(q.en.answers[i])}</i>")
    return lines


# -- learn / review --------------------------------------------------------

def _learn_title(s: Session) -> str:
    return "📘 <b>Learn</b>" if s.kind == LEARN else "🔁 <b>Review</b>"


def learn_question(q: Question, s: Session, right: int, wrong: int) -> str:
    head = f"{_learn_title(s)} · {s.position + 1}/{s.total}"
    if right or wrong:
        head += f"   ✅ {right} · ❌ {wrong}"
    return "\n".join([
        head, _label(q), "",
        *_question(q, english=True), "",
        *_answers(q, english=True), "",
        "👇 <i>Tap your answer</i>",
    ])


def next_review(card, now: float) -> str:
    """When the question comes back, for the line under the verdict."""
    if card is None:
        return ""
    if card.box == 0:
        return "🔁 <i>It comes back in your next round until you know it.</i>"
    days = max(1, round((card.due - now) / 86400))
    when = "tomorrow" if days == 1 else f"in {days} days"
    dots = "●" * card.box + "○" * (5 - card.box)
    return f"🧠 {dots} <i>Next time: {when}</i>"


def learn_feedback(q: Question, s: Session, pos: int, chosen: int,
                   card=None, now: float = 0.0) -> str:
    ok = chosen == q.correct
    marks = ["▫️"] * 4
    marks[q.correct] = "✅"
    if not ok:
        marks[chosen] = "❌"
    verdict = ("✅ <b>Richtig!</b> Correct." if ok
               else f"❌ <b>Falsch.</b> The right answer is {KEYCAPS[q.correct]}")
    return "\n".join([
        f"{_learn_title(s)} · {pos + 1}/{s.total}", _label(q), "",
        *_question(q, english=True), "",
        *_answers(q, english=True, marks=marks, bold=q.correct,
                  strike=None if ok else chosen), "",
        verdict,
        *([next_review(card, now)] if card is not None else []),
    ])


# -- exam (German only) ----------------------------------------------------

def exam_question(q: Question, s: Session, now: float | None = None) -> str:
    lines = [
        f"📝 <b>Prüfung</b> · Frage {s.position + 1}/{s.total} · ⏱ {format_time(s.remaining(now))}",
        _label(q), "",
        *_question(q, english=False),
    ]
    if has_long_answers(q):   # the buttons cut them, so list them in full
        lines += ["", *_answers(q, english=False)]
    return "\n".join(lines)


def exam_answered(q: Question, s: Session, pos: int, chosen: int) -> str:
    return "\n".join([
        f"📝 <b>Prüfung</b> · Frage {pos + 1}/{s.total}",
        _label(q), "",
        *_question(q, english=False), "",
        f"➡️ {KEYCAPS[chosen]} {escape(q.de.answers[chosen])}",
    ])


# -- end of a round --------------------------------------------------------

def progress_bar(part: int, whole: int, width: int = 10, empty: str = "🟥") -> str:
    if whole <= 0:
        return "⬜" * width
    filled = round(width * part / whole)
    return "🟩" * filled + empty * (width - filled)


def summary(cat: Catalog, s: Session, r: Result, *, stopped: bool = False,
            timed_out: bool = False, seconds_used: int | None = None) -> str:
    if s.kind == EXAM:
        title = "📝 <b>Prüfung beendet</b> · Mock exam finished"
    elif s.kind == LEARN:
        title = "🏁 <b>Round finished</b>"
    else:
        title = "🏁 <b>Review finished</b>"
    if timed_out:
        title += "\n⏰ <i>Time is up</i>"
    elif stopped:
        title += "\n⏹ <i>Stopped</i>"

    # An exam is scored out of all 33; a learn round out of the questions answered.
    base = r.total if s.kind == EXAM else r.answered
    pct = round(100 * r.correct / base) if base else 0
    lines = [title, ""]
    lines.append(f"✅ Right       <b>{r.correct}</b>")
    lines.append(f"❌ Wrong       <b>{r.wrong_count}</b>")
    if r.unanswered:
        lines.append(f"⏭ Not answered  <b>{r.unanswered}</b>")
    lines += ["", f"{progress_bar(r.correct, base)}  <b>{pct}%</b>"]
    if seconds_used is not None:
        lines.append(f"⏱ Time: {format_time(seconds_used)} of {format_time(s.duration or 0)}")

    if s.kind == EXAM or r.answered == r.total == 33:
        lines.append("")
        if r.passed_naturalisation:
            lines.append(f"🎉 <b>Bestanden!</b> {r.correct}/33. "
                         f"You need {PASS_NATURALISATION} for the Einbürgerungstest.")
        elif r.passed_orientation:
            lines.append(f"🟡 <b>{r.correct}/33</b>: enough for the Leben-in-Deutschland "
                         f"certificate ({PASS_ORIENTATION}), not for naturalisation "
                         f"({PASS_NATURALISATION}).")
        else:
            lines.append(f"❌ <b>Nicht bestanden.</b> {r.correct}/33. "
                         f"You need {PASS_NATURALISATION}.")

    # Only questions answered wrong; unanswered ones are already counted above.
    shown = [(qid, c) for qid, c in r.wrong if c is not None]
    if shown:
        lines += ["", "<b>Your mistakes</b>"]
        for n, (qid, chosen) in enumerate(shown, 1):
            q = cat.by_id(qid)
            lines += [
                f"<b>{n}.</b> {_label(q)}",
                escape(q.de.question),
                f"{INDENT}❌ {escape(q.de.answers[chosen])}",
                f"{INDENT}✅ <b>{escape(q.de.answers[q.correct])}</b>",
                "",
            ]
    if r.wrong_count:
        lines.append("Your mistakes come back in your next rounds until you know them.\n"
                     "🔁 /review practises them now · 📘 /learn starts a new round")
    else:
        lines.append("📘 /learn for a new round · 📝 /exam for a mock exam")
    return "\n".join(lines).strip()
