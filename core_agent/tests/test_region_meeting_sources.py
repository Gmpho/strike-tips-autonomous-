"""Meeting-list day proof + late-window off-time guard (Dec-2026).

The region scan now merges the live card's meetings (the TAB manifest only
names the meetings TAB publishes a sheet for — 2 of 8 USA meetings), so both
new paths must be provably safe:

* a snapshot from an earlier day may add nothing, and
* a race whose SAST off time has passed may not be analysed, or the 00:15 USA
  window would flag "value" on Gulfstream races already run.
"""

import json
import os
from datetime import datetime, timedelta

import pytest
from zoneinfo import ZoneInfo

from core_agent.core.strike_tips import _sast_off_already_passed

SAST = ZoneInfo("Africa/Johannesburg")


def _today() -> str:
    return datetime.now(SAST).date().isoformat()


def _strike(tmp_path):
    from core_agent.core.strike_tips import StrikeTips

    obj = StrikeTips.__new__(StrikeTips)
    obj.data_dir = str(tmp_path)
    return obj


def _write_snapshot(tmp_path, events, timestamp):
    with open(os.path.join(tmp_path, "market_snapshot_latest.json"), "w") as f:
        json.dump({"timestamp": timestamp, "events": events}, f)


def _event(course, race_day=None, finished=False):
    ev = {
        "course": course,
        "raceNumber": 1,
        "race_day": race_day,
        "isFinished": finished,
        "runners": [{"name": "A"}, {"name": "B"}],
    }
    return ev


# ── off-time guard ────────────────────────────────────────────────────────
def test_future_off_time_is_kept():
    future = (datetime.now(SAST) + timedelta(hours=3)).strftime("%H:%M")
    assert _sast_off_already_passed(future) is False


def test_past_off_time_is_dropped():
    past = (datetime.now(SAST) - timedelta(hours=3)).strftime("%H:%M")
    assert _sast_off_already_passed(past) is True


def test_just_off_race_keeps_its_grace_window():
    """A race off two minutes ago may still be analysed (card settles late)."""
    just = (datetime.now(SAST) - timedelta(minutes=2)).strftime("%H:%M")
    assert _sast_off_already_passed(just) is False


@pytest.mark.parametrize("value", ["", "TBD", "junk", "99:99", None])
def test_unprovable_time_fails_open(value):
    assert _sast_off_already_passed(value) is False


# ── meeting list ──────────────────────────────────────────────────────────
def test_today_card_adds_meetings_the_manifest_does_not_name(tmp_path):
    _write_snapshot(
        tmp_path,
        {"t1": _event("Turfway", race_day=_today())},
        f"{_today()}T09:00:00",
    )
    out = _strike(tmp_path)._meetings_including_snapshot(
        [{"meeting": "gulfstream_park", "region": "USA"}], ["USA"]
    )
    assert [m["meeting"] for m in out] == ["gulfstream_park", "Turfway"]


def test_manifest_slug_and_live_venue_are_one_meeting(tmp_path):
    """``gulfstream_park`` (manifest) and ``Gulfstream`` (card) are the same."""
    _write_snapshot(
        tmp_path,
        {"t1": _event("Gulfstream", race_day=_today())},
        f"{_today()}T09:00:00",
    )
    out = _strike(tmp_path)._meetings_including_snapshot(
        [{"meeting": "gulfstream_park", "region": "USA"}], ["USA"]
    )
    assert len(out) == 1


def test_stale_snapshot_adds_nothing(tmp_path):
    """The host's real snapshot is yesterday's — it must never seed a scan."""
    yesterday = (datetime.now(SAST) - timedelta(days=1)).date().isoformat()
    _write_snapshot(
        tmp_path,
        {"t1": _event("Turfway")},  # no per-event day proof
        f"{yesterday}T20:00:00",
    )
    out = _strike(tmp_path)._meetings_including_snapshot([], ["USA"])
    assert out == []


def test_event_day_wins_over_an_old_write_stamp(tmp_path):
    """A card written before midnight still carries tomorrow's races."""
    yesterday = (datetime.now(SAST) - timedelta(days=1)).date().isoformat()
    _write_snapshot(
        tmp_path,
        {"t1": _event("Turfway", race_day=_today())},
        f"{yesterday}T23:50:00",
    )
    out = _strike(tmp_path)._meetings_including_snapshot([], ["USA"])
    assert [m["meeting"] for m in out] == ["Turfway"]


def test_other_region_meetings_are_not_added(tmp_path):
    _write_snapshot(
        tmp_path,
        {"t1": _event("Gulfstream", race_day=_today())},
        f"{_today()}T09:00:00",
    )
    out = _strike(tmp_path)._meetings_including_snapshot([], ["UK", "IRE"])
    assert out == []


def test_finished_meeting_is_not_added(tmp_path):
    _write_snapshot(
        tmp_path,
        {"t1": _event("Turfway", race_day=_today(), finished=True)},
        f"{_today()}T09:00:00",
    )
    out = _strike(tmp_path)._meetings_including_snapshot([], ["USA"])
    assert out == []


def test_missing_snapshot_keeps_the_manifest_list(tmp_path):
    seeded = [{"meeting": "gulfstream_park", "region": "USA"}]
    out = _strike(tmp_path)._meetings_including_snapshot(seeded, ["USA"])
    assert out == seeded
