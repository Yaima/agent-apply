#!/usr/bin/env python3
"""Find current openings at named companies and append them to the tracker.
Usage: python discover.py --tracker YourTracker.xlsx --companies "roblox, figma, gusto, google"
Resolves each company's source automatically (Greenhouse/Ashby/Lever boards, Google, Apple,
Workday); filters by profile.search (or LLM relevance with --match llm); dedupes; appends rows.
Bot-gated sites (e.g. Salesforce) are reported as manual — add those by URL with --urls.
"""
import argparse, asyncio, json, re
import httpx, yaml
from pathlib import Path
from datetime import date, timedelta
from html import unescape
from typing import NamedTuple
from urllib.parse import quote, unquote, urlparse
from openpyxl import load_workbook
from agent.tracker import backup, column
from agent import greenhouse, person, referrals
from agent.ats import RECAPTCHA_V3

ALIAS = {"sony":"sonyinteractiveentertainmentglobal","playstation":"sonyinteractiveentertainmentglobal","glean":"gleanwork"}

class Job(NamedTuple):
    title: str
    location: str
    url: str
    pay: str = ""
    posted: str = ""       # YYYY-MM-DD, or "" when the site doesn't say

# Company-owned career sites with no public board API. Some serve real HTML we can read
# with httpx (Apple); others do ALL search/filter/pagination client-side via a bot-guarded
# XHR and render the same unfiltered list to any non-interactive request — those can't be
# discovered without forging anti-bot tokens, which this tool refuses to do (see JS_GATED).
# Each fetcher returns (ats_label, [Job, ...]) — the same
# shape probe() returns, so dedup/filter/append downstream is unchanged.
APPLE_BASE = "https://jobs.apple.com"
APPLE_LOC = {"united states":"united-states-USA","usa":"united-states-USA","us":"united-states-USA"}
GOOGLE_BASE = "https://www.google.com/about/careers/applications/jobs/results/"
# Known Workday endpoints (host, site) for common companies — checked before auto-resolve.
WORKDAY = {
    "nvidia": ("nvidia.wd5.myworkdayjobs.com", "NVIDIAExternalCareerSite"),
    "cisco":  ("cisco.wd5.myworkdayjobs.com", "Cisco_Careers"),
}
# Datacenters and site-name templates tried when auto-resolving a Workday tenant by name.
WD_DCS = ("wd1", "wd3", "wd5", "wd103", "wd12", "wd101")
def _wd_sites(tenant):
    cap = tenant.capitalize()
    return [f"{tenant.upper()}ExternalCareerSite", f"{cap}ExternalCareerSite", "ExternalCareerSite",
            "External", f"{cap}_Careers", f"{cap}Careers", "Careers", "careers", tenant, f"{cap}External"]

# Companies whose careers sites filter only via a bot-guarded JS API: search/team/location
# and pagination params are all ignored for httpx AND a real automated browser (verified for
# Salesforce 2026-06: every request returns the full unfiltered list). Route to --urls.
JS_GATED = {"salesforce": "careers.salesforce.com filters only via a bot-guarded JS API"}

def jobid(u):
    """The job id from a posting URL = the LAST 6+ digit run (not a board/segment id).
    Used for dedup, scoped to a company so ids never collide across employers."""
    ids = re.findall(r"(\d{6,})", str(u))
    return ids[-1] if ids else None

async def fetch_apple(client, query, location, max_pages):
    """jobs.apple.com — server-rendered cards; location honored via URL slug."""
    slug = APPLE_LOC.get((location or "").strip().lower())
    if location and not slug:  # weak fallback for unmapped locations
        slug = re.sub(r"[^a-z0-9]+", "-", location.lower()).strip("-") + "-USA"
    jobs = []
    for page in range(1, max_pages + 1):
        loc_q = f"&location={slug}" if slug else ""
        url = f"{APPLE_BASE}/en-us/search?search={quote(query)}{loc_q}&page={page}"
        r = await client.get(url, timeout=20)
        if r.status_code != 200: break
        html = r.text
        cards = list(re.finditer(
            r'<a class="link-inline[^"]*"[^>]*href="(/en-us/details/(\d+-\d+)/[^"?]*)[^"]*"[^>]*>([^<]+)</a>',
            html))
        if not cards: break
        for m in cards:
            href, _jid, title = m.groups()
            tail = html[m.end():m.end() + 1400]
            loc = (re.search(r'search-store-name-container[^"]*"[^>]*>([^<]+)<', tail) or [None, ""])[1].strip()
            jobs.append(Job(title.strip(), loc, APPLE_BASE + href))
    return "apple", jobs

async def fetch_google(client, query, location, max_pages):
    """google.com/about/careers — server-rendered, query-filtered. Parse per card so each
    title/location binds to its own job id (no positional zip that can silently misalign)."""
    jobs = []
    for page in range(1, max_pages + 1):
        loc_q = f"&location={quote(location)}" if location else ""
        url = f"{GOOGLE_BASE}?q={quote(query)}{loc_q}&page={page}"
        r = await client.get(url, timeout=20)
        if r.status_code != 200: break
        html = r.text
        slug_by_id = {}
        for jid, slug in re.findall(r'jobs/results/(\d+)-([a-z0-9\-]+)', html):
            slug_by_id.setdefault(jid, f"{jid}-{slug}")
        cards = re.split(r'<li class="lLd3Je"', html)[1:]
        if not cards: break
        for card in cards:
            tm = re.search(r'<h3 class="QJPWVe">([^<]+)</h3>', card)
            im = re.search(r"ssk='1\d:(\d+)'", card) or re.search(r'jobs/results/(\d+)-', card)
            if not tm or not im: continue
            full = slug_by_id.get(im.group(1))
            if not full: continue
            loc = re.sub(r"^[;\s]+", "", (re.search(r'class="r0wTof[^"]*">([^<]+)<', card) or [None, ""])[1]).strip()
            jobs.append(Job(tm.group(1).strip(), loc, f"{GOOGLE_BASE}{full}"))
    return "google", jobs

class SiteRefused(Exception):
    """A careers site turned the request away, so what it lists is unknown."""

def _refusal(r):
    """Why this reply is a refusal rather than data, or None. Security checks answer with a web page."""
    if r.status_code in (401, 403, 429): return f"HTTP {r.status_code}"
    return "a web page instead of job data" if r.status_code == 200 and "html" in r.headers.get("content-type", "") else None

async def fetch_workday(client, host, site, tenant, query, location, max_pages):
    """Workday public cxs JSON API — paginate by offset until total."""
    jobs, total = [], None
    for page in range(max_pages):
        body = {"appliedFacets": {}, "limit": 20, "offset": page * 20, "searchText": query or ""}
        r = await client.post(f"https://{host}/wday/cxs/{tenant}/{site}/jobs",
                              json=body, headers={"Content-Type": "application/json"}, timeout=20)
        why = _refusal(r)
        if why and not jobs: raise SiteRefused(f"{host} answered with {why}")
        if why: print(f"  note: {host} stopped answering ({why}), so its list may be incomplete")
        if why or r.status_code != 200: break
        data = r.json()
        total = data.get("total") if total is None else total
        posts = data.get("jobPostings") or []
        if not posts: break
        for j in posts:
            jobs.append(Job(j.get("title", "").strip(), (j.get("locationsText") or "").strip(),
                            f"https://{host}/{site}{j.get('externalPath','')}", posted=_days_ago(j.get("postedOn"))))
        if total is not None and (page + 1) * 20 >= total: break
    return "workday", jobs

async def resolve_workday(client, tenant):
    """Best-effort: probe datacenters x site-name templates for a tenant. Returns (host, site) or None.
    Raises SiteRefused when none is found but a site turned the probe away. Skips a whole
    datacenter once its host proves unreachable, to avoid a long serial request storm."""
    probe_body = {"appliedFacets": {}, "limit": 1, "offset": 0, "searchText": ""}
    refused = None
    for dc in WD_DCS:
        host = f"{tenant}.{dc}.myworkdayjobs.com"
        for i, site in enumerate(_wd_sites(tenant)):
            try:
                r = await client.post(f"https://{host}/wday/cxs/{tenant}/{site}/jobs",
                                      json=probe_body, headers={"Content-Type": "application/json"}, timeout=5)
            except Exception:
                if i == 0: break     # DNS/connect failure on the first try → this DC is dead, skip its templates
                continue
            if r.status_code == 200 and "total" in r.text:
                return host, site
            if r.status_code in (403, 429): refused = refused or f"{host} answered with {_refusal(r)}"
    if refused: raise SiteRefused(refused)
    return None

def _days_ago(text):
    """The date behind Workday's "Posted Today", "Posted 3 Days Ago" or "Posted 30+ Days Ago"."""
    text = str(text or "").lower()
    m = re.search(r"(\d+)(\+?) days? ago", text)
    days = 0 if "today" in text else 1 if "yesterday" in text else int(m.group(1)) + bool(m.group(2)) if m else None
    return "" if days is None else (date.today() - timedelta(days=days)).isoformat()

_MONEY = r"(?:US|CA|C)?[$£€]\s?\d{2,3}(?:,\d{3}|k)(?:\.\d\d)?"
_PAY_RX = re.compile(rf"{_MONEY}(?: USD| CAD)? ?(?:-|–|—|to) ?{_MONEY}", re.I)

def _written_pay(html):
    """Pay ranges mentioned in a posting's text."""
    return _PAY_RX.findall(" ".join(unescape(re.sub(r"<[^>]+>", " ", html)).split()))

def _join_pay(ranges):
    ranges = list(dict.fromkeys(filter(None, ranges)))
    return "; ".join(ranges[:3]) + ("; …" if len(ranges) > 3 else "")

def _greenhouse_pay(j):
    """Pay ranges the company filled in, else the ones written in the posting."""
    sign, out = {"USD": "$", "GBP": "£", "EUR": "€", "CAD": "CA$"}, []
    for p in j.get("pay_input_ranges") or []:
        unit, title = sign.get(p["currency_type"], p["currency_type"] + " "), (p.get("title") or "").lower()
        ends = dict.fromkeys(f"{unit}{cents / 100:,.0f}" for cents in (p["min_cents"], p["max_cents"]) if cents)
        out.append(" – ".join(ends) + (" an hour" if "hour" in title else " on target" if "target" in title else ""))
    if not out:                           # the posting text is escaped HTML
        out = _written_pay(unescape(j.get("content") or ""))
    return _join_pay(out)

def _lever_pay(j):
    p = j.get("salaryRange") or {}
    if not p.get("min") or not p.get("max"):
        parts = [j.get(k) for k in ("salaryDescription", "description", "additional")] + [x.get("content") for x in j.get("lists") or []]
        return _join_pay(_written_pay(" ".join(filter(None, parts))))
    return f"{p.get('currency', '')} {p['min']:,} – {p['max']:,}".strip() + (" an hour" if "hour" in str(p.get("interval")) else "")

def fresh(job, max_age_days):
    """Posted within the limit. A posting without a date is kept, since its age is unknown."""
    return not max_age_days or not job.posted or job.posted >= (date.today() - timedelta(days=max_age_days)).isoformat()

def board_from_url(url):
    """(ats, board token) from a Greenhouse, Lever or Ashby board or posting URL, else (None, None).
    The token is kept exactly as written: "acme-corp" and "acmecorp" are different boards."""
    p = urlparse(url if "//" in url else f"https://{url}")
    host = (p.hostname or "").lower()
    first = next((unquote(s) for s in p.path.split("/") if s), None)
    token = greenhouse.board_token(url)
    if token: return "greenhouse", token
    if host == "jobs.lever.co": return ("lever", first) if first else (None, None)
    if host == "jobs.ashbyhq.com": return ("ashby", first) if first else (None, None)
    return None, None

async def fetch_board(client, ats, token):
    """All open roles on one public board: a list of Jobs. Empty if none."""
    tok = quote(token, safe="")
    if ats == "greenhouse":
        r = await client.get(f"https://boards-api.greenhouse.io/v1/boards/{tok}/jobs?content=true&pay_transparency=true", timeout=45)
        if r.status_code != 200: return []
        return [Job(j["title"], (j.get("location") or {}).get("name", ""), j["absolute_url"], _greenhouse_pay(j), (j.get("first_published") or "")[:10])
                for j in r.json().get("jobs") or []]
    if ats == "ashby":
        r = await client.get(f"https://api.ashbyhq.com/posting-api/job-board/{tok}?includeCompensation=true", timeout=12)
        if r.status_code != 200: return []
        return [Job(j["title"], j.get("location", ""), j.get("jobUrl") or j.get("applyUrl", ""),
                    (j.get("compensation") or {}).get("compensationTierSummary") or "", (j.get("publishedAt") or "")[:10])
                for j in r.json().get("jobs") or [] if j.get("isListed", True)]
    r = await client.get(f"https://api.lever.co/v0/postings/{tok}?mode=json", timeout=12)
    if r.status_code != 200: return []
    # Lever says only when a posting was created, which can be years before an opening that is still
    # current, so its jobs carry no date and the age limit leaves them alone.
    return [Job(j["text"], (j.get("categories") or {}).get("location", ""), j.get("hostedUrl", ""), _lever_pay(j))
            for j in r.json() or []]

async def fetch_from_url(client, careers_url, query, location, max_pages):
    """Reliable universal path: detect the ATS from a pasted careers URL and pull all roles."""
    p = urlparse(careers_url)
    host = p.netloc
    if "myworkdayjobs.com" in host:
        tenant = host.split(".")[0]
        segs = [s for s in p.path.split("/") if s and not re.fullmatch(r"[a-z]{2}-[A-Z]{2}", s)
                and s not in ("wday", "cxs", "jobs")]
        site = next((s for s in segs if s != tenant), segs[0] if segs else None)
        if site:
            return await fetch_workday(client, host, site, tenant, query, location, max_pages)
    if "jobs.apple.com" in host:
        return await fetch_apple(client, query, location, max_pages)
    if "google.com" in host and "careers" in p.path:
        return await fetch_google(client, query, location, max_pages)
    ats, token = board_from_url(careers_url)
    if token:
        try:
            jobs = await fetch_board(client, ats, token)
        except (httpx.HTTPError, ValueError):
            jobs = []
        if jobs: return ats, jobs
    return None, []

CUSTOM = {"apple": fetch_apple, "google": fetch_google}

async def probe(client, name):
    slug = ALIAS.get(name, re.sub(r"[^a-z0-9]", "", name.lower()))
    for ats in ("greenhouse", "ashby", "lever"):
        try:
            jobs = await fetch_board(client, ats, slug)
            if jobs: return ats, jobs
        except Exception:
            pass
    return None, []

async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tracker", required=True)
    ap.add_argument("--companies", default=None, help="comma-separated company names")
    ap.add_argument("--urls", default=None, help="comma-separated posting URLs to append directly (Google, Apple, anywhere)")
    ap.add_argument("--company-name", default=None, help="company label for --urls rows")
    ap.add_argument("--search", default=None, help="search term for company sites (Google/Apple/Workday); defaults to profile.search.roles")
    ap.add_argument("--location", default="united states", help='location scope for company-owned sites (default "united states"; "" = all locations)')
    ap.add_argument("--max-pages", type=int, default=12, help="page cap per company-owned site")
    ap.add_argument("--careers-url", default=None, help="explicit careers/ATS URL (Workday/Greenhouse/Lever/Ashby/Google/Apple) for one company; pair with --company-name")
    ap.add_argument("--match", choices=["auto", "llm", "keyword"], default="auto",
                    help="how to match roles: 'llm' ranks by résumé+profile (needs ANTHROPIC_API_KEY), 'keyword' uses profile.search regex, 'auto' picks llm when a key is present")
    ap.add_argument("--near", default=None, help='commute area to keep roles within, e.g. "Seattle area" or "<city> <zip>" (LLM match; Remote always kept)')
    ap.add_argument("--relocate", action="store_true", help="with --near: also keep strong out-of-area roles as relocation options")
    ap.add_argument("--max-age-days", type=int, default=None, help="skip postings older than this; 0 = any age (default: profile.search.max_age_days, else 30)")
    ap.add_argument("--person", default=None, help="use people/<name>/ for the profile, résumé, tracker and logs")
    ap.add_argument("--profile", default="profile.yaml")
    args = ap.parse_args()
    if args.person: person.enter(args.person)
    from agent import llm
    llm.load_env()
    try:
        with open(args.profile) as f:
            prof = yaml.safe_load(f) or {}
    except FileNotFoundError:
        raise SystemExit(f"{args.profile} not found — copy profile.example.yaml to {args.profile} and fill it in.")
    except yaml.YAMLError as e:
        raise SystemExit(f"{args.profile} isn't valid YAML:\n  {e}")
    srch = prof.get("search", {}) or {}
    if args.near is None:
        args.near = srch.get("near")        # default commute area from profile.search.near
    max_age = args.max_age_days if args.max_age_days is not None else srch.get("max_age_days", 30)
    def rx_from(words):
        return re.compile("|".join(re.escape(w).replace(r"\ ", r"\s+") for w in words), re.I) if words else None
    if srch.get("title_match"):           # advanced: raw regex wins
        inc, exc = re.compile(srch["title_match"], re.I), re.compile(srch.get("title_exclude") or r"$^", re.I)
        lvl = None
    else:                                  # plain-language: roles / levels / exclude lists
        inc = rx_from(srch.get("roles")) or re.compile(r"$^")
        exc = rx_from(srch.get("exclude")) or re.compile(r"$^")
        lvl = rx_from(srch.get("levels"))
    out = src = args.tracker            # one tracker: read and write the same file
    if Path(src).exists():
        backup(src)
        wb = load_workbook(src)
        if "Job Tracker" not in wb.sheetnames:
            raise SystemExit(f'{src} has no "Job Tracker" sheet (found: {wb.sheetnames}). Point --tracker at the right file.')
        sh = wb["Job Tracker"]
    else:
        from openpyxl import Workbook
        from openpyxl.styles import Font
        print(f"'{args.tracker}' doesn't exist yet — creating a fresh tracker.")
        wb = Workbook(); sh = wb.active; sh.title = "Job Tracker"
        sh.append(["#","Company","Role","Level","Address / Location","City/Area","Mode","Approx Mi",
                   "Caltrain<1mi","Salary","Application URL","Notes","Status","Applied?","Date",
                   "Follow-up","ATS","Posted"])
        for c in range(1, 19): sh.cell(1, c).font = Font(bold=True)
        for col, w in {"B":18,"C":46,"F":22,"J":22,"K":60,"L":26,"M":22}.items():
            sh.column_dimensions[col].width = w
    posted_col = column(sh, "Posted")
    people = referrals.load(prof)
    seen_urls, seen_ids = set(), set()       # full URLs + (company, job-id) — id scoped to company
    def is_dup(company, url):
        return url in seen_urls or (jobid(url) and (str(company).strip().lower(), jobid(url)) in seen_ids)
    def remember(company, url):
        seen_urls.add(url)
        if jobid(url): seen_ids.add((str(company).strip().lower(), jobid(url)))
    for r in range(2, sh.max_row + 1):
        u = str(sh.cell(r, 11).value or "")
        if u: remember(sh.cell(r, 2).value, u)
    added = 0
    if args.urls:
        for u in [x.strip() for x in args.urls.split(",") if x.strip()]:
            label = args.company_name or re.sub(r"^www\.|\..*$", "", u.split("//")[-1].split("/")[0]).title()
            if is_dup(label, u): continue
            remember(label, u)
            r = sh.max_row + 1
            sh.cell(r,1).value = r - 1
            sh.cell(r,2).value = label
            sh.cell(r,3).value = "(added by URL — title on posting)"
            sh.cell(r,11).value = u
            sh.cell(r,12).value = f"Added by URL {date.today().isoformat()}"
            added += 1
        print(f"{added} URL row(s) appended")
    if not args.companies and not args.careers_url:
        wb.save(out); print(f"-> {out}"); return
    # one or more role queries (comma-separated --search, else profile.search.roles)
    queries = [q.strip() for q in (args.search or "").split(",") if q.strip()] or list(srch.get("roles") or [])
    use_llm = args.match == "llm" or (args.match == "auto" and llm.available())
    if args.match == "llm" and not llm.available():
        print("note: --match llm needs ANTHROPIC_API_KEY — falling back to keyword matching"); use_llm = False
    if args.near and not use_llm:
        print('note: --near filtering needs LLM matching (set ANTHROPIC_API_KEY); ignoring location for now')
    brief = llm.candidate_brief(prof) if use_llm else None
    if use_llm:
        print(f"matching: LLM relevance (résumé + profile)" + (f" within {args.near}" if args.near else ""))

    def refused_note(name, why):
        return (f"{name}: couldn't read its jobs. {why}. That is often a security check, which this tool won't try to get around. "
                f"If its jobs are on another site, pass that page with --careers-url. Otherwise pick postings in your browser and add them with:\n"
                f"   python discover.py --tracker {args.tracker} --urls \"<posting url>,...\" --company-name {name.title()}")

    async def union(fetch_one):
        """Run a query-driven fetcher once per role query; union jobs by URL. Returns (ats, jobs)."""
        ats, seen_u, acc = None, set(), []
        for q in (queries or [""]):
            try:
                a, js = await fetch_one(q)
            except SiteRefused as e:
                if not acc: raise
                print(f"  note: {e}, so the list may be incomplete"); break
            ats = a or ats
            for j in js:
                if j[2] not in seen_u:
                    seen_u.add(j[2]); acc.append(j)
        return ats, acc

    def keep_decisions(jobs):
        """Return list of (keep, reason) aligned to jobs — LLM ranking (role + location) or keyword regex."""
        if use_llm:
            return llm.rank_roles([(j.title, j.location) for j in jobs], brief, args.near or "", args.relocate)
        out = []
        for title, *_ in jobs:
            ok = bool(inc.search(title)) and not exc.search(title) and (not lvl or lvl.search(title))
            out.append((ok, ""))
        return out

    def append_jobs(name, ats, jobs):
        nonlocal added
        known = referrals.describe(referrals.at(people, name))
        new = 0
        found = len(jobs)
        jobs = [j for j in jobs if not is_dup(name, j.url)]
        recent = sorted((j for j in jobs if fresh(j, max_age)), key=lambda j: j.posted, reverse=True)
        for (title, loc, url, sal, posted), (keep, reason) in zip(recent, keep_decisions(recent)):
            if not keep or is_dup(name, url): continue
            remember(name, url)
            r = sh.max_row + 1
            sh.cell(r,1).value = r - 1; sh.cell(r,2).value = name.title()
            sh.cell(r,3).value = title; sh.cell(r,6).value = loc
            sh.cell(r,10).value = sal; sh.cell(r,11).value = url
            sh.cell(r,12).value = (f"Discovered {date.today().isoformat()}"
                                   + (f" — {reason}" if reason else ""))
            sh.cell(r,17).value = (f"{ats.title()} (reCAPTCHA v3 — apply by hand)" if ats in RECAPTCHA_V3
                                   else f"{ats.title()} ({'site' if ats in CUSTOM else 'auto'})")
            sh.cell(r,posted_col).value = posted
            if known: sh.cell(r, column(sh, "Referral")).value = known
            new += 1; added += 1
        if new and known: print(f"{name}: you know someone there, so ask about a referral first: {known}")
        print(f"{name}: {found} open roles on {ats}, {new} new matching rows appended"
              + (f" ({len(jobs) - len(recent)} posted more than {max_age} days ago skipped)" if len(jobs) > len(recent) else ""))

    async with httpx.AsyncClient(headers={"User-Agent": "Mozilla/5.0"}) as client:
        if args.careers_url:
            name = args.company_name or board_from_url(args.careers_url)[1] or re.sub(r"^www\.|\..*$", "", args.careers_url.split("//")[-1].split("/")[0])
            try:
                ats, jobs = await union(lambda q: fetch_from_url(client, args.careers_url, q, args.location, args.max_pages))
            except SiteRefused as e:
                print(refused_note(name, e)); ats = jobs = None
            if jobs is None: pass
            elif not jobs:
                print(f"{name}: couldn't read roles from {args.careers_url} — unsupported ATS, or pass a Workday cxs / board URL")
            else:
                append_jobs(name, ats, jobs)
        for name in [c.strip() for c in (args.companies or "").split(",") if c.strip()]:
            slug = ALIAS.get(name.lower(), re.sub(r"[^a-z0-9]", "", name.lower()))
            if slug in JS_GATED:
                print(f"{name}: {JS_GATED[slug]} — not auto-discoverable. Pick postings on the site and add them with:\n"
                      f"   python discover.py --tracker {args.tracker} --urls \"<posting url>,...\" --company-name {name.title()}")
                continue
            try:
                if slug in CUSTOM:
                    if not any(q.strip() for q in queries):
                        print(f"{name}: needs a search term — pass --search \"...\" or set profile.search.roles"); continue
                    ats, jobs = await union(lambda q: CUSTOM[slug](client, q, args.location, args.max_pages))
                else:
                    ats, jobs = await probe(client, name)
                    if not jobs:  # try Workday (registry, then best-effort auto-resolve)
                        wd = WORKDAY.get(slug) or await resolve_workday(client, slug)
                        if wd:
                            ats, jobs = await union(lambda q: fetch_workday(client, wd[0], wd[1], slug, q, args.location, args.max_pages))
            except SiteRefused as e:
                print(refused_note(name, e)); continue
            except Exception as e:
                print(f"{name}: discovery error ({type(e).__name__}: {str(e)[:100]}) — skipping"); continue
            if not jobs:
                print(f"{name}: no public board found (Greenhouse/Ashby/Lever/Workday/Google/Apple). "
                      f"If it's on another ATS, pass --careers-url \"<careers url>\" --company-name {name.title()}")
                continue
            append_jobs(name, ats, jobs)
    try:
        wb.save(out)
    except PermissionError:
        out = out.replace(".xlsx", f".rescued-{date.today().isoformat()}.xlsx")
        wb.save(out)
        print(f"(tracker was locked — open in Excel? — saved this run to {out} instead)")
    if llm.cost_note(): print(llm.cost_note())
    print(f"\n{added} rows appended -> {out}. Apply with: python run.py{f' --person {args.person}' if args.person else ''} --tracker {args.tracker} --company <name>")

if __name__ == "__main__":
    asyncio.run(main())
