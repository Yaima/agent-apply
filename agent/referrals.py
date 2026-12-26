"""People you know at a company, from your LinkedIn connections export and your profile.
Everything stays on this machine."""
import csv
import re
from pathlib import Path

_SUFFIX = {"inc", "llc", "ltd", "corp", "corporation", "co", "company", "gmbh", "plc", "limited", "incorporated"}

def _words(company):
    words = re.findall(r"[^\W_]+", re.sub(r"['’.]", "", str(company or "").lower()))
    while len(words) > 1 and words[-1] in _SUFFIX: words.pop()
    return words

def load(profile):
    """[(name, company, position)] from the profile's `referrals` section."""
    cfg = profile.get("referrals") or {}
    people = [(str(p.get("name") or ""), str(p.get("company") or ""), str(p.get("position") or "")) for p in cfg.get("people") or []]
    path = cfg.get("connections_csv")
    if path and not Path(path).exists():
        print(f"note: referrals.connections_csv points to {path}, which isn't there")
    elif path:
        lines = Path(path).read_text(encoding="utf-8-sig").splitlines()
        # LinkedIn puts a few lines of notes above the headings
        start = next((i for i, line in enumerate(lines) if line.startswith("First Name,")), None)
        if start is None: print(f"note: {path} doesn't look like LinkedIn's Connections.csv")
        else:
            for row in csv.DictReader(lines[start:]):
                name = f"{row.get('First Name') or ''} {row.get('Last Name') or ''}".strip()
                people.append((name, row.get("Company") or "", row.get("Position") or ""))
    return [p for p in people if p[0] and _words(p[1])]

def at(people, company):
    """Those whose company is this one, or starts with its name ("Sony" finds "Sony Interactive Entertainment")."""
    want = _words(company)
    return [p for p in people if want and _words(p[1])[:len(want)] == want]

def describe(found):
    names = [f"{name} ({', '.join(filter(None, (position, company)))})" for name, company, position in found]
    return "; ".join(names[:5]) + (f"; and {len(names) - 5} more" if len(names) > 5 else "")
