"""Ashby's public job list. A closed Ashby posting still answers 200 and says so only in
JavaScript, so the list is the reliable way to tell. https://developers.ashbyhq.com/docs/public-job-posting-api"""
import re
from urllib.parse import quote, unquote, urlparse

API = "https://api.ashbyhq.com/posting-api/job-board"
_UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
_listed = {}   # company -> ids on its list; large boards run to several MB, so read each once per run

def posting(url):
    """(company, posting id) from a jobs.ashbyhq.com link, else None."""
    p = urlparse(url)
    m = re.match(rf"/([^/]+)/({_UUID})(?:/|$)", p.path, re.I)
    return (unquote(m.group(1)), m.group(2).lower()) if m and p.hostname == "jobs.ashbyhq.com" else None

def is_gone(client, url):
    """True when the company's list can be read, has jobs, and this posting is not one of them."""
    found = posting(url)
    if not found: return False
    company, job = found
    if company not in _listed:
        try:
            r = client.get(f"{API}/{quote(company, safe='')}", timeout=30)
            if r.status_code != 200: return False
            _listed[company] = {str(j["id"]).lower() for j in r.json()["jobs"]}
        except Exception:
            return False                  # couldn't read the list: that says nothing about the job
    return bool(_listed[company]) and job not in _listed[company]
