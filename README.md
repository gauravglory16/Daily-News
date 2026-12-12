# GLOBAL DAILY INTELLIGENCE

*Your Daily Briefing on Politics, Technology, Science, Business & the World.*

An automated news intelligence system that collects the last 24 hours of news from
reputable sources worldwide, uses Claude to select, verify and analyse the most
important developments, and emails you a newspaper-style briefing every morning at
about **7:00 AM Sydney/Melbourne time**. It runs entirely on GitHub Actions, so your
computer doesn't need to be on.

- **Coverage:** Australia (with Victoria), Nepal, the United States and the rest of the world, in 13 sections.
- **Every story** has: headline, country/region, category, event date vs publication date, what happened,
  background, why it matters, impacts, implications for Australia/Nepal/US, what happens next, an
  impact rating with its reason, a verification label, and working source links.
- **Front page:** executive summary, top 5 developments, the biggest issue to monitor, key statistics
  (each with date and source), Technology Watch, what to watch today and upcoming events.
- **Memory:** articles already sent are never sent again as new; important ongoing stories are tracked
  so later editions say *what has changed*.

See a rendered example: [`examples/sample_newsletter.html`](examples/sample_newsletter.html)
(download it and open it in a browser). **All of its content is fictional sample data.**

---

## 1. Architecture

```
            ┌──────────── GitHub Actions (daily cron + manual "Run workflow") ────────────┐
            │                                                                             │
 RSS feeds ─┤                                                                             │
 GDELT API ─┼─► 1 Collect ─► 2 De-duplicate ─► 3 Select (Claude) ─► 4 Fetch article text  │
 NewsAPI* ──┤   news_collector   news_deduplicator   news_analyser       article_fetcher    │
            │                                                                             │
            │   ─► 5 Write each section (Claude) ─► 6 Validate links ─► 7 Front page (Claude)│
            │        news_analyser                   source_validator      news_analyser   │
            │                                                                             │
            │   ─► 8 Render HTML + text (Jinja2) ─► 9 Email (Gmail SMTP) ─► 10 Save history │
            │        newsletter_generator              email_sender          history → git  │
            └─────────────────────────────────────────────────────────────────────────────┘
                                         * optional
```

**How fabrication is prevented.** Claude never writes URLs. Every article gets an id, the model refers to
sources only by id, and the code maps ids back to the URLs that were actually collected. Anything the model
returns that doesn't match a collected article (an invented id, URL, statistic source or story reference)
is discarded. Links are then checked over HTTP; dead links are removed, and a story with no working link is
dropped. The model is instructed to use only the supplied article text, to attribute claims, to separate
event dates from publication dates, and to mark single-source or developing stories.

**Pluggable providers.** News sources (`src/news_collector.py`, `SOURCE_REGISTRY`), the AI provider
(`src/providers/`) and the email provider (`src/email_sender.py`, `get_sender`) are each behind a small
interface, so any of them can be swapped without touching the rest.

| File | Purpose |
|---|---|
| `src/main.py` | Pipeline entry point and CLI |
| `src/news_collector.py` | RSS/Atom, GDELT DOC API, NewsAPI collectors |
| `src/news_deduplicator.py` | URL canonicalisation, near-duplicate headlines, already-sent filter |
| `src/article_fetcher.py` | Article body extraction (trafilatura) and official-source links |
| `src/news_analyser.py` | The three Claude stages (selection, writing, editorial) |
| `src/prompts.py` | Prompts and JSON schemas |
| `src/providers/` | AI provider interface + Claude implementation |
| `src/source_validator.py` | URL safety and link checking |
| `src/newsletter_generator.py` | Builds and renders the newsletter |
| `src/email_sender.py` | SMTP (Gmail) and file email providers |
| `src/history.py` | Processed articles, story tracker, run history |
| `src/schedule_guard.py` | Daylight-saving time guard |
| `src/notify_failure.py` | Failure alert emails |
| `templates/newsletter.html` / `.txt` | Email templates (HTML + plain-text alternative) |
| `config/settings.yaml` | All settings (sections, models, sources, schedule, email) |
| `config/feeds.yaml` | RSS feed list |
| `data/*.json` | History, committed back to the repo after each run |
| `.github/workflows/daily_news.yml` | Daily automation |
| `.github/workflows/tests.yml` | Unit tests on every push |

---

## 2. Setup (about 15 minutes)

### Step 1 - Get an Anthropic API key
1. Sign in at <https://platform.claude.com> (create an account if needed) and add a payment method / credits.
2. Go to **API Keys → Create Key**, and copy the key (starts with `sk-ant-`).

### Step 2 - Create a Gmail App Password
Gmail requires an App Password for SMTP; your normal password will not work.
1. Turn on **2-Step Verification** for the Google account that will send the email:
   <https://myaccount.google.com/security>.
2. Open <https://myaccount.google.com/apppasswords>, create an app password named e.g. "Daily News",
   and copy the 16-character password (spaces don't matter).

You can send from and to the same Gmail address.

### Step 3 - (Optional) NewsAPI key
The system works well with RSS + GDELT alone (both free). If you want NewsAPI too, register at
<https://newsapi.org>. Note the free Developer plan has limits (around 100 requests/day, delayed
articles, and terms that restrict production use), so check that it suits you.

### Step 4 - Add GitHub Secrets
In your repository: **Settings → Secrets and variables → Actions → New repository secret**. Add:

| Secret | Required | Value |
|---|---|---|
| `ANTHROPIC_API_KEY` | yes | your Anthropic key |
| `SENDER_EMAIL` | yes | the Gmail address that sends |
| `SENDER_EMAIL_PASSWORD` | yes* | the 16-character App Password (*or name it `APP_PASSWORD`) |
| `RECIPIENT_EMAIL` | yes | where the briefing goes (comma-separate several addresses) |
| `NEWS_API_KEY` | no | NewsAPI key |
| `NOTIFY_EMAIL` | no | where failure alerts go (defaults to `RECIPIENT_EMAIL`) |

Secrets are never printed: GitHub masks them, and the app also redacts them from its own logs and alerts.

### Step 5 - Allow the workflow to save history
**Settings → Actions → General → Workflow permissions → Read and write permissions → Save.**
(The workflow commits `data/*.json` so tomorrow's run knows what was already sent.)

### Step 6 - Test the email (no AI cost)
**Actions → Daily News Briefing → Run workflow**, tick **"Send the fictional SAMPLE newsletter"**, and run.
Within a minute or two you should receive an email marked *[SAMPLE]*. If not, open the run's logs.

### Step 7 - Run a real edition
**Run workflow** again with no boxes ticked. A full run takes roughly 5-15 minutes. The HTML and the log are
also saved as a downloadable artifact on the run page. After that it runs by itself every morning.

---

## 3. Schedule and daylight saving time

GitHub's cron runs in UTC only, and Sydney/Melbourne switch between AEST (UTC+10) and AEDT (UTC+11).
The workflow therefore has **two** daily triggers, at 19:30 and 20:30 UTC. A guard step
(`src/schedule_guard.py`) converts the trigger time to `Australia/Sydney` for that day and lets only the one
that equals **06:30 local** proceed. The pipeline starts at 06:30 and the email typically arrives around
7:00 AM. This works on DST changeover days too, and is covered by tests that check every day of the year.

To change the time, edit `schedule.run_local_time` in `config/settings.yaml` **and** both cron lines (they must
be the same local time in AEDT and AEST respectively). Note that GitHub may start scheduled jobs late during
busy periods (often 5-30 minutes); the guard uses the intended time, so a late start still runs. A safety
check also prevents a second email on the same day (use **"Send even if already sent"** to override).

GitHub disables scheduled workflows in repositories with no activity for 60 days. The daily history commit
counts as activity, so this shouldn't happen, but if the schedule ever stops, re-enable it under **Actions**.

---

## 4. Manual runs

**Actions → Daily News Briefing → Run workflow** offers:

- **Send even if already sent** - generate and send another edition today.
- **Dry run** - build the newsletter without emailing; download it from the run's artifacts.
- **Send the fictional SAMPLE newsletter** - tests delivery and the template, no AI cost.
- **News window in hours** - e.g. `48` after a long weekend (1-168).

### Running locally

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env            # fill it in; never commit .env
set -a; source .env; set +a

python -m src.main --sample --dry-run   # renders output/sample-newsletter.html
python -m src.main --check-feeds        # shows which RSS feeds work
python -m src.main --dry-run            # full pipeline, no email, history unchanged
python -m src.main                      # full run and send
python -m pytest -q                     # tests
```

---

## 5. Customising

Everything lives in `config/settings.yaml` and `config/feeds.yaml`:

- **Sections and story targets** (`sections`): titles, scope descriptions and min/max targets. Targets are
  guides; the AI sends fewer stories when news is thin.
- **Lookback window** (`newsletter.lookback_hours`, default 24).
- **Feeds** (`config/feeds.yaml`): add/remove feeds, or set `enabled: false`.
- **GDELT / NewsAPI queries** (`collection.providers`).
- **Source tiers** (`source_tiers`): which outlets are preferred when the same story appears several times.
- **Official domains** (`validation.official_domain_suffixes`): government, central bank, journal and
  advisory domains whose links inside articles are offered as primary sources.
- **Models and effort** (`ai.stages`): each stage's model, effort level and output limit.
- **Technology Watch companies** (`technology_watch`).
- **Email** (`email`): SMTP host/port. For a non-Gmail provider change the host, port and `use_ssl`.

### Switching providers
- **AI:** add `src/providers/<name>_provider.py` implementing `AIProvider.generate_json`, register it in
  `src/providers/__init__.py`, and set `ai.provider`.
- **News:** subclass `NewsSource` in `src/news_collector.py` and add it to `SOURCE_REGISTRY`.
- **Email:** subclass `EmailSender` and register it in `get_sender` (e.g. an API-based service).

---

## 6. Costs

- GitHub Actions: free for this usage (one ~10-minute job a day).
- RSS, GDELT: free. NewsAPI: optional.
- Claude API: the only meaningful cost. With the default `claude-opus-5-5` at `medium` effort, expect
  roughly **US$1-2.50 per day** depending on how much news there is. Each run logs its token use and an
  estimated cost (see the run summary and `data/run_history.json`).
  To roughly halve it, set the stages' `model` to `claude-sonnet-5-5`; lowering `effort` to `low`,
  `ai.max_candidates_for_selection`, `ai.max_articles_per_story` or `fetching.max_chars_per_article`
  also reduces cost. Set a monthly spend limit in the Anthropic Console as a safeguard.

---

## 7. Reliability and security

- **Retries:** feeds, GDELT, NewsAPI, link checks and SMTP retry with exponential backoff; the Anthropic SDK
  retries rate limits and server errors; an unusable AI response is retried once.
- **Rate limits:** GDELT requests are spaced 6 seconds apart; feeds are fetched with modest concurrency.
- **Graceful degradation:** a failing feed or provider is logged and skipped. If one section fails, the rest
  are still sent with a notice. If the AI is completely unavailable, a clearly labelled headline-only digest
  from trusted outlets is sent instead, and you get a failure alert.
- **Failure alerts:** any failure emails you a short alert with the reason and a link to the run logs
  (secrets redacted). GitHub also emails the repository owner when a workflow fails (configurable in your
  GitHub notification settings).
- **No duplicates:** one edition per Sydney date unless forced; previously sent articles are excluded for
  21 days (`dedup.history_retention_days`).
- **History:** `data/run_history.json` (every run, status, counts, AI usage and cost),
  `data/processed_articles.json`, `data/story_tracker.json`.
- **Secrets:** only via GitHub Secrets / environment variables; redacted from logs; NewsAPI key sent in a
  header rather than the URL. Workflow inputs are passed as environment variables, never interpolated into
  shell commands.
- **URLs:** only http(s) links to public hostnames; IPs, localhost, credentials-in-URL and shorteners are
  rejected.

---

## 8. Things to know

- **Feed URLs change over time.** The feed list uses publishers' official RSS URLs, but some may move or
  stop. Run `python -m src.main --check-feeds` (or check the "failed sources" line in each run summary)
  and disable or replace failing feeds in `config/feeds.yaml`. Reuters and AP don't offer public RSS
  feeds; their stories are discovered through GDELT.
- **Paywalls** (FT, NYT, The Australian, etc.): headlines and summaries are used when the full text can't
  be read; links are marked "may require subscription".
- **Gmail clipping:** Gmail truncates emails over ~102 KB with a "View entire message" link (it still opens
  inside Gmail). A full HTML copy is attached to every email as a backup.
- **AI output can be wrong.** The system is designed to minimise errors (source-only writing, id-based
  citations, link validation), but always check the original source before acting on anything important.
  Impact ratings are editorial judgements.

---

## 9. Troubleshooting

| Symptom | Fix |
|---|---|
| `SMTP login failed` | Use a Gmail **App Password**, and check `SENDER_EMAIL` matches that Google account. |
| `Missing required secrets` | Add the named secret (Step 4). Names are case-sensitive. |
| `Anthropic API key was rejected` | Recreate the key and update `ANTHROPIC_API_KEY`; check your credit balance. |
| No email but the run succeeded | Check Spam; check `RECIPIENT_EMAIL`; check the run summary status (`skipped_already_sent`?). |
| Scheduled run "skipped" | Normal: one of the two daily triggers always skips (see §3). |
| History commit failed | Enable read and write workflow permissions (Step 5). |
| Many failed sources | Run `--check-feeds` and update `config/feeds.yaml`. |

---

## 10. Project structure

```
.
├── .github/workflows/
│   ├── daily_news.yml          # daily schedule, manual dispatch, failure alert
│   └── tests.yml               # unit tests on push
├── config/
│   ├── settings.yaml
│   └── feeds.yaml
├── data/                       # history (committed by the workflow)
├── examples/
│   ├── sample_newsletter.html  # rendered example (FICTIONAL data)
│   └── sample_newsletter.json
├── src/
│   ├── main.py  news_collector.py  news_deduplicator.py  article_fetcher.py
│   ├── news_analyser.py  prompts.py  source_validator.py  newsletter_generator.py
│   ├── email_sender.py  history.py  schedule_guard.py  notify_failure.py
│   ├── config.py  models.py  utils.py
│   └── providers/  (base.py, anthropic_provider.py)
├── templates/  (newsletter.html, newsletter.txt)
├── tests/
├── requirements.txt  requirements-dev.txt
├── .env.example  .gitignore
└── README.md
```
