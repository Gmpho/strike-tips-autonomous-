"""Card hygiene: no earlier-day races, no duplicate rows (2026-11-23).

The local card swung 349 ↔ 31 ↔ 272 and showed Saturday's Scottsville races on a
Monday with no SA meeting. Two causes:

* ``t`` is a wall clock with no date, so a carried-forward race re-anchors to
  today at the same HH:MM and never expires.
* the monitor wrote its state straight to disk after the id-based carry-forward
  and registry merges, so rows the dedupe had just dropped came straight back.

These tests pin the daily-card gate, the absolute lifetime stamp, and the
sanitise-after-merge composition.
"""

import json
import time
from datetime import datetime, timedelta, timezone

from core_agent.core import adaptive_odds_monitor as mon
from core_agent.core.snapshot_writer import sanitize_snapshot
from core_agent.skills.parsers import betway_api as bw


def _future_t(minutes=90, base=None):
    """Future off-time in the card's clock.

    ``t`` is UTC wall-clock with no date, so a "90 minutes from now" built
    from the SAST host clock is read as UTC and, after ~20:00 UTC, correctly
    deferred to tomorrow's card. Tests that go through the card gate pass the
    pinned ``card_clock``.
    """
    if base is None:
        base = datetime.now(timezone.utc).replace(tzinfo=None)
    return (base + timedelta(minutes=minutes)).strftime("%H:%M")


def test_daily_ids_empty_when_cache_is_stale(tmp_path, monkeypatch):
    path = tmp_path / "daily.json"
    monkeypatch.setattr(bw, "_DAILY_CACHE_PATH", str(path))
    bw._save_daily_cache({"regions": [{"name": "USA", "sportEvents": [{"eventId": 7}]}]})
    assert bw.daily_event_ids() == {7}
    # Backdate the stored stamp beyond the parser's own trust window.
    old = time.time() - (bw._DAILY_CACHE_MAX_AGE_SECS + 600)
    path.write_text(json.dumps({"ts": old, "payload": {"regions": [{"sportEvents": [{"eventId": 7}]}]}}))
    assert bw.daily_event_ids() == set(), "a stale list must never empty the card"


def test_yesterdays_daily_list_never_prunes_todays_card(tmp_path, monkeypatch):
    path = tmp_path / "daily.json"
    monkeypatch.setattr(bw, "_DAILY_CACHE_PATH", str(path))
    now = datetime.now(timezone.utc)
    yesterday = now - timedelta(days=1)
    path.write_text(json.dumps({
        "ts": yesterday.timestamp(),
        "payload": {"regions": [{"sportEvents": [{"eventId": 7}]}]},
    }))
    assert bw.daily_event_ids(max_age_seconds=48 * 3600) == set()


def test_daily_ids_missing_cache_is_empty(tmp_path, monkeypatch):
    monkeypatch.setattr(bw, "_DAILY_CACHE_PATH", str(tmp_path / "nope.json"))
    assert bw.daily_event_ids() == set()


def test_races_absent_from_todays_card_are_dropped(monkeypatch, card_clock):
    monkeypatch.setattr(bw, "daily_event_ids", lambda *a, **k: {101, 102})
    state = {
        "events": {
            "101": {"en": "UK and Ireland: Huntingdon", "t": _future_t(base=card_clock)},
            "102": {"en": "USA: Zia Park", "t": _future_t(base=card_clock)},
            # Saturday's Scottsville card — same wall clock, different day.
            "999": {"en": "South Africa: Scottsville", "raceNumber": 2,
                    "t": _future_t(base=card_clock)},
        }
    }
    out = mon._drop_stale_card_entries(state)
    assert set(out["events"]) == {"101", "102"}
    assert out["count"] == 2


def test_betfair_spine_rows_survive_the_daily_gate(monkeypatch):
    monkeypatch.setattr(bw, "daily_event_ids", lambda *a, **k: {101})
    state = {
        "events": {
            "101": {"en": "USA: Zia Park", "t": _future_t()},
            "bf:1.265866347": {"en": "GB: Lingfield", "t": _future_t(), "source": "betfair"},
        }
    }
    out = mon._drop_stale_card_entries(state)
    assert "bf:1.265866347" in out["events"]


def test_carried_forward_betfair_row_from_tomorrow_is_dropped(monkeypatch):
    monkeypatch.setattr(bw, "daily_event_ids", lambda *a, **k: {101})
    from datetime import timedelta

    # "+12h" is not "tomorrow": at 01:40 SAST it lands on the *same* SAST date,
    # where keeping the row is correct behaviour, so this test went red for a
    # couple of hours a day. Anchor to the next SAST midnight instead, so the
    # row is unambiguously on a different card day whatever the hour.
    sast_midnight = (datetime.now(timezone.utc) + timedelta(hours=2)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    tomorrow_off = sast_midnight + timedelta(days=1, hours=6) - timedelta(hours=2)
    state = {
        "events": {
            "bf:1.265911185": {
                "en": "USA: Zia Park",
                "raceNumber": 8,
                "t": tomorrow_off.strftime("%H:%M"),
                "source": "betfair",
                "expires_at": tomorrow_off.timestamp() + 120,
            }
        }
    }
    out = mon._drop_stale_card_entries(state)
    assert out["events"] == {}


def test_unavailable_daily_list_never_empties_the_card(monkeypatch, card_clock):
    monkeypatch.setattr(bw, "daily_event_ids", lambda *a, **k: set())
    # No card at all — not even a stale one — is no evidence against any race.
    monkeypatch.setattr(bw, "daily_event_days_any_age", lambda *a, **k: {})
    state = {"events": {"101": {"en": "USA: Zia Park", "t": _future_t(base=card_clock)}}}
    out = mon._drop_stale_card_entries(state)
    assert set(out["events"]) == {"101"}


def test_stale_card_evidence_prunes_yesterdays_ghosts(monkeypatch):
    """7 Dec 2026, Monday dark day: the only card on the volume was Sunday's.

    ``daily_event_days`` rejects it (age > trust window, previous UTC day), so
    the gate opened and two Turffontein rows whose UTC clock face had not passed
    yet stayed on the board. The stale card still proves those ids are Sunday's.
    """
    today_sast = (datetime.now(timezone.utc) + timedelta(hours=2)).date()
    yesterday = today_sast - timedelta(days=1)
    monkeypatch.setattr(bw, "daily_event_days", lambda *a, **k: {})
    monkeypatch.setattr(bw, "daily_event_ids", lambda *a, **k: set())
    monkeypatch.setattr(
        bw, "daily_event_days_any_age", lambda *a, **k: {17572305: yesterday}
    )
    state = {
        "events": {
            "17572305": {
                "en": "South Africa: Turffontein",
                "raceNumber": 3,
                "t": _future_t(),
            },
            # Not on the stale card: may be SportyBet/spine/daily-scan, keep it.
            "777": {"en": "USA: Zia Park", "raceNumber": 2, "t": _future_t()},
        }
    }
    out = mon._drop_stale_card_entries(state)
    assert set(out["events"]) == {"777"}
    assert out["count"] == 1


def test_stale_card_evidence_never_touches_betfair_rows(monkeypatch):
    today_sast = (datetime.now(timezone.utc) + timedelta(hours=2)).date()
    yesterday = today_sast - timedelta(days=1)
    monkeypatch.setattr(bw, "daily_event_days", lambda *a, **k: {})
    monkeypatch.setattr(bw, "daily_event_ids", lambda *a, **k: set())
    monkeypatch.setattr(
        bw, "daily_event_days_any_age", lambda *a, **k: {501: yesterday}
    )
    state = {
        "events": {
            "bf:1.234": {
                "course": "Lingfield",
                "t": _future_t(),
                "expires_at": time.time() + 3600,
            }
        }
    }
    out = mon._drop_stale_card_entries(state)
    assert set(out["events"]) == {"bf:1.234"}


def test_race_day_is_stamped_from_the_card_day_not_the_wall_clock(monkeypatch):
    today_sast = (datetime.now(timezone.utc) + timedelta(hours=2)).date()
    monkeypatch.setattr(bw, "daily_event_days", lambda *a, **k: {101: today_sast})
    monkeypatch.setattr(bw, "daily_event_ids", lambda *a, **k: {101})
    state = {"events": {"101": {"en": "UK: Lingfield", "raceNumber": 1, "t": _future_t()}}}
    out = mon._drop_stale_card_entries(state)
    assert out["events"]["101"]["race_day"] == today_sast.isoformat()
    # Idempotent: a later cycle must not rewrite the day from a re-anchored clock.
    out = mon._drop_stale_card_entries(out)
    assert out["events"]["101"]["race_day"] == today_sast.isoformat()


def _sast_noon_ms(days=0):
    today_sast = (datetime.now(timezone.utc) + timedelta(hours=2)).date()
    day = today_sast + timedelta(days=days)
    noon = datetime(
        day.year, day.month, day.day, 12, 0, tzinfo=timezone(timedelta(hours=2))
    )
    return int(noon.timestamp() * 1000)


def test_daily_ids_exclude_previous_day_events_in_a_fresh_cache(tmp_path, monkeypatch):
    """A card stamped "today" can still be yesterday's races.

    5 Dec 2026: the cache was refreshed at 05:02 SAST with the whole 4 Dec
    Fairview/Greyville card (all isFinished), so ``daily_event_ids`` admitted
    every ghost. Each event's own start epoch must decide.
    """
    path = tmp_path / "daily.json"
    monkeypatch.setattr(bw, "_DAILY_CACHE_PATH", str(path))
    bw._save_daily_cache({
        "regions": [{
            "name": "South Africa",
            "sportEvents": [
                {"eventId": 11, "expectedStartEpoch": _sast_noon_ms(-1)},
                {"eventId": 12, "expectedStartEpoch": _sast_noon_ms(0)},
            ],
        }]
    })
    assert bw.daily_event_ids() == {12}
    days = bw.daily_event_days()
    assert set(days) == {11, 12}
    assert days[12] == (datetime.now(timezone.utc) + timedelta(hours=2)).date()
    assert days[11] != days[12]


def test_yesterdays_ids_in_state_are_not_trusted(monkeypatch):
    """The id list handed in by the fetch is not proof of today's card."""
    today_sast = (datetime.now(timezone.utc) + timedelta(hours=2)).date()
    yesterday = today_sast - timedelta(days=1)
    monkeypatch.setattr(bw, "daily_event_days", lambda *a, **k: {501: yesterday})
    monkeypatch.setattr(bw, "daily_event_ids", lambda *a, **k: {501})
    state = {
        "daily_ids": [501],
        "events": {
            "501": {
                "en": "South Africa: Fairview",
                "raceNumber": 1,
                "t": _future_t(),
            }
        },
    }
    out = mon._drop_stale_card_entries(state)
    assert out["events"] == {}, (
        "an id carried on yesterday's card must not admit a race"
    )


def test_card_with_no_race_today_prunes_only_rows_it_proves_stale(monkeypatch):
    """A card holding only earlier-day races condemns its own ids — nothing else.

    It used to close *every* Betway row. That emptied the board on 12 Dec 2026:
    the monitor fell back to the Worker KV card, re-stamped yesterday's list as
    today's, and the id gate deleted today's races the stale card had never
    listed. Provenance still holds — the ids this card *does* name on an
    earlier day are dropped.
    """
    today_sast = (datetime.now(timezone.utc) + timedelta(hours=2)).date()
    yesterday = today_sast - timedelta(days=1)
    monkeypatch.setattr(
        bw, "daily_event_days", lambda *a, **k: {501: yesterday, 502: yesterday}
    )
    monkeypatch.setattr(bw, "daily_event_ids", lambda *a, **k: set())
    monkeypatch.setattr(
        bw, "daily_event_days_any_age", lambda *a, **k: {501: yesterday, 502: yesterday}
    )
    state = {
        "events": {
            "501": {"en": "South Africa: Fairview", "raceNumber": 1, "t": _future_t()},
            "502": {"en": "South Africa: Greyville", "raceNumber": 1, "t": _future_t()},
            # A row the stale card never listed — today's Worker-KV race.
            "503": {"en": "South Africa: Turffontein", "raceNumber": 1, "t": _future_t()},
        }
    }
    out = mon._drop_stale_card_entries(state)
    assert set(out["events"]) == {"503"}
    assert out["count"] == 1


def test_restored_stale_daily_card_cannot_empty_the_board(monkeypatch):
    """12 Dec 2026 regression: an old card must never delete unknown rows."""
    today_sast = (datetime.now(timezone.utc) + timedelta(hours=2)).date()
    yesterday = today_sast - timedelta(days=1)
    monkeypatch.setattr(bw, "daily_event_days", lambda *a, **k: {900: yesterday})
    monkeypatch.setattr(bw, "daily_event_ids", lambda *a, **k: set())
    monkeypatch.setattr(bw, "daily_event_days_any_age", lambda *a, **k: {900: yesterday})
    state = {
        "daily_ids": [900],
        "events": {
            "900": {"en": "USA: Gulfstream", "raceNumber": 8, "t": _future_t()},
            "17597307": {
                "en": "South Africa: Turffontein",
                "raceNumber": 1,
                "t": _future_t(),
            },
        },
    }
    out = mon._drop_stale_card_entries(state)
    assert "900" not in out["events"], "yesterday's id is proven stale"
    assert "17597307" in out["events"], "today's race must survive the gate"


def test_details_from_daily_skip_previous_day_races():
    """Unfinished rows (an abandoned meeting) must not be re-added from GetDaily."""
    payload = {
        "regions": [{
            "name": "South Africa",
            "sportEvents": [
                {
                    "eventId": 7,
                    "isFinished": False,
                    "expectedStartEpoch": _sast_noon_ms(-1),
                    "raceEventDetails": {"racers": [{"name": "Ghost"}]},
                },
                {
                    "eventId": 8,
                    "isFinished": False,
                    "expectedStartEpoch": _sast_noon_ms(0),
                    "raceEventDetails": {"racers": [{"name": "Live"}]},
                },
            ],
        }]
    }
    out = bw._details_from_daily(payload, set(), ["South Africa"])
    assert [d["eventId"] for d in out] == [8]


def test_lifetime_stamp_expires_a_race_whose_clock_looks_upcoming():
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    ancient = (now - timedelta(hours=48)).replace(tzinfo=timezone.utc).timestamp()
    events = {
        "old": {
            "en": "South Africa: Scottsville",
            "raceNumber": 2,
            "t": _future_t(120),  # looks like a race later today
            "card_since": ancient,
        }
    }
    out = mon._close_overdue_races(events)
    assert out == {}, "a 48h-old race must not survive on a re-anchored wall clock"


def test_lifetime_stamp_is_set_once_and_preserved():
    events = {"r": {"en": "USA: Zia Park", "raceNumber": 1, "t": _future_t()}}
    first = mon._close_overdue_races(events)
    stamp = first["r"]["card_since"]
    assert stamp > 0
    second = mon._close_overdue_races(first)
    assert second["r"]["card_since"] == stamp, "the stamp must never be refreshed"


def test_recent_race_is_kept():
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    recent = (now - timedelta(hours=2)).replace(tzinfo=timezone.utc).timestamp()
    events = {
        "r": {
            "en": "USA: Zia Park",
            "raceNumber": 1,
            "t": _future_t(),
            "card_since": recent,
        }
    }
    assert "r" in mon._close_overdue_races(events)


def test_sanitising_after_a_merge_removes_reintroduced_duplicates():
    """The monitor's final gate: carry-forward re-adds rows, sanitize removes them."""
    live = {
        "999": {
            "course": "Huntingdon",
            "raceNumber": 1,
            "t": _future_t(),
            "runners": [{"name": "A", "odds": 3.5}],
            "expires_at": time.time() + 3600,
        }
    }
    # A carry-forward merge brings back the same race under an older id.
    merged = dict(live)
    merged["111"] = {
        "course": "Huntingdon",
        "raceNumber": 1,
        "t": _future_t(),
        "runners": [{"name": "A", "odds": "SP"}],
        "expires_at": time.time() + 3600,
    }
    out = sanitize_snapshot({"events": merged}, source="monitor")
    assert out["count"] == 1
    assert "999" in out["events"], "the priced row wins its slot"
