from datetime import date

import pytest

from app.rag.dates import add_durations
from app.rag.llm import build_messages

TODAY = date(2026, 12, 28)


@pytest.mark.parametrize("text, expected", [
    ("AIOps Engineer 06/2026 – Present", "AIOps Engineer 06/2026 – Present (about 6 months)"),
    ("Engineer (since June 2026) at", "Engineer (since June 2026 (about 6 months)) at"),
    ("Intern 01/2024 – 02/2024", "Intern 01/2024 – 02/2024 (about 2 months)"),
    ("Jan 2023 - Apr 2025", "Jan 2023 - Apr 2025 (about 2 years 4 months)"),
    ("12/2026 – Present", "12/2026 – Present (less than a month)"),
    ("06/2027 – Present", "06/2027 – Present"),
    ("B.Tech 2022 – 2026, alert after 10-20 min", "B.Tech 2022 – 2026, alert after 10-20 min"),
])
def test_durations(text, expected):
    assert add_durations(text, TODAY) == expected


def test_prompt_has_todays_date_and_durations():
    messages = build_messages("How long?", [{"title": "Resume", "text": "Engineer 01/2020 – 12/2020"}])
    assert str(date.today().year) in messages[0]["content"]
    assert "01/2020 – 12/2020 (about 1 year)" in messages[-1]["content"]