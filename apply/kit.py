"""Apply kit: every question an application form asks, with a ready answer to copy-paste.

Greenhouse jobs: the real questions from that company's form (labels, options, required).
Other sites: the standard questions those forms usually ask.
Personal answers (notice period, CTC, ...) come from the APPLY_PROFILE secret, never from this public repo.
"""
import html
import json
import os
import re

import requests
import yaml

import tailor as T

ASK = "⚠️ You decide"

STANDARD = [
    ("First name", True, []), ("Last name", True, []), ("Email", True, []), ("Phone", True, []),
    ("Current location / city", True, []), ("Resume / CV", True, []), ("LinkedIn profile", False, []),
    ("GitHub / Portfolio", False, []), ("Current company", False, []), ("Current job title", False, []),
    ("Total years of experience", False, []), ("Notice period", False, []), ("Current CTC", False, []),
    ("Expected CTC", False, []), ("Are you willing to relocate?", False, []),
    ("Do you require visa sponsorship?", False, []), ("How did you hear about us?", False, []),
    ("Why do you want to join us?", False, []), ("Cover letter / additional information", False, []),
]

# EEO / diversity questions: never answered by the bot
SENSITIVE = ["gender", "race", "ethnic", "veteran", "disability", "sexual", "pronoun", "hispanic", "latino",
             "age range", "religion", "caste", "marital"]


def contact_from_resume(tex):
    c = {}
    m = re.search(r"\\LARGE\s*\\textbf\{([^}]+)\}", tex)
    if m:
        parts = m.group(1).split()
        c["first_name"], c["last_name"], c["full_name"] = parts[0], " ".join(parts[1:]), m.group(1)
    m = re.search(r"mailto:([^}\s]+)", tex)
    c["email"] = m.group(1) if m else ""
    m = re.search(r"(\+?\d[\d\- ]{8,}\d)", tex)
    c["phone"] = m.group(1) if m else ""
    m = re.search(r"\\href\{(https?://(?:www\.)?linkedin\.com[^}]+)\}", tex)
    c["linkedin"] = m.group(1) if m else ""
    m = re.search(r"\\href\{(https?://(?:www\.)?github\.com[^}]+)\}", tex)
    c["github"] = m.group(1) if m else ""
    m = re.search(r"\n([A-Z][A-Za-z ]+, [A-Za-z ]+, [A-Za-z ]+)\s*\\,\|", tex)
    c["location"] = m.group(1).strip() if m else ""
    m = re.search(r"\\entry\{([^}]+)\}\{[^}]*\}\{([^}]+)\}\{[^}]*Present", tex)
    if m:
        c["company"], c["title"] = m.group(1), m.group(2)
    return c


def personal_profile():
    raw = os.getenv("APPLY_PROFILE", "")
    try:
        return yaml.safe_load(raw) or {} if raw.strip() else {}
    except Exception:
        return {}


def greenhouse_questions(job):
    """Real form questions for a Greenhouse job, or None."""
    gh = job.get("gh")
    if not gh:
        return None
    r = requests.get(f"https://boards-api.greenhouse.io/v1/boards/{gh[0]}/jobs/{gh[1]}",
                     params={"questions": "true"}, timeout=30)
    r.raise_for_status()
    data = r.json()
    qs = []
    for group in ("questions", "location_questions", "compliance", "demographic_questions"):
        items = data.get(group) or []
        if group == "compliance":  # EEO block: list of {questions:[...]}
            items = [q for block in items for q in (block.get("questions") or [])]
        if isinstance(items, dict):
            items = items.get("questions") or []
        for q in items:
            label = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", q.get("label") or q.get("description") or "")).strip()
            if not label:
                continue
            opts = []
            for f in q.get("fields") or []:
                opts += [v.get("label") for v in (f.get("values") or []) if v.get("label")]
            for a in q.get("answer_options") or []:
                if a.get("label"):
                    opts.append(a["label"])
            qs.append((label, bool(q.get("required")), opts[:25]))
    return qs or None


def direct_answer(label, contact, prof, years):
    """Answers we know for certain. Returns None if the AI (or you) should handle it."""
    l = label.lower()
    if any(s in l for s in SENSITIVE):
        return ASK + " (personal / optional — your choice)"
    rules = [
        (("first name", "given name"), contact.get("first_name")),
        (("last name", "surname", "family name"), contact.get("last_name")),
        (("full name", "legal name", "your name"), contact.get("full_name")),
        (("email",), contact.get("email")),
        (("phone", "mobile", "contact number"), contact.get("phone")),
        (("linkedin",), contact.get("linkedin")),
        (("github", "portfolio", "website", "personal site"), contact.get("github")),
        (("resume", "cv"), "📎 Attach the tailored PDF from this email"),
        (("notice period", "notice", "earliest start", "when can you start", "joining"), prof.get("notice_period")),
        (("current ctc", "current salary", "current compensation", "current annual"), prof.get("current_ctc")),
        (("expected ctc", "expected salary", "salary expectation", "desired salary", "expected compensation",
          "compensation expectation"), prof.get("expected_ctc")),
        (("relocat",), prof.get("relocate")),
        (("sponsor", "visa", "work authori", "authorized to work", "right to work", "work permit"),
         prof.get("work_authorization")),
        (("hear about", "how did you find", "referral source"), prof.get("heard_from", "Company careers page")),
        (("current company", "current employer", "most recent employer"), contact.get("company")),
        (("current title", "current role", "job title", "current position"), contact.get("title")),
        (("years of experience", "years of professional", "how many years"), f"{years:.1f} years ({int(years)}+)"),
        (("location", "city", "where are you based", "current address"), contact.get("location")),
    ]
    if l.strip(" *:") == "name":
        return contact.get("full_name")
    for keys, val in rules:
        if keys and any(k in l for k in keys):
            return val if val else f"{ASK} — add it to your APPLY_PROFILE secret"
    return None


PROMPT = """You help a candidate fill a job application form. Use ONLY the facts below. Never invent.
For each question, write the answer the candidate can paste.
- Dropdown questions (options given): answer with one option copied EXACTLY, or "{ask}" if the facts don't decide it.
- Yes/No about things not in the facts (e.g. criminal record, non-compete, previous employment at this company,
  willingness for specific shifts): answer "{ask}".
- Free text like "Why do you want to join us": 3-4 sentences, specific to this company and job, first person, honest.
- Keep short answers short.
Also write "cover_note": 4-5 sentences, first person, for this job, using only resume facts.

FACTS:
{facts}

JOB: {title} at {company} ({location})
{description}

QUESTIONS (label | required | options):
{questions}

Return ONLY JSON: {{"answers": {{"<exact question label>": "<answer>"}}, "cover_note": "..."}}
"""


def build(job, base_tex, original, years):
    """Returns list of (label, required, answer, options) and a cover note."""
    contact = contact_from_resume(base_tex)
    prof = personal_profile()
    exact = None
    try:
        exact = greenhouse_questions(job)
    except Exception as ex:
        print(f"   (couldn't read form questions: {str(ex)[:80]})")
    qs = exact or STANDARD

    rows, open_qs = [], []
    for label, req, opts in qs:
        ans = direct_answer(label, contact, prof, years)
        if ans is None:
            open_qs.append((label, req, opts))
        rows.append([label, req, ans, opts])

    cover = ""
    key = os.getenv("GEMINI_API_KEY")
    if key:
        facts = {"resume": original, "years_experience": round(years, 1), "contact": contact,
                 "personal_answers": prof}
        qtext = "\n".join(f"{l} | {'required' if r else 'optional'} | {'; '.join(o) if o else '-'}"
                          for l, r, o in open_qs) or "(none)"
        try:
            out = T._call(PROMPT.format(ask=ASK, facts=json.dumps(facts, ensure_ascii=False)[:9000],
                                        title=job["title"], company=job["company"], location=job["location"],
                                        description=job["description"][:4000], questions=qtext), key)
            ai = out.get("answers") or {}
            cover = str(out.get("cover_note") or "")
            for row in rows:
                if row[2] is None:
                    a = str(ai.get(row[0], "")).strip()
                    if row[3] and a not in row[3] and not a.startswith("⚠️"):
                        a = f"{ASK} (options: {', '.join(row[3][:8])})"
                    row[2] = a or ASK
        except Exception as ex:
            print(f"   (couldn't draft answers: {str(ex)[:80]})")
    for row in rows:
        if row[2] is None:
            row[2] = ASK
        if "cover letter" in row[0].lower() and cover and row[2].startswith("⚠️"):
            row[2] = cover
    return rows, cover, bool(exact)


def to_html(rows, cover, exact):
    head = ("📝 <b>Apply kit</b> — " + ("these are the <b>exact questions</b> on this company's form"
                                         if exact else "standard questions this kind of form usually asks"))
    tr = []
    for label, req, ans, opts in rows:
        star = " <span style='color:#c00'>*</span>" if req else ""
        warn = "background:#fff7e6;" if str(ans).startswith("⚠️") else ""
        opt = (f"<div style='color:#888;font-size:11px'>Options: {html.escape(', '.join(opts[:10]))}</div>"
               if opts else "")
        tr.append(f"<tr><td style='padding:6px;border:1px solid #eee;width:38%;vertical-align:top'>"
                  f"{html.escape(label)}{star}{opt}</td>"
                  f"<td style='padding:6px;border:1px solid #eee;{warn}white-space:pre-wrap'>{html.escape(str(ans))}</td></tr>")
    cov = (f"<div style='margin-top:8px'><b>Cover note</b> (paste if there's a cover letter box):"
           f"<div style='background:#f6f8fa;padding:8px;border-radius:6px;white-space:pre-wrap'>{html.escape(cover)}</div></div>"
           if cover else "")
    return (f"<details open style='margin-top:10px'><summary>{head}</summary>"
            f"<table style='border-collapse:collapse;width:100%;font-size:13px;margin-top:6px'>{''.join(tr)}</table>"
            f"{cov}<div style='color:#888;font-size:11px'>* required · ⚠️ = fill yourself. Always double-check before submitting.</div>"
            f"</details>")
