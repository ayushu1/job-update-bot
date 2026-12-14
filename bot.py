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
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
      "Accept": "application/rss+xml, application/xml;q=0.9, */*;q=0.8"}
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
    r = requests.get(src["url"], headers=UA, timeout=TIMEOUT)
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code} (site may be blocking GitHub)")
    feed = feedparser.parse(r.content)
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


_BOARDS = None
TECH_WORDS = ["engineer", "developer", "sde", "software", "frontend", "front-end", "backend", "back-end",
              "full stack", "fullstack", "data", "analyst", "devops", "sre", "qa", "test", "android", "ios",
              "mobile", "cloud", "security", "ml", "machine learning", "ai ", "product designer", "ui", "ux"]
FOREIGN = ["united states", "usa", " us", "u.s.", "canada", "united kingdom", " uk", "europe", "emea", "germany",
           "latam", "mexico", "brazil", "australia", "san francisco", "new york", "seattle", "london", "toronto",
           "berlin", "amsterdam", "dublin", "paris", "americas", "singapore", "japan", "tokyo"]
INDIA = ["india", "bengaluru", "bangalore", "hyderabad", "pune", "gurgaon", "gurugram", "noida", "mumbai",
         "chennai", "delhi", "kolkata", "ahmedabad", "indore", "jaipur", "kochi", "chandigarh"]


def fetch_boards(src):
    """Company career boards (Greenhouse / Lever / Ashby) listed in apply/config.yaml."""
    global _BOARDS
    if _BOARDS is None:
        sys.path.insert(0, str(ROOT / "apply"))
        import sources as S
        acfg = yaml.safe_load((ROOT / "apply" / "config.yaml").read_text())
        _BOARDS, _ = S.fetch_all(acfg)
    scope = src.get("scope", "india")
    out = []
    for j in _BOARDS:
        if j.get("source") not in ("Greenhouse", "Lever", "Ashby"):
            continue
        title, loc = j["title"].lower(), f" {(j.get('location') or '').lower()} "
        if not any(w in f" {title} " for w in TECH_WORDS):
            continue
        age = time.time() - (j.get("posted_at") or time.time())
        if age > src.get("backfill_days", 4) * 86400:  # only fresh openings in the channel
            continue
        is_india = any(c in loc for c in INDIA)
        is_remote = "remote" in loc or "anywhere" in loc or "worldwide" in loc
        if scope == "india" and not is_india:
            continue
        if scope == "remote" and not (is_remote and not is_india
                                      and not any(f in loc for f in FOREIGN)):
            continue
        out.append({"id": j["id"], "title": j["title"], "company": j["company"],
                    "location": j.get("location") or "Remote", "link": j["link"], "tags": "",
                    "recent": time.time() - (j.get("posted_at") or 0) < src.get("backfill_days", 4) * 86400})
    return out


FETCHERS = {"rss": fetch_rss, "remoteok": fetch_remoteok, "adzuna": fetch_adzuna, "boards": fetch_boards}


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
        json={"to": channel, "body": text, "no_link_preview": True},  # channels hide link-preview posts
        timeout=TIMEOUT,
    )
    print(f"  Whapi reply {r.status_code}: {r.text[:400]}")
    if r.status_code >= 300:
        raise RuntimeError(f"Whapi error {r.status_code}: {r.text[:300]}")
    check_delivery(r, token)


def check_delivery(r, token):
    """Asks Whapi what happened to the post a few seconds later (sent / pending / failed)."""
    try:
        msg_id = (r.json().get("message") or {}).get("id") or r.json().get("id")
        if not msg_id:
            return
        time.sleep(10)
        s = requests.get(f"https://gate.whapi.cloud/messages/{msg_id}",
                         headers={"Authorization": f"Bearer {token}"}, timeout=TIMEOUT)
        print(f"  Delivery check {s.status_code}: {s.text[:400]}")
    except Exception as ex:
        print(f"  (delivery check skipped: {ex})")


# ---------- main ----------

STATE_PATH = ROOT / "state.json"
IST = timezone(__import__("datetime").timedelta(hours=5, minutes=30))


def load_seen():
    if SEEN_PATH.exists():
        return json.loads(SEEN_PATH.read_text())
    return None  # first run


def save_seen(seen):
    # keep the file small: newest 5000 ids
    items = sorted(seen.items(), key=lambda kv: kv[1], reverse=True)[:5000]
    SEEN_PATH.write_text(json.dumps(dict(items), indent=0))


def load_state():
    if STATE_PATH.exists():
        return json.loads(STATE_PATH.read_text())
    return {}


def format_combined(groups, footer):
    lines = ["🔔 *New Job Updates*", ""]
    n = 0
    for cat, jobs in groups:
        lines.append(f"{cat['emoji']} *{cat['name']}*")
        for j in jobs:
            n += 1
            lines.append(f"{n}. *{clean(j['title'], 90)}*")
            meta = " · ".join(x for x in [clean(j.get("company"), 50), clean(j.get("location"), 40)] if x)
            if meta:
                lines.append(f"   {meta}")
            lines.append(f"   {j['link']}")
        lines.append("")
    if footer:
        lines.append(footer)
    return "\n".join(lines).strip()


def run():
    cfg = yaml.safe_load(CONFIG_PATH.read_text())
    dry = os.getenv("DRY_RUN") == "1"
    seen = load_seen()
    first_run = seen is None
    seen = seen or {}
    now = int(time.time())
    per_post = cfg.get("max_jobs_per_post", 12)
    max_per_day = cfg.get("max_posts_per_day", 30)
    min_gap = cfg.get("min_minutes_between_posts", 30)
    max_backlog = cfg.get("max_backlog", 60)

    # ---- collect new jobs per category
    state = load_state()
    seeded = set(state.get("seeded_sources", []))
    posted_ids = set(state.get("posted_ids", []))
    pending = []  # (cat, [jobs])
    for cat in cfg["categories"]:
        print(f"\n== {cat['name']}")
        fresh = {}
        for src in cat["sources"]:
            try:
                jobs = FETCHERS[src["type"]](src)
                print(f"  {src.get('name', src['type'])}: {len(jobs)} jobs")
            except Exception as ex:  # one bad source shouldn't kill the run
                print(f"  {src.get('name', src['type'])}: FAILED ({ex})")
                continue
            sname = src.get("name", src["type"])
            if not first_run and sname not in seeded:  # new source: remember its current jobs, don't flood
                for j in jobs:
                    if j.get("id"):
                        seen[j["id"]] = now
                seeded.add(sname)
                print(f"    (new source: saved {len(jobs)} existing jobs, will post only new ones)")
                continue
            seeded.add(sname)
            backfill = [j for j in jobs if j.get("recent") and j["id"] in seen and j["id"] not in posted_ids]
            if backfill and not first_run:  # recent openings saved quietly earlier: share a few each post
                for j in backfill[: src.get("backfill_per_post", 4)]:
                    if matches(j, cat.get("include"), cat.get("exclude")):
                        fresh[j["id"]] = j
            for j in jobs:
                if not j.get("id") or not j.get("link") or j["id"] in seen or j["id"] in fresh:
                    continue
                if matches(j, cat.get("include"), cat.get("exclude")):
                    fresh[j["id"]] = j
        print(f"  new matching: {len(fresh)}")
        pending.append((cat, list(fresh.values())))

    state["seeded_sources"] = sorted(seeded)
    STATE_PATH.write_text(json.dumps(state))
    save_seen(seen)
    if first_run and not cfg.get("post_on_first_run", False):
        for _, jobs in pending:
            for j in jobs:
                seen[j["id"]] = now
        save_seen(seen)
        print("\nFirst run: saved current jobs as seen, nothing posted. New jobs post from next run.")
        return

    total = sum(len(j) for _, j in pending)
    if not total:
        save_seen(seen)
        print("\nNo new jobs. Nothing to post.")
        return

    # ---- free-plan budget: max posts per day + minimum gap
    today = datetime.now(IST).strftime("%Y-%m-%d")
    if state.get("day") != today:
        state.update({"day": today, "posts": 0})
    mins_since = (now - state.get("last_post", 0)) / 60
    if state["posts"] >= max_per_day:
        print(f"\n{total} new jobs waiting, but today's limit of {max_per_day} posts is used. They'll go out tomorrow.")
        return
    if mins_since < min_gap:
        print(f"\n{total} new jobs waiting. Last post was {mins_since:.0f} min ago; next post allowed after {min_gap} min.")
        return

    # ---- pick jobs round-robin across categories so every category gets a turn
    picked = {id(c): [] for c, _ in pending}
    queues = [(c, list(js)) for c, js in pending]
    count = 0
    while count < per_post and any(q for _, q in queues):
        for c, q in queues:
            if q and count < per_post:
                picked[id(c)].append(q.pop(0))
                count += 1
    groups = [(c, picked[id(c)]) for c, _ in pending if picked[id(c)]]

    text = format_combined(groups, cfg.get("footer", ""))
    if dry:
        print("\n----- WOULD POST -----\n" + text + "\n----------------------")
    else:
        send_whatsapp(text)
    for _, js in groups:
        for j in js:
            seen[j["id"]] = now
            posted_ids.add(j["id"])
    state["posted_ids"] = sorted(posted_ids)[-6000:]

    # don't let a huge backlog pile up: drop the oldest leftovers
    leftovers = [j for _, q in queues for j in q]
    if len(leftovers) > max_backlog:
        for j in leftovers[max_backlog:]:
            seen[j["id"]] = now
        print(f"  skipped {len(leftovers) - max_backlog} older jobs to keep the backlog small")

    state["posts"] += 1
    state["last_post"] = now
    STATE_PATH.write_text(json.dumps(state))
    save_seen(seen)
    print(f"\nPosted {count} jobs in 1 message. Posts today: {state['posts']}/{max_per_day}  ({datetime.now(IST):%H:%M} IST)")


if __name__ == "__main__":
    try:
        run()
    except KeyError as ex:
        sys.exit(f"Missing environment variable: {ex}")
