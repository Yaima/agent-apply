"""One folder per person, so that profiles, résumés, trackers and logs never mix."""
import os
from pathlib import Path

PEOPLE = Path(__file__).resolve().parent.parent / "people"

def enter(name, root=PEOPLE):
    """Work inside people/<name>: every relative path (profile, résumé, tracker, logs) is then theirs."""
    there = sorted(p.name for p in root.glob("*") if p.is_dir()) if root.is_dir() else []
    match = next((p for p in there if p.lower() == name.strip().lower()), None)
    if not match:
        raise SystemExit(f"There's no folder people/{name}. " + (f"Folders there: {', '.join(there)}. " if there else "") +
                         "To add someone, run these in the agent-apply folder:\n"
                         "  mkdir -p people/NAME/resume\n  cp profile.example.yaml people/NAME/profile.yaml")
    os.chdir(root / match)
    print(f"Working for {match} (people/{match})")
