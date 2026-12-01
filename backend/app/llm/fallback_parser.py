"""Natural-language request -> structured, validated intent.

This is a deterministic rule-based parser (no paid API, no network). It produces a
`ParsedIntent`; nothing is written to the database here. The bot layer then shows
the interpretation, asks for clarification when something is ambiguous, and only
then calls the service layer, which validates again.

An LLM can be plugged in later behind the same `ParsedIntent` contract (see
`parse()`), but it must never write to the database directly.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, time, timedelta

INTENTS = ("add_event", "update_event", "cancel_event", "show_schedule", "set_alarm",
           "add_reminder", "mark_done", "help", "unknown")

WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
NUM_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
             "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
             "half an": 0.5, "half a": 0.5, "fifteen": 15, "twenty": 20, "thirty": 30,
             "forty-five": 45, "forty five": 45}
PARTS_OF_DAY = {"morning": time(9, 0), "afternoon": time(14, 0), "evening": time(18, 0),
                "night": time(20, 0), "noon": time(12, 0), "midday": time(12, 0), "tonight": time(20, 0)}

CATEGORY_WORDS = [
    ("collegebot", "collegebot"), ("cybersecurity", "cybersecurity"), ("cyber", "cybersecurity"),
    ("security", "cybersecurity"), ("grc", "grc"), ("exam", "college"), ("college", "college"),
    ("class", "college"), ("lecture", "college"), ("gym", "fitness"), ("workout", "fitness"),
    ("run", "fitness"), ("crossfit", "fitness"), ("meeting", "meeting"), ("call", "meeting"),
    ("deadline", "deadline"), ("due", "deadline"), ("work", "work"), ("shift", "work"),
    ("sleep", "sleep"), ("nap", "sleep"),
]

_TIME_RE = r"(?:(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)|([01]?\d|2[0-3]):([0-5]\d)|(noon|midnight))"


@dataclass
class ParsedIntent:
    intent: str
    title: str | None = None
    date: date | None = None
    start: time | None = None
    end: time | None = None
    new_date: date | None = None
    new_start: time | None = None
    old_start: time | None = None
    duration_min: int | None = None
    reminder_min: int | None = None
    recurrence: str = "none"
    days: str = ""
    priority: str = "normal"
    category: str = "general"
    event_id: int | None = None
    approximate_time: bool = False
    clarify: str | None = None        # set => ask the user this question instead of acting
    notes: list[str] = field(default_factory=list)


# ------------------------------------------------------------------ helpers
def _norm(text: str) -> str:
    t = text.strip().lower()
    t = t.replace("’", "'").replace("a.m.", "am").replace("p.m.", "pm")
    t = re.sub(r"\b(today|tomorrow|tonight)'s\b", r"\1", t)
    return re.sub(r"\s+", " ", t)


def parse_time_str(s: str) -> time | None:
    m = re.fullmatch(_TIME_RE, s.strip().lower())
    if not m:
        return None
    try:
        return _time_from_match(m)
    except ValueError:
        return None


def _time_from_match(m: re.Match) -> time:
    h12, mm12, ap, h24, mm24, word = m.groups()
    if word == "noon":
        return time(12, 0)
    if word == "midnight":
        return time(0, 0)
    if h24 is not None:
        return time(int(h24), int(mm24))
    h, mi = int(h12), int(mm12 or 0)
    if not 1 <= h <= 12 or mi > 59:
        raise ValueError("bad time")
    ap = ap.replace(".", "")
    if ap == "am":
        h = 0 if h == 12 else h
    else:
        h = 12 if h == 12 else h + 12
    return time(h, mi)


def find_times(text: str) -> list[tuple[time, int, int]]:
    out = []
    for m in re.finditer(r"\b" + _TIME_RE, text):
        try:
            out.append((_time_from_match(m), m.start(), m.end()))
        except ValueError:
            continue
    return out


def find_date(text: str, today: date) -> tuple[date | None, str | None]:
    """Returns (date, matched_phrase)."""
    if m := re.search(r"\bday after tomorrow\b", text):
        return today + timedelta(days=2), m.group(0)
    if m := re.search(r"\b(today|tonight)\b", text):
        return today, m.group(0)
    if m := re.search(r"\btomorrow\b", text):
        return today + timedelta(days=1), m.group(0)
    if m := re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", text):
        try:
            return date(int(m[1]), int(m[2]), int(m[3])), m.group(0)
        except ValueError:
            return None, None
    months = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
    if m := re.search(r"\b(\d{1,2})(?:st|nd|rd|th)? (jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b", text):
        d = _future_date(int(m[1]), months.index(m[2]) + 1, today)
        return d, m.group(0)
    if m := re.search(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]* (\d{1,2})(?:st|nd|rd|th)?\b", text):
        d = _future_date(int(m[2]), months.index(m[1]) + 1, today)
        return d, m.group(0)
    if m := re.search(r"\b(next |this |on )?(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b", text):
        target = WEEKDAYS.index(m[2])
        delta = (target - today.weekday()) % 7
        if m[1] == "next " and delta == 0:
            delta = 7
        elif m[1] == "next ":
            delta = delta or 7
        return today + timedelta(days=delta), m.group(0)
    return None, None


def _future_date(day: int, month: int, today: date) -> date | None:
    try:
        d = date(today.year, month, day)
    except ValueError:
        return None
    return d if d >= today else date(today.year + 1, month, day)


def find_duration(text: str) -> int | None:
    m = re.search(r"\b(\d+(?:\.\d+)?) ?(hours?|hrs?|minutes?|mins?)\b", text) or re.search(
        r"\b(" + "|".join(sorted(NUM_WORDS, key=len, reverse=True)) + r") (hours?|hrs?|minutes?|mins?)\b", text)
    if not m:
        return None
    raw = m[1]
    n = float(raw) if re.fullmatch(r"\d+(?:\.\d+)?", raw) else NUM_WORDS[raw]
    return int(round(n * 60)) if m[2].startswith("h") else int(n)


def find_category(text: str) -> str:
    for word, cat in CATEGORY_WORDS:
        if re.search(rf"\b{word}\b", text):
            return cat
    return "general"


def find_recurrence(text: str) -> tuple[str, str]:
    """(recurrence for events, days string for alarms)."""
    if re.search(r"\b(every ?day|daily)\b", text):
        return "daily", "daily"
    if re.search(r"\b(every weekday|weekdays|monday to friday|mon-fri)\b", text):
        return "weekdays", "weekdays"
    if re.search(r"\b(weekends|every weekend)\b", text):
        return "none", "weekends"
    if m := re.search(r"\bevery (monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b", text):
        return "weekly", m[1][:3]
    return "none", ""


def _clean_title(t: str) -> str:
    t = re.sub(r"\b(my|the|a|an|session|today'?s|tomorrow'?s|of)\b", " ", t)
    t = re.sub(r"\s+", " ", t).strip(" .,!?:-")
    return t


def _restore_case(title: str, original: str) -> str:
    """Give each word of the (lower-cased) title the casing the user typed."""
    if not title:
        return title
    words = []
    for w in title.split():
        m = re.search(rf"\b{re.escape(w)}\b", original, re.IGNORECASE)
        words.append(m.group(0) if m else w)
    out = " ".join(words)
    return out[0].upper() + out[1:]


def _strip_phrases(text: str, phrases: list[str]) -> str:
    for p in phrases:
        if p:
            text = text.replace(p, " ")
    return re.sub(r"\s+", " ", text).strip()


# ------------------------------------------------------------------ main entry
def parse(text: str, today: date) -> ParsedIntent:
    t = _norm(text)
    d, date_phrase = find_date(t, today)
    times = find_times(t)
    prio = "high" if re.search(r"\b(important|urgent|high priority|critical|exam)\b", t) else "normal"

    # ---- help
    if re.fullmatch(r"(help|\?|what can you do\??)", t):
        return ParsedIntent("help")

    # ---- show schedule
    if re.search(r"\b(show|what'?s|what is|view|list|see)\b.*\b(schedule|plan|agenda|events?|day|week)\b", t) \
            or re.fullmatch(r"(my )?(schedule|agenda)( for .+)?", t):
        if re.search(r"\bweek\b", t):
            return ParsedIntent("show_schedule", date=today, notes=["week"])
        return ParsedIntent("show_schedule", date=d or today)

    # ---- multi-step / judgement requests -> ask, don't guess
    if re.search(r"\b(adjust|rearrange|reorganize|reorganise|optimi[sz]e|plan my)\b", t):
        return ParsedIntent("unknown", clarify=(
            "I won't rearrange several events on my own guess. Tell me the specific changes, e.g. "
            "\"move CollegeBot work tomorrow to 6 pm\" or \"cancel tomorrow's gym\", and I'll apply "
            "each one and check for conflicts."))

    # ---- wake-up alarm
    if re.search(r"\b(wake me( up)?|alarm|wake-up|wake up)\b", t) and not re.search(r"\bremind\b", t):
        p = ParsedIntent("set_alarm", date=d, priority=prio)
        rec, days = find_recurrence(t)
        p.days = days
        if re.search(r"\b(auto|automatic|based on my schedule|from my schedule)\b", t):
            p.notes.append("auto")
            p.date = d or today + timedelta(days=1)
            return p
        if not times:
            p.clarify = "What time should the alarm ring? (e.g. \"wake me up tomorrow at 6 am\")"
            return p
        p.start = times[-1][0]
        if not d and not days:
            p.notes.append("next_occurrence")  # bot picks today if still ahead, else tomorrow
        return p

    # ---- reminder N minutes before X
    if m := re.search(r"\bremind me (\d+|" + "|".join(NUM_WORDS) + r") ?(minutes?|mins?|hours?|hrs?|h)"
                      r" (before|ahead of) (.+)", t):
        n = float(m[1]) if m[1].isdigit() else NUM_WORDS[m[1]]
        mins = int(n * 60) if m[2].startswith("h") else int(n)
        target = _clean_title(_strip_phrases(m[4], [date_phrase or ""]))
        return ParsedIntent("add_reminder", title=target or None, reminder_min=mins, date=d,
                            clarify=None if target else "Which event should I remind you about?")

    # ---- mark done
    if m := re.search(r"\b(done with|finished|completed|mark) (.+?)( as done| done)?$", t):
        if re.search(r"\b(done|finished|completed)\b", t):
            return ParsedIntent("mark_done", title=_clean_title(_strip_phrases(m[2], [date_phrase or ""])), date=d)

    # ---- cancel / delete
    if m := re.search(r"\b(cancel|delete|remove|drop|skip) (.+)", t):
        target = _clean_title(_strip_phrases(m[2], [date_phrase or ""] + [t[a:b] for _, a, b in times]))
        target = re.sub(r"\b(at|on|for|from)\b\s*$", "", target).strip()
        return ParsedIntent("cancel_event", title=target or None, date=d,
                            clarify=None if target else "Which event should I cancel?")

    # ---- move / reschedule
    if m := re.search(r"\b(move|reschedule|shift|push|change|postpone|bring forward) (.+)", t):
        body = m[2]
        p = ParsedIntent("update_event", date=d)
        # "from 7 am to 9 am"
        fm = re.search(r"\bfrom (.+?) to (.+)$", body)
        target_part = body
        if fm and parse_time_str(fm[1].strip()) and find_times(fm[2]):
            p.old_start = parse_time_str(fm[1].strip())
            p.new_start = find_times(fm[2])[0][0]
            target_part = body[:fm.start()]
        else:
            tm = re.search(r"\b(to|at|until) (.+)$", body)
            if tm:
                rest = tm[2]
                ts = find_times(rest)
                if ts:
                    p.new_start = ts[0][0]
                else:
                    for word, tval in PARTS_OF_DAY.items():
                        if re.search(rf"\b{word}\b", rest):
                            p.new_start, p.approximate_time = tval, True
                            break
                nd, nd_phrase = find_date(rest, today)
                if nd and nd_phrase and nd_phrase in rest:
                    p.new_date = nd
                target_part = body[:tm.start()]
        p.title = _clean_title(_strip_phrases(target_part, [date_phrase or ""])) or None
        if not p.title:
            p.clarify = "Which event should I move?"
        elif not p.new_start and not p.new_date:
            p.clarify = f"When should I move '{p.title}' to?"
        elif p.approximate_time:
            p.clarify = (f"'{p.title}' -> {p.new_start.strftime('%H:%M')}? You said a part of the day; "
                         f"reply with an exact time to be sure, or confirm below.")
        return p

    # ---- add event (default for statements with a time or a 'schedule/add' verb)
    if re.search(r"\b(schedule|add|book|plan|put|create|i have|there'?s|block)\b", t) or (times and d):
        p = ParsedIntent("add_event", date=d, priority=prio)
        p.recurrence, _ = find_recurrence(t)
        p.category = find_category(t)
        p.duration_min = find_duration(t)
        if len(times) >= 2 and re.search(r"\b(from|between)\b", t):
            p.start, p.end = times[0][0], times[1][0]
        elif times:
            p.start = times[0][0]
        else:
            for word, tval in PARTS_OF_DAY.items():
                if re.search(rf"\b{word}\b", t):
                    p.start, p.approximate_time = tval, True
                    break
        # title: remove verbs, dates, times, durations
        title = re.sub(r"^(please )?(schedule|add|book|plan|put|create|block|i have|there'?s)( out)?\s*", "", t)
        title = re.sub(r"\b(for |of )?(\d+(?:\.\d+)?|" + "|".join(sorted(NUM_WORDS, key=len, reverse=True))
                       + r") ?(hours?|hrs?|minutes?|mins?)( of)?\b", " ", title)
        title = re.sub(r"\b" + _TIME_RE, " ", title)
        title = _strip_phrases(title, [date_phrase or ""])
        title = re.sub(r"\b(every ?day|daily|every weekday|weekdays|every \w+day)\b", " ", title)
        title = re.sub(r"\b(" + "|".join(PARTS_OF_DAY) + r")\b", " ", title)
        title = re.sub(r"\b(at|on|from|to|between|in the|and|for|on my calendar|to my schedule)\b", " ", title)
        title = re.sub(r"\b(important|urgent|high priority|i have|i've got|there'?s|there is)\b", " ", title)
        p.title = _restore_case(_clean_title(title), text)
        if not p.title:
            p.clarify = "What should I call this event?"
        elif not p.date and p.recurrence == "none":
            p.clarify = f"Which day is '{p.title}'? (e.g. today, tomorrow, friday, 2026-12-05)"
        elif not p.start:
            p.clarify = f"What time does '{p.title}' start?"
        elif p.approximate_time:
            p.notes.append(f"You said a part of the day, so I picked {p.start.strftime('%H:%M')}.")
        return p

    return ParsedIntent("unknown", clarify=(
        "Sorry, I didn't understand that. Try: \"schedule gym tomorrow at 6 pm\", "
        "\"move cyber study to 9 am\", \"wake me up tomorrow at 5:30 am\", or /help."))
