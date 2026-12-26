# Agent Apply - auto-apply agent for a job tracker spreadsheet

Reads a tracker spreadsheet of job postings, verifies each is still live, fills the
application from `profile.yaml` (+ your resume PDF), and — in live mode — submits.
Results write back into the **same tracker** (a timestamped snapshot is saved under
`backups/` first); anything needing a human lands in an **Exceptions** tab. Every attempt
produces a full-page screenshot and a `_result.json` in `logs/` so you can audit exactly
what went out.

Built for one job search; written to be reusable for anyone's. Pair it with an
AI-assisted tracker build (any spreadsheet matching the schema below works).

## Code map
```
discover.py       company name → source resolver + role fetchers (Greenhouse/Ashby/Lever
                  boards, Google, Apple, Workday) + --careers-url + dedupe/append
run.py            apply loop: liveness → classify ATS → fill → human-reviewed submit.
                  Also --check (liveness sweep) and --mark (manual status), no browser
agent/ats.py      ATS detection from URL/HTML; AUTOMATABLE and RECAPTCHA_V3 sets
agent/forms/      snapshot.js/retag.js discover form fields; common.py maps fields ↔ profile
                  (sensitive fields never guessed); match.py picks the one option that states
                  your answer, or none; apply.py runs the fill+submit flow
agent/llm.py      Claude helpers: résumé-aware role ranking + free-text answers,
                  key-gated with graceful keyword fallback
agent/person.py   --person: one folder each for people who share the tool
agent/referrals.py  people you know at a company, from your LinkedIn export or profile
agent/review.py   the review sheet: every answer, its source, and what is left for you
agent/ashby.py    checks whether a posting is still on a company's public Ashby job list
agent/greenhouse.py  reads the application form Greenhouse publishes for a posting and
                  ties its questions to the fields on the page
agent/tracker.py  the .xlsx read/write, status marks, and backups/
profile.yaml      who you are (gitignored); profile.example.yaml is the template
```

## The process, end to end
1. Fill `profile.yaml` (copy from `profile.example.yaml`); put your resume PDF in `resume/`.
2. Get a tracker: bring your own spreadsheet matching the schema below, or bootstrap
   one with `discover.py` (creates the file if it doesn't exist).
3. Dry run (`python run.py`). Nothing submits. Read `logs/` screenshots and the
   Exceptions tab of your tracker.
4. Triage loop: every "required-fields-unresolved" question becomes a two-line
   `answers.custom` entry (or a profile field). Re-run; exceptions shrink.
5. Pilot live: `--live --headed --limit 3`. The tool fills each form, then pauses —
   inspect it, fix anything by hand, press Enter to submit (or `s` to skip). Verify the
   confirmation emails arrive and the tracker shows "Applied".
6. Scale: raise `--limit`; target with `--company` / `--rows`; refresh roles with
   `discover.py`. The submit is always yours — there is no unattended-submit mode to graduate to.
7. Work the manual tail with `--assist --headed` (Workday/Google/Apple: you log
   in and click Next, the agent types). LinkedIn and `human_only_companies`
   stay fully by-hand, on purpose.
8. The Exceptions tab is the standing to-do list; the Follow-up column is yours.

## Tracker schema (sheet must be named "Job Tracker")
Columns by position: A `#`, B `Company`, C `Role`, D `Level`, E `Address`, F `City`,
G `Mode`, H `Approx Mi`, I `Caltrain`, J `Salary`, **K `Application URL`**, L `Notes`,
M `Status`, N `Applied?`, O `Date`, P `Follow-up`, Q `ATS`. The agent reads K, writes M–P.
A `Posted` column (the posting's date) is added after these if the sheet has none.
Rows with anything in `Applied?` are never re-attempted.

## Setup
    python3 -m venv .venv && source .venv/bin/activate   # activate again in each new Terminal window
    pip install -r requirements.txt                      # run again after updating the code
    python -m playwright install chromium
    cp .env.example .env                # then add ANTHROPIC_API_KEY: résumé-aware matching, --near, free-text answers

`.env` is read from the project folder. A key already set in your shell takes priority.

Copy `profile.example.yaml` → `profile.yaml` and fill it in. Hard rules the agent
enforces, in your favor:
- EEO/demographics, work authorization, sponsorship, salary come ONLY from the
  profile. Missing → the form's "decline to self-identify" option; no decline
  option → Exceptions. The LLM never guesses these, and never invents employers,
  dates, or facts.
- A stored answer is selected only when exactly one option clearly states it. No match,
  or more than one, → left for you.
- On Greenhouse postings, the tool first reads the form Greenhouse publishes: the exact
  questions, which are required, and their options. If that can't be read, it falls back to
  the labels on the page and says so. Required questions it can't find on the page are listed.
- `start_in_days: 14` computes "available from <date>" at run time — no stale dates.
- `answers.custom` is a no-code answer map: when a run reports an unresolved
  question, add `{match: "phrase from the question", answer: "..."}` and re-run.
- `human_only_companies` routes listed companies (Anthropic ships in the default —
  their posted policy asks candidates not to use AI on applications) entirely to
  the Exceptions tab; a page-text detector catches other companies' AI policies.
- Dry-run is the default. `--live` refuses to start while the profile has TODOs,
  and `policy.max_per_run` caps the forms opened per invocation.

## More than one person
Give each person a folder with their own profile, résumé, tracker and logs:

    mkdir -p people/sam/resume
    cp profile.example.yaml people/sam/profile.yaml
    python discover.py --person sam --tracker Sam.xlsx --companies "figma"
    python run.py --person sam

Paths in that profile and on the command line are relative to `people/sam/`. The API key in `.env`
is shared. `people/` is gitignored. Without `--person`, the tool uses the project folder as before.

## Targeting & discovery
    python discover.py --tracker YourTracker.xlsx --companies "roblox, figma, sony, google, nvidia"
If the tracker file doesn't exist yet, it is created with the correct schema — discovery
doubles as the from-zero bootstrap. For each company it resolves the right source
automatically, pulls open roles, keeps the ones that fit you, dedupes against the tracker,
and appends them as agent-ready rows.

Only postings from the last 30 days are added, newest first. Change that with `search.max_age_days`
in the profile or `--max-age-days` (0 = any age). Google, Apple and Lever
don't give a usable date (Lever only says when a posting was first created), so their jobs are kept
whatever their age and `Posted` stays empty. Pay goes in `Salary` when a Greenhouse, Ashby or Lever
posting states it. It isn't collected from Workday, Google or Apple. When a site turns the tool away
with a security check, it says so and you add those postings with `--urls`.

**Where roles come from, by company (resolved automatically from the name):**
- **Greenhouse / Ashby / Lever** — public board APIs (figma, roblox, stripe, …).
- **Google** — `careers.google.com` (server-rendered, query-filtered).
- **Apple** — `jobs.apple.com` keyword search.
- **Workday** (NVIDIA, Cisco, and thousands more) — public JSON API. Resolved from a small
  built-in registry, else a best-effort tenant probe. If the probe misses, pass the URL:
      python discover.py --tracker YourTracker.xlsx --careers-url "https://<tenant>.wd5.myworkdayjobs.com/<Site>" --company-name Adobe
  `--careers-url` is the reliable universal path for any supported ATS — paste a company's
  Workday / Greenhouse / Lever / Ashby / Google / Apple careers URL and it pulls all roles.

**Scope the search** with `--search "ux designer, design systems"` (a comma list of roles,
each searched and unioned; defaults to your `search.roles`), `--location` (default
"united states"), and `--max-pages` (default 12).

**Filter by commute** with `--near` (LLM matching only) — keep only roles within commuting
range of an area you name; Remote is always kept, far metros (e.g. NYC) dropped. Add
`--relocate` to also keep strong out-of-area roles as relocation options:
    python discover.py --tracker YourTracker.xlsx --companies "google, nvidia" \
        --search "ux designer, design systems" --near "San Francisco Bay Area"

**Matching — `--match` (default `auto`):**
- `llm` (auto when `ANTHROPIC_API_KEY` is set) — ranks each role against your **profile +
  résumé PDF** with Claude; the kept rows note why. Truly "based on your résumé."
- `keyword` (auto when no key) — your `search:` profile (`roles`/`levels`/`exclude`, or a
  raw `title_match` regex) filters titles. Fast, free, deterministic.

**Salesforce and other JS-gated sites** run all search/filter/pagination through a
bot-guarded JavaScript API that returns the same unfiltered list to any non-interactive
request (verified, even via a real browser). They can't be auto-discovered without forging
anti-bot tokens — which this tool refuses to do — so `discover.py` says so and points you to
`--urls` for hand-picked postings:
    python discover.py --tracker YourTracker.xlsx --urls "<posting url>" --company-name Salesforce
Discovered Google/Apple/Workday rows are tagged accordingly — applied by hand / `--assist`
(custom portals, never auto-submitted). Then apply to just some companies:
    python run.py --tracker YourTracker.xlsx --company roblox --live --headed

## Run
    python run.py --tracker YourTracker.xlsx                       # dry run (fills; attaches and submits nothing)
    python run.py --tracker YourTracker.xlsx --company google,roblox  # only these companies
    python run.py --tracker YourTracker.xlsx --rows 10-40,55       # specific rows/ranges
    python run.py --tracker YourTracker.xlsx --live --headed --limit 3   # pilot
With no `--company`/`--rows`, it works every unapplied row (capped by `--limit` /
`policy.max_per_run`). **A human always confirms each submit:** `--live` requires `--headed`,
and the tool fills each form, then pauses so you inspect it (fix any field by hand) and
press Enter to submit — there is no fully-automated submit path, by design. Required fields it
couldn't answer are listed at that pause so you can complete them in the browser. After your
review it pauses again if there is a visible CAPTCHA to click.

The tracker is edited **in place** (a timestamped snapshot is saved under `backups/` first).
Two no-browser helpers work on the same file, honoring `--rows`/`--company`:
    python run.py --tracker YourTracker.xlsx --check               # which postings are still live? marks closed ones
    python run.py --tracker YourTracker.xlsx --mark applied --rows 42 --note "ref #123"   # set status by hand
`--check` reports each row as `live`, `CLOSED` (with the reason, and marked in the tracker),
`job-list` (the link leads to a list of jobs, not one posting: replace it), `http-…` or
`unreachable:…` (couldn't be read, so nothing is marked), or `no-url`. A row marked closed
earlier loses that mark when its posting turns out to be open. Other runs skip rows marked closed,
unless you name them with `--rows`.
`--mark` takes `applied` | `closed` | `skip` | any free text. Recaptcha-v3 (Ashby) rows are
labeled "apply by hand"; in `--assist --headed` they open on the **role page** (where "Apply
now" lives) so you complete them in your own session — the agent fills, you submit.

Re-runs resume from the same tracker automatically — applied rows are skipped, so
interrupting and restarting never double-applies. In `--live --headed` mode the run
pauses at visible CAPTCHAs (new Greenhouse forms end in a reCAPTCHA checkbox): click
it in the browser, press Enter in the terminal, the agent submits and verifies. The
agent does not and will not bypass CAPTCHAs.

## The review sheet
Each run writes `logs/review.html`: for every form, what still needs you, then each answer and
where it came from. In a live run the form's own sheet opens in the next tab when the tool pauses.
An answer Claude wrote is used only when it quotes your profile or résumé, and the tool checks that
the quote is really there. The sheet shows the quote, because a real quote can still be the wrong
one for the question. Otherwise the question is left for you.

## Drafts for essay questions
For required questions like "Why do you want to join us?", Claude writes a draft from your résumé,
profile and the job posting. The draft appears in the review sheet with the passages it relied on
(in `--assist`, in the terminal). It is never typed into the form, and a live run won't submit a
form that contains it unchanged. To use your version again, save it under `answers.custom`; add
`company:` to use an answer for one company only:

    - company: Figma
      match: why do you want to join
      answer: "Your own words"

## Referrals
Referred applicants get far more interviews than people who apply cold, so the tool points out jobs
where you know someone. Download your connections from LinkedIn and set `referrals.connections_csv`,
or list people under `referrals.people`. New rows from `discover.py` and every run then fill a
`Referral` column. In `--live` and `--assist` runs the tool asks before opening the form: press `r`
to set the row aside for 7 days while you ask. Matching is by company name, so check that the person
still works there. Names stay on your computer and are never sent to Claude.

## Assist mode — companies that need a human anyway
    python run.py --tracker YourTracker.xlsx --assist --headed
Rows on Workday, Google Careers, Apple, and custom portals open in the visible
browser instead of going straight to Exceptions: you log in and navigate to the
form (the part automation can't do), press `f` and the agent fills the page in
front of you, you click Next and repeat, then `d` once you've submitted (marks
Applied) or `s` to skip. Two deliberate exceptions remain: LinkedIn (platform
terms prohibit automated activity even supervised) and `human_only_companies`
(Anthropic's policy covers AI-prepared content, not just submission).

## What's automated vs. not
- **Fully fillable, you submit**: Greenhouse (reCAPTCHA v2 — the visible checkbox you
  click during a run), Lever. The agent fills everything and reaches the submit button;
  you review and press Enter (or `s` to skip). Custom domains backed by these are followed.
- **Filled but NOT auto-submitted**: Ashby. Ashby uses invisible reCAPTCHA v3,
  which scores the whole browser session and flags Playwright-driven submits as
  spam. Live runs fill these for your reference and route them to Exceptions as
  "apply by hand". Submit them in your normal browser, or use `--assist` to fill
  inside your own session. (`--allow-flagged` forces a submit attempt; it will
  almost certainly be rejected — don't.)
- **Routed to Exceptions** (or handled interactively with `--assist`): Workday,
  Google Careers, Apple, aggregators — plus, always by hand: LinkedIn,
  unreachable/bot-blocked sites, dead postings, AI-policy companies, and any
  required question the profile + LLM can't answer above the confidence floor.
- Closed postings are detected by status code AND by the silent redirect-to-board
  pattern, and marked "Posting closed".

## reCAPTCHA, honestly
Greenhouse = reCAPTCHA v2: a visible checkbox. The agent pauses, you click it, it
submits. Works. Ashby = reCAPTCHA v3: invisible, scores how human the *session*
looks; an automated session fails no matter who clicks submit, and clicking by
hand inside that session doesn't rescue it. The tool will not try to defeat bot
detection — for v3 sites it fills the form as a reference and you submit yourself.
This is a deliberate limit, not a bug.

## Audit habits that kept this honest
Trust screenshots over logs until you've watched a few clean live runs. Read the
LLM-answered text in `logs/review.html` before scaling up — it's your voice going
out. And keep the human on the CAPTCHA click and the essay questions that deserve
a person (some companies explicitly require it; respect that).

## Work authorization by country
`work_authorization` and `requires_sponsorship` are about the US. For a question about another
country, or a job elsewhere, the tool uses `work.other_countries` and otherwise leaves the
question for you. A job whose location it can't place is left for you too.

## Claude: model, cost, and what is sent
Claude calls use Opus 5.6 (`MODEL` in `agent/llm.py`): $4 per million tokens in, $20 out. Each run
prints how many requests it made and roughly what they cost. Anthropic keeps requests to this model for 30 days.
Without an API key nothing is sent. With one:
- Answers to questions your profile doesn't cover send the `candidate`, `work` and `answers` sections,
  your résumé's text, and the company, role, location, posting link and question.
- Drafts for essay questions send the same, plus the job posting's text.
- Role matching sends `candidate`, `work` and `search`, your résumé PDF, and the job titles and locations.

`eeoc`, `policy`, the portfolio password and file paths are never sent, unless you typed them into another section.

## Note on attestations
Forms include "I certify this is accurate." The agent checks it because the
candidate authorized the run. It does not give consent (demographic data, background checks,
text messages) or accept arbitration agreements: those are listed for you to decide,
unless you wrote an answer for them under `answers.custom`. Keep the candidate in the loop via screenshots and
the updated tracker so they always know what went out under their name.

## Privacy & publishing
This repo is built to be public; your data is not. The `.gitignore` keeps everything
personal out of git: `profile.yaml` (name, address, EEO, passwords), `.env` (API key),
your trackers (`*.xlsx`), `resume/`, and run artifacts (`logs/`, `backups/`). Only the
code and the blank `profile.example.yaml` are tracked. Before pushing a fork, sanity-check
with `git status` that no `.xlsx`, `profile.yaml`, or `.env` is staged. To get a new copy
going: `cp profile.example.yaml profile.yaml`, fill it in, drop your résumé in `resume/`,
and set `ANTHROPIC_API_KEY` (in `.env` or your shell).

## Running tests
Stdlib `unittest`, no extra dependencies — they cover the safety-critical logic (sensitive
fields are never guessed, a missing résumé routes to a human, dedup, liveness, the
no-double-apply guard, LLM-no-key fallback):

    python -m unittest discover -s tests -v

`tests/test_form_flow.py` drives the real filling code against local test pages in Chromium,
and is skipped if the browser isn't installed. Nothing in the tests touches a real job site.
GitHub runs all of them on every pull request (`.github/workflows/tests.yml`).

## Contributing
Contributions welcome — bug reports, new ATS fetchers, and form-mapping improvements
especially. `develop` is the default branch; open a pull request against it (direct pushes
to `main`/`develop` are protected). Please:
- Run `python -m unittest discover -s tests` and add tests for new logic.
- Keep the **non-negotiables** intact: a human reviews and submits every live application
  (no autonomous submit path), the tool never guesses EEO/work-auth/sponsorship/salary, and
  it never tries to defeat CAPTCHAs or bot detection.
- Keep all personal data out of commits (`profile.yaml`, `.env`, `*.xlsx`, `resume/`, `logs/`).

## License
[MIT](LICENSE) — © 2026 Yaima Valdivia. Use it, fork it, help someone land their next role.
