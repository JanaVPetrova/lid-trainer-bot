"""Turn the BAMF PDF into data/questions.json (German text) and data/images/*.png.

    python scripts/parse_catalog.py path/to/gesamtfragenkatalog-lebenindeutschland.pdf

The BAMF PDF has no answer key, so correct answers and English translations
are merged in from data/answers.json and data/en/*.json (see README).
Answer order is kept exactly as printed in the PDF.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from lid_bot.catalog import STATES  # noqa: E402

DATA = ROOT / "data"
SOURCE_URL = (
    "https://www.bamf.de/SharedDocs/Anlagen/DE/Integration/Einbuergerung/"
    "gesamtfragenkatalog-lebenindeutschland.pdf"
)
CHECKBOXES = {"\uf0a3", "□", "☐"}  # empty box in front of every answer (Wingdings2 or Arial)
HEADER_BOTTOM = 125          # logo area
FOOTER_TOP = 750             # "Seite x von 191"
NAME_TO_CODE = {name: code for code, name in STATES.items()}


def events(doc: pymupdf.Document):
    """Yield ('line', page, y, x, text, bold) and ('img', page, bbox) in reading order."""
    for pno, page in enumerate(doc):
        items = []
        for b in page.get_text("dict")["blocks"]:
            for line in b.get("lines", []):
                spans = [s for s in line["spans"] if s["text"].strip()]
                if not spans:
                    continue
                y = line["bbox"][1]
                if y < HEADER_BOTTOM or y > FOOTER_TOP:
                    continue
                if any(s["text"].strip() in CHECKBOXES for s in spans):
                    items.append((y - 8, 0, ("box", pno, y)))  # its text can sit a few pt higher
                    spans = [s for s in spans if s["text"].strip() not in CHECKBOXES]
                    if not spans:
                        continue
                text = "".join(s["text"] for s in spans).strip()
                bold = all("Bold" in s["font"] for s in spans)
                items.append((y, 1, ("line", pno, y, line["bbox"][0], text, bold)))
        for info in page.get_image_info():
            x0, y0, x1, y1 = info["bbox"]
            if y1 < HEADER_BOTTOM:  # BAMF logo
                continue
            items.append((y0, 2, ("img", pno, info["bbox"])))
        items.sort(key=lambda t: (t[0], t[1]))
        for _, _, ev in items:
            yield ev


def join(lines: list[str]) -> str:
    out = ""
    for ln in lines:
        ln = ln.strip()
        if not out:
            out = ln
        elif out.endswith("-") and ln[:1].islower() and not out.endswith(" -"):
            out = out[:-1] + ln   # word broken across lines: "Bundes-" + "land"
        else:
            out += " " + ln
    return re.sub(r"\s+", " ", out).strip()


def parse(pdf: Path) -> dict:
    doc = pymupdf.open(pdf)
    first_page = doc[0].get_text()
    m = re.search(r"Stand:\s*(\d{2}\.\d{2}\.\d{4})", first_page)
    if not m:
        raise SystemExit("could not find 'Stand: dd.mm.yyyy' on page 1")
    stand = m.group(1)

    general: list[dict] = []
    states: dict[str, list[dict]] = {}
    section: str | None = None   # None = Teil I, else state code
    cur: dict | None = None
    target: list[str] | None = None

    def close() -> None:
        nonlocal cur
        if cur is None:
            return
        question = join(cur["q"])
        # a few questions repeat their own number: "184. Auf welcher …"
        question = re.sub(rf"^{cur['number']}\.\s*", "", question)
        credit = None
        cm = re.search(r"\s*(©.*)$", question)
        if cm:  # photo credit printed under the picture
            credit = cm.group(1).strip()
            question = question[: cm.start()].strip()
        q = {
            "id": cur["id"],
            "number": cur["number"],
            "de": {"question": question,
                   "answers": [join(a) for a in cur["a"]]},
            "_images": cur["images"],
            "_boxes": cur["boxes"],
        }
        if credit:
            q["image_credit"] = credit
        if len(q["de"]["answers"]) != 4:
            raise SystemExit(f"{cur['id']}: found {len(cur['a'])} answers")
        (general if section is None else states[section]).append(q)
        cur = None

    for ev in events(doc):
        if ev[0] == "img":
            if cur is not None:
                cur["images"].append((ev[1], ev[2]))
            continue
        if ev[0] == "box":
            if cur is None:
                raise SystemExit(f"answer box outside a question on page {ev[1] + 1}")
            cur["a"].append([])
            target = cur["a"][-1]
            cur["boxes"].append((ev[1], ev[2]))
            continue
        _, pno, y, x, text, bold = ev
        sm = re.fullmatch(r"Fragen für das Bundesland (.+)", text)
        if sm:
            close()
            section = NAME_TO_CODE[sm.group(1).strip()]
            states[section] = []
            continue
        if text in ("Teil I", "Teil II", "Allgemeine Fragen"):
            continue
        am = re.fullmatch(r"Aufgabe\s*(\d+)", text)
        if am and bold:
            close()
            n = int(am.group(1))
            qid = f"g{n}" if section is None else f"{section}-{n}"
            cur = {"id": qid, "number": n, "q": [], "a": [], "images": [], "boxes": []}
            target = cur["q"]
            continue
        if cur is None or target is None:
            continue
        if cur["images"] and not cur["a"] and re.fullmatch(r"Bild \d", text):
            continue  # labels under the pictures; they are part of the cropped image
        target.append(text)
    close()

    # Crop one image per picture question, labels included, as in the PDF.
    img_dir = DATA / "images"
    img_dir.mkdir(parents=True, exist_ok=True)
    for q in general + [q for qs in states.values() for q in qs]:
        imgs = q.pop("_images")
        boxes_y = [y for p, y in q.pop("_boxes") if p == (imgs[0][0] if imgs else -1)]
        if not imgs:
            continue
        pno = imgs[0][0]
        page = doc[pno]
        boxes = [b for p, b in imgs if p == pno]
        top = min(b[1] for b in boxes) - 6
        bottom = max(b[3] for b in boxes) + 6
        # include the "Bild n" captions just below the pictures
        for b in page.get_text("dict")["blocks"]:
            for line in b.get("lines", []):
                t = "".join(s["text"] for s in line["spans"]).strip()
                ly0, ly1 = line["bbox"][1], line["bbox"][3]
                if re.fullmatch(r"Bild \d", t) and bottom - 10 <= ly0 <= bottom + 40:
                    bottom = max(bottom, ly1 + 6)
        if boxes_y:  # stop above the answer checkboxes
            bottom = min(bottom, min(boxes_y) - 6)
        left = max(0, min(b[0] for b in boxes) - 12)
        right = min(page.rect.width, max(b[2] for b in boxes) + 12)
        clip = pymupdf.Rect(left, top, right, bottom)
        name = f"{q['id']}.jpg"
        page.get_pixmap(dpi=130, clip=clip).save(img_dir / name, jpg_quality=88)
        q["image"] = name

    return {
        "source": {
            "title": "Gesamtfragenkatalog zum Test „Leben in Deutschland“ und zum „Einbürgerungstest“",
            "stand": stand,
            "url": SOURCE_URL,
            "publisher": "Bundesamt für Migration und Flüchtlinge",
        },
        "general": general,
        "states": states,
    }


def merge(raw: dict) -> dict:
    """Add correct answers and English translations."""
    answers = json.loads((DATA / "answers.json").read_text(encoding="utf-8"))
    en: dict[str, dict] = {}
    for f in sorted((DATA / "en").glob("*.json")):
        en.update(json.loads(f.read_text(encoding="utf-8")))
    problems = []
    for q in raw["general"] + [q for qs in raw["states"].values() for q in qs]:
        if q["id"] not in answers:
            problems.append(f"{q['id']}: no answer in answers.json")
            continue
        q["correct"] = answers[q["id"]] - 1   # answers.json is 1-based like the PDF
        tr = en.get(q["id"])
        if tr:
            if len(tr["answers"]) != 4:
                problems.append(f"{q['id']}: English needs 4 answers")
            q["en"] = tr
    if problems:
        raise SystemExit("\n".join(problems))
    return raw


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf", type=Path)
    ap.add_argument("--german-only", action="store_true",
                    help="write data/questions.de.json without answers/English")
    args = ap.parse_args()
    raw = parse(args.pdf)
    if args.german_only:
        out = DATA / "questions.de.json"
    else:
        raw = merge(raw)
        out = DATA / "questions.json"
    out.write_text(json.dumps(raw, ensure_ascii=False, indent=1), encoding="utf-8")
    n_state = {k: len(v) for k, v in raw["states"].items()}
    print(f"Stand {raw['source']['stand']}: {len(raw['general'])} general, states {n_state}")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
