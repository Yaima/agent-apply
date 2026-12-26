"""Pick the form option that means the same as a stored answer, or pick nothing.

Every rule must point to exactly one option. A near miss or a tie returns None, so the
caller hands the question to a person instead of sending an answer they never gave."""
import re

DECLINE_RX = re.compile(
    r"\bdecline\b|\bprefer not\b|\brather not\b|\bchoose not\b|"
    r"\b(do not|don['’]?t) (wish|want|care) to\b|\bnot (wish|want) to\b", re.I)
ACCEPT_RX = re.compile(r"\b(acknowledge|agree|accept|consent|i have read)\b|^\s*yes\b", re.I)
_REFUSE_RX = re.compile(r"\b(not|no|decline|disagree|reject|refuse)\b|n['’]t\b", re.I)
_NEGATIVE = {"no", "not", "never", "none", "without"}

_STATES = {
    "al": "alabama", "ak": "alaska", "az": "arizona", "ar": "arkansas", "ca": "california",
    "co": "colorado", "ct": "connecticut", "de": "delaware", "fl": "florida", "ga": "georgia",
    "hi": "hawaii", "id": "idaho", "il": "illinois", "in": "indiana", "ia": "iowa",
    "ks": "kansas", "ky": "kentucky", "la": "louisiana", "me": "maine", "md": "maryland",
    "ma": "massachusetts", "mi": "michigan", "mn": "minnesota", "ms": "mississippi",
    "mo": "missouri", "mt": "montana", "ne": "nebraska", "nv": "nevada", "nh": "new hampshire",
    "nj": "new jersey", "nm": "new mexico", "ny": "new york", "nc": "north carolina",
    "nd": "north dakota", "oh": "ohio", "ok": "oklahoma", "or": "oregon", "pa": "pennsylvania",
    "ri": "rhode island", "sc": "south carolina", "sd": "south dakota", "tn": "tennessee",
    "tx": "texas", "ut": "utah", "vt": "vermont", "va": "virginia", "wa": "washington",
    "wv": "west virginia", "wi": "wisconsin", "wy": "wyoming", "dc": "district of columbia",
}
# Applied only when the alias is the whole answer (or a whole comma-separated part of it).
_ALIASES = {**_STATES, "us": "united states", "u s": "united states", "usa": "united states",
            "u s a": "united states", "united states of america": "united states",
            "man": "male", "woman": "female", "true": "yes", "false": "no"}


def _norm(text):
    t = str(text).lower().replace("’", "'")
    t = re.sub(r"\bcan't\b", "can not", t)
    t = re.sub(r"n't\b", " not", t)
    t = re.sub(r"\blatin[aex]\b", "latino", t)
    return " ".join(re.findall(r"[^\W_]+", t))


def _whole(text):
    """Normalized text, with a trailing dial code dropped and whole-answer aliases applied."""
    t = _norm(re.sub(r"\s*\(?\+\d[\d\s-]*\)?\s*$", "", str(text)))
    return _ALIASES.get(t, t)


def _place(text):
    return [_whole(part) for part in str(text).split(",") if _norm(part)]


def _only(indexes, texts):
    """The single matching index. Options with identical text count as one."""
    if indexes and len({_whole(texts[i]) for i in indexes}) == 1:
        return indexes[0]
    return None


def match_option(value, texts):
    """Index of the one option in `texts` that states `value`, else None."""
    texts = list(texts)
    want = _whole(value)
    if not want:
        return None
    exact = [i for i, t in enumerate(texts) if _whole(t) == want]
    if exact:
        return _only(exact, texts)

    lead = re.match(r"\s*(yes|no)\s*([,.;:!–—]|-\s|$)", want if want in ("yes", "no") else str(value), re.I)
    if lead:   # "No" may match "No, I do not ...", never "Not sure" or "None"
        return _only([i for i, t in enumerate(texts)
                      if _norm(t).split()[:1] == [lead.group(1).lower()]], texts)

    if "," in str(value):   # places: same first part, and neither side contradicts the other
        mine = _place(value)
        hits = []
        for i, t in enumerate(texts):
            theirs = _place(t)
            if theirs and theirs[0] == mine[0] and (set(theirs) <= set(mine) or set(mine) <= set(theirs)):
                hits.append(i)
        if hits:
            return _only(hits, texts)

    if re.search(r"\d", want):   # numbers and ranges: containing the same digits is not agreement
        return None

    # "White" should match "White (Not Hispanic or Latino)", so asides are left out here
    plain = [_norm(re.sub(r"\([^)]*\)", " ", str(t))) for t in texts]
    words = want.split()
    negative = bool(_NEGATIVE & set(words))
    same_sense = [i for i, t in enumerate(plain) if t and bool(_NEGATIVE & set(t.split())) == negative]
    phrase = [i for i in same_sense if f" {want} " in f" {plain[i]} "]
    if phrase:
        return _only(phrase, texts)
    return _only([i for i in same_sense if set(words) <= set(plain[i].split())], texts)


def match_accept(texts):
    """Index of the one option that accepts ("I agree"), never one that refuses."""
    texts = list(texts)
    return _only([i for i, t in enumerate(texts)
                  if ACCEPT_RX.search(t) and not _REFUSE_RX.search(t)], texts)


def match_decline(texts):
    """Index of the first option that declines to answer. "I don't have ..." is an answer."""
    return next((i for i, t in enumerate(texts) if DECLINE_RX.search(t)), None)
