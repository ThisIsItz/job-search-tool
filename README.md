# AI-Powered Job Search Automation

[![CI](https://github.com/ThisIsItz/job-search-tool/actions/workflows/ci.yml/badge.svg)](https://github.com/ThisIsItz/job-search-tool/actions/workflows/ci.yml)

A personal pipeline that finds the jobs worth applying to, so I don't have
to scroll job boards. It pulls postings from company ATS APIs, job
aggregators and LinkedIn/Indeed, screens them with a cheap keyword filter
and then an LLM, and sends the good ones to my phone twice a day. A local
web board lets me review them and track my applications.

In a typical batch, **~3,000 fetched postings → ~1,100 after dedup and the
keyword filter → ~110 kept by the AI filter**, ranked by how well they
match my stack.

<img width="2532" height="1215" alt="Web review board" src="https://github.com/user-attachments/assets/679cea89-3156-4e46-af3c-74d3e0d9b30c" />

## Features

- **Many sources, one pipeline.** Greenhouse, Ashby, Lever, Workable and
  SmartRecruiters APIs; Adzuna, Remotive, RemoteOK, Jobicy and We Work
  Remotely; LinkedIn and Indeed via [JobSpy](https://github.com/speedyapply/JobSpy).
  Every source is normalized to one job shape, including annual salary.
- **Two-stage filtering.** A free keyword filter drops the obvious misses.
  Then an LLM (Gemini Decisions API) reads each remaining posting and
  answers closed questions: remote, hybrid or on-site; whether I can be
  hired from where I live; role type; seniority; stack fit (0–4); and
  required languages.
- **Same job, many countries.** Postings repeated per country (one
  employer posted the same opening in 46) are grouped into one.
- **Telegram alerts.** One message per new match, best fit first, with
  buttons to open the posting or apply. Capped per run so it never floods.
- **Review board.** A Next.js app over the same SQLite database: sort by
  stack fit or salary, filter, and track `applied / interview / rejected`
  with notes.
- **Application drafts.** Builds a grounded prompt for a cover letter and
  CV notes for one job you picked, to paste into a chat you already use.
- **Optional deep evaluation.** Claude scores fit 0–100 against a
  competency-based profile and lists concrete gaps and strengths.
- **Runs itself.** Scheduled twice a day on weekdays with launchd; failures
  are reported to Telegram.

## How it works

```mermaid
flowchart LR
    A[ATS APIs<br/>Greenhouse, Ashby, Lever…] --> F
    B[Aggregators<br/>Adzuna, Remotive, RemoteOK…] --> F
    C[LinkedIn / Indeed<br/>via JobSpy] --> F
    F[Fetch + normalize<br/>app/main.py] --> K[Keyword filter + dedup<br/>filters.py, dedup.py]
    K --> AI[AI filter<br/>Gemini Decisions API]
    AI --> G[Group same job<br/>across countries]
    G --> DB[(SQLite)]
    DB --> W[Web board<br/>Next.js]
    DB --> T[Telegram alerts]
    DB -. optional .-> E[Claude fit evaluation]
```

## Design decisions

- **Cheap filter first, LLM second.** The keyword filter only drops what's
  certain (non-technical titles, stale postings) and costs nothing. The
  LLM then reads only what survives. An earlier, stricter keyword filter
  dropped good jobs whose wording it didn't know ("Remoto", "Spain",
  "Junior UX/UI Designer", "SDE II"), so location, stack and role type
  moved to the LLM, which reads the whole posting.
- **Probabilities, not prose.** The Decisions API returns calibrated
  probabilities and a confidence per question, so rejection rules are
  plain thresholds in code. An unsure answer (e.g. a thin description that
  never mentions work mode) keeps the job instead of dropping it. Work
  mode is judged by the total probability of *not* being remote, so a
  posting split between "hybrid" and "on-site" is still rejected.
- **"Remote" isn't enough.** Most rejections are remote roles restricted to
  one country (US-only, Canada-only…). That only shows up in the text,
  which is exactly what keyword matching can't catch.
- **Group after screening, not before.** The same posting in different
  countries can have different eligibility, so each version is screened
  on its own and only the passing ones are grouped, by company, title and
  ≥80% similar description. A different description stays separate: a
  duplicate may show twice, but a distinct job is never hidden.
- **Untrusted input.** Job text is third-party content that can try to
  steer an LLM ("ignore your instructions…"), so it's wrapped and marked
  as data in every prompt.
- **Resilient scheduled runs.** Per-job commits (a crash keeps finished
  work), retries on dropped connections, waiting for Wi-Fi after the Mac
  wakes, and a Telegram notice when a run fails.
- **Privacy by default.** Personal config (profile, target companies,
  searches, API keys) is gitignored, with examples committed. Each API only
  gets the posting plus the preferences it needs. The web board only
  listens on localhost, and the bot token is scrubbed from error messages.

**Stack:** Python 3.14 (httpx, JobSpy, google-genai, anthropic), SQLite,
Next.js 16 + TypeScript, Telegram Bot API, launchd, pytest, GitHub Actions.

## Quick start

**Requirements:** Python 3.14, Node.js 22 (for the web board), and macOS
if you want the scheduled daily run.

```bash
# 1. Python environment (the scheduled run expects it at .venv)
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 2. Secrets: fill in the keys you need (see the comments in the file)
cp .env.example .env

# 3. Your own config (gitignored), from the committed templates
cp profile.example.yaml profile.yaml
cp companies.example.yaml companies.yaml
cp aggregators.example.yaml aggregators.yaml

# 4. First run, then open the board at http://localhost:3000
python -m app.main
npm --prefix web install
make web
```

### API keys

| Key | Needed for | Where to get it |
|-----|------------|-----------------|
| `GEMINI_API_KEY` | AI filter | Free at [aistudio.google.com](https://aistudio.google.com) |
| `ANTHROPIC_API_KEY` | Optional Claude evaluation and paid application drafts | [console.anthropic.com](https://console.anthropic.com) |
| `ADZUNA_APP_ID`, `ADZUNA_APP_KEY` | Only if `aggregators.yaml` has an Adzuna entry | Free at [developer.adzuna.com](https://developer.adzuna.com) |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | Daily alerts | See [Daily run](#5-daily-run-with-telegram-alerts) |

Remotive, RemoteOK, Jobicy, We Work Remotely and JobSpy (LinkedIn/Indeed)
need no key. JobSpy uses the sites' public, logged-out job search.

### Make it yours

Before the first real run, edit:

1. **`profile.yaml` → `core_stack`**: the technologies the AI filter scores
   stack fit against.
2. **`profile.yaml` → `ai_filter`**: where you can be hired, an optional
   relocation city (the only place where hybrid or on-site work is
   accepted), the languages you speak, and which role types and
   seniorities you accept.
3. **`companies.yaml`**: the companies to fetch directly from their ATS
   (format in the file's header comment).
4. **`aggregators.yaml`**: the keyword and location searches.
5. **`filters.yaml`** (committed): title exclusion keywords and the
   maximum posting age.

`profile.example.yaml` is a blank template. For a fully worked, fictional
example of how specific each evidence bullet should be, see
[`profile.sample.yaml`](profile.sample.yaml).

## Usage

Every step has an interactive `make` target that asks for the options, or
you can call the Python module with flags.

### 1. Fetch and filter (free)

```bash
python -m app.main                     # all companies + aggregators, then the AI filter
python -m app.main --company gitlab    # one company, to debug a fetcher
python -m app.main --skip-companies    # aggregators.yaml only
python -m app.main --skip-aggregators  # companies.yaml only
python -m app.main --skip-discovery    # don't add newly found companies to companies.yaml
python -m app.main --skip-ai-filter    # stop before the AI filter
make run                               # interactive
```

Results land in `data/seen_jobs.sqlite3`. When an Adzuna result turns out
to be a Greenhouse or Lever board that isn't tracked yet, the company is
appended to `companies.yaml` so future runs fetch its whole board directly.

### 2. AI filter (free tier)

Runs automatically at the end of step 1 when `GEMINI_API_KEY` is set.

```bash
python -m app.ai_filter --dry-run   # what's queued, no API calls
python -m app.ai_filter --limit 20  # screen 20 first
python -m app.ai_filter             # screen everything not screened yet
python -m app.ai_filter --rescreen  # re-screen everything, after changing the rules
make ai-filter                      # interactive
```

Preferences come from `profile.yaml`'s `ai_filter` section; thresholds are
constants at the top of `app/ai_filter.py`. Every verdict is stored with
its raw probabilities in the `ai_filter` table, so you can audit why a job
was dropped. Rejected jobs are hidden from the board and skipped by step 3.

#### Measuring the AI filter

An eval against your own judgment, on 100 jobs you label by hand: half
passes, half rejections across every rule, weighted towards the closest
calls.

```bash
python -m app.eval_ai_filter sample  # writes data/eval/ai_filter_labels.csv
# fill its should_pass column with y/n (it doesn't show the filter's verdict)
python -m app.eval_ai_filter replay  # free: current rules on the stored answers
python -m app.eval_ai_filter live    # uses Gemini quota: asks the model again
```

It reports how often the filter agrees with you and lists both kinds of
mistake: jobs it passed that you'd reject, and jobs it rejected that you'd
keep. Run `replay` after changing a threshold in `app/ai_filter.py`, and
`live` after changing the questions or the model. The sheet stays in
`data/` (gitignored) and neither mode writes to the database.

### 3. AI evaluation (optional, paid)

```bash
python -m app.ai_evaluate --dry-run   # what's queued, no cost
python -m app.ai_evaluate --limit 20  # sanity-check quality and cost first
python -m app.ai_evaluate             # score everything not scored yet
make evaluate                         # interactive
```

Scores are stored, so a job is never paid for twice.

### 4. Review on the web board

```bash
make web   # http://localhost:3000
```

The board reads and writes `data/seen_jobs.sqlite3` directly. It shows each
job's source and, when the source provides one (Adzuna, Jobicy, RemoteOK,
LinkedIn/Indeed), its annual salary, with a minimum-salary filter. A job
posted in several countries is one row with a `+N` badge. See
[`web/README.md`](web/README.md) for a custom `DB_PATH` and production
builds.

### 5. Daily run with Telegram alerts

<img width="285" alt="Telegram alerts: one message per job with location, stack fit, salary and a View job button" src="docs/telegram-alerts.jpg" />

`make daily` runs fetch → filter → AI filter, then sends one Telegram
message per job that passed, with buttons to open the posting and the
employer's apply page when known. It sends at most `MAX_JOBS_PER_RUN` (10)
per run: jobs posted today first, then jobs found since the last run, then
older unsent ones from the last `MAX_PENDING_DAYS` (7), each group best
stack fit first. Only the first
message of a run makes a sound. If a step fails, you get a failure notice
instead.

1. In Telegram, message @BotFather, send `/newbot`, and put the token in
   `.env` as `TELEGRAM_BOT_TOKEN`.
2. Send any message to your new bot, run
   `python -m app.notify_telegram --find-chat-id`, and put the number in
   `.env` as `TELEGRAM_CHAT_ID`.
3. Run `make install-daily` to schedule it at 09:00 and 18:00, Monday to
   Friday, via launchd. `make uninstall-daily` removes it.

Notes:

- Logs go to `data/logs/daily-<date>.log` and are deleted after 14 days.
- It only runs while the Mac is on. If it's asleep at those times, the run
  starts on wake, after waiting up to ~5 minutes for the network.
- Keep the repo outside `~/Documents` and `~/Desktop`: macOS blocks
  scheduled jobs from reading them.

### 6. Draft an application

```bash
python -m app.generate_application --url <job_url>        # free: writes a prompt to paste into a chat
python -m app.generate_application --url <job_url> --api  # paid: calls Claude and writes the drafts
make apply                                                # interactive
```

The free mode writes `data/applications/<company>-<title>/prompt_for_chat.md`
for you to paste into claude.ai or ChatGPT. The prompt only allows facts
from `profile.yaml`, so it never invents metrics, employers or skills.
Nothing is ever submitted for you.

### Debugging tools

```bash
python -m app.inspect_job <url>         # full stored record of one job
python -m app.inspect_job --rejected 20 # the last 20 keyword-filter rejections, and why
python -m app.refilter --dry-run        # re-run the current filters.yaml on stored jobs
```

## Makefile commands

| Command | What it does |
|---------|--------------|
| `make run` | Fetch + filter + AI filter (steps 1–2). Default target. |
| `make ai-filter` | AI filter only (step 2). |
| `make evaluate` | Claude evaluation (step 3). |
| `make web` | Review board on localhost, pointed at `data/seen_jobs.sqlite3`. |
| `make daily` | The scheduled run (step 5), non-interactive. |
| `make install-daily` / `make uninstall-daily` | Schedule or remove the daily run. |
| `make apply` | Application prompt for one job (step 6). |
| `make test` | The full test suite. |

## Project layout

```
app/
  main.py                  orchestrates fetch -> filter -> dedup -> SQLite -> AI filter
  ats_clients.py           one fetch function per ATS
  aggregator_clients.py    one fetch function per aggregator (incl. JobSpy)
  filters.py               applies filters.yaml's rules
  dedup.py                 SQLite store and queries
  ai_filter.py             Gemini Decisions API screening
  duplicates.py            groups the same job posted in several countries
  notify_telegram.py       Telegram alerts
  ai_evaluate.py           optional Claude fit scoring
  generate_application.py  cover letter / CV notes prompt for one job
  application_prompt.py    application prompt for the web board's /apply page
  discover_companies.py    appends newly found companies to companies.yaml
  eval_ai_filter.py        measures the AI filter against your own labels
  inspect_job.py           look up a stored job or recent rejections
  refilter.py              re-run current filters on already-fetched jobs
  scripts/                 one-off diagnostic and maintenance scripts
  tests/                   pytest + standalone sanity-check scripts
web/                       Next.js review board (see web/README.md)
launchd/                   template for the scheduled daily run
.github/workflows/         CI: Python tests + web type check
*.example.yaml             templates for the gitignored config files
profile.sample.yaml        fully worked, fictional profile
filters.yaml               title exclusions and maximum posting age
```

## Tests

```bash
make test
```

Runs the pytest suite plus the standalone sanity-check scripts
(`test_pipeline.py`, `test_discover_companies.py`, `test_ai_evaluate.py`).
None of them call a live API, so CI runs them on every push with no
secrets, alongside the web app's type check.

## Known limitations

- The Greenhouse, Ashby, Workable and Lever fetchers were validated
  against real responses. SmartRecruiters was built from documentation
  only, so check a new SmartRecruiters company with
  `python -m app.main --company <slug>` first.
- A failing company fetch logs a warning and the run continues.
- LinkedIn rate-limits by IP (HTTP 429) after roughly 10 pages per run; the
  other sources keep working when it does.

## Possible next steps

- Run the daily job in the cloud (e.g. GitHub Actions) instead of on a Mac,
  syncing the database back for the web board.
- Detect postings that have since closed.
- Normalize company names for cross-source dedup ("Acme Corp" vs. "Acme").
- Workday support (`*.myworkdayjobs.com`), whose POST-based search API
  paginates differently from the supported ATSes.

## License

[MIT](LICENSE)
