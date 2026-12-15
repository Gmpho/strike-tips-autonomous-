"""Race clock must be UTC, never the host's local zone (15 Dec 2026).

``expectedStartEpoch`` is an absolute epoch, but the card's ``t``/``st`` fields
are documented — and relied on by ``_resolve_race_off_utc`` — as UTC wall
clock. Formatting the epoch with a bare ``datetime.fromtimestamp`` renders it
in the HOST zone instead.

Production containers run UTC, so the drift was invisible there. Running the
same recovery code on a SAST (+02:00) machine shifted every off-time two hours
ahead, so an 18:30 SAST Wolverhampton card resolved to "yesterday 18:30 UTC",
failed the overdue check, and every UK and USA race was pruned before publish.
The dashboard showed Japan/Australia only, on a day the UK card was live.

These tests force the host zone to SAST so the regression cannot pass by
accident on a UTC box.
"""

import os
import time
from datetime import datetime, timezone

import pytest

# 2026-12-15 16:30Z — Wolverhampton R1's true off time (18:30 SAST), taken
# from today's GetDaily payload (eventId 17611170). Wolverhampton also raced
# on 14 Dec under different IDs, so this pins the exact card that was deleted.
UK_EPOCH = 1797352200


@pytest.fixture
def sast_host():
    """Run the test body with TZ=Africa/Johannesburg, then restore."""
    previous = os.environ.get("TZ")
    os.environ["TZ"] = "Africa/Johannesburg"
    time.tzset()
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = previous
        time.tzset()


def test_betway_race_clock_is_utc_on_a_sast_host(sast_host):
    from core_agent.skills.parsers.betway_api import _utc_clock

    assert _utc_clock(UK_EPOCH) == datetime.fromtimestamp(
        UK_EPOCH, timezone.utc
    ).strftime("%H:%M")
    assert _utc_clock(UK_EPOCH) == "16:30"


def test_race_metadata_clock_is_utc_on_a_sast_host(sast_host):
    from core_agent.skills.parsers.race_metadata_manager import (
        RaceMetadataManager,
    )

    assert RaceMetadataManager.extract_race_time(
        {"expectedStartEpoch": UK_EPOCH}
    ) == "16:30"


def test_millisecond_epoch_is_normalised():
    """The API mixes seconds and milliseconds; both must read the same."""
    from core_agent.skills.parsers.betway_api import _utc_clock

    assert _utc_clock(UK_EPOCH * 1000) == _utc_clock(UK_EPOCH) == "16:30"


def test_utc_clock_keeps_a_late_card_on_todays_sast_day(sast_host):
    """The failure mode itself: an 18:30 SAST race seen at 07:50 SAST stays TODAY.

    With the host zone leaking in, the card stored 18:30 and the resolver's
    nearest-day rule preferred yesterday 18:30 over today's, so the closer
    deleted the whole UK card as ~11h overdue before it had been run.
    """
    from core_agent.core.adaptive_odds_monitor import (
        _close_overdue_races,
        _resolve_race_off_utc,
    )
    from core_agent.skills.parsers.betway_api import _utc_clock

    now = datetime(2026, 12, 15, 5, 50)
    event = {
        "en": "UK and Ireland: Wolverhampton",
        "course": "Wolverhampton",
        "raceNumber": 1,
        "t": _utc_clock(UK_EPOCH),
        "st": _utc_clock(UK_EPOCH),
        "bw_start_epoch": UK_EPOCH,
        "name": "16:30 Wolverhampton",
        "isFinished": False,
    }

    assert _resolve_race_off_utc(event, now) == datetime(2026, 12, 15, 16, 30)
    kept = _close_overdue_races({"uk": event}, now_utc=now)
    assert "uk" in kept, "a race 10h40m before post must not be closed as overdue"
    assert kept["uk"]["expires_at"] == UK_EPOCH + 300


def test_exact_epoch_beats_the_6h_placeholder_guard():
    """A day card legitimately lists evening races ~11h early.

    String-only events are still rejected as "far future" placeholders; the
    exact epoch is what keeps a real evening card on the board.
    """
    from core_agent.core.adaptive_odds_monitor import _resolve_race_off_utc

    now = datetime(2026, 12, 15, 5, 50)
    assert _resolve_race_off_utc({"t": "16:30"}, now) is None
    assert _resolve_race_off_utc(
        {"t": "16:30", "bw_start_epoch": UK_EPOCH}, now
    ) == datetime(2026, 12, 15, 16, 30)


def test_millisecond_betway_epoch_is_normalised():
    from core_agent.core.adaptive_odds_monitor import _resolve_race_off_utc

    now = datetime(2026, 12, 15, 5, 50)
    assert _resolve_race_off_utc(
        {"t": "16:30", "bw_start_epoch": UK_EPOCH * 1000}, now
    ) == datetime(2026, 12, 15, 16, 30)


def test_finished_race_with_exact_epoch_still_closes():
    """The epoch must not resurrect a race that has genuinely run."""
    from core_agent.core.adaptive_odds_monitor import _close_overdue_races

    now = datetime(2026, 12, 15, 20, 0)
    event = {"en": "UK and Ireland: Wolverhampton", "raceNumber": 1,
             "t": "16:30", "bw_start_epoch": UK_EPOCH}
    assert "uk" not in _close_overdue_races({"uk": event}, now_utc=now)
