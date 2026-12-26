"""The review sheet: every answer on a form, where it came from, and what is left for you."""
import re
from html import escape
import yaml

SOURCES = {"profile": "Your profile", "sensitive": "Your profile", "custom": "Your saved answer",
           "decline": "Declined, because your profile has no answer", "consent": "Notice acknowledged",
           "llm": "Claude, based on:", "blank": "Optional, left blank", "file": "Your file"}

_STYLE = """body{font:15px/1.5 system-ui,sans-serif;max-width:60rem;margin:2rem auto;padding:0 1rem;color:#1c1c1c;background:#fff}
h2{margin:2.5rem 0 .25rem}table{border-collapse:collapse;width:100%}td,th{text-align:left;vertical-align:top;padding:.5rem .75rem .5rem 0;border-bottom:1px solid #ddd}
th{font-weight:600}td{width:33%;overflow-wrap:anywhere;white-space:pre-line}.todo{border-left:4px solid #b45309;background:#fff7ed;padding:.5rem 1rem;margin:1rem 0}
.todo ul{margin:.25rem 0;padding-left:1.25rem}.ai td{background:#eff6ff}blockquote{margin:.25rem 0;padding-left:.75rem;border-left:3px solid #93c5fd}.muted{color:#595959}
.draft{background:#fff;padding:.75rem;margin:.5rem 0;white-space:pre-line}pre{white-space:pre-wrap;overflow-wrap:anywhere}"""

def _row(a):
    where = escape(SOURCES.get(a["source"], a["source"])) + "".join(f"<blockquote>{escape(q)}</blockquote>" for q in a.get("quotes") or [])
    kind = ' class="ai"' if a["source"] == "llm" else ""
    return f"<tr{kind}><td>{escape(a['question'])}</td><td>{escape(a['answer'])}</td><td>{where}</td></tr>"

def _todo(a, company):
    why = escape(a["answer"].removeprefix("needs human: "))
    out = f'<li>{escape(a["question"])}<br><span class="muted">{why}</span>'
    if a.get("draft"):
        saved = yaml.safe_dump([{"company": company, "match": re.escape(a["question"].strip(" *")).replace("\\ ", " "), "answer": "TODO your version"}],
                               sort_keys=False, allow_unicode=True, width=10**6)
        out += (f'<p class="draft">{escape(a["draft"])}</p><span class="muted">Based on:</span>'
                + "".join(f"<blockquote>{escape(q)}</blockquote>" for q in a["quotes"])
                + "<details><summary>Save your version for the next run</summary>Add this under answers: custom: in your profile."
                + f"<pre>{escape(saved)}</pre></details>")
    return out + "</li>"

def _section(s):
    todo = [a for a in s["answers"] if a["source"] == "you"]
    # answers Claude wrote come first: they are the ones to check
    done = sorted((a for a in s["answers"] if a["source"] != "you"), key=lambda a: (a["source"] != "llm", a["source"] == "blank"))
    out = [f"<h2>{escape(s['company'])}: {escape(s['role'])}</h2>",
           f'<p class="muted"><a href="{escape(s["url"])}">Job posting</a>' if s["url"].startswith(("http://", "https://")) else '<p class="muted">']
    if s.get("screenshot"): out.append(f' · <a href="{escape(s["screenshot"])}">Screenshot</a>')
    out.append(f" · {escape(s['status'])}</p>")
    if todo:
        out.append('<div class="todo"><strong>Needs you</strong><ul>' +
                   "".join(_todo(a, s["company"]) for a in todo) + "</ul></div>")
    if done:
        out.append("<table><tr><th>Question</th><th>Answer</th><th>Where it came from</th></tr>" + "".join(map(_row, done)) + "</table>")
    return "".join(out)

def page(sections):
    """HTML for one or more forms. Each section: company, role, url, status, answers, screenshot (optional)."""
    return ('<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
            f"<title>Review sheet</title><style>{_STYLE}</style></head><body><h1>Review sheet</h1>"
            '<p class="muted">What the tool entered. Changes you make in the browser are not shown here.</p>'
            + "".join(map(_section, sections)) + "</body></html>")
