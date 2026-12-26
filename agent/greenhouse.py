"""Greenhouse publishes each posting's application form: every question, whether it is
required, and its exact options. Read it, and attach it to the fields found on the page.
https://docs.greenhouse.io/job-board.html (public, no key; it cannot submit applications)"""
import html as html_lib
import re
from dataclasses import dataclass, field
from urllib.parse import parse_qs, quote, unquote, urlparse
import httpx

API = "https://boards-api.greenhouse.io/v1/boards"

@dataclass
class Question:
    name: str            # Greenhouse's field name: first_name, question_123, gender, ...
    label: str
    type: str            # input_file|input_text|textarea|multi_value_single_select|multi_value_multi_select
    required: bool
    options: list = field(default_factory=list)

    @property
    def multi(self): return self.type == "multi_value_multi_select"

def board_token(url):
    """Company token from a Greenhouse board, posting or embed URL, else None."""
    p = urlparse(url if "//" in url else f"https://{url}")
    host = (p.hostname or "").lower()
    if host != "greenhouse.io" and not host.endswith(".greenhouse.io"): return None
    first = next((unquote(s) for s in p.path.split("/") if s), None)
    if first == "embed":                  # embed/job_board?for=acme and embed/job_app?for=acme
        return (parse_qs(p.query).get("for") or [None])[0]
    return first

def is_board_home(url):
    """True for a company's Greenhouse job list, which is where links to closed postings lead."""
    return bool(board_token(url)) and len([s for s in urlparse(url).path.split("/") if s]) == 1

def is_listed(client, url):
    """True when Greenhouse's public API still lists this posting. False means only "not shown"."""
    found = posting([url])
    if not found: return False
    try:
        r = client.get(f"{API}/{quote(found[0], safe='')}/jobs/{found[1]}", timeout=12)
        return r.status_code == 200 and str(r.json().get("id")) == found[1]
    except Exception:
        return False

def form_url(found):
    """The bare application form for a (token, job id) from posting()."""
    return f"https://boards.greenhouse.io/embed/job_app?for={quote(found[0], safe='')}&token={found[1]}"

def posting(urls, html=""):
    """(company token, job id) worked out from the page's addresses and embed script, else None."""
    token = job = None
    for url in filter(None, urls):
        token = token or board_token(url)
        p = urlparse(url); q = parse_qs(p.query)
        in_path = re.search(r"/jobs/(\d+)", p.path) if board_token(url) else None
        job = job or (q.get("gh_jid") or [None])[0] or (in_path and in_path.group(1)) \
            or ((q.get("token") or [None])[0] if board_token(url) else None)
    if not token:                         # company careers pages load the board with a script tag
        m = re.search(r"greenhouse\.io/embed/job_board(?:/js)?\?(?:[^\"'\s]*&(?:amp;)?)?for=([\w-]+)", html)
        token = m and m.group(1)
    return (token, job) if token and job and str(job).isdigit() else None

def parse(job):
    """Flatten a job's question blocks into Questions, leaving out hidden inputs."""
    out = []
    groups = (job.get("questions") or []) + (job.get("location_questions") or [])
    for block in job.get("compliance") or []:
        groups += block.get("questions") or []
    for q in groups:
        required = bool(q.get("required"))
        for f in q.get("fields") or []:
            if f.get("type") == "input_hidden" or not f.get("name"): continue
            options = [str(v["label"]) for v in f.get("values") or [] if v.get("label")]
            out.append(Question(f["name"].removesuffix("[]"), q.get("label") or "", f.get("type") or "", required, options))
            required = False              # e.g. a resume as a file or as text: one of them is enough
    for q in (job.get("demographic_questions") or {}).get("questions") or []:
        out.append(Question(str(q["id"]), q.get("label") or "", q.get("type") or "", bool(q.get("required")),
                            [str(o["label"]) for o in q.get("answer_options") or [] if o.get("label")]))
    return out

async def fetch_form(urls, html="", client=None):
    """(questions, job location, posting text), or ([], "", "") when they can't be read (labels then decide)."""
    found = posting(urls, html)
    if not found: return [], "", ""
    url = f"{API}/{quote(found[0], safe='')}/jobs/{found[1]}?questions=true"
    try:
        if client: r = await client.get(url, timeout=12)
        else:
            async with httpx.AsyncClient() as c: r = await c.get(url, timeout=12)
        if r.status_code != 200: return [], "", ""
        job = r.json()
        text = re.sub(r"<[^>]+>", " ", html_lib.unescape(job.get("content") or ""))   # escaped HTML
        return parse(job), (job.get("location") or {}).get("name") or "", " ".join(html_lib.unescape(text).split())
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        return [], "", ""

def _same(label):
    label = re.sub(r"\(\s*(optional|required)\s*\)|[*✱]", " ", label.lower())
    return " ".join(re.findall(r"[^\W_]+", label))

def _names(f):
    """Greenhouse field names a page control's id/name could stand for."""
    out = set()
    for raw in (f.dom_id, f.name):
        m = re.fullmatch(r"job_application\[(\w+)\](\[\])?", raw or "")
        raw = m.group(1) if m else raw or ""
        out.add(raw.split("[]")[0])       # question_123[] and question_123[]_456 are one question
        if raw == "candidate-location": out.add("location")
    return out - {""}

def _fits(f, q):
    return (f.kind == "file") == (q.type == "input_file") and not (f.kind == "textarea" and q.options)

def attach(fields, questions, make_group):
    """Tell each page field which published question it is. Returns (fields, missing), where
    missing = labels of required questions that no field on the page could be tied to.
    make_group(question, checkboxes) builds one field from a question's separate checkboxes."""
    left, fields = list(questions), list(fields)

    def tie(f, q):
        f.key, f.question, f.multi = q.name, q.label, q.multi
        if f.kind == "file": f.required = q.required or "*" in f.label
        else: f.required = f.required or q.required
        if f.kind == "text" and q.options: f.options = [(o, None) for o in q.options]
        left.remove(q)

    controls = [f for f in fields if f.kind != "checkbox"]
    for f in controls:
        q = next((q for q in left if q.name in _names(f) and _fits(f, q)), None)
        if q: tie(f, q)
    for f in controls:                    # otherwise by label, only where it is unique on both sides
        if f.key: continue
        qs = [q for q in left if _same(q.label) and _same(q.label) == _same(f.label) and _fits(f, q)]
        twins = [g for g in controls if not g.key and _same(g.label) == _same(f.label)]
        if len(qs) == 1 and len(twins) == 1: tie(f, qs[0])

    for q in [q for q in left if q.options]:
        boxes = [f for f in fields if f.kind == "checkbox" and q.name in _names(f)]
        if not boxes:
            wanted = [_same(o) for o in q.options]
            boxes = [f for f in fields if f.kind == "checkbox" and _same(f.label) in wanted]
            if sorted(_same(f.label) for f in boxes) != sorted(wanted): continue   # not clearly this question's
        fields[fields.index(boxes[0])] = make_group(q, boxes)
        fields = [f for f in fields if not any(f is b for b in boxes)]
        left.remove(q)
    missing = []
    for q in left:
        if q.required and q.name == "location" and any("location" in f.label.lower() for f in fields): continue
        if q.required: missing.append(q.label)
    return fields, missing
