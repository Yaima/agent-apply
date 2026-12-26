"""Claude API helpers: answer custom questions, choose options, score confidence.
Degrades gracefully when ANTHROPIC_API_KEY is absent (heuristics-only mode)."""
import base64, json, os
from pathlib import Path

MODEL = "claude-opus-5-6"
PRICE = {"input_tokens": 4, "cache_creation_input_tokens": 5, "cache_read_input_tokens": 0.2, "output_tokens": 20}  # $ per million
spent = {"calls": 0, "usd": 0.0}
_client = None
_brief = None  # cached candidate brief for a discovery run

def load_env(path=Path(__file__).resolve().parent.parent / ".env"):
    """Read .env from the project folder. A variable already set in the shell wins."""
    from dotenv import load_dotenv
    load_dotenv(path)

def available() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY"))

def _cl():
    global _client
    if _client is None:
        import anthropic
        _client = anthropic.Anthropic()
    return _client

class NoAnswer(Exception):
    """Claude gave no usable reply; the message says why."""

def _ask(content, system="", schema=None, effort="medium"):
    """One request. Returns the reply's text, or the parsed object when a schema is given."""
    import anthropic
    config = {"effort": effort}
    if schema: config["format"] = {"type": "json_schema", "schema": schema}
    try:
        msg = _cl().beta.messages.create(
            model=MODEL, max_tokens=16000, system=system, output_config=config,
            messages=[{"role": "user", "content": content}],
            betas=["server-side-fallback-2026-07-01"], fallbacks="default")   # another model answers if a safety filter misfires
    except anthropic.AuthenticationError:
        raise NoAnswer("the Anthropic API key was rejected") from None
    except anthropic.APIStatusError as e:
        raise NoAnswer(f"Claude API error {e.status_code}: {e.message[:150]}") from None
    except anthropic.APIConnectionError:
        raise NoAnswer("couldn't reach the Claude API") from None
    spent["calls"] += 1
    spent["usd"] += sum((getattr(msg.usage, k, 0) or 0) * price for k, price in PRICE.items()) / 1e6
    text = [b.text for b in msg.content if b.type == "text"]
    if msg.stop_reason != "end_turn" or not text:   # refused, cut off, or never matched the schema
        raise NoAnswer(f"no usable reply from Claude ({msg.stop_reason})")
    if not schema: return "".join(text).strip()
    try:
        return json.loads(text[-1])
    except ValueError:
        raise NoAnswer("Claude's reply wasn't valid JSON") from None

def cost_note():
    """What this run's Claude calls cost, or "" when there were none."""
    if not spent["calls"]: return ""
    return f"Claude: {spent['calls']} request{'s' if spent['calls'] > 1 else ''}, about ${spent['usd']:.2f}"

def _object(**props):
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}

ANSWER = _object(answer={"type": ["string", "null"]}, confidence={"type": "number"}, reason={"type": "string"})
KEEP = _object(keep={"type": "array", "items": _object(index={"type": "integer"}, reason={"type": "string"})})

def _candidate(profile: dict) -> dict:
    """Candidate details that may go to the API: no passwords, no local file paths."""
    return {k: v for k, v in (profile.get("candidate") or {}).items()
            if "path" not in k and "password" not in k}

def answer_question(question: str, kind: str, options: list, profile: dict, job: dict):
    """Returns dict {answer, confidence, reason}. Never invents facts not in profile."""
    if not available():
        return {"answer": None, "confidence": 0.0, "reason": "no API key"}
    ctx = {
        "candidate": _candidate(profile),
        "work": profile.get("work", {}),
        "canned_answers": profile.get("answers", {}),
    }
    opts = f"\nOptions (must pick exactly one): {[o for o, _ in options]}" if options else ""
    try:
        return _ask(
            [{"type": "text", "text": f"Profile:\n{json.dumps(ctx, default=str)}", "cache_control": {"type": "ephemeral"}},
             {"type": "text", "text": f"Job: {json.dumps(job, default=str)}\nField type: {kind}\nQuestion: {question}{opts}"}],
            "You fill job application fields for a candidate using ONLY the provided profile. "
            "Rules: never invent employers, dates, degrees, demographics, salary, or legal status; "
            "if the profile lacks the needed fact, return a null answer with confidence 0. Short fields get short answers; "
            "free-text questions get 2-4 specific sentences in first person, plain tone, no buzzwords. "
            "confidence is between 0 and 1.", ANSWER)
    except NoAnswer as e:
        return {"answer": None, "confidence": 0.0, "reason": str(e)}


def candidate_brief(profile: dict) -> str:
    """One short paragraph describing who the candidate is, from profile + résumé PDF.
    Cached per process. Returns a profile-only brief when no API key / no résumé file."""
    global _brief
    if _brief is not None:
        return _brief
    ctx = {"search": profile.get("search", {}), "work": profile.get("work", {}),
           "candidate": _candidate(profile)}
    if not available():
        _brief = json.dumps(ctx, default=str); return _brief
    resume_path = (profile.get("candidate", {}) or {}).get("resume_path")
    content = []
    try:
        # résumé-aware matching reads a PDF; any other format (or none) falls back to profile text
        if resume_path and str(resume_path).lower().endswith(".pdf") and Path(resume_path).exists():
            data = base64.standard_b64encode(Path(resume_path).read_bytes()).decode()
            content.append({"type": "document",
                            "source": {"type": "base64", "media_type": "application/pdf", "data": data}})
    except Exception:
        pass
    content.append({"type": "text", "text":
        f"Profile preferences:\n{json.dumps(ctx, default=str)}\n\n"
        "Write a 3-4 sentence brief of this candidate for matching job titles: their target "
        "roles/seniority, core skills/domain, and any hard constraints (location, level). "
        "Plain text, no preamble."})
    try:
        _brief = _ask(content)
    except NoAnswer as e:
        print(f"  note: {e}; matching on the profile text alone")
        _brief = json.dumps(ctx, default=str)
    return _brief


def rank_roles(items: list, brief: str, near: str = "", relocate: bool = False, batch: int = 40) -> list:
    """items = [(title, location)]. Return [(keep: bool, reason: str)] aligned to items.
    Keeps roles that fit the candidate brief AND (when `near` is set) the location preference.
    No API key → returns all True (caller should use the keyword filter instead)."""
    if not available() or not items:
        return [(True, "") for _ in items]
    if near:
        loc_rule = (f"LOCATION: keep a role only if its location is within commuting range of "
                    f"'{near}' — keep Remote/anywhere roles too. "
                    + ("Out-of-area roles that are a strong fit may be kept as relocation options "
                       "(note 'relocate' in the reason)." if relocate
                       else "Drop roles whose location is clearly outside that area (e.g. other metros)."))
    else:
        loc_rule = "Location is not a filter."
    out = []
    for start in range(0, len(items), batch):
        chunk = items[start:start + batch]
        listing = "\n".join(f"{i}. {t}  [location: {loc or 'unspecified'}]" for i, (t, loc) in enumerate(chunk))
        try:
            res = _ask(f"Candidate brief:\n{brief}\n\nPostings:\n{listing}",
                       "You match job postings to a candidate brief. Keep a posting only if it is a "
                       "plausible fit for the candidate's target roles and seniority; drop unrelated "
                       "functions and clearly wrong levels. Be inclusive on borderline role fit. "
                       f"{loc_rule} List the postings to keep, by index, each with a short reason.", KEEP, effort="low")
        except NoAnswer as e:   # fail closed (keep none) + warn, rather than silently keeping everything unfiltered
            print(f"  warning: {e}; keeping none of this batch of {len(chunk)} role(s) — re-run to retry")
            res = {"keep": []}
        reasons = {k["index"]: k["reason"] for k in res["keep"]}
        for i, _ in enumerate(chunk):
            out.append((i in reasons, reasons.get(i, "")))
    return out
