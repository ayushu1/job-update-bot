"""Reads your resume.tex, applies a tailoring plan (reorder + new summary), compiles to PDF.
Only reorders what is already in your resume; never adds skills or experience."""
import re
import shutil
import subprocess
import tempfile
from datetime import date
from pathlib import Path

LATEX_SPECIAL = {"&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#", "_": r"\_", "~": r"\textasciitilde{}",
                 "^": r"\textasciicircum{}"}


def latex_escape(s):
    return "".join(LATEX_SPECIAL.get(c, c) for c in s)


def years_of_experience(career_start, today=None):
    y, m = map(int, career_start.split("-"))
    today = today or date.today()
    months = (today.year - y) * 12 + (today.month - m)
    return months / 12


def _section(tex, name):
    """Return (start, end) of the body of \\section*{name} up to the next section or \\end{document}."""
    m = re.search(r"\\section\*\{" + re.escape(name) + r"\}\s*\n", tex)
    if not m:
        return None
    nxt = re.search(r"\n%-{5,}|\\section\*\{|\\end\{document\}", tex[m.end():])
    end = m.end() + (nxt.start() if nxt else len(tex) - m.end())
    return m.end(), end


def parse(tex):
    data = {"summary": "", "skills": [], "jobs": [], "role_line": ""}
    rl = re.search(r"\{\\LARGE[^\n]*\}\\\\\[\dpt\]\n(.*?)\\\\\[\dpt\]", tex)
    if rl:
        data["role_line"] = rl.group(1).strip()
    s = _section(tex, "Summary")
    if s:
        data["summary"] = tex[s[0]:s[1]].strip()
    s = _section(tex, "Skills")
    if s:
        for m in re.finditer(r"\\item \\textbf\{(.+?):\}\s*(.+)", tex[s[0]:s[1]]):
            data["skills"].append({"category": m.group(1), "items": [i.strip() for i in m.group(2).split(",")]})
    s = _section(tex, "Experience")
    if s:
        body = tex[s[0]:s[1]]
        for m in re.finditer(r"\\entry\{(.+?)\}.*?\\begin\{itemize\}(.*?)\\end\{itemize\}", body, re.S):
            bullets = [b.strip() for b in re.split(r"\n\s*\\item\s+", "\n" + m.group(2).strip()) if b.strip()]
            data["jobs"].append({"company": m.group(1), "bullets": bullets})
    return data


def update_experience_years(tex, years):
    """Keeps '3+ years' in the summary current."""
    return re.sub(r"\b\d+\+ years", f"{int(years)}+ years", tex, count=1)


def apply_plan(tex, plan, original):
    out = tex
    # summary
    if plan.get("summary"):
        s = _section(out, "Summary")
        out = out[:s[0]] + latex_escape(plan["summary"]).strip() + "\n" + out[s[1]:]
    # skills: same items, new order
    if plan.get("skills"):
        s = _section(out, "Skills")
        lines = "\n".join(f"\\item \\textbf{{{c['category']}:}} {', '.join(c['items'])}" for c in plan["skills"])
        body = "\\begin{itemize}\n" + lines + "\n\\end{itemize}\n"
        out = out[:s[0]] + body + out[s[1]:]
    # experience bullets: same bullets, new order
    for job in plan.get("jobs", []):
        pat = re.compile(r"(\\entry\{" + re.escape(job["company"]) + r"\}.*?\\begin\{itemize\}\n)(.*?)(\\end\{itemize\})",
                         re.S)
        bullets = "".join(f"\\item {b}\n" for b in job["bullets"])
        out = pat.sub(lambda m: m.group(1) + bullets + m.group(3), out, count=1)
    # role line under the name
    if plan.get("role_line") and original.get("role_line"):
        out = out.replace(original["role_line"], plan["role_line"], 1)
    return out


def compile_pdf(tex, out_path):
    """Compiles with pdflatex. Returns page count, or raises with the LaTeX error."""
    with tempfile.TemporaryDirectory() as d:
        src = Path(d) / "resume.tex"
        src.write_text(tex)
        res_dir = Path(__file__).parent / "resume"
        for res in (res_dir.glob("*") if res_dir.exists() else []):  # .cls, fonts, images if any
            if res.suffix != ".tex" and res.is_file():
                shutil.copy(res, d)
        p = subprocess.run(["pdflatex", "-interaction=nonstopmode", "-halt-on-error", "resume.tex"],
                           cwd=d, capture_output=True, text=True, timeout=120)
        pdf = Path(d) / "resume.pdf"
        if p.returncode != 0 or not pdf.exists():
            err = "\n".join(l for l in p.stdout.splitlines() if l.startswith("!"))[:300]
            raise RuntimeError(f"LaTeX failed: {err}")
        pages = len(re.findall(rb"/Type\s*/Page[^s]", pdf.read_bytes()))
        shutil.copy(pdf, out_path)
        return pages
