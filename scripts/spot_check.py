"""Spot-check data/questions.json against the BAMF PDF.

    python scripts/spot_check.py path/to/gesamtfragenkatalog-lebenindeutschland.pdf [-n 10] [--state BE]

For random questions (always including some from your state) it finds the
question in the PDF's raw page text and checks that the wording matches and
that the four answers follow it in the same order. It prints each question
so you can also compare it by eye with the PDF.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parent.parent


def squash(s: str) -> str:
    # ignore line breaks, hyphenation at line ends and checkbox glyphs
    s = re.sub(r"[\uf000-\uf0ff□☐]", " ", s)
    s = re.sub(r"(\w)-\s*\n\s*(\w)", r"\1\2", s)
    return re.sub(r"\s+", " ", s).strip()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf", type=Path)
    ap.add_argument("-n", type=int, default=10)
    ap.add_argument("--state", default="BE")
    ap.add_argument("--seed", type=int)
    ap.add_argument("--all", action="store_true", help="check all 460 questions")
    args = ap.parse_args()

    data = json.loads((ROOT / "data" / "questions.json").read_text(encoding="utf-8"))
    doc = pymupdf.open(args.pdf)
    stand = re.search(r"Stand:\s*([\d.]+)", doc[0].get_text())
    print(f"PDF: Stand {stand.group(1) if stand else '?'} · data: Stand {data['source']['stand']}")

    # whole text of each section: Teil I, then one block per state
    full = squash("\n".join(p.get_text() for p in doc))
    parts = re.split(r"Fragen für das Bundesland ", full)
    sections = {"general": parts[0]}
    names = {
        "Baden-Württemberg": "BW", "Bayern": "BY", "Berlin": "BE", "Brandenburg": "BB",
        "Bremen": "HB", "Hamburg": "HH", "Hessen": "HE", "Mecklenburg-Vorpommern": "MV",
        "Niedersachsen": "NI", "Nordrhein-Westfalen": "NW", "Rheinland-Pfalz": "RP",
        "Saarland": "SL", "Sachsen-Anhalt": "ST", "Sachsen": "SN",
        "Schleswig-Holstein": "SH", "Thüringen": "TH",
    }
    for part in parts[1:]:
        for name, code in sorted(names.items(), key=lambda kv: -len(kv[0])):
            if part.startswith(name):
                sections[code] = part
                break

    rng = random.Random(args.seed)
    if args.all:
        picks = [("general", q) for q in data["general"]]
        picks += [(code, q) for code, qs in data["states"].items() for q in qs]
    else:
        n_state = min(10, max(2, args.n // 4))
        picks = [("general", q) for q in rng.sample(data["general"], min(300, args.n - n_state))]
        picks += [(args.state, q) for q in rng.sample(data["states"][args.state], n_state)]

    failures = 0
    for section, q in picks:
        text = sections[section]
        m = re.search(rf"Aufgabe\s*{q['number']}\b", text)
        chunk = text[m.end():] if m else ""
        nxt = re.search(r"Aufgabe\s*\d+\b", chunk)
        chunk = chunk[: nxt.start()] if nxt else chunk
        problems = []
        if not m:
            problems.append("question number not found")
        if squash(q["de"]["question"]) not in chunk:
            problems.append("question wording differs")
        pos = chunk.find(squash(q["de"]["question"]))
        pos = pos + len(q["de"]["question"]) if pos >= 0 else 0
        for i, a in enumerate(q["de"]["answers"], 1):
            found = chunk.find(squash(a), pos)
            if found < 0:
                problems.append(f"answer {i} not found in order")
                break
            pos = found + len(squash(a))
        label = q["id"]
        status = "OK " if not problems else "BAD"
        failures += bool(problems)
        if args.all and not problems:
            continue
        print(f"\n[{status}] {label}: {q['de']['question']}")
        for i, a in enumerate(q["de"]["answers"], 1):
            mark = "*" if i - 1 == q["correct"] else " "
            print(f"   {mark}{i}. {a}")
        for p in problems:
            print(f"   !! {p}")
    print(f"\n{len(picks) - failures}/{len(picks)} match the PDF (* = answer the bot accepts)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
