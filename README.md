# LiD trainer bot

A Telegram bot for practising the German **„Leben in Deutschland“** test and the
**Einbürgerungstest** (naturalisation test).

- Uses the official BAMF catalogue, **Gesamtfragenkatalog, Stand 07.05.2025**:
  300 general questions plus 10 for each of the 16 federal states.
- **You choose your state** (Bundesland) in the bot with `/state`. You always
  practise the 310 questions that apply to you: 300 general + 10 for your state.
- **Learning rounds** of 33 random questions (30 general + 3 for your state)
  show the German question and answers, with the English translation on the
  same screen underneath, hidden in a Telegram spoiler: tap it to read it. You
  tap an answer number, see right or wrong at once, and get a summary of your
  right and wrong answers at the end. Answers are in the same order as in the
  BAMF PDF.
- **Spaced repetition** (Leitner boxes): a question you get wrong comes back in
  every round until you answer it right. After that it comes back after 1, 3,
  7, 14 and 30 days. It counts as learned once you answer it right 3 times in a
  row, days apart. Up to 70% of a round is repetition; the rest is new questions.
- **Timed mock exams** follow the real format: 33 questions (30 general + 3
  for your state) in 60 minutes, **in German only**. You pass with 17 correct
  answers for naturalisation, or 15 for the Leben-in-Deutschland certificate.
- Picture questions (coats of arms, maps, flags, photos) show the picture
  from the PDF.

## Commands

| Command | What it does |
|---|---|
| `/start` | Shows the catalogue date and question count, and asks for your state |
| `/state` | Changes your federal state |
| `/learn` | A round of 33 questions in German, with the English hidden in a spoiler underneath. Tap the number buttons 1–4 to answer and see the right answer after each one, with statistics at the end. The ⏹ Stop button under each question ends the round early |
| `/review` | A round of up to 33 due questions, weakest first: your mistakes and the questions to repeat today |
| `/exam` | Timed mock exam: 33 questions in German only, 60 minutes, reminder at 10 minutes left, results at the end. Number buttons and ⏹ Stop, as in /learn |
| `/stop` | Ends the current round or mock exam and shows the statistics |
| `/stats` | Learned / still learning / not seen / due, and mock exam results |
| `/testcenter` | Link to the official BAMF Online-Testcenter (German only) |
| `/reset` | Deletes your progress but keeps your state |

## Run it

1. Create a bot with [@BotFather](https://t.me/BotFather) and copy its token.
2. Install and start:

   ```bash
   python3 -m venv .venv && . .venv/bin/activate
   pip install -e .
   TELEGRAM_BOT_TOKEN=123456:ABC... lid-bot
   ```

   Or with Docker:

   ```bash
   docker build -t lid-bot .
   docker run -d --name lid-bot -e TELEGRAM_BOT_TOKEN=123456:ABC... -v lid-data:/data lid-bot
   ```

The bot uses long polling, so it needs no public URL or webhook.

### Settings (environment variables)

| Variable | Default | Meaning |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | – (required) | Token from @BotFather |
| `DEFAULT_STATE` | none | State for users who haven't chosen one yet, e.g. `BE`. Each user can still change it with `/state` |
| `DB_PATH` | `lid_bot.sqlite3` | SQLite file holding each user's state and progress |
| `PERSISTENCE_PATH` | `lid_bot.pickle` | Keeps running mock exams across restarts |

State codes: `BW` Baden-Württemberg, `BY` Bayern, `BE` Berlin, `BB` Brandenburg,
`HB` Bremen, `HH` Hamburg, `HE` Hessen, `MV` Mecklenburg-Vorpommern,
`NI` Niedersachsen, `NW` Nordrhein-Westfalen, `RP` Rheinland-Pfalz, `SL` Saarland,
`SN` Sachsen, `ST` Sachsen-Anhalt, `SH` Schleswig-Holstein, `TH` Thüringen.

## Deploy (Kamal + GitHub Actions)

Every push to `main` runs the tests and then deploys to a server with
[Kamal](https://kamal-deploy.org) (`.github/workflows/deploy.yml`). The image
goes to ghcr.io. The bot needs no open port or domain, only SSH to the server.

Add these repository secrets (Settings → Secrets and variables → Actions):

| Secret | Value |
|---|---|
| `DROPLET_IP` | The server's IP address |
| `SSH_PRIVATE_KEY` | Private key whose public key is in the server's `/root/.ssh/authorized_keys` |
| `TELEGRAM_BOT_TOKEN` | The token from @BotFather |

The workflow's built-in `GITHUB_TOKEN` pushes and pulls the image. To deploy
from your own machine instead, export `DROPLET_IP`, `TELEGRAM_BOT_TOKEN` and
`KAMAL_REGISTRY_PASSWORD` (a classic GitHub token with `write:packages`), then
run `kamal setup` the first time and `kamal deploy` after that.

Progress is kept in the Docker volume `lid-trainer-bot-data` on the server.

## Where the questions come from

`data/questions.json` and `data/images/` are generated from the BAMF PDF
([bamf.de](https://www.bamf.de/SharedDocs/Anlagen/DE/Integration/Einbuergerung/gesamtfragenkatalog-lebenindeutschland.pdf)):

```bash
pip install -e '.[dev]'
python scripts/parse_catalog.py gesamtfragenkatalog-lebenindeutschland.pdf
```

The parser reads the date from the PDF's title page ("Stand: 07.05.2025"),
keeps each question's wording and answer order exactly as printed, and crops
each picture question as an image.

**The BAMF PDF has no answer key**: every option has the same empty checkbox.
The correct answers in `data/answers.json` (1–4, in PDF order) were put together as follows:

1. They were matched by question and answer text against two MIT-licensed
   datasets: [leben-in-deutschland/leben-in-deutschland-app](https://github.com/leben-in-deutschland/leben-in-deutschland-app)
   and [abdullahbutt/leben-in-deutschland-test](https://github.com/abdullahbutt/leben-in-deutschland-test).
2. All 460 questions were then checked by hand. Every picture question
   (coats of arms, maps, ballot papers, occupation zones) was checked against
   the image. 22 answers were set by hand, where the datasets disagreed or
   had no match for the 2025 wording.

Before the real test, double-check these, because they may change or are uncertain:

- **Aufgabe 72 (Chancellor) and 75 (head of state)** depend on who holds the
  office. The next Federal President election is due in February 2027. If BAMF
  updates the catalogue, regenerate the data.
- **Rheinland-Pfalz Aufgabe 4** (minimum voting age in municipal elections):
  the bot accepts 18, as both datasets do. Check it in the Online-Testcenter.

The English text is an **unofficial translation**. Most of it comes from the
two datasets above; the rest is our own (see `data/en/`). The real test is in
German only.

### Spot-check against the PDF

```bash
python scripts/spot_check.py gesamtfragenkatalog-lebenindeutschland.pdf -n 10 --state BE
python scripts/spot_check.py gesamtfragenkatalog-lebenindeutschland.pdf --all
```

This picks random questions (some from your state). It checks that the
wording and answer order match the PDF text, and prints them so you can
compare them by eye. `--all` checks all 460.

### Final check

Finish with the official **BAMF Online-Testcenter**, in German, without
translations: <https://oet.bamf.de/ords/oetut/f?p=514:1:0> (or `/testcenter` in the bot).

## Development

```bash
pip install -e '.[dev]'
pytest
```

The tests cover the catalogue (300 + 16×10, every question with English and an
answer), the exam rules (30 + 3 questions, 60-minute timer, pass marks), and
the Telegram handlers. The handlers are tested end to end against a fake
Bot API, with no network needed.

## Licence

Code: MIT, see `LICENSE`. The question text and pictures are from the BAMF
catalogue. For the reused English translations, see `THIRD_PARTY_NOTICES.md`.
