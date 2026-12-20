"""Message text for a question: German and English together on one screen."""

from __future__ import annotations

from html import escape

from .catalog import Question

MARKS = ("1", "2", "3", "4")


def question_text(q: Question, header: str = "", reveal: int | None = None,
                  chosen: int | None = None) -> str:
    """HTML for one question.

    reveal: index of the correct answer to mark, or None to hide it.
    chosen: index the user picked, marked wrong if it differs from `reveal`.
    """
    lines: list[str] = []
    top = f"<b>{escape(q.label)}</b>"
    if header:
        top += f" · {escape(header)}"
    lines.append(top)
    lines.append("")
    lines.append(f"🇩🇪 <b>{escape(q.de.question)}</b>")
    if q.en:
        lines.append(f"🇬🇧 <i>{escape(q.en.question)}</i>")
    lines.append("")
    for i, de in enumerate(q.de.answers):
        mark = MARKS[i]
        if reveal is not None:
            if i == reveal:
                mark = "✅"
            elif i == chosen:
                mark = "❌"
        lines.append(f"{mark}  {escape(de)}")
        if q.en:
            lines.append(f"      <i>{escape(q.en.answers[i])}</i>")
    return "\n".join(lines)
