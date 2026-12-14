"""Asks Gemini for a tailoring plan and checks it never invents anything."""
import json
import os
import re
import time

import requests

_MODELS = None


def models(key):
    """Asks Google which models this key can use; prefers Flash-Lite (biggest free quota), then Flash."""
    global _MODELS
    if _MODELS is None:
        names = []
        try:
            r = requests.get("https://generativelanguage.googleapis.com/v1beta/models", params={"pageSize": 200},
                             headers={"x-goog-api-key": key}, timeout=20)
            for m in r.json().get("models", []):
                n = m["name"].split("/")[-1]
                if "generateContent" in m.get("supportedGenerationMethods", []) and "flash" in n \
                        and not any(x in n for x in ("image", "tts", "audio", "live", "thinking", "embedding")):
                    names.append(n)
        except Exception as ex:
            print(f"   (couldn't list Gemini models: {str(ex)[:80]})")

        def rank(n):
            ver = [float(x) for x in re.findall(r"(\d+(?:\.\d+)?)", n)[:1]] or [0]
            return ("lite" not in n, "preview" in n or "exp" in n, -ver[0], n)
        _MODELS = sorted(set(names), key=rank)[:4] or ["gemini-flash-lite-latest", "gemini-flash-latest"]
        print(f"   Gemini models: {', '.join(_MODELS)}")
    return _MODELS

PROMPT = """You tailor a software engineer's resume to one job. STRICT RULES:
- Never add any skill, tool, company, number, or achievement that is not already in the resume.
- Skills: keep every category and every item exactly as written; only change the ORDER (most relevant to this job first).
- Experience: keep every bullet text exactly as written; only change the ORDER inside each company.
- Summary: rewrite in 2-3 sentences (max 60 words) aimed at this job, using only facts from the resume.
  Say "{years}+ years of experience". Do not use any number that is not in the resume.
- role_line: pick 4-6 items from this list, most relevant first, joined by " \\\\,|\\\\, ": {role_items}
- fit_reason: one short sentence on why this candidate fits the job.
- missing: up to 4 important skills the job asks for that the resume does not have (be honest).

Return ONLY JSON:
{{"summary": "...", "role_line_items": ["..."], "skills": [{{"category": "...", "items": ["..."]}}],
  "jobs": [{{"company": "...", "bullet_order": [0, 2, 1]}}], "fit_reason": "...", "missing": ["..."]}}

RESUME (structured):
{resume}

JOB: {title} at {company} ({location})
{description}
"""


def _call(prompt, key):
    last = None
    for model in models(key):
        for attempt in range(2):
            r = requests.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                headers={"x-goog-api-key": key, "Content-Type": "application/json"},
                json={"contents": [{"parts": [{"text": prompt}]}],
                      "generationConfig": {"temperature": 0.3, "responseMimeType": "application/json"}},
                timeout=45,
            )
            if r.status_code == 200:
                parts = r.json()["candidates"][0]["content"]["parts"]
                return json.loads("".join(p.get("text", "") for p in parts))
            last = f"{model}: {r.status_code} {r.text[:200]}"
            if r.status_code in (429, 500, 503) and attempt == 0:
                time.sleep(8)
                continue
            break  # 404 / 400: try next model
    raise RuntimeError(f"Gemini failed: {last}")


def _numbers(s):
    return set(re.findall(r"\d+(?:\.\d+)?", s))


def validate(plan, original, original_text, years):
    """Builds a safe plan: anything invented is dropped and the original is kept."""
    safe = {"fit_reason": str(plan.get("fit_reason", ""))[:200],
            "missing": [str(m)[:40] for m in (plan.get("missing") or [])][:4]}

    # summary: no new numbers, sensible length
    summ = str(plan.get("summary", "")).strip()
    allowed_nums = _numbers(original_text) | {str(int(years))}
    if summ and len(summ.split()) <= 75 and _numbers(summ) <= allowed_nums:
        safe["summary"] = summ

    # skills: exactly the same items per category, just reordered
    orig = {c["category"]: c["items"] for c in original["skills"]}
    new = []
    for c in plan.get("skills") or []:
        cat = c.get("category")
        if cat in orig and sorted(c.get("items", [])) == sorted(orig[cat]) and cat not in [n["category"] for n in new]:
            new.append({"category": cat, "items": c["items"]})
    if len(new) == len(orig):
        safe["skills"] = new

    # bullets: a permutation of the original indices
    jobs = []
    for j in plan.get("jobs") or []:
        match = next((o for o in original["jobs"] if o["company"] == j.get("company")), None)
        order = j.get("bullet_order") or []
        if match and sorted(order) == list(range(len(match["bullets"]))):
            jobs.append({"company": match["company"], "bullets": [match["bullets"][i] for i in order]})
    safe["jobs"] = jobs

    # role line: only items that were already in the role line or skills
    role_pool = role_items(original)
    items = [i for i in (plan.get("role_line_items") or []) if i in role_pool]
    first = role_pool[0]  # keep your main title (e.g. "Software Engineer") first
    items = ([first] + [i for i in items if i != first])[:6]
    if len(items) >= 3:
        safe["role_line"] = " \\,|\\, ".join(items)
    return safe


def role_items(original):
    base = [x.strip() for x in original["role_line"].split("\\,|\\,") if x.strip()]
    skills = [i for c in original["skills"] for i in c["items"]]
    return list(dict.fromkeys(base + skills))


def tailor(job, original, original_text, years):
    key = os.getenv("GEMINI_API_KEY")
    if not key:
        return None
    structured = {
        "summary": original["summary"],
        "skills": original["skills"],
        "jobs": [{"company": j["company"], "bullets": {i: b for i, b in enumerate(j["bullets"])}} for j in original["jobs"]],
    }
    prompt = PROMPT.format(years=int(years), role_items=json.dumps(role_items(original)),
                           resume=json.dumps(structured, ensure_ascii=False, indent=1), title=job["title"],
                           company=job["company"], location=job["location"], description=job["description"][:5000])
    return validate(_call(prompt, key), original, original_text, years)
