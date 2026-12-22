"""Kept so that mock exams saved by older versions (lid_bot.exam.Exam) still unpickle."""

from .session import Session as Exam

__all__ = ["Exam"]
