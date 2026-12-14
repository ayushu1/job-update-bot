"""
Job Update Bot -> WhatsApp Channel
Fetches new jobs from feeds/APIs, skips ones already posted, and posts
a digest per category to a WhatsApp Channel via Whapi.Cloud.

Env vars:
  WHAPI_TOKEN        Whapi.Cloud API token          (required unless DRY_RUN=1)
  WHATSAPP_CHANNEL   Channel id, e.g. 1203...@newsletter (required unless DRY_RUN=1)
  ADZUNA_APP_ID      optional, enables India private/tech jobs from Adzuna
  ADZUNA_APP_KEY     optional
  DRY_RUN=1          print posts instead of sending
"""
import html
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import feedparser
import requests
import yaml

ROOT = Path(__file__).parent
CONFIG_PATH = ROOT / "config.yaml"
SEEN_PATH = ROOT / "seen.json"
UA = {"User-Agent": "Mozilla/5.0 (job-update-bot; +https://github.com)"}
TIMEOUT = 30


# ---------- helpers ----------

def clean(text, limit=None):
    text = html.unescape(re.sub(r"<[^>]+>", " ", text or ""))
    text = re.sub(r"\s+", " ", text).strip()
    if limit and len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text


def matches(job, include, exclude):
    hay = " ".join(str(job.get(k) or "") for k in ("title", "company", "location", "tags")).lower()
    if include and not any(k.lower() in hay for k in include):
        return False
    if exclude and any(k.lower() in hay for k in exclude):
        return False
    return True


# ---------- sources ----------

def fetch_rss(src):
    feed = feedparser.parse(src["url"], request_headers=UA)
    jobs = []
    for e in feed.entries:
        title = clean(e.get("title"))
        company = ""
        # We Work Remotely titles look like "Company: Role"
        if src.get("split_company") and ": " in title:
            company, title = title.split(": ", 1)
        jobs.append({
            "id": e.get("id") or e.get("link"),
            "title": title,
            "company": company,
            "location": clean(e.get("region", "")),
            "link": e.get("link"),
            "tags": clean(e.get("category", "")),
        })
    return jobs


def fetch_remoteok(src):
    r = requests.get("https://remoteok.com/api", headers=UA, timeout=TIMEOUT)
    r.raise_for_status()
    jobs = []
    for j in r.json():
        if "position" not in j:  # first element is a legal notice
            continue
        jobs.append({
            "id": f"remoteok-{j.get('id')}",
            "title": clean(j.get("position")),
            "company": clean(j.get("company")),
            "location": clean(j.get("location")) or "Remote",
            "link": j.get("url"),
            "tags": " ".join(j.get("tags") or []),
        })
    return jobs


def fetch_adzuna(src):
    app_id, app_key = os.getenv("ADZUNA_APP_ID"), os.getenv("ADZUNA_APP_KEY")
    if not (app_id and app_key):
        print("  (skipped: ADZUNA_APP_ID / ADZUNA_APP_KEY not set)")
        return []
    jobs = []
    for what in src.get("queries", ["software developer"]):
        r = requests.get(
            f"https://api.adzuna.com/v1/api/jobs/{src.get('country', 'in')}/search/1",
            params={
                "app_id": app_id, "app_key": app_key, "what": what,
                "results_per_page": 20, "max_days_old": 2, "sort_by": "date",
                "content-type": "application/json",
            },
            headers=UA, timeout=TIMEOUT,
        )
        r.raise_for_status()
        for j in r.json().get("results", []):
            jobs.append({
                "id": f"adzuna-{j.get('id')}",
                "title": clean(j.get("title")),
                "company": clean((j.get("company") or {}).get("display_name")),
                "location": clean((j.get("location") or {}).get("display_name")),
                "link": j.get("redirect_url"),
                "tags": what,
            })
    return jobs


FETCHERS = {"rss": fetch_rss, "remoteok": fetch_remoteok, "adzuna": fetch_adzuna}


# ---------- formatting ----------

def format_post(category, jobs, footer):
    lines = [f"{category['emoji']} *{category['name']}*", ""]
    for i, j in enumerate(jobs, 1):
        head = f"{i}. *{clean(j['title'], 90)}*"
        meta = " · ".join(x for x in [clean(j.get("company"), 50), clean(j.get("location"), 40)] if x)
        lines.append(head)
        if meta:
            lines.append(f"   {meta}")
        lines.append(f"   {j['link']}")
        lines.append("")
    if footer:
        lines.append(footer)
    return "\n".join(lines).strip()


# ---------- sending ----------

def send_whatsapp(text):
    token = os.environ["WHAPI_TOKEN"]
    channel = os.environ["WHATSAPP_CHANNEL"]
    r = requests.post(
        "https://gate.whapi.cloud/messages/text",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        json={"to": channel, "body": text},
        timeout=TIMEOUT,
    )
    if r.status_code >= 300:
        raise RuntimeError(f"Whapi error {r.status_code}: {r.text[:300]}")


# ---------- main ----------

def load_seen():
    if SEEN_PATH.exists():
        return json.loads(SEEN_PATH.read_text())
    return None  # first run


def save_seen(seen):
    # keep the file small: newest 5000 ids
    items = sorted(seen.items(), key=lambda kv: kv[1], reverse=True)[:5000]
    SEEN_PATH.write_text(json.dumps(dict(items), indent=0))


def run():
    cfg = yaml.safe_load(CONFIG_PATH.read_text())
    dry = os.getenv("DRY_RUN") == "1"
    seen = load_seen()
    first_run = seen is None
    seen = seen or {}
    now = int(time.time())
    per_post = cfg.get("max_jobs_per_post", 8)
    posted = 0

    for cat in cfg["categories"]:
        print(f"\n== {cat['name']}")
        fresh = []
        for src in cat["sources"]:
            try:
                jobs = FETCHERS[src["type"]](src)
                print(f"  {src.get('name', src['type'])}: {len(jobs)} jobs")
            except Exception as ex:  # one bad source shouldn't kill the run
                print(f"  {src.get('name', src['type'])}: FAILED ({ex})")
                continue
            for j in jobs:
                if not j.get("id") or not j.get("link") or j["id"] in seen:
                    continue
                if not matches(j, cat.get("include"), cat.get("exclude")):
                    continue
                fresh.append(j)

        # de-dupe within this run
        uniq = {j["id"]: j for j in fresh}
        fresh = list(uniq.values())
        print(f"  new matching: {len(fresh)}")

        if first_run and not cfg.get("post_on_first_run", False):
            for j in fresh:
                seen[j["id"]] = now
            continue

        batch = fresh[:per_post]
        if not batch:
            continue
        text = format_post(cat, batch, cfg.get("footer", ""))
        if dry:
            print("\n----- WOULD POST -----\n" + text + "\n----------------------")
        else:
            send_whatsapp(text)
            time.sleep(cfg.get("delay_between_posts_sec", 5))
        posted += 1
        for j in batch:
            seen[j["id"]] = now
        # leftovers stay unseen and go out next run

    save_seen(seen)
    if first_run and not cfg.get("post_on_first_run", False):
        print("\nFirst run: saved current jobs as seen, nothing posted. New jobs post from next run.")
    print(f"\nDone. Posts sent: {posted}  ({datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC)")


if __name__ == "__main__":
    try:
        run()
    except KeyError as ex:
        sys.exit(f"Missing environment variable: {ex}")
