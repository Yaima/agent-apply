"""Which countries a question or a job location is about. Used to decide whether a stored work
authorization answer applies, so anything not recognised is reported as unknown, never assumed."""
import re
from agent.forms.match import _STATES

_NAMES = {   # country: its names, then cities that postings often give alone
    "united states": "united states|usa|america|new york|nyc|bay area|san francisco|los angeles|seattle|chicago|boston|denver|"
                     "boulder|austin|atlanta|silicon valley|washington dc|washington d c",
    "canada": "canada|canadian|toronto|vancouver|montreal|ottawa|calgary|ontario|quebec|british columbia|alberta",
    "united kingdom": "united kingdom|britain|england|scotland|wales|northern ireland|london|manchester|edinburgh",
    "ireland": "ireland|dublin", "germany": "germany|berlin|munich|hamburg", "france": "france|paris",
    "netherlands": "netherlands|amsterdam|utrecht", "spain": "spain|madrid|barcelona", "portugal": "portugal|lisbon",
    "italy": "italy|milan|rome", "poland": "poland|warsaw|krakow", "sweden": "sweden|stockholm", "denmark": "denmark|copenhagen",
    "norway": "norway|oslo", "finland": "finland|helsinki", "switzerland": "switzerland|zurich|geneva", "austria": "austria|vienna",
    "belgium": "belgium|brussels", "czechia": "czechia|czech republic|prague", "romania": "romania|bucharest",
    "hungary": "hungary|budapest", "ukraine": "ukraine|kyiv", "estonia": "estonia|tallinn", "greece": "greece|athens",
    "israel": "israel|tel aviv|jerusalem", "turkey": "turkey|istanbul", "united arab emirates": "united arab emirates|dubai|abu dhabi",
    "india": "india|bangalore|bengaluru|hyderabad|mumbai|delhi|gurgaon|gurugram|pune|chennai", "pakistan": "pakistan",
    "china": "china|shanghai|beijing|shenzhen", "hong kong": "hong kong", "taiwan": "taiwan|taipei", "japan": "japan|tokyo|osaka",
    "south korea": "korea|seoul", "singapore": "singapore", "malaysia": "malaysia|kuala lumpur", "indonesia": "indonesia|jakarta",
    "philippines": "philippines|manila", "thailand": "thailand|bangkok", "vietnam": "vietnam|hanoi",
    "australia": "australia|sydney|melbourne|brisbane", "new zealand": "new zealand|auckland", "brazil": "brazil|sao paulo|são paulo",
    "argentina": "argentina|buenos aires", "colombia": "colombia|bogota|bogotá|medellin", "chile": "chile|santiago", "peru": "peru|lima",
    "costa rica": "costa rica", "south africa": "south africa|cape town|johannesburg", "nigeria": "nigeria|lagos", "kenya": "kenya|nairobi",
    "egypt": "egypt|cairo", "mexico": r"(?<!new )mexico|guadalajara",
}
_NAMED = {c: re.compile(rf"\b(?:{names})\b") for c, names in _NAMES.items()}
_US_STATES = re.compile(r"\b(?:" + "|".join(sorted(set(_STATES.values()), key=len, reverse=True)) + r")\b")
_PROVINCES = re.compile(r",\s*(?:ON|QC|BC|AB|MB|NS|NB|SK|NL|PE)\b")
# Two-letter codes that also stand for a country (Delaware/Germany, Illinois/Israel, ...) don't settle it.
_US_CODES = re.compile(r",\s*(?:" + "|".join(sorted(c.upper() for c in _STATES if c not in ("de", "in", "il", "co", "ar"))) + r")\b")
_FILLER = re.compile(r"\b(?:remote|hybrid|on-?site|in-?office|office|only|or|and|in|the|area|metro|full-?time)\b|[\W_]+", re.I)


def countries(text):
    """Countries named in the text. Case matters for US and UK ("join us" is not a country)."""
    text = str(text or "")
    low = re.sub(r"[.\s]+", " ", text.lower())
    out = {c for c, rx in _NAMED.items() if rx.search(low)}
    if re.search(r"\bU\.?S\.?(?:A\.?)?(?![A-Za-z])", text): out.add("united states")
    if re.search(r"\bU\.?K\.?(?![A-Za-z])", text): out.add("united kingdom")
    if re.search(r"\bUAE\b", text): out.add("united arab emirates")
    return out


def job_countries(location):
    """Countries a job location covers. Empty when any part of it can't be placed."""
    out = set()
    for part in re.split(r"[;•|/\n]| or ", str(location or "")):
        if not _FILLER.sub("", part): continue
        found = countries(part)
        if _PROVINCES.search(part): found.add("canada")
        if not found and (_US_CODES.search(part) or _US_STATES.search(part.lower())): found.add("united states")
        if not found: return set()
        out |= found
    return out
