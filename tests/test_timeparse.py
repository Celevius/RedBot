from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from redbot.timeparse import TimeParseError, parse_when

TZ = ZoneInfo("Europe/Berlin")
# Wednesday, 16 December 2026, 17:00 in Berlin
NOW = datetime(2026, 12, 16, 17, 0, tzinfo=TZ)


def p(text):
    return parse_when(text, NOW, TZ)


@pytest.mark.parametrize("text, expected", [
    ("20:00", datetime(2026, 12, 16, 20, 0)),
    ("16:30", datetime(2026, 12, 17, 16, 30)),       # already passed today -> tomorrow
    ("Friday 20:00", datetime(2026, 12, 18, 20, 0)),
    ("fr 20 uhr", datetime(2026, 12, 18, 20, 0)),
    ("am Freitag um 20:00", datetime(2026, 12, 18, 20, 0)),
    ("next friday 8pm", datetime(2026, 12, 18, 20, 0)),
    ("Wednesday 18:00", datetime(2026, 12, 16, 18, 0)),  # today, still ahead
    ("mittwoch 16:00", datetime(2026, 12, 23, 16, 0)),   # today but passed -> next week
    ("tomorrow 19:30", datetime(2026, 12, 17, 19, 30)),
    ("morgen 19.30", datetime(2026, 12, 17, 19, 30)),
    ("übermorgen 21h", datetime(2026, 12, 18, 21, 0)),
    ("24.12. 18:00", datetime(2026, 12, 24, 18, 0)),
    ("24.12 18:00", datetime(2026, 12, 24, 18, 0)),
    ("2.1. 20:00", datetime(2027, 1, 2, 20, 0)),          # date passed this year -> next year
    ("05.01.2027 20:15", datetime(2027, 1, 5, 20, 15)),
    ("2027-01-05 20:15", datetime(2027, 1, 5, 20, 15)),
    ("14.06.2027 20:00", datetime(2027, 6, 14, 20, 0)),   # half a year ahead (the limit was 120 days)
    ("in 2h", datetime(2026, 12, 16, 19, 0)),
    ("in 45 min", datetime(2026, 12, 16, 17, 45)),
])
def test_parses(text, expected):
    assert p(text) == expected.replace(tzinfo=TZ)


def test_uses_server_time_zone_across_dst():
    # 28 March 2027 is the switch to summer time in Germany: 20:00 there is 18:00 UTC.
    when = parse_when("28.03.2027 20:00", NOW, TZ)
    assert when.utcoffset().total_seconds() == 7200


@pytest.mark.parametrize("text, hint", [
    ("", "say when"),
    ("Friday", "time of day"),
    ("01.03.2028 20:00", "days ahead"),
    ("someday 20:00", "someday"),
    ("31.02. 20:00", "valid date"),
    ("25:00", "valid time"),
    ("01.12.2026 20:00", "past"),
    ("01.12.2030 20:00", "days ahead"),
    ("friday tomorrow 20:00", "two different days"),
])
def test_helpful_errors(text, hint):
    with pytest.raises(TimeParseError) as err:
        p(text)
    assert hint in str(err.value)
