"""ATS-agnostic form discovery and filling. Works on rendered DOM via Playwright."""
import re
from dataclasses import dataclass, field
from pathlib import Path

from agent.places import countries, job_countries
from agent.forms.match import match_accept, match_decline, match_option

class NoOptionMatch(ValueError):
    """The form offers choices and none of them clearly states the answer."""

@dataclass
class Field:
    handle: object
    kind: str            # text|email|tel|textarea|select|file|checkbox|radio-group|checkbox-group
    label: str
    required: bool
    options: list = field(default_factory=list)
    name: str = ""
    dom_id: str = ""
    # filled in when the site publishes its form definition (agent/greenhouse.py)
    key: str = ""        # the site's own name for the question
    question: str = ""   # the question's published wording
    multi: bool = False  # more than one option may be chosen

    @property
    def ask(self): return self.question or self.label

H = [  # (regex on label, profile path)
    (r"\bfirst\s*name\b", "candidate.first_name"),
    (r"\blegal name\b", "candidate.full_name"),
    (r"\b(last\s*name|surname|family name)\b", "candidate.last_name"),
    (r"^(full\s*)?name\b(?! of)", "candidate.full_name"),
    (r"\be-?mail\b", "candidate.email"),
    (r"\b(tele)?phone\b|\bmobile (phone|number)\b|^mobile\W*$", "candidate.phone"),
    (r"\blinkedin\b", "candidate.linkedin"),
    (r"(portfolio|work samples?).{0,12}password", "candidate.portfolio_password"),
    (r"\bpronouns?\b", "candidate.pronouns"),
    (r"^(?!.*(github|gitlab|twitter|facebook|instagram|dribbble|behance)).*\b(portfolio|website|personal site|url)\b",
     "candidate.website"),
    (r"^(current |your |candidate )?location\b|\b(current|your|home) (city|location)\b|^city\b|"
     r"\b(what|which) city\b|where.*\b(based|located)\b|current.*\bresidence\b", "candidate.location"),
    (r"\bcountry\b", "candidate.country"),
    (r"\b(zip|postal)\b", "candidate.zip"),
    (r"\b(street )?address\b", "candidate.address"),
    (r"\bcurrent (company|employer)\b|\bmost recent (company|employer)\b|^company name", "work.most_recent_employer"),
    (r"^(job )?title\b|\b(current|recent) (job |position )?title\b", "work.current_title"),
    (r"\bhow did you (first )?(hear|find|learn)\b|how.*hear.*about", "work.how_heard"),
    (r"\bnotice period\b|\bstart date\b|when.*\bavailable\b|\bavailable (from|to start)\b|"
     r"when can you start|start a new role|earliest.*start", "work.notice_period"),
    (r"\b(state|where)\b.*(reside|currently live)|which (u\.?s\.? )?state\b", "candidate.state"),
]
SENSITIVE = [
    (r"\bsponsor(ship)?\b|\bvisas?\b", "work.requires_sponsorship"),   # MUST precede authorization: sponsorship questions often say "work authorization"
    (r"\bauthori[sz]|legally.*\bwork\b|right to work", "work.work_authorization"),
    (r"\bsalary\b|\bcompensation\b|\bpay (expectation|range)", "work.salary_expectation"),
    (r"\bgender\b", "eeoc.gender"),
    (r"\btransgender\b", "eeoc.transgender"),
    (r"\bsexual orientation\b|\blgbtq?", "eeoc.sexual_orientation"),
    (r"\bfirst.?generation\b", "eeoc.first_generation"),
    (r"\bhispanic\b|\blatin[oaxe]?\b", "eeoc.hispanic_latino"),
    (r"\brac(e|ial)\b|\bethnic", "eeoc.race_ethnicity"),
    (r"\bveterans?\b", "eeoc.veteran_status"),
    (r"\bdisab(led|ilit)", "eeoc.disability_status"),
    (r"18\+|over (the age of )?18|at least 18 years", "candidate.over_18"),
    (r"^i identify\b|^do you identify\b", "eeoc.self_id_misc"),  # catch-all: must stay last
]
# Open questions about experience: a stored fact is never the answer, whatever words they contain.
ESSAY_RX = re.compile(r"^(please )?(tell us|share|explain|walk us|why\b|describe (a|an|how|the|your (experience|approach|role)))|"
                      r"\bexperience (with|in|of|managing|leading|working)\b|\bfavou?rite\b", re.I)

INTEREST_RX = re.compile(r"\bwhy\b.*\b(you|us|join|work|role|company|interested)\b|\b(interests?|excites?|motivates?|draws?|drew) you\b|"
                         r"\binterested in (this|the|our|working|joining)\b", re.I)

def wants_essay(f):
    """A question to answer in the candidate's own words, not with a fact."""
    return not f.options and (f.kind == "textarea" or f.kind == "text" and bool(ESSAY_RX.search(f.ask) or INTEREST_RX.search(f.ask)))

# Greenhouse's fixed field names say what is being asked without reading the label.
KEYS = {"first_name": "candidate.first_name", "last_name": "candidate.last_name", "email": "candidate.email",
        "phone": "candidate.phone", "location": "candidate.location"}
SENSITIVE_KEYS = {"gender": "eeoc.gender", "race": "eeoc.race_ethnicity", "hispanic_ethnicity": "eeoc.hispanic_latino",
                  "veteran_status": "eeoc.veteran_status", "disability_status": "eeoc.disability_status"}

def checkbox_group(q, boxes):
    """One field for a question whose options are separate checkboxes."""
    f = Field(boxes[0].handle, "checkbox-group", q.label, q.required, [(b.label, b.handle) for b in boxes],
              boxes[0].name, key=q.name, question=q.label, multi=q.multi)
    f.page = getattr(boxes[0], "page", None)
    return f

def get(profile: dict, path: str):
    cur = profile
    for p in path.split("."):
        if not isinstance(cur, dict) or p not in cur: return None
        cur = cur[p]
    return cur


_SNAP = Path(__file__).with_name("snapshot.js").read_text()
_RETAG = Path(__file__).with_name("retag.js").read_text()

def _mk(page, d):
    f = Field(page.locator(f'[data-aa="{d["aa"]}"]'), d["kind"], d["label"], d["required"],
              [(t, v) for t, v in d["options"]], d.get("name", ""), d.get("id", ""))
    f.page, f.aa = page, d["aa"]
    if d["kind"] == "radio-group":
        f.options = [(t, page.locator(f'[data-aa="{aa}"]')) for t, aa in d["options"]]
    return f

async def discover(page) -> list[Field]:
    data = await page.evaluate(_SNAP)
    return [_mk(page, d) for d in data]

async def retag(f: Field):
    aa = await f.page.evaluate(_RETAG, [f.label, f.kind, f.dom_id])
    if aa is None: return False
    f.aa, f.handle = aa, f.page.locator(f'[data-aa="{aa}"]')
    return True


CONSENT_RX = re.compile(r"\backnowledge|\bprivacy (notice|policy)\b|\bterms (of (use|service|employment)|(and|&) conditions)\b|\bconsent to\b", re.I)

# Consent and binding agreements are the candidate's to give, box by box.
PERSONAL_CONSENT_RX = re.compile(r"\bconsent|\barbitration\b|\bbe bound\b|\bbackground check|\bi authori[sz]e\b|\b(sms|text messages?|marketing)\b", re.I)
# Citizenship and immigration status: no stored fact answers these, and nothing may guess them.
LEGAL_RX = re.compile(r"\bcitizen|\bnationalit|\bpermanent residen|\bimmigration\b|\bwork permit|\beligible to work\b|\bexport control", re.I)
WORK_PATHS = ("work.requires_sponsorship", "work.work_authorization")
HOME = "united states"   # work_authorization and requires_sponsorship in the profile are about the US

def _work_answer(path, asked, profile):
    """The stored answer for the countries asked about, or None unless it is the same for all of them."""
    key = path.split(".")[1]
    other = {}
    for name, facts in (get(profile, "work.other_countries") or {}).items():
        for c in countries(name) or {str(name).lower()}: other[c] = facts or {}
    found = [get(profile, path) if c == HOME else other.get(c, {}).get(key) for c in asked]
    return found[0] if found and all(v == found[0] for v in found) else None

def _custom_answer(lab, profile, company, about=None):
    """The candidate's own answer to this question. `about` = countries it must have been written for."""
    entries = get(profile, "answers.custom") or []
    for entry in sorted(entries, key=lambda e: not e.get("company")):   # an answer for this company beats a general one
        if entry.get("company") and str(entry["company"]).strip().lower() != str(company or "").strip().lower(): continue
        if about is not None and not (about and about <= countries(entry.get("match", ""))): continue
        try:
            hit = re.search(entry.get("match", ""), lab, re.I)
        except re.error:
            hit = entry.get("match", "").lower() in lab
        if hit: return str(entry.get("answer", ""))
    return None

def map_field(f: Field, profile: dict, job: dict = None):
    """Returns (value, source) or (None, None).
    source: 'profile'|'custom'|'sensitive'|'decline'|'consent'|
    'sensitive-missing'|'consent-missing'|'file-missing'."""
    lab, company = f.ask.lower(), (job or {}).get("company")
    texts = [t for t, _ in f.options]
    consent, essay = CONSENT_RX.search(lab), ESSAY_RX.search(lab)
    if f.kind != "file" and PERSONAL_CONSENT_RX.search(lab):
        custom = _custom_answer(lab, profile, company)
        return (custom, "profile") if custom is not None else (None, "consent-missing")
    path = SENSITIVE_KEYS.get(f.key)
    if path: consent = essay = None      # a standard question, whatever its label looks like
    elif f.key in KEYS:
        v = get(profile, KEYS[f.key])
        if v: return (str(v), "profile")
    path = path or next((p for rx, p in SENSITIVE if re.search(rx, lab)), None)
    if not path and f.kind != "file" and LEGAL_RX.search(lab): path = "legal"
    if path:
        # A consent or essay question that also touches a sensitive topic is not asking for the
        # stored fact, so only an answer the candidate wrote for it will do.
        v = None if consent or essay or f.kind == "textarea" else get(profile, path)
        about = None
        if path in WORK_PATHS:            # an answer about one country says nothing about another
            asked = countries(f.ask) or job_countries((job or {}).get("location"))
            if asked != {HOME}: about = asked
            v = None if v is None and asked == {HOME} else _work_answer(path, asked, profile)
        if v is None:
            custom = _custom_answer(lab, profile, company, about)
            if custom is not None: return (custom, "profile")
            i = match_decline(texts)
            if i is not None: return (texts[i], "decline")
            return (None, "sensitive-missing")
        if isinstance(v, bool): v = "Yes" if v else "No"
        return (v, "sensitive")
    if consent and f.options:
        i = match_accept(texts)
        if i is not None and PERSONAL_CONSENT_RX.search(texts[i]): return (None, "consent-missing")
        if i is not None: return (texts[i], "profile")
    if consent and f.kind == "text":
        return ("acknowledge", "consent")  # combobox acknowledgments: pick the accept option
    if f.kind == "checkbox":
        if re.search(r"i agree|certify|acknowledge|i confirm", lab):
            return ("Yes", "profile")
        hh = get(profile, "work.how_heard") or []
        hh = hh if isinstance(hh, list) else [hh]
        if any(h.lower() == lab.strip().lower() for h in hh):
            return ("Yes", "profile")
        return (None, None)
    custom = _custom_answer(lab, profile, company)
    if custom is not None: return (custom, "custom")
    if f.kind == "file":
        lab = f.key.replace("_", " ") if f.key in ("resume", "cover_letter") else lab
        kinds = {"resume": r"\br[eé]sum[eé]|\bcv\b|curriculum vitae", "cover": r"\bcover\b"}
        at = {k: m.start() for k, rx in kinds.items() if (m := re.search(rx, lab))}
        kind = min(at, key=at.get) if at else ("resume" if not lab else None)
        if kind is None: return (None, "file-missing")
        p = get(profile, "candidate.resume_path" if kind == "resume" else "candidate.cover_letter_path")
        return (p, "profile") if p and Path(p).exists() else (None, "file-missing")
    if re.search(r"(portfolio|website).*password", lab) \
            and not re.search(r"(portfolio|website|site)('s)? password|password (for|to)\b", lab) and get(profile, "candidate.website"):
        link, pw = get(profile, "candidate.website"), get(profile, "candidate.portfolio_password")
        return (f"{link} (password: {pw})" if pw else str(link), "profile")   # "Portfolio + Password" wants both
    if not essay:
        for rx, path in H:
            if re.search(rx, lab):
                v = get(profile, path)
                if v: return (v if isinstance(v, list) else str(v), "profile")
    return (None, None)

async def choose_combobox(f, choose, query=None):
    """Open a custom combobox (react-select style) and click the option `choose` picks.
    `choose` takes the option texts and returns an index or None. Returns the clicked text,
    None when the field offers no options, and raises NoOptionMatch when none of them fits."""
    pg = f.page
    offered = []

    async def attempt():
        ctrl = await f.handle.get_attribute("aria-controls")
        opts = pg.locator(f'[id="{ctrl}"] [role=option]') if ctrl else pg.locator("[role=option]:visible")
        if ctrl and not await opts.count():
            opts = pg.locator("[role=option]:visible")
        texts = [t.strip() for t in await opts.all_inner_texts()]
        offered.extend(texts)
        i = choose(texts)
        if i is None: return None
        await opts.nth(i).click(timeout=5000)
        return texts[i]

    await pg.keyboard.press("Escape")
    await f.handle.scroll_into_view_if_needed()
    await f.handle.click(timeout=5000)
    await pg.wait_for_timeout(700)
    picked = await attempt()
    if picked is None and query:   # type-ahead widget: real keystrokes, short query
        await f.handle.fill("")
        await pg.keyboard.type(query, delay=50)
        await pg.wait_for_timeout(1600)
        picked = await attempt()
        if picked is None: await f.handle.fill("")
    await pg.keyboard.press("Escape")
    if picked is None and offered:
        raise NoOptionMatch(f"none of the {len(offered)} options clearly matches: {[t[:45] for t in offered[:8]]}")
    return picked

def _pick(f, value, any_of):
    """Index into f.options for a value or list of values."""
    values = value if isinstance(value, list) else [value]
    if len(values) > 1 and not any_of:
        raise NoOptionMatch(f"one choice allowed, but the profile lists {len(values)}")
    texts = [t for t, _ in f.options]
    for v in values:
        i = match_option(v, texts)
        if i is not None: return i
    raise NoOptionMatch(f"no option clearly matches the stored answer; offered: {[t[:45] for t in texts[:8]]}")

async def fill_field(f: Field, value, source="profile"):
    """Fill one field and return what was entered. Raises when the form's choices do not clearly include the answer."""
    any_of = source != "sensitive"   # e.g. how_heard lists alternatives; a race list means all of them
    if f.kind == "file":
        await f.handle.set_input_files(value); return Path(str(value)).name
    if f.kind == "select":
        i = _pick(f, value, any_of)
        await f.handle.select_option(value=f.options[i][1]); return f.options[i][0]
    if f.kind == "radio-group":
        i = _pick(f, value, any_of)
        await f.options[i][1].check(); return f.options[i][0]
    if f.kind == "checkbox-group":
        texts = [t for t, _ in f.options]
        values = value if isinstance(value, list) else [value]
        picks = [match_option(v, texts) for v in values]
        if not any_of and None in picks or all(i is None for i in picks) or (not f.multi and len(set(picks)) > 1):
            raise NoOptionMatch(f"the options do not clearly include the stored answer: {[t[:45] for t in texts[:8]]}")
        for i in picks:
            if i is not None: await f.options[i][1].check()
        return ", ".join(texts[i] for i in dict.fromkeys(picks) if i is not None)
    if f.kind == "checkbox":
        if str(value).lower() in ("yes", "true", "1"):
            await f.handle.check()
            if not await f.handle.evaluate("e=>e.checked"):
                raise ValueError(f"checkbox did not register: {f.label!r}")
            return "Checked"
        return "Not checked"
    values = value if isinstance(value, list) else [value]
    if len(values) > 1 and not any_of and not f.multi and \
            not (f.kind == "text" and not f.key and await f.handle.evaluate("e => !!e.closest('[class*=is-multi]')")):
        raise NoOptionMatch(f"one answer allowed, but the profile lists {len(values)}")
    if f.kind == "text":
        if f.options and source != "consent":   # published options: rule out a mismatch before touching the page
            for v in [values] if any_of else values:
                _pick(f, v, any_of)
        combo = await f.handle.evaluate("""e=>e.getAttribute('aria-autocomplete')==='list'||e.getAttribute('role')==='combobox'||!!e.closest('[role=combobox]')""")
        if combo or f.options or source in ("sensitive", "consent", "llm"):   # some comboboxes carry no role; look before typing
            picked = []
            for n, v in enumerate(values):
                choose = match_accept if source == "consent" else (lambda texts, v=v: match_option(v, texts))
                query = " ".join(str(v).split(",")[0].split()[:3]) if combo and source != "consent" else None
                try:
                    picked.append(await choose_combobox(f, choose, query))
                except NoOptionMatch:
                    if not any_of or n == len(values) - 1: raise
                    continue
                if any_of or picked[-1] is None: break
            if any(picked): return ", ".join(filter(None, picked))
            await f.handle.fill(str(values[0]))
            if combo:   # without a suggestion list, make sure the widget keeps the typed text
                await f.page.keyboard.press("Tab")
                await f.page.wait_for_timeout(200)
                if not await f.handle.input_value():
                    raise NoOptionMatch("the widget discarded the typed answer")
            return str(values[0])
    text = ", ".join(str(v) for v in values)
    await f.handle.fill(text)
    return text
