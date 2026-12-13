# GLOBAL DAILY INTELLIGENCE

*Your Daily Briefing on Politics, Technology, Science, Business & the World.*

An automated news briefing that collects the last 24 hours of news from reputable
sources worldwide and publishes a newspaper-style page every morning at about
**7:00 AM Sydney/Melbourne time**, with its own dated link:

- Archive of all editions: **https://gauravglory16.github.io/Daily-News/**
- One edition: `https://gauravglory16.github.io/Daily-News/YYYY-MM-DD/`

It runs entirely on GitHub Actions and GitHub Pages, so your computer doesn't need to be on, and
**by default it costs nothing**: no AI, no paid APIs, no secrets needed.

### Two modes

| | **Free mode** (default) | **AI mode** (optional) |
|---|---|---|
| Cost | $0 | about US$1-2 per month with Claude Haiku 5.5 |
| Story choice | Rules: source reputation, how many outlets reported it, recency, hard-news keywords | Claude reads all candidates and picks by importance |
| Story text | Publisher's own headline and summary | Full analysis: what happened, background, why it matters, impacts, what's next |
| Front page | Most-reported stories, Technology Watch | Executive summary, top 5, biggest issue, key statistics, what to watch, upcoming events |
| Follow-ups of ongoing stories | No | Yes ("what has changed") |

Both modes de-duplicate stories, never repeat articles from earlier editions, group by section and
link every item to the original articles. Turn on AI mode with `ai.enabled: true` in
`config/settings.yaml` (or for a single run, tick **use_ai** when running the workflow manually) and add the
`ANTHROPIC_API_KEY` secret. Email delivery is also optional (`delivery.send_email`).

**Layout:** one block per country, in this order: 🇦🇺 **Australia**, 🇳🇵 **Nepal**, 🇺🇸 **United States**, then
🌍 **World News**. Each block has the same sections: Politics & Government, Economy & Business, Society &
Social Issues, Science/Technology/Environment, and Sports. Only the most important stories are kept (up
to 3 per section, 4 for World), and sections with nothing important that day are left out. Stories show the
publisher's picture where one is available (from the RSS feed, or the article page's preview image), linked
from the publisher's site rather than copied.

An example of an AI-mode edition: [`examples/sample_newsletter.html`](examples/sample_newsletter.html)
(download and open in a browser). **All of its content is fictional sample data.**

---

## 1. Architecture

```
GitHub Actions, every morning (or "Run workflow")
  1. Collect        RSS feeds, GDELT, NewsAPI*                 news_collector.py
  2. De-duplicate   same URL / near-identical headlines /      news_deduplicator.py
                    already used in an earlier edition
  3. Choose & write FREE: rule-based ranking, publisher text   free_digest.py
                    AI*:  Claude selects, writes, edits        news_analyser.py
  4. Check links    remove dead links                          source_validator.py
  5. Render         HTML page (Jinja2)                         newsletter_generator.py
  6. Publish        docs/YYYY-MM-DD/ + archive docs/index.html site_publisher.py
                    -> deployed to GitHub Pages
  7. Email*         Gmail SMTP                                 email_sender.py
  8. Save history   data/*.json committed to the repo          history.py
                                                     * optional
```

**How fabrication is prevented.** In free mode nothing is rewritten: every headline and summary is the
publisher's own. In AI mode, Claude never writes URLs. Every article gets an id, the model refers to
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
| `src/free_digest.py` | Free mode: rule-based ranking and grouping (no AI) |
| `src/news_analyser.py` | AI mode: the three Claude stages (selection, writing, editorial) |
| `src/site_publisher.py` | Writes `docs/YYYY-MM-DD/index.html` and the archive `docs/index.html` |
| `src/prompts.py` | Prompts and JSON schemas |
| `src/providers/` | AI provider interface + Claude implementation |
| `src/source_validator.py` | URL safety and link checking |
| `src/newsletter_generator.py` | Builds and renders the newsletter |
| `src/email_sender.py` | SMTP (Gmail) and file email providers |
| `src/history.py` | Processed articles, story tracker, run history |
| `src/schedule_guard.py` | Daylight-saving time guard |
| `src/notify_failure.py` | Failure alert emails |
| `templates/newsletter.html` / `.txt` | Edition templates (HTML + plain-text for email) |
| `templates/site_index.html` | Archive page listing every edition by date |
| `docs/` | The published website (committed by the workflow) |
| `config/settings.yaml` | All settings (sections, models, sources, schedule, email) |
| `config/feeds.yaml` | RSS feed list |
| `data/*.json` | History, committed back to the repo after each run |
| `.github/workflows/daily_news.yml` | Daily automation and GitHub Pages deployment |
| `.github/workflows/tests.yml` | Unit tests on every push |

---

## 2. Setup

### Free mode (default) - about 2 minutes, no accounts or keys
1. **Settings → Pages → Build and deployment → Source: GitHub Actions.**
2. **Settings → Actions → General → Workflow permissions → Read and write permissions → Save.**
   (The workflow commits each day's page and the history files.)
3. **Actions → Daily News Briefing → Run workflow** to publish today's edition straight away.
   When it finishes, the run page shows the site link. After that it runs by itself every morning.

GitHub emails you if a run fails (GitHub → Settings → Notifications → Actions).

> The repository is public, so the pages are public too (anyone with the link can read them). GitHub
> Pages and Actions are free for public repositories.

### Optional: AI mode (Claude analysis)
1. Create an API key at <https://platform.claude.com> → API Keys, and add some credit. Setting a monthly
   spend limit there is a good safeguard.
2. Add it as a repository secret: **Settings → Secrets and variables → Actions → New repository secret**,
   name `ANTHROPIC_API_KEY`.
3. Either set `ai.enabled: true` in `config/settings.yaml` (every day), or tick **use_ai** when running the
   workflow manually (just that run). If the AI fails on a given day, the free edition is published instead.

### Optional: email delivery
Set `delivery.send_email: true` (or tick **send_email** on a manual run) and add these secrets:

| Secret | Value |
|---|---|
| `SENDER_EMAIL` | the Gmail address that sends |
| `SENDER_EMAIL_PASSWORD` (or `APP_PASSWORD`) | a Gmail **App Password**: turn on 2-Step Verification, then create one at <https://myaccount.google.com/apppasswords> |
| `RECIPIENT_EMAIL` | where it goes (comma-separate several) |
| `NOTIFY_EMAIL` | optional, for failure alerts |

When email secrets are present, failures are also emailed to you. `NEWS_API_KEY` (optional, <https://newsapi.org>)
adds NewsAPI as a source; the free plan has limits, and the system works fine without it.

Secrets are never printed: GitHub masks them, and the app also redacts them from its own logs.

---

## 3. Schedule and daylight saving time

GitHub's cron runs in UTC only, and Sydney/Melbourne switch between AEST (UTC+10) and AEDT (UTC+11).
The workflow therefore has **two** daily triggers, at 18:37 and 19:37 UTC. A guard step
(`src/schedule_guard.py`) converts the trigger time to `Australia/Sydney` for that day and lets only the one
that equals **05:37 local** proceed. The build takes about 3 minutes, but GitHub often starts scheduled
jobs late (over an hour has been seen), which is why it is scheduled at 5:37 AM. The news window
ends when the job actually runs. A failed GitHub Pages deploy is retried automatically. This works on DST changeover days too, and is covered by tests that check every day of the year.

To change the time, edit `schedule.run_local_time` in `config/settings.yaml` **and** both cron lines (they must
be the same local time in AEDT and AEST respectively). The guard uses the intended time, so a late start still runs. Manual runs never block the scheduled
morning edition: if you run it manually late at night, the 6 AM run still rebuilds that date with fresh news. A safety
check also prevents a second edition on the same day (tick **force** to redo it).

GitHub disables scheduled workflows in repositories with no activity for 60 days. The daily history commit
counts as activity, so this shouldn't happen, but if the schedule ever stops, re-enable it under **Actions**.

---

## 4. Manual runs

**Actions → Daily News Briefing → Run workflow** offers:

- **force** - rebuild and republish today's edition.
- **dry_run** - build it without publishing; download it from the run's artifacts.
- **use_ai** - use Claude analysis for this run only (needs `ANTHROPIC_API_KEY`).
- **send_email** - also email this run's edition (needs the email secrets).
- **lookback_hours** - e.g. `48` after a long weekend (1-168).

### Running locally

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env            # fill it in; never commit .env
set -a; source .env; set +a

python -m src.main --sample --dry-run   # renders output/sample-newsletter.html (AI-mode example)
python -m src.main --check-feeds        # shows which RSS feeds work
python -m src.main --dry-run            # full pipeline, nothing published, history unchanged
python -m src.main                      # full run: writes docs/YYYY-MM-DD/ and docs/index.html
AI_ENABLED=true python -m src.main --dry-run   # try AI mode once
python -m pytest -q                     # tests
```

---

## 5. Customising

Everything lives in `config/settings.yaml` and `config/feeds.yaml`:

- **Countries and sections** (`layout`): the country blocks and their order, the topic sections inside each,
  `max_stories` per section, and `show_images`. `free_mode.min_score` controls how important a story must be
  to appear (higher = fewer, more important stories).
- **Lookback window** (`newsletter.lookback_hours`, default 24).
- **Feeds** (`config/feeds.yaml`): add/remove feeds, or set `enabled: false`. A feed's `region` decides its
  country block; `topic` is optional for topical feeds (e.g. a sports feed).
- **GDELT / NewsAPI queries** (`collection.providers`).
- **Source tiers** (`source_tiers`): which outlets are preferred when the same story appears several times.
- **Official domains** (`validation.official_domain_suffixes`): government, central bank, journal and
  advisory domains whose links inside articles are offered as primary sources.
- **Delivery** (`delivery`, `site`): web pages and/or email; `site.keep_days` limits the archive.
- **AI** (`ai.enabled`, `ai.stages`): on/off, and each stage's model, effort level and output limit.
- **Technology Watch companies** (`technology_watch`).
- **Email** (`email`): SMTP host/port, used only when email delivery is on.

### Switching providers
- **AI:** add `src/providers/<name>_provider.py` implementing `AIProvider.generate_json`, register it in
  `src/providers/__init__.py`, and set `ai.provider`.
- **News:** subclass `NewsSource` in `src/news_collector.py` and add it to `SOURCE_REGISTRY`.
- **Email:** subclass `EmailSender` and register it in `get_sender` (e.g. an API-based service).

---

## 6. Costs

- **Free mode: $0.** GitHub Actions and GitHub Pages are free for public repositories; RSS feeds and GDELT
  are free.
- **AI mode (optional):** with the default `claude-haiku-5-5`, roughly US$0.03-0.07 per edition, i.e. about
  **US$1-2 per month**. Each run logs its token use and estimated cost (`data/run_history.json`). Higher
  quality models cost more: `claude-sonnet-5-5` is about 20x Haiku, `claude-opus-5-5` about 40x
  (roughly US$1-2.50 per day). Set the model per stage in `ai.stages`.

---

## 7. Reliability and security

- **Retries:** feeds, GDELT, NewsAPI, link checks and SMTP retry with exponential backoff; the Anthropic SDK
  retries rate limits and server errors; an unusable AI response is retried once.
- **Rate limits:** GDELT requests are spaced 6 seconds apart; feeds are fetched with modest concurrency.
- **Graceful degradation:** a failing feed or provider is logged and skipped. In AI mode, if one section
  fails the rest are still published with a notice, and if the AI is completely unavailable the free edition
  is published instead (clearly labelled).
- **Failure alerts:** GitHub notifies you when a workflow fails. If email secrets are set, you also get an
  email with the reason and a link to the run logs (secrets redacted).
- **No duplicates:** one edition per Sydney date unless forced; articles used in earlier editions are
  excluded for 21 days (`dedup.history_retention_days`).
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
- **Free mode is a curated list, not analysis.** Ranking by rules is good at surfacing widely reported
  stories but can't judge importance like an editor; some sections may be thin on quiet days or when a
  feed is down. Summary quality depends on what each publisher puts in its RSS feed.
- **AI output can be wrong.** AI mode is designed to minimise errors (source-only writing, id-based
  citations, link validation), but always check the original source before acting on anything important.
  Impact ratings are editorial judgements.
- **Gmail clipping (email only):** Gmail truncates emails over ~102 KB; a full HTML copy is attached.

---

## 9. Troubleshooting

| Symptom | Fix |
|---|---|
| Site link shows 404 | Settings → Pages → Source must be **GitHub Actions**; then run the workflow once. |
| Deploy step fails with an environment error | Settings → Environments → github-pages: allow the `main` branch. |
| `SMTP login failed` | Use a Gmail **App Password**, and check `SENDER_EMAIL` matches that Google account. |
| `Missing required secrets` | Only for AI or email mode: add the named secret (§2). Names are case-sensitive. |
| `Anthropic API key was rejected` | Recreate the key and update `ANTHROPIC_API_KEY`; check your credit balance. |
| No new page today | Check the run summary status (`skipped_already_sent`?) and the run logs. |
| Scheduled run "skipped" | Normal: one of the two daily triggers always skips (see §3). |
| History commit failed | Enable read and write workflow permissions (§2). |
| Many failed sources | Run `--check-feeds` and update `config/feeds.yaml`. |

---

## 10. Project structure

```
.
├── .github/workflows/
│   ├── daily_news.yml          # daily schedule, manual dispatch, Pages deploy, failure alert
│   └── tests.yml               # unit tests on push
├── config/
│   ├── settings.yaml
│   └── feeds.yaml
├── data/                       # history (committed by the workflow)
├── docs/                       # the website: index.html + one folder per date
├── examples/
│   ├── sample_newsletter.html  # rendered example (FICTIONAL data)
│   └── sample_newsletter.json
├── src/
│   ├── main.py  news_collector.py  news_deduplicator.py  free_digest.py  article_fetcher.py
│   ├── news_analyser.py  prompts.py  source_validator.py  newsletter_generator.py  site_publisher.py
│   ├── email_sender.py  history.py  schedule_guard.py  notify_failure.py
│   ├── config.py  models.py  utils.py
│   └── providers/  (base.py, anthropic_provider.py)
├── templates/  (newsletter.html, newsletter.txt, site_index.html)
├── tests/
├── requirements.txt  requirements-dev.txt
├── .env.example  .gitignore
└── README.md
```
