"""Generic application flow used for greenhouse/lever/ashby (rendered-DOM driven)."""
import re
from agent.forms import common
from agent import greenhouse, llm

INVISIBLE_CAPTCHA_ATS = {"ashby"}
SUBMIT_RX = re.compile(r"submit application|submit|apply now|send application", re.I)
CONFIRM_RX = re.compile(r"thank you|application (was )?(submitted|received)|we('| ha)ve received", re.I)

async def goto_application(page, url, ats):
    if ats == "ashby" and "ashbyhq.com" in url and not url.rstrip("/").endswith("/application"):
        url = url.rstrip("/") + "/application"
    await page.goto(url, wait_until="domcontentloaded", timeout=45000)
    await page.wait_for_timeout(2500)
    # Lever and many Greenhouse pages need a click-through to the form
    for sel in ('a:has-text("Apply for this job")', 'a:has-text("Apply")',
                'button:has-text("Apply")', '[data-qa="btn-apply"]'):
        loc = page.locator(sel).first
        try:
            if await loc.count() and await loc.is_visible():
                href = await loc.evaluate("e => e.tagName === 'A' && e.target && e.target !== '_self' ? e.href : ''")
                if href.startswith("http"):     # would open a new tab, which this page never sees
                    await page.goto(href, wait_until="domcontentloaded", timeout=45000)
                else:
                    await loc.click()
                await page.wait_for_timeout(2500); break
        except Exception:
            pass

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

async def fill_fields(page, fields, profile, job):
    """Returns (filled, unmapped, lowest LLM confidence). unmapped = required fields left for a person."""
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
        value, source = common.map_field(f, profile)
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
        if source == "sensitive-missing":
            chosen = None
            if f.kind == "text":
                try:
                    chosen = await with_retry(lambda: common.choose_combobox(f, common.match_decline))
                except Exception:
                    pass                    # no decline option: left for the person below
            if chosen:
                filled.append((f.ask, f"decline:{chosen[:40]}")); continue
            if f.required:
                unmapped.append((f.ask, "needs human: demographic/legal field with no decline option or profile value"))
            continue
        if f.kind == "checkbox" and value is None:
            continue  # option-style checkboxes (e.g. 'how did you hear') are never individually required
        if value is None and source is None and f.required:
            if f.multi:
                unmapped.append((f.ask, "needs human: choose all that apply")); continue
            r = llm.answer_question(f.ask, f.kind, f.options, profile, job)
            if r.get("answer") and r.get("confidence", 0) >= profile["policy"]["min_confidence"]:
                value, source, min_conf = r["answer"], "llm", min(min_conf, r["confidence"])
            else:
                unmapped.append((f.ask, r.get("reason", "no mapping")))
                continue
        if value is None:
            continue
        try:
            await with_retry(lambda: common.fill_field(f, value, source))
            filled.append((f.ask, source))
        except Exception as e:
            if f.required:
                unmapped.append((f.ask, f"fill-error: {str(e)[:200]}"))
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
_CAPTCHA_SOLVED = """() => [...document.querySelectorAll('[name=g-recaptcha-response],[name=h-captcha-response]')].some(e => e.value)"""

FRAME = 'iframe[src*="greenhouse"], iframe[src*="ashbyhq"], iframe#grnhse_iframe[src]'

def _is_form(fields):
    return any(f.kind == "file" or "email" in f.label.lower() for f in fields)

async def run(page, url, ats, profile, job, screenshot_path, live=False, pause_for_human=None, review_pause=None, allow_flagged=False, confirm_timeout=20000,
              get_questions=None, form_timeout=8000):
    """Returns dict(status='submitted'|'dry-run-ok'|'exception', reason, detail, filled, unmapped).
    get_questions(urls, html) reads a Greenhouse posting's published form; without it, labels decide."""
    await goto_application(page, url, ats)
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
    questions = await get_questions([page.url, url], await page.content()) if get_questions and ats == "greenhouse" else []
    fields, missing = greenhouse.attach(fields, questions, common.checkbox_group) if questions else (fields, [])
    filled, unmapped, min_conf = await fill_fields(page, fields, profile, job)
    info = {"form_definition": bool(questions), "not_found_on_page": missing}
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
