"""Work out how long date ranges last, because small models don't know today's date and can't subtract dates."""

import re
from datetime import date

_MONTHS = {m: i for i, m in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), start=1)}
_POINT = r"(?:(?:0?[1-9]|1[0-2])/(?:19|20)\d\d|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(?:19|20)\d\d)"
_RANGE = re.compile(
    rf"\b(?P<start>{_POINT})\s*(?:-|–|—|to)\s*(?P<end>{_POINT}|present|current|now|today)\b"
    rf"|\bsince\s+(?P<since>{_POINT})\b",
    re.IGNORECASE,
)


def today_text(today: date | None = None) -> str:
    today = today or date.today()
    return f"{today.day} {today:%B %Y}"


def _month_index(point: str) -> int:
    head, year = re.split(r"[/\s]+", point.strip())
    month = int(head) if head.isdigit() else _MONTHS[head[:3].lower()]
    return int(year) * 12 + month


def _length(months: int) -> str:
    years, rest = divmod(months, 12)
    parts = [f"{n} {unit}{'s' if n > 1 else ''}" for n, unit in ((years, "year"), (rest, "month")) if n]
    return "about " + " ".join(parts) if parts else "less than a month"


def add_durations(text: str, today: date | None = None) -> str:
    """'06/2026 – Present' becomes '06/2026 – Present (about 6 months)'. The original text is kept as is."""
    today = today or date.today()
    now = today.year * 12 + today.month

    def annotate(m: re.Match) -> str:
        start = _month_index(m["start"] or m["since"])
        end = m["end"]
        if end and end[-1].isdigit():
            months = _month_index(end) - start + 1  # both months were worked: 01/2024 – 02/2024 is 2 months
        else:
            months = now - start
        return m[0] if months < 0 else f"{m[0]} ({_length(months)})"

    return _RANGE.sub(annotate, text)