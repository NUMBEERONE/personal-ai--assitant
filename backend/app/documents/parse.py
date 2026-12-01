"""Deterministic schedule extraction: text/tables -> candidate events for the user to review.

Handles the common layouts:
  * grid timetable  - header row of weekdays, first column of time slots, subjects in cells
  * row timetable   - each row has a weekday, a time range and a subject (any column order)
  * dated lines     - "Exam: Network Security 2026-12-05 09:00-11:00", "5 Dec 10am Physics exam"
  * deadlines       - "Assignment 2 due 12 Dec" -> task candidate
Each candidate carries a confidence and a list of issues; nothing is saved until confirmed.
"""
from __future__ import annotations

import re
from datetime import date, datetime

from app.llm import fallback_parser as fp

WEEKDAY_NAMES = {"mon": 0, "monday": 0, "tue": 1, "tues": 1, "tuesday": 1, "wed": 2, "wednesday": 2,
                 "thu": 3, "thur": 3, "thurs": 3, "thursday": 3, "fri": 4, "friday": 4,
                 "sat": 5, "saturday": 5, "sun": 6, "sunday": 6}
_DAY_RE = re.compile(r"\b(" + "|".join(sorted(WEEKDAY_NAMES, key=len, reverse=True)) + r")\b\.?", re.I)
_T = r"(?:[01]?\d|2[0-3])(?:[:.][0-5]\d)?\s*(?:am|pm|a\.m\.|p\.m\.)?"
_RANGE_RE = re.compile(rf"(?<![\d:.\-/])(?P<a>{_T})\s*(?:-|–|—|to|until)\s*(?P<b>{_T})(?![\d/])", re.I)
_ISO_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_BREAKS = re.compile(r"(?i)^\s*(break|lunch|free|recess|-+|—|n/?a|tea break)\s*$")
CATEGORY_HINTS = [("exam", "exam"), ("test", "exam"), ("quiz", "exam"), ("assignment", "assignment"),
                  ("deadline", "assignment"), ("due", "assignment"), ("shift", "work"), ("work", "work"),
                  ("lab", "college"), ("lecture", "college"), ("class", "college"), ("tutorial", "college"),
                  ("security", "cybersecurity"), ("cyber", "cybersecurity"), ("grc", "grc")]


def _tm(raw: str, pm_hint: bool = False) -> str | None:
    raw = raw.strip().lower().replace(".", ":").replace("a:m:", "am").replace("p:m:", "pm")
    raw = re.sub(r"\s+", "", raw)
    m = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?(am|pm)?", raw)
    if not m:
        return None
    h, mi, ap = int(m[1]), int(m[2] or 0), m[3]
    if ap == "pm" and h < 12:
        h += 12
    elif ap == "am" and h == 12:
        h = 0
    elif not ap and pm_hint and 1 <= h <= 7:
        h += 12  # "1-2" in an afternoon slot of a college timetable means 13:00-14:00
    if h > 23 or mi > 59:
        return None
    return f"{h:02d}:{mi:02d}"


def parse_range(text: str) -> tuple[str, str, list[str]] | None:
    m = _RANGE_RE.search(_ISO_DATE.sub(" ", text))
    if not m:
        return None
    a_raw, b_raw = m["a"], m["b"]
    issues = []
    has_ampm = re.search(r"(am|pm)", a_raw + b_raw, re.I)
    if not has_ampm:
        ha = int(re.match(r"\d+", a_raw.strip()).group(0))
        hb = int(re.match(r"\d+", b_raw.strip()).group(0))
        if 1 <= ha <= 7 and 1 <= hb <= 8:  # "1-2" on a timetable is 13:00-14:00, not the middle of the night
            a, b = _tm(a_raw, True), _tm(b_raw, True)
            if a and b and b > a:
                return a, b, ["Assumed afternoon times (no AM/PM given)."]
    # carry am/pm from the end to the start when only the end has it ("9-11am")
    ap = re.search(r"(am|pm)", b_raw, re.I)
    if ap and not re.search(r"(am|pm)", a_raw, re.I):
        a_raw += ap[1]
    a, b = _tm(a_raw), _tm(b_raw)
    if not a or not b:
        return None
    if b <= a and not re.search(r"(am|pm)", b_raw, re.I):
        pm_a, pm_b = _tm(a_raw, True), _tm(b_raw, True)
        if pm_a and pm_b and pm_b > pm_a:
            a, b = pm_a, pm_b
            issues.append("Assumed afternoon times (no AM/PM given).")
    if b <= a:
        issues.append("End time is not after start time.")
    return a, b, issues


def guess_category(title: str) -> str:
    t = title.lower()
    for word, cat in CATEGORY_HINTS:
        if re.search(rf"\b{word}", t):
            return cat
    return "college"


def _clean_title(text: str) -> str:
    text = _ISO_DATE.sub(" ", text)
    text = _RANGE_RE.sub(" ", text)
    text = _DAY_RE.sub(" ", text)
    text = re.sub(r"[|;\t]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip(" -:,.")
    return text[:120]


def _cand(n: int, **kw) -> dict:
    base = {"id": f"c{n}", "kind": "event", "title": "", "date": None, "weekday": None, "start": None, "end": None,
            "all_day": False, "recurrence": "none", "until": None, "category": "college", "confidence": "medium",
            "issues": [], "source": ""}
    base.update(kw)
    return base


def from_grid(table: list[list[str]], n0: int) -> list[dict]:
    """Header row contains weekdays; first column contains time ranges."""
    if len(table) < 2:
        return []
    header = table[0]
    day_cols = {i: WEEKDAY_NAMES[_DAY_RE.search(c).group(1).lower()] for i, c in enumerate(header)
                if c and _DAY_RE.fullmatch(c.strip().lower().rstrip("."))}
    if len(day_cols) < 2:
        return []
    out = []
    for row in table[1:]:
        if not row:
            continue
        rng = parse_range(row[0] or "")
        if not rng:
            continue
        a, b, issues = rng
        for i, wd in day_cols.items():
            cell = (row[i] if i < len(row) else "").strip()
            if not cell or _BREAKS.match(cell):
                continue
            title = re.sub(r"\s+", " ", cell)[:120]
            out.append(_cand(n0 + len(out), title=title, weekday=wd, start=a, end=b, recurrence="weekly",
                             category=guess_category(title), confidence="high" if not issues else "medium",
                             issues=list(issues), source=f"{header[i]} {row[0]}: {cell}"[:200]))
    return out


def from_rows(rows: list[list[str]], n0: int) -> list[dict]:
    out = []
    for row in rows:
        line = " | ".join(c for c in row if c)
        out.extend(from_line(line, n0 + len(out), today=None))
    return out


def from_line(line: str, n: int, today: date | None) -> list[dict]:
    line = line.strip()
    if len(line) < 4 or len(line) > 400:
        return []
    rng = parse_range(line)
    low = line.lower()
    dm = _DAY_RE.search(line)
    explicit_date, _ = fp.find_date(low, today or date.today())
    if explicit_date and re.search(r"\b(today|tonight|tomorrow|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b", low) \
            and not re.search(r"\d", low.replace(dm.group(0).lower() if dm else "", "")):
        explicit_date = None  # a bare weekday means "every <day>", not one date
    if re.search(r"\b(due|deadline|submit|submission)\b", low) and explicit_date:
        title = _clean_title(re.sub(r"(?i)\b(due|deadline|submit(ted)?|submission)\b( on| by)?", " ", line))
        title = re.sub(r"(?i)\b(\d{1,2}(st|nd|rd|th)?\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*)\b", " ", title).strip()
        return [_cand(n, kind="task", title=title or "Deadline", date=explicit_date.isoformat(),
                      category="assignment", confidence="medium", source=line[:200])]
    if not rng:
        return []
    a, b, issues = rng
    title = _clean_title(line)
    title = re.sub(r"(?i)\b(\d{1,2}(st|nd|rd|th)?\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*|"
                   r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+\d{1,2})\b", " ", title)
    title = re.sub(r"\s+", " ", title).strip(" -:,.|")
    if not title:
        return []
    if explicit_date and not (dm and not re.search(r"\d{1,2}\s*(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)|\d{4}-\d{2}", low)):
        return [_cand(n, title=title, date=explicit_date.isoformat(), start=a, end=b, recurrence="none",
                      category=guess_category(title), confidence="high" if not issues else "medium",
                      issues=issues, source=line[:200])]
    if dm:
        wd = WEEKDAY_NAMES[dm.group(1).lower()]
        return [_cand(n, title=title, weekday=wd, start=a, end=b, recurrence="weekly",
                      category=guess_category(title), confidence="high" if not issues else "medium",
                      issues=issues, source=line[:200])]
    return [_cand(n, title=title, start=a, end=b, confidence="low",
                  issues=issues + ["No day or date found - pick one."], source=line[:200])]


def candidates(text: str, tables: list[list[list[str]]], today: date) -> list[dict]:
    out: list[dict] = []
    for t in tables:
        grid = from_grid(t, len(out))
        out.extend(grid if grid else from_rows(t, len(out)))
    if not out:
        for line in text.splitlines():
            out.extend(from_line(line, len(out), today))
    # de-duplicate identical candidates (same title/day/date/time)
    seen, uniq = set(), []
    for c in out:
        key = (c["title"].lower(), c["weekday"], c["date"], c["start"], c["end"], c["kind"])
        if key in seen:
            continue
        seen.add(key)
        c["id"] = f"c{len(uniq)}"
        uniq.append(c)
    return uniq[:300]
