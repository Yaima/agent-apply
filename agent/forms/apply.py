"""Generic application flow used for greenhouse/lever/ashby (rendered-DOM driven)."""
import os, re
from agent.forms import common
from agent import greenhouse, llm

INVISIBLE_CAPTCHA_ATS = {"ashby"}
SUBMIT_RX = re.compile(r"submit application|submit|apply now|send application", re.I)
CONFIRM_RX = re.compile(r"thank you|application (was )?(submitted|received)|we('| ha)ve received", re.I)

_HEADINGS = """() => [document.title, ...[...document.querySelectorAll('h1, h2')].map(e => e.innerText)]
  .map(t => (t || '').replace(/\\s+/g, ' ').trim()).filter(Boolean)"""
# Visible Apply controls. A link's address is given unless it only moves within the page.
_APPLY = """() => [...document.querySelectorAll('a, button')].flatMap((e, i) => {
  const r = e.getBoundingClientRect(), text = (e.innerText || '').trim();
  if (r.width < 2 || r.height < 2 || !/^apply(\\s+(now|here|today|online|for|to)\\b.*)?$/i.test(text)) return [];
  e.dataset.aaApply = i;
  const here = location.href.split('#')[0];
  const href = e.tagName === 'A' && /^http/.test(e.href) && e.href.split('#')[0] !== here ? e.href : '';
  return [{ i, href }];
})"""
_SHORT = {"sr": "senior", "jr": "junior", "mgr": "manager", "eng": "engineer"}

def _words(text):
    text = re.sub(r"\([^)]*\)", " ", text or "")       # "(6-mo contract)" and similar notes in the tracker
    return {_SHORT.get(w, w) for w in re.findall(r"[a-z0-9]{2,}", text.lower())} - {"and", "of", "the", "for", "amp"}

def names_role(role, headings):
    """Does one of the page's headings name this role? None when the tracker has no usable title."""
    want = set() if str(role or "").startswith("(added by URL") else _words(str(role or ""))
    if not want: return None
    return any(len(want & _words(h)) >= 0.8 * len(want) for h in headings)

def _job_ids(url):
    return set(re.findall(r"\d{6,}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", url or "", re.I))

async def _is_this_job(page, job):
    """The page is the tracker row's posting: same job id in the address, or a heading that names the role."""
    if _job_ids(job.get("url")) & _job_ids(page.url): return True
    return names_role(job.get("role"), await page.evaluate(_HEADINGS)) is not False

async def goto_application(page, url, ats, job):
    """Open the posting and go to its form. Returns False, having followed nothing, when the
    page is some other job or a list of jobs."""
    if ats == "ashby" and "ashbyhq.com" in url and not url.rstrip("/").endswith("/application"):
        url = url.rstrip("/") + "/application"
    await page.goto(url, wait_until="domcontentloaded", timeout=45000)
    for _ in range(3):                    # career pages often draw their headings late
        await page.wait_for_timeout(2500)
        if await _is_this_job(page, job):
            job["posting"] = await page.evaluate("document.body.innerText")
            break
    else:
        return False
    if _is_form(await common.discover(page)): return True
    # Lever and many Greenhouse pages need a click-through to the form
    found = await page.evaluate(_APPLY)
    links = {c["href"] for c in found if c["href"]}
    if len(links) > 1:                    # Apply links to several jobs: only this job's own will do
        ids = _job_ids(job.get("url"))
        links = {h for h in links if ids & _job_ids(h)}
        if len(links) != 1: return True   # stay here; the caller reports that no form was found
    if links:
        await page.goto(links.pop(), wait_until="domcontentloaded", timeout=45000)
    elif found:
        await page.locator(f'[data-aa-apply="{found[0]["i"]}"]').click()
    if found: await page.wait_for_timeout(2500)
    return True

async def detect_blockers(page):
    cap = page.locator('iframe[src*="recaptcha"]:visible, iframe[src*="hcaptcha"]:visible, .h-captcha:visible, .g-recaptcha:visible')
    for i in range(await cap.count()):
        box = await cap.nth(i).bounding_box()
        if box and box["width"] > 10 and box["height"] > 10:
            return "captcha-challenge"
    if re.search(r"sign in|log in to apply|create.*account", (await page.title()).lower()):
        return "login-wall"
    return None

async def _needs_answer(f):
    """False for a repeated control that is hidden, gone, or already answered."""
    if f.kind in ("radio-group", "checkbox-group"):
        return not any([await opt.is_checked() for _, opt in f.options])
    if not await f.handle.count(): return False
    if f.kind != "file" and not await f.handle.is_visible(): return False
    return not await f.handle.input_value()

async def fill_fields(page, fields, profile, job, upload=True, answers=None, drafts=None):
    """Returns (filled, unmapped, lowest LLM confidence). unmapped = fields left for a person.
    upload=False attaches no files: sites can receive a file as soon as it is chosen.
    answers: a list to add an entry to for each question, for the review sheet.
    drafts: a dict that receives question -> draft for essay questions, which are never filled in."""
    posting, job = job.get("posting", ""), {k: v for k, v in job.items() if k != "posting"}
    drafts = {} if drafts is None else drafts
    answers = [] if answers is None else answers
    secret = common.get(profile, "candidate.portfolio_password")
    def record(f, answer, source, quotes=()):
        if secret: answer = answer.replace(str(secret), "(your portfolio password)")
        answers.append({"question": f.ask, "answer": answer, "source": source, "quotes": list(quotes)})
    filled, unmapped, min_conf, seen = [], [], 1.0, set()
    for f in fields:
        if f.kind != "file" and not f.ask:
            if f.required: unmapped.append((f.name or "(unlabelled field)", "needs human: field has no readable label"))
            continue
        if (f.ask, f.kind) in seen:
            # the label can't tell the two apart, so the first one's answer may be wrong here
            if f.required and f.kind != "checkbox" and await _needs_answer(f):
                unmapped.append((f.ask, "needs human: another field has the same label"))
            continue
        seen.add((f.ask, f.kind))
        value, source = common.map_field(f, profile, job)
        async def with_retry(op):
            try:
                return await op()
            except common.NoOptionMatch:
                raise                       # a wrong or missing choice won't improve on a second try
            except Exception:
                if not await common.retag(f): raise
                return await op()
        if source == "file-missing":
            if f.required:
                unmapped.append((f.ask, "needs human: required file — check that candidate.resume_path / cover_letter_path points to an existing file"))
            continue
        if f.kind == "file" and value and not upload:
            filled.append((f.ask, f"not attached in this run: {os.path.basename(str(value))}"))
            record(f, f"{os.path.basename(str(value))} (not attached in this run)", "file"); continue
        if source == "consent-missing":
            if f.required or "demographic" in f.ask.lower():   # needed once a demographic question is answered
                unmapped.append((f.ask, "needs human: consent or a binding agreement"))
            continue
        if source == "sensitive-missing":
            chosen = None
            if f.kind == "text":
                try:
                    chosen = await with_retry(lambda: common.choose_combobox(f, common.match_decline))
                except Exception:
                    pass                    # no decline option: left for the person below
            if chosen:
                filled.append((f.ask, f"decline:{chosen[:40]}")); record(f, chosen, "decline"); continue
            if f.required:
                unmapped.append((f.ask, "needs human: demographic/legal field with no decline option or profile value"))
            continue
        if f.kind == "checkbox" and value is None:
            continue  # option-style checkboxes (e.g. 'how did you hear') are never individually required
        quotes = ()
        if value is None and source is None and f.required:
            if f.multi:
                unmapped.append((f.ask, "needs human: choose all that apply")); continue
            if common.wants_essay(f):
                r = llm.draft_answer(f.ask, profile, job, posting)
                if r["draft"]: drafts[f.ask] = r
                unmapped.append((f.ask, r.get("reason") or "needs human: rewrite the draft in your own words"))
                continue
            r = llm.answer_question(f.ask, f.kind, f.options, profile, job)
            if r.get("answer") and r.get("confidence", 0) >= profile["policy"]["min_confidence"]:
                value, source, min_conf, quotes = r["answer"], "llm", min(min_conf, r["confidence"]), r.get("quotes", ())
            else:
                unmapped.append((f.ask, r.get("reason", "no mapping")))
                continue
        if value is None:
            record(f, "", "blank"); continue
        try:
            try:
                entered = await with_retry(lambda: common.fill_field(f, value, source))
            except common.NoOptionMatch:
                # the candidate wrote a sentence and the form wants a choice: ask which option it means
                if source != "custom" or not f.options or f.multi: raise
                r = llm.answer_question(f.ask, f.kind, f.options, profile, job)
                if not r.get("answer") or r.get("confidence", 0) < profile["policy"]["min_confidence"]: raise
                value, source, min_conf, quotes = r["answer"], "llm", min(min_conf, r["confidence"]), r.get("quotes", ())
                entered = await with_retry(lambda: common.fill_field(f, value, source))
            filled.append((f.ask, source))
            record(f, entered, "file" if f.kind == "file" else source, quotes)
        except Exception as e:
            if f.required:
                unmapped.append((f.ask, f"fill-error: {str(e)[:200]}"))
            else: record(f, "", "blank")
    answers += [{"question": q, "answer": why, "source": "you", **drafts.get(q, {})} for q, why in unmapped]
    return filled, unmapped, min_conf

# Confirmation must be new: wording that was already on the page before the click only counts
# once the form itself is gone.
_COUNT_CONFIRM = "rx => (document.body.innerText.match(new RegExp(rx, 'gi')) || []).length"
_CONFIRMED = """([rx, before]) => {
  const found = (document.body.innerText.match(new RegExp(rx, 'gi')) || []).length;
  if (found > before) return true;
  const shown = [...document.querySelectorAll('input:not([type=hidden]), textarea, select')]
    .some(e => { const r = e.getBoundingClientRect(); return r.width > 1 && r.height > 1; });
  return found > 0 && !shown;
}"""
# True when the browser itself would block the submit because a required field is empty or invalid.
_BLOCKED = "b => !!b.form && !b.form.noValidate && !b.formNoValidate && !b.form.checkValidity()"
_TYPED = "() => [...document.querySelectorAll('textarea, input')].map(e => e.value || '')"
_CAPTCHA_SOLVED = """() => [...document.querySelectorAll('[name=g-recaptcha-response],[name=h-captcha-response]')].some(e => e.value)"""

FRAME = 'iframe[src*="greenhouse"], iframe[src*="ashbyhq"], iframe#grnhse_iframe[src]'

def _is_form(fields):
    return any(f.kind == "file" or "email" in f.label.lower() for f in fields)

async def run(page, url, ats, profile, job, screenshot_path, live=False, pause_for_human=None, review_pause=None, allow_flagged=False, confirm_timeout=20000,
              get_form=None, form_timeout=8000, answers=None):
    """Returns dict(status='submitted'|'dry-run-ok'|'exception', reason, detail, filled, unmapped).
    get_form(urls, html) reads a Greenhouse posting's published questions and location; without it, labels decide.
    answers: a list that receives an entry for each question, for the review sheet."""
    job, drafts = dict(job), {}
    if not await goto_application(page, url, ats, job):
        await page.screenshot(path=screenshot_path, full_page=True)
        return {"status": "exception", "reason": "different-page",
                "detail": f"the page doesn't name this role: {(await page.title())[:80]!r} at {page.url}"}
    body = await page.content()
    if re.search(r"sign in to apply|log in to apply", body[:5000], re.I):
        return {"status": "exception", "reason": "login-wall", "detail": page.url}
    if re.search(r"candidates.{0,4}AI usage|policy for using AI in (our|the) application|do not use AI assist|without (the use of|using) AI (assistants|tools)", body, re.I):
        return {"status": "exception", "reason": "ai-policy-human-required",
                "detail": "posting declares an AI-usage policy for applications; complete by hand"}
    fields = await common.discover(page)
    if not _is_form(fields):
        # company career pages often load the form late, or inside a Greenhouse/Ashby frame
        try:
            await page.wait_for_selector(f"input[type=file], input[type=email], {FRAME}", state="attached", timeout=form_timeout)
        except Exception:
            pass
        src = await page.evaluate("s => { const f = document.querySelector(s); return f ? f.src : null }", FRAME)
        found = greenhouse.posting([page.url, url], await page.content()) if ats == "greenhouse" else None
        fields = await common.discover(page)
        for next_url in filter(None, (src, found and greenhouse.form_url(found))):
            if _is_form(fields): break
            await page.goto(next_url, wait_until="domcontentloaded", timeout=45000)
            await page.wait_for_timeout(2500)
            fields = await common.discover(page)
        if not _is_form(fields):
            await page.screenshot(path=screenshot_path, full_page=True)
            return {"status": "exception", "reason": "no-application-form", "detail": f"{len(fields)} fields found at {page.url}"}
    questions, location, description = await get_form([page.url, url], await page.content()) if get_form and ats == "greenhouse" else ([], "", "")
    job |= {"location": location or job.get("location") or "", "posting": description or job.get("posting", "")}
    # attach files only when this run can go on to submit the form
    upload = live and review_pause is not None and (ats not in INVISIBLE_CAPTCHA_ATS or allow_flagged)
    has_definition = bool(questions)
    filled, unmapped, min_conf, missing, known = [], [], 1.0, [], set()
    for _ in range(3):   # an answer can reveal another question, e.g. Race after Hispanic/Latino = No
        fields = [f for f in fields if (f.dom_id or f.name, f.label, f.kind) not in known]
        if not fields: break
        known |= {(f.dom_id or f.name, f.label, f.kind) for f in fields}
        if questions:
            fields, missing = greenhouse.attach(fields, questions, common.checkbox_group)
            done = {f.key for f in fields}
            questions = [q for q in questions if q.name not in done]
        done = await fill_fields(page, fields, profile, job, upload, answers, drafts)
        filled += done[0]; unmapped += done[1]; min_conf = min(min_conf, done[2])
        fields = await common.discover(page)
    if answers is not None:
        answers += [{"question": q, "answer": "required, but not found on the page", "source": "you"} for q in missing]
    info = {"form_definition": has_definition, "not_found_on_page": missing}
    await page.screenshot(path=screenshot_path, full_page=True)
    if unmapped and (not live or review_pause is None or (ats in INVISIBLE_CAPTCHA_ATS and not allow_flagged)):
        return {"status": "exception", "reason": "required-fields-unresolved",
                "detail": "; ".join(l for l, _ in unmapped[:5]), "filled": filled, "unmapped": unmapped, **info}
    if not live:
        return {"status": "dry-run-ok", "filled": filled, "unmapped": [], "confidence": min_conf, **info}
    # LIVE — a human must authorize every submit; there is no autonomous submit path.
    if review_pause is None:
        return {"status": "exception", "reason": "no-human-review",
                "detail": "refusing to submit without a human reviewer (--live requires --headed)", "filled": filled}
    if ats in INVISIBLE_CAPTCHA_ATS and not allow_flagged:
        return {"status": "exception", "reason": "recaptcha-v3-apply-by-hand", "filled": filled,
                "detail": f"{ats} uses invisible reCAPTCHA v3, which scores the whole browser session; "
                          "automated submits get flagged as spam. The form was filled for your reference — "
                          "apply by hand in your normal browser, or use --assist to fill it inside your own session."}
    btn = page.locator("button:visible, input[type=submit]:visible").filter(has_text=SUBMIT_RX).first
    if not await btn.count():
        return {"status": "exception", "reason": "no-submit-button", "detail": "", "filled": filled, "unmapped": unmapped}
    # Final, authoritative human gate: the reviewer finishes anything unresolved in the browser,
    # then decides submit vs skip. Nothing is clicked until they choose "submit".
    todo = [label for label, _ in unmapped] + [f"{label} (required, but not found on the page)" for label in missing]
    before = await page.evaluate(_COUNT_CONFIRM, CONFIRM_RX.pattern)
    while True:
        if await review_pause(page, todo) == "skip":
            return {"status": "exception", "reason": "human-skipped", "filled": filled, "unmapped": unmapped,
                    "detail": "you chose not to submit this one" + (f"; unresolved: {'; '.join(todo[:5])}" if todo else "")}
        if not await btn.count():   # the reviewer pressed the page's own submit button
            if await page.evaluate(_CONFIRMED, [CONFIRM_RX.pattern, before]):
                return {"status": "submitted", "filled": filled, "unmapped": unmapped, "confidence": min_conf,
                        "detail": "submitted by hand; confirmation text detected"}
            return {"status": "exception", "reason": "no-confirmation-after-submit", "detail": page.url,
                    "filled": filled, "unmapped": unmapped}
        entered = {" ".join(v.split()) for v in await page.evaluate(_TYPED)}
        todo = [f"rewrite the draft in your own words: {q}" for q, d in drafts.items() if " ".join(d["draft"].split()) in entered]
        if todo: continue
        if not await btn.evaluate(_BLOCKED): break
        todo = ["the form still has an empty or invalid required field"]
    # CAPTCHA comes after the review because a solved one expires within minutes.
    if await detect_blockers(page) == "captcha-challenge" and not await page.evaluate(_CAPTCHA_SOLVED):
        if not pause_for_human:
            return {"status": "exception", "reason": "captcha-needs-human", "detail": page.url,
                    "filled": filled, "unmapped": unmapped}
        await pause_for_human(page)   # human clicks the checkbox, then we continue
    # what the person actually approved, including fields they completed by hand
    await page.screenshot(path=screenshot_path, full_page=True)
    await btn.click()
    try:
        await page.wait_for_function(
            _CONFIRMED, arg=[CONFIRM_RX.pattern, before], timeout=confirm_timeout)
        await page.screenshot(path=screenshot_path.replace(".png", "_confirm.png"), full_page=True)
        return {"status": "submitted", "filled": filled, "unmapped": unmapped, "confidence": min_conf,
                "detail": "confirmation text detected"}
    except Exception:
        return {"status": "exception", "reason": "no-confirmation-after-submit", "detail": page.url,
                "filled": filled, "unmapped": unmapped}
