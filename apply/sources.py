"""Job sources. Every fetcher returns a list of dicts:
id, title, company, location, link, description (plain text), source."""
import html
import os
import re

import feedparser
import requests

UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"}
TIMEOUT = 30


def text(s, limit=None):
    s = html.unescape(re.sub(r"<[^>]+>", " ", html.unescape(s or "")))
    s = re.sub(r"\s+", " ", s).strip()
    return s[:limit] if limit else s


def _ts(v):
    """ISO date or epoch-ms -> epoch seconds (0 if unknown)."""
    from datetime import datetime
    if not v:
        return 0
    if isinstance(v, (int, float)):
        return int(v / 1000) if v > 1e11 else int(v)
    try:
        return int(datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp())
    except Exception:
        return 0


def remoteok(cfg):
    r = requests.get("https://remoteok.com/api", headers=UA, timeout=TIMEOUT)
    r.raise_for_status()
    want = [t.lower() for t in cfg.get("tags", [])]
    out = []
    for j in r.json():
        if "position" not in j:
            continue
        tags = " ".join(j.get("tags") or []).lower()
        if want and not any(t in tags or t in j["position"].lower() for t in want):
            continue
        out.append({
            "id": f"remoteok-{j.get('id')}", "title": text(j["position"]), "company": text(j.get("company")),
            "location": text(j.get("location")) or "Remote", "link": j.get("url"),
            "description": text(j.get("description"), 6000) + " " + tags, "source": "RemoteOK",
        })
    return out


def weworkremotely(cfg):
    out = []
    for url in cfg.get("feeds", []):
        feed = feedparser.parse(url, request_headers=UA)
        for e in feed.entries:
            title, company = text(e.get("title")), ""
            if ": " in title:
                company, title = title.split(": ", 1)
            out.append({
                "id": e.get("id") or e.get("link"), "title": title, "company": company,
                "location": "Remote " + text(e.get("region", "")), "link": e.get("link"),
                "description": text(e.get("description"), 6000), "source": "We Work Remotely",
            })
    return out


def greenhouse(slug):
    r = requests.get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs",
                     params={"content": "true"}, headers=UA, timeout=TIMEOUT)
    r.raise_for_status()
    return [{
        "id": f"gh-{slug}-{j['id']}", "title": text(j.get("title")), "company": slug.title(),
        "location": text((j.get("location") or {}).get("name")), "link": j.get("absolute_url"),
        "description": text(j.get("content"), 6000), "source": "Greenhouse", "gh": [slug, j["id"]],
        "posted_at": _ts(j.get("first_published") or j.get("updated_at")),
    } for j in r.json().get("jobs", [])]


def lever(slug):
    r = requests.get(f"https://api.lever.co/v0/postings/{slug}", params={"mode": "json"}, headers=UA, timeout=TIMEOUT)
    r.raise_for_status()
    out = []
    for j in r.json():
        cats = j.get("categories") or {}
        lists = " ".join(text(l.get("content")) for l in j.get("lists") or [])
        out.append({
            "id": f"lever-{slug}-{j['id']}", "title": text(j.get("text")), "company": slug.title(),
            "location": text(cats.get("location")) + (" Remote" if j.get("workplaceType") == "remote" else ""),
            "link": j.get("hostedUrl"),
            "description": text((j.get("descriptionPlain") or "") + " " + lists, 6000), "source": "Lever",
            "posted_at": _ts(j.get("createdAt")),
        })
    return out


def ashby(slug):
    r = requests.get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}", headers=UA, timeout=TIMEOUT)
    r.raise_for_status()
    out = []
    for j in r.json().get("jobs", []):
        loc = text(j.get("location")) + (" Remote" if j.get("isRemote") else "")
        out.append({
            "id": f"ashby-{slug}-{j.get('id')}", "title": text(j.get("title")), "company": slug.title(),
            "location": loc, "link": j.get("jobUrl"),
            "description": text(j.get("descriptionPlain") or j.get("descriptionHtml"), 6000), "source": "Ashby",
            "posted_at": _ts(j.get("publishedAt") or j.get("updatedAt")),
        })
    return out


def adzuna(queries):
    app_id, app_key = os.getenv("ADZUNA_APP_ID"), os.getenv("ADZUNA_APP_KEY")
    if not (app_id and app_key):
        return []
    out = []
    for q in queries:
        r = requests.get(f"https://api.adzuna.com/v1/api/jobs/{q['country']}/search/1", headers=UA, timeout=TIMEOUT,
                         params={"app_id": app_id, "app_key": app_key, "what": q["what"], "results_per_page": 30,
                                 "max_days_old": 3, "sort_by": "date", "content-type": "application/json"})
        r.raise_for_status()
        for j in r.json().get("results", []):
            out.append({
                "id": f"adzuna-{j.get('id')}", "title": text(j.get("title")),
                "company": text((j.get("company") or {}).get("display_name")),
                "location": text((j.get("location") or {}).get("display_name")) + f" ({q['country'].upper()})",
                "link": j.get("redirect_url"), "description": text(j.get("description"), 6000),
                "source": "Adzuna",
            })
    return out


CACHE = "/tmp/job_sources_cache.json"


def fetch_all(cfg):
    """Returns (jobs, problems). Cached for 10 minutes so the channel bot and personal alerts share one fetch."""
    import json, time
    try:
        with open(CACHE) as f:
            c = json.load(f)
        if time.time() - c["at"] < 600:
            print(f"  (using jobs fetched {int(time.time() - c['at'])}s ago)")
            return c["jobs"], c["problems"]
    except Exception:
        pass
    jobs, problems = _fetch_all(cfg)
    try:
        with open(CACHE, "w") as f:
            json.dump({"at": time.time(), "jobs": jobs, "problems": problems}, f)
    except Exception:
        pass
    return jobs, problems


def _fetch_all(cfg):
    s = cfg["sources"]
    jobs, problems = [], []

    def run(name, fn, *args):
        try:
            got = fn(*args)
            print(f"  {name}: {len(got)}")
            jobs.extend(got)
        except Exception as ex:
            print(f"  {name}: FAILED ({ex})")
            problems.append(f"{name}: {str(ex)[:120]}")

    if s.get("remoteok", {}).get("enabled"):
        run("RemoteOK", remoteok, s["remoteok"])
    if s.get("weworkremotely"):
        run("We Work Remotely", weworkremotely, s["weworkremotely"])
    for slug in s.get("greenhouse", []):
        run(f"Greenhouse/{slug}", greenhouse, slug)
    for slug in s.get("lever", []):
        run(f"Lever/{slug}", lever, slug)
    for slug in s.get("ashby", []):
        run(f"Ashby/{slug}", ashby, slug)
    if s.get("adzuna"):
        run("Adzuna", adzuna, s["adzuna"])
    return jobs, problems
