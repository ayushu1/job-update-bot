"""Matching + email helpers for the personal job alerts.

Secrets / env:
  GEMINI_API_KEY       free key from aistudio.google.com (for tailoring; without it you get your original resume)
  GMAIL_ADDRESS        your Gmail
  GMAIL_APP_PASSWORD   16-letter Gmail app password
  EMAIL_TO             optional, defaults to GMAIL_ADDRESS
  ADZUNA_APP_ID/KEY    optional extra source
  DRY_RUN=1            don't email; save the email as out/email.html
"""
import html
import json
import os
import re
import smtplib
import time
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path

import yaml


ROOT = Path(__file__).parent
OUT = ROOT / "out"
SEEN_PATH = ROOT / "seen.json"
IST = timezone(timedelta(hours=5, minutes=30))


# ---------------- matching ----------------

def required_years(desc):
    """Smallest 'X years' requirement mentioned near 'experience', or None."""
    d = desc.lower()
    hits = []
    for m in re.finditer(r"(\d{1,2})\s*(?:\+|plus)?\s*(?:-|–|to)?\s*(\d{1,2})?\s*\+?\s*(?:years|yrs)", d):
        window = d[max(0, m.start() - 60): m.end() + 60]
        if "experience" in window or "exp" in window:
            lo = int(m.group(1))
            if lo <= 20:
                hits.append(lo)
    return min(hits) if hits else None


def score_job(job, cfg, skills, years):
    p = cfg["profile"]
    title = job["title"].lower()
    if not any(t in title for t in p["title_include"]):
        return None, "title"
    if any(t in f" {title} " for t in p["title_exclude"]):
        return None, "title-excluded"

    desc = (job["description"] + " " + job["title"]).lower()
    loc = (job["location"] or "").lower()
    visa = any(k in desc for k in cfg["visa_keywords"])
    loc_ok = any(l in loc for l in p["locations"]) or not loc
    foreign = [f for f in p.get("foreign_only", []) if f in f" {loc} "]
    if foreign and not any(w in loc for w in ("india", "worldwide", "anywhere", "apac", "asia", "global")):
        loc_ok = False
    # "Remote" jobs whose description limits them to another country
    us_only = ["authorized to work in the united states", "authorized to work in the us", "must reside in the u",
               "must be located in the u", "located in the united states", "based in the united states",
               "us-based", "u.s.-based", "within the united states", "anywhere in the us", "us only", "usa only",
               "pay range", "salary range for this role", "us work authorization", "eligible to work in the u",
               "canada only", "must be based in europe", "within the eu", "uk only"]
    if loc_ok and "india" not in loc and any(k in desc for k in us_only) and "india" not in desc:
        loc_ok = False
    if not loc_ok and not visa:
        return None, "location"

    req = required_years(desc)
    if req is not None and req > years + 1:
        return None, "too-senior"
    if "senior" in title and years < 3:
        return None, "too-senior"

    score = 0
    matched = [s for s in skills if re.search(r"(?<![a-z])" + re.escape(s.lower()) + r"(?![a-z])", desc)]
    score += len(matched)
    score += 2 * sum(1 for s in p["core_skills"] if s in desc)
    if any(k in title for k in ["react", "frontend", "front-end", "front end", "full stack", "fullstack", "full-stack"]):
        score += 3
    if req is not None and req <= years:
        score += 1
    job.update({"score": score, "matched": matched[:10], "visa": visa, "req_years": req,
                "bucket": "visa" if visa and not any(x in loc for x in ["india", "remote", "anywhere", "worldwide"])
                else ("india" if any(c in loc for c in p["locations"] if c not in ("remote", "anywhere", "worldwide"))
                      else "remote")})
    return score, "ok"


def all_skill_words(original):
    words = set()
    for c in original["skills"]:
        for item in c["items"]:
            base = re.sub(r"\s*\(.*?\)", "", item).replace("\\", "").strip()
            if len(base) > 1:
                words.add(base)
                if base.lower().endswith(".js") and base.lower() not in ("next.js", "node.js", "express.js"):
                    words.add(base[:-3])  # React.js -> React
    return sorted(words)


# ---------------- email ----------------

def build_email(picked, extras, problems, years, tailored_ok):
    today = datetime.now(IST).strftime("%d %b %Y")
    groups = [("india", "🇮🇳 India (on-site / hybrid)"), ("remote", "🌍 Remote"), ("visa", "✈️ Visa sponsorship / relocation")]

    def card(j):
        extra = ""
        if j.get("fit_reason"):
            extra += f"<div style='color:#333'>✅ {html.escape(j['fit_reason'])}</div>"
        if j.get("missing"):
            extra += f"<div style='color:#a15c00'>⚠️ Brush up: {html.escape(', '.join(j['missing']))}</div>"
        att = f"<div style='color:#555'>📎 {html.escape(j['pdf_name'])}</div>" if j.get("pdf_name") else ""
        req = f" · asks {j['req_years']}+ yrs" if j.get("req_years") is not None else ""
        return (f"<div style='border:1px solid #ddd;border-radius:8px;padding:12px;margin:10px 0'>"
                f"<div style='font-size:16px'><b>{html.escape(j['title'])}</b> — {html.escape(j['company'])}</div>"
                f"<div style='color:#666'>{html.escape(j['location'] or '')} · match score {j['score']}{req} · {j['source']}</div>"
                f"{extra}{att}"
                f"<div style='margin-top:8px'><a href='{html.escape(j['link'])}' "
                f"style='background:#2563eb;color:#fff;padding:6px 14px;border-radius:6px;text-decoration:none'>Apply →</a></div></div>")

    parts = [f"<h2>🎯 Your job matches — {today}</h2>",
             f"<p>{len(picked)} jobs picked for you (experience counted: <b>{years:.1f} years</b>). "
             + ("Each one has a <b>tailored resume attached</b>." if tailored_ok else
                "Tailoring was off today, so your original resume is attached.")
             + " Open the job, attach its resume, apply. ✍️</p>"]
    for key, label in groups:
        js = [j for j in picked if j["bucket"] == key]
        if js:
            parts.append(f"<h3>{label} ({len(js)})</h3>" + "".join(card(j) for j in js))
    if extras:
        parts.append(f"<h3>More good matches ({len(extras)}) — no tailored resume</h3><ul>")
        parts += [f"<li><a href='{html.escape(j['link'])}'>{html.escape(j['title'])}</a> — "
                  f"{html.escape(j['company'])} ({html.escape(j['location'] or '')})</li>" for j in extras]
        parts.append("</ul>")
    if not picked and not extras:
        parts.append("<p>No new matching jobs today. The bot will look again tomorrow.</p>")
    if problems:
        parts.append("<hr><p style='color:#888;font-size:12px'>Sources that didn't work today (you can remove "
                     "them in config.yaml):<br>" + "<br>".join(html.escape(p) for p in problems[:30]) + "</p>")
    return f"Job matches {today}: {len(picked)} tailored + {len(extras)} more", "\n".join(parts)


def send_email(subject, body_html, attachments):
    user = os.environ["GMAIL_ADDRESS"].strip()
    pwd = "".join(os.environ["GMAIL_APP_PASSWORD"].split())  # drop spaces / newlines from the pasted password
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject, user, os.getenv("EMAIL_TO") or user
    msg.set_content("Open this email in HTML view to see your job matches.")
    msg.add_alternative(body_html, subtype="html")
    for path in attachments:
        msg.add_attachment(path.read_bytes(), maintype="application", subtype="pdf", filename=path.name)
    if len(pwd) != 16:
        raise RuntimeError(f"GMAIL_APP_PASSWORD should be 16 letters, got {len(pwd)}. Make a new app password.")
    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=60) as s:
            s.login(user, pwd)
            s.send_message(msg)
    except smtplib.SMTPAuthenticationError:
        raise RuntimeError("Gmail rejected the login: check GMAIL_ADDRESS and make a new GMAIL_APP_PASSWORD.")
    except (smtplib.SMTPServerDisconnected, OSError):
        with smtplib.SMTP("smtp.gmail.com", 587, timeout=60) as s:  # second route
            s.starttls()
            s.login(user, pwd)
            s.send_message(msg)


