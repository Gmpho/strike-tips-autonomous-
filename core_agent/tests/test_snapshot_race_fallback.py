"""Race discovery from the monitor's published card.

Dec-2026: `scrape_and_analyze_track` sourced races only from Betway's live API,
then TAB. When Betway 403'd and TAB had no card for an international meeting,
the scan reported "analysis unavailable" even though a complete card sat in
`market_snapshot_latest.json` — the same card the HUD renders. The fallback
must recover it, and must never analyse a card that is not today's.
"""

import json
from datetime import datetime, timedelta, timezone

from core_agent.core.strike_tips import _races_from_market_snapshot


def _today() -> str:
    return datetime.now(timezone(timedelta(hours=2))).date().isoformat()


def _event(course="Greyville", race=1, off="14:20", runners=6, **extra):
    return {
        "course": course,
        "raceNumber": race,
        "bf_off_time": off,
        "distance_m": 1600,
        "runners": [
            {
                "outcomeName": f"Horse {i}",
                "odds": 2.0 + i,
                "jockeyName": f"Jockey {i}",
                "draw": i,
                "form": "1234",
            }
            for i in range(1, runners + 1)
        ],
        **extra,
    }


def _write(tmp_path, events, timestamp=None):
    snap = {
        "timestamp": timestamp or f"{_today()}T10:00:00",
        "events": {f"e{i}": ev for i, ev in enumerate(events)},
    }
    (tmp_path / "market_snapshot_latest.json").write_text(json.dumps(snap))


def test_recovers_todays_card_without_betway_or_tab(tmp_path):
    _write(tmp_path, [_event(race=2, off="14:55"), _event(race=1, off="14:20")])
    races = _races_from_market_snapshot(str(tmp_path), "Greyville", _today())
    assert [r.race_number for r in races] == [1, 2]  # sorted by off time
    assert races[0].race_time == "14:20"
    assert races[0].distance == 1600
    assert len(races[0].runners) == 6
    assert races[0].runners[0].horse_name == "Horse 1"
    assert races[0].runners[0].jockey == "Jockey 1"
    assert races[0].jurisdiction == "SA"


def test_track_match_ignores_source_prefix_and_case(tmp_path):
    _write(tmp_path, [_event(course="GB: Catterick")])
    races = _races_from_market_snapshot(str(tmp_path), "catterick", _today())
    assert len(races) == 1
    assert races[0].jurisdiction == "UK"


def test_never_analyses_a_card_from_another_day(tmp_path):
    # No bf_event_date, and the write stamp says yesterday -> no proof it is
    # today's racing, so nothing is recovered.
    yesterday = (
        datetime.now(timezone(timedelta(hours=2))) - timedelta(days=1)
    ).date().isoformat()
    _write(tmp_path, [_event()], timestamp=f"{yesterday}T10:00:00")
    assert _races_from_market_snapshot(str(tmp_path), "Greyville", _today()) == []


def test_event_stamped_for_another_day_is_skipped(tmp_path):
    _write(tmp_path, [_event(bf_event_date="2026-01-01")])
    assert _races_from_market_snapshot(str(tmp_path), "Greyville", _today()) == []


def test_finished_races_and_thin_fields_are_skipped(tmp_path):
    _write(
        tmp_path,
        [
            _event(race=1, isFinished=True),
            _event(race=2, runners=1),
            _event(race=3),
        ],
    )
    races = _races_from_market_snapshot(str(tmp_path), "Greyville", _today())
    assert [r.race_number for r in races] == [3]


def test_unpriced_runners_keep_the_field_intact_but_stay_unpriced(tmp_path):
    """An absent price is not a price (Dec-2026).

    This used to rewrite every unpriced runner to 5.0, which turned "no
    market" into "every horse is a 20% chance" and produced a card full of
    identical 5.0 value bets. The field must survive; the price must not be
    invented.
    """
    ev = _event(runners=3)
    for r in ev["runners"]:
        r["odds"] = None
    _write(tmp_path, [ev])
    races = _races_from_market_snapshot(str(tmp_path), "Greyville", _today())
    assert len(races[0].runners) == 3
    assert all(r.odds_decimal == 0.0 for r in races[0].runners)
    assert all(r.price_source is None for r in races[0].runners)


def test_market_snapshot_keeps_the_price_it_was_given(tmp_path):
    _write(tmp_path, [_event(runners=2)])
    races = _races_from_market_snapshot(str(tmp_path), "Greyville", _today())
    assert [r.odds_decimal for r in races[0].runners] == [3.0, 4.0]


def test_missing_or_unreadable_snapshot_is_empty(tmp_path):
    assert _races_from_market_snapshot(str(tmp_path), "Greyville", _today()) == []
    (tmp_path / "market_snapshot_latest.json").write_text("{not json")
    assert _races_from_market_snapshot(str(tmp_path), "Greyville", _today()) == []
