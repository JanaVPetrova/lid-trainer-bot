"""The official BAMF question catalogue, loaded from data/questions.json.

The JSON is produced by scripts/parse_catalog.py from the BAMF PDF
"Gesamtfragenkatalog zum Test „Leben in Deutschland“ und zum „Einbürgerungstest“".
Answer order is kept exactly as in the PDF.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

# The repo's data/ folder; set LID_DATA_DIR when the package is installed elsewhere.
DATA_DIR = Path(os.environ.get("LID_DATA_DIR") or Path(__file__).resolve().parent.parent / "data")
DEFAULT_CATALOG = DATA_DIR / "questions.json"

GENERAL_COUNT = 300
STATE_COUNT = 10

# Codes follow ISO 3166-2:DE. Names as used in the BAMF catalogue.
STATES: dict[str, str] = {
    "BW": "Baden-Württemberg",
    "BY": "Bayern",
    "BE": "Berlin",
    "BB": "Brandenburg",
    "HB": "Bremen",
    "HH": "Hamburg",
    "HE": "Hessen",
    "MV": "Mecklenburg-Vorpommern",
    "NI": "Niedersachsen",
    "NW": "Nordrhein-Westfalen",
    "RP": "Rheinland-Pfalz",
    "SL": "Saarland",
    "SN": "Sachsen",
    "ST": "Sachsen-Anhalt",
    "SH": "Schleswig-Holstein",
    "TH": "Thüringen",
}


@dataclass(frozen=True)
class Text:
    question: str
    answers: tuple[str, str, str, str]


@dataclass(frozen=True)
class Question:
    id: str            # "g42" for general, "BE-3" for state questions
    number: int        # number as printed in the PDF ("Aufgabe 42")
    state: str | None  # None for the 300 general questions
    de: Text
    en: Text | None
    correct: int       # 0..3, index into answers (PDF order)
    image: str | None  # file name in data/images, if the question has a picture
    image_credit: str | None = None

    @property
    def label(self) -> str:
        if self.state is None:
            return f"Aufgabe {self.number}"
        return f"{STATES[self.state]} · Aufgabe {self.number}"


@dataclass(frozen=True)
class Catalog:
    stand: str
    source_url: str
    general: tuple[Question, ...]
    states: dict[str, tuple[Question, ...]]

    def by_id(self, qid: str) -> Question:
        return self._index[qid]

    def pool(self, state: str) -> list[Question]:
        """The 310 questions that matter for someone in `state`."""
        return list(self.general) + list(self.states[state])

    def has_english(self) -> bool:
        return all(q.en is not None for q in self.general)

    def __post_init__(self) -> None:
        index = {q.id: q for q in self.general}
        for qs in self.states.values():
            index.update({q.id: q for q in qs})
        object.__setattr__(self, "_index", index)


def _text(raw: dict | None) -> Text | None:
    if not raw:
        return None
    answers = tuple(raw["answers"])
    if len(answers) != 4:
        raise ValueError(f"expected 4 answers, got {len(answers)}: {raw}")
    return Text(raw["question"], answers)  # type: ignore[arg-type]


def _question(raw: dict, state: str | None) -> Question:
    return Question(
        id=raw["id"],
        number=raw["number"],
        state=state,
        de=_text(raw["de"]),  # type: ignore[arg-type]
        en=_text(raw.get("en")),
        correct=raw["correct"],
        image=raw.get("image"),
        image_credit=raw.get("image_credit"),
    )


def load(path: Path = DEFAULT_CATALOG) -> Catalog:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    general = tuple(_question(q, None) for q in raw["general"])
    states = {
        code: tuple(_question(q, code) for q in qs)
        for code, qs in raw["states"].items()
    }
    cat = Catalog(
        stand=raw["source"]["stand"],
        source_url=raw["source"]["url"],
        general=general,
        states=states,
    )
    validate(cat)
    return cat


def validate(cat: Catalog) -> None:
    if len(cat.general) != GENERAL_COUNT:
        raise ValueError(f"expected {GENERAL_COUNT} general questions, got {len(cat.general)}")
    missing = set(STATES) - set(cat.states)
    if missing:
        raise ValueError(f"missing states: {sorted(missing)}")
    for code, qs in cat.states.items():
        if len(qs) != STATE_COUNT:
            raise ValueError(f"{code}: expected {STATE_COUNT} questions, got {len(qs)}")
    for q in list(cat.general) + [q for qs in cat.states.values() for q in qs]:
        if not 0 <= q.correct <= 3:
            raise ValueError(f"{q.id}: correct index out of range")
        if q.image and not (DATA_DIR / "images" / q.image).exists():
            raise ValueError(f"{q.id}: image {q.image} not found")
