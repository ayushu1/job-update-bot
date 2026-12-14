"""Personal job alerts for the job-update-bot repo.

  python apply/personal.py watch    every 5 min: new matching jobs -> tailored resume -> "Apply now" email
  python apply/personal.py digest   6 PM: one email with every job matched today

Your resume comes from the RESUME_TEX secret, so it never appears in this public repo.
Logs only show job titles, never resume content.

Secrets: RESUME_TEX, GEMINI_API_KEY, GMAIL_ADDRESS, GMAIL_APP_PASSWORD, EMAIL_TO (optional)
"""
import html
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import yaml

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
import core  # noqa: E402
import kit  # noqa: E402
import resume as R  # noqa: E402
import sources  # noqa: E402
import tailor as T  # noqa: E402

SEEN = HERE / "seen.json"
TODAY = HERE / "today.json"
OUT = HERE / "out"
DRY = os.getenv("DRY_RUN") == "1"


def load(path, default):
    return json.loads(path.read_text()) if path.exists() else default


def save(path, data):
    path.write_text(json.dumps(data, indent=0))


def resume_tex():
    tex = os.getenv("RESUME_TEX")
    if tex and tex.strip():
        return tex
    local = HERE / "resume" / "resume.tex"  # for testing on your own computer only (git-ignored)
    if local.exists():
        return local.read_text()
    sys.exit("RESUME_TEX secret is missing. Add your resume.tex content as a secret.")


def ensure_latex():
    if shutil.which("pdflatex"):
        return
    print("Installing LaTeX (only happens when there's a job to tailor)...")
    subprocess.run("sudo apt-get update -qq && sudo apt-get install -y -qq --no-install-recommends "
                   "texlive-latex-recommended texlive-latex-extra texlive-fonts-recommended lmodern > /dev/null",
                   shell=True, check=True)


def card(j, now_style=False):
    bits = []
    if j.get("fit_reason"):
        bits.append(f"<div style='color:#333'>✅ {html.escape(j['fit_reason'])}</div>")
    if j.get("missing"):
        bits.append(f"<div style='color:#a15c00'>⚠️ Brush up: {html.escape(', '.join(j['missing']))}</div>")
    if j.get("pdf_name"):
        bits.append(f"<div style='color:#555'>📎 {html.escape(j['pdf_name'])}</div>")
    req = f" · asks {j['req_years']}+ yrs" if j.get("req_years") is not None else ""
    if j.get("posted_at"):
        days = int((time.time() - j["posted_at"]) // 86400)
        req += " · posted today" if days == 0 else f" · posted {days} day{'s' if days > 1 else ''} ago"
    when = f" · found {j['found_at']}" if j.get("found_at") and not now_style else ""
    kit_html = j.get("kit_html", "") if now_style else ""
    return (f"<div style='border:1px solid #ddd;border-radius:8px;padding:12px;margin:10px 0'>"
            f"<div style='font-size:16px'><b>{html.escape(j['title'])}</b> — {html.escape(j['company'])}</div>"
            f"<div style='color:#666'>{html.escape(j.get('location') or '')} · score {j['score']}{req} · "
            f"{html.escape(j['source'])}{when}</div>{''.join(bits)}"
            f"<div style='margin-top:8px'><a href='{html.escape(j['link'])}' style='background:#2563eb;color:#fff;"
            f"padding:6px 14px;border-radius:6px;text-decoration:none'>Apply →</a></div>{kit_html}</div>")


def send(subject, body, attachments=()):
    if DRY:
        OUT.mkdir(exist_ok=True)
        name = re.sub(r"[^A-Za-z0-9]+", "_", subject)[:40]
        (OUT / f"{name}.html").write_text(body)
        print(f"DRY RUN email: {subject} ({len(attachments)} PDFs)")
    else:
        core.send_email(subject, body, list(attachments))
        print(f"Email sent: {subject}")


# ---------------- every 5 minutes ----------------

def watch():
    cfg = yaml.safe_load((HERE / "config.yaml").read_text())
    lim = cfg["limits"]
    seen = load(SEEN, None)
    first_run = seen is None
    seen = seen or {}
    today = load(TODAY, {"jobs": [], "tailored": 0, "day": ""})
    day = datetime.now(core.IST).strftime("%Y-%m-%d")
    if today.get("day") != day:  # new day: reset the daily tailoring budget (digest clears the job list)
        today.update({"day": day, "tailored": 0})

    years = R.years_of_experience(cfg["profile"]["career_start"])
    base_tex = R.update_experience_years(resume_tex(), years)
    original = R.parse(base_tex)
    skills = core.all_skill_words(original)

    jobs, problems = sources.fetch_all(cfg)
    now = int(time.time())
    fresh = {}
    for j in jobs:
        if j.get("id") and j.get("link") and j["id"] not in seen:
            fresh.setdefault((j["title"].lower(), j["company"].lower()), j)
    matches = []
    max_age = lim.get("max_age_days", 7) * 86400
    for j in fresh.values():
        if j.get("posted_at") and now - j["posted_at"] > max_age:
            continue  # old opening
        s, _ = core.score_job(j, cfg, skills, years)
        if s is not None and s >= lim["min_score"]:
            matches.append(j)
    matches.sort(key=lambda j: j["score"], reverse=True)
    for j in fresh.values():
        seen[j["id"]] = now
    print(f"New jobs: {len(fresh)} | relevant to you: {len(matches)}")

    if not matches:
        save(SEEN, dict(sorted(seen.items(), key=lambda kv: kv[1], reverse=True)[:20000]))
        save(TODAY, today)
        return

    budget = min(lim["tailor_per_run"], lim["tailor_per_day"] - today["tailored"])
    if first_run:
        budget = min(budget, 5)
        matches = matches[:15]  # first run: best current openings only, no flood
    to_tailor, links_only = matches[:max(budget, 0)], matches[max(budget, 0):]

    # save progress first, so a failed email never makes the bot redo (and re-spend) work
    for j in matches:
        seen[j["id"]] = now
    save(SEEN, dict(sorted(seen.items(), key=lambda kv: kv[1], reverse=True)[:20000]))

    started = time.time()
    attachments = []
    if to_tailor:
        ensure_latex()
        OUT.mkdir(exist_ok=True)
        for i, j in enumerate(to_tailor, 1):
            if time.time() - started > 180:  # keep each 5-minute check short
                print("   time budget used; the rest go as links this round")
                links_only = to_tailor[i - 1:] + links_only
                to_tailor = to_tailor[:i - 1]
                break
            print(f"Tailoring {i}/{len(to_tailor)}: {j['title']} @ {j['company']}")
            try:
                plan = T.tailor(j, original, base_tex, years) or {}
                j["fit_reason"], j["missing"] = plan.get("fit_reason"), plan.get("missing")
                pdf = OUT / f"Ayush_Upadhyay_{re.sub(r'[^A-Za-z0-9]+', '_', j['company'])[:30]}_{i}.pdf"
                pages = R.compile_pdf(R.apply_plan(base_tex, plan, original), pdf)
                if pages > 1:
                    plan.pop("summary", None)
                    R.compile_pdf(R.apply_plan(base_tex, plan, original), pdf)
                j["pdf_name"] = pdf.name
                attachments.append(pdf)
                today["tailored"] += 1
                rows, cover, exact = kit.build(j, base_tex, original, years)
                j["kit_html"] = kit.to_html(rows, cover, exact)
            except Exception as ex:
                print(f"   tailoring failed ({str(ex)[:120]}), attaching your original resume")
                pdf = OUT / "Ayush_Upadhyay_Resume.pdf"
                if not pdf.exists():
                    R.compile_pdf(base_tex, pdf)
                j["pdf_name"] = pdf.name
                if pdf not in attachments:
                    attachments.append(pdf)
            time.sleep(4)

    stamp = datetime.now(core.IST).strftime("%I:%M %p")
    for j in matches:
        j["found_at"] = stamp
    top = matches[0]
    subject = (f"🔥 Apply now: {top['title']} @ {top['company']}" if len(matches) == 1
               else f"🔥 {len(matches)} new jobs to apply now — {top['title']} @ {top['company']} +{len(matches) - 1}")
    body = [f"<h2>🔥 Fresh openings that fit you ({stamp})</h2>",
            "<p>Posted in the last few minutes. Apply early — open the job, attach its resume, submit.</p>"]
    body += [card(j, now_style=True) for j in to_tailor]
    if links_only:
        body.append("<h3>Also relevant (today's tailoring limit reached)</h3>")
        body += [card(j, now_style=True) for j in links_only]
    keep = ["title", "company", "location", "link", "score", "source", "fit_reason", "missing", "req_years",
            "bucket", "found_at", "posted_at"]
    today["jobs"] += [{k: j.get(k) for k in keep} for j in matches]
    save(TODAY, today)
    try:
        send(subject, "\n".join(body), attachments)
    except Exception as ex:
        print(f"EMAIL FAILED: {ex}\nThese jobs are saved and will be in the 6 PM digest.")
        raise


# ---------------- 6 PM digest ----------------

def digest():
    today = load(TODAY, {"jobs": [], "tailored": 0, "day": ""})
    max_age = 7 * 86400
    jobs = [j for j in today.get("jobs", []) if not j.get("posted_at") or time.time() - j["posted_at"] <= max_age]
    date = datetime.now(core.IST).strftime("%d %b %Y")
    groups = [("india", "🇮🇳 India"), ("remote", "🌍 Remote"), ("visa", "✈️ Visa sponsorship / relocation")]
    body = [f"<h2>📋 Today's job matches — {date}</h2>"]
    if not jobs:
        body.append("<p>No new matching jobs since the last digest.</p>")
    else:
        body.append(f"<p>{len(jobs)} jobs matched your profile today. You already got each one as an "
                    f"'Apply now' email with its tailored resume. Here they are in one place — tick off the ones "
                    f"you've applied to.</p>")
        for key, label in groups:
            js = sorted([j for j in jobs if j.get("bucket") == key], key=lambda j: -j["score"])
            if js:
                body.append(f"<h3>{label} ({len(js)})</h3>" + "".join(card(j) for j in js))
    send(f"📋 Daily job digest {date}: {len(jobs)} matches", "\n".join(body))
    today["jobs"] = []
    save(TODAY, today)


if __name__ == "__main__":
    {"watch": watch, "digest": digest}[sys.argv[1] if len(sys.argv) > 1 else "watch"]()
