"""UK/IE result matching: bookmaker slugs and country-suffixed runners.

Dec-2026 regression (7 Dec, paper book). Fifteen UK paper singles sat PENDING
for a day while their results were already in ``atr_results_snapshot.json``:

1. **Track slugs.** The ledger stores the bookmaker's key (``ffos_las``); the
   results feed prints the display name ("Ffos Las"). ``_monitor_cached_results``
   compared raw lowercased strings, so ``"ffos_las" not in "ffos las"`` threw
   away all seven Ffos Las races. The fallbacks could not save it either:
   ``_raceform_url`` only reaches raceform.co.za (South African meetings), and
   ATR matches ``track_name.title()`` → "Ffos_Las".

2. **Country flags.** ATR names read "Selhurst (FR) (6)". Only the saddle
   number was stripped, so the tokenised name carried an extra "fr" and a
   single-word runner scored exactly 0.500 — under the 0.55 bar. In the live
   3-day blob that is 283 runners that no settle pass could ever match.

Both were silent: the ticket stayed PENDING, which is indistinguishable from
"race not run". These tests pin the matching, using the real 7 Dec rows.
"""

import json

import pytest

import core_agent.config.paths as paths
from core_agent.skills.result_tracker import (
    ResultTracker,
    _clean_runner_name,
    _norm_name,
    _race_runners_by_number,
    _track_display,
    _track_key,
)

DAY = "2026-12-07"

# Two real races from the feed, trimmed to the rows that matter.
FFOS_LAS_R1 = {
    "date": DAY,
    "course": "Ffos Las",
    "time": "12:25",
    "title": "1\n12:25 - Diplomat Hotel Llanelli Handicap Hurdle\n(Class 5)",
    "runners": [
        {"name": "Kaiser Ball", "position": "1st"},
        {"name": "The Flaggy Shore", "position": "2nd"},
        {"name": "That'll Be Oxo", "position": "3rd"},
        {"name": "Headofthevalley", "position": "4th"},
        {"name": "Mighty Rhythm", "position": "6th"},
        {"name": "Megatothemax", "position": "8th"},
    ],
}

WOLVERHAMPTON_R2 = {
    "date": DAY,
    "course": "Wolverhampton",
    "time": "17:30",
    "title": "2\n17:30 - AW Trials Day Fillies' Novice Stakes\n(Class 5)",
    "runners": [
        {"name": "Rajiba (3)", "position": "1st"},
        {"name": "Wedding (IRE) (4)", "position": "2nd"},
        {"name": "Hasita (IRE) (1)", "position": "3rd"},
        {"name": "Du Val (7)", "position": "4th"},
        {"name": "Selhurst (FR) (6)", "position": ""},
    ],
}


def _write_blob(tmp_path, races, timestamp="2026-12-07T18:00:30"):
    path = tmp_path / "atr_results_snapshot.json"
    path.write_text(json.dumps({"timestamp": timestamp, "results": races}))
    return path


@pytest.fixture
def tracker(tmp_path, monkeypatch):
    blob = _write_blob(tmp_path, [FFOS_LAS_R1, WOLVERHAMPTON_R2])
    monkeypatch.setattr(paths, "ATR_RESULTS_PATH", blob)
    return ResultTracker()


def test_track_key_folds_slug_display_and_country():
    assert _track_key("ffos_las") == _track_key("Ffos Las") == _track_key("Ffos-Las")
    assert _track_key("kenilworth") in _track_key("Kenilworth (RSA)")
    assert _track_key("") == ""


def test_track_display_drops_underscores():
    assert _track_display("ffos_las") == "ffos las"
    assert _track_display("Kenilworth") == "Kenilworth"


def test_slug_resolves_to_the_meeting_it_names(tracker):
    """The Dec-2026 bug: 'ffos_las' returned 0 races while 'Ffos Las' returned 7."""
    races = tracker._monitor_cached_results("ffos_las", DAY)
    assert len(races) == 1
    assert races[0]["course"] == "Ffos Las"

    runners = _race_runners_by_number(races, 1)
    assert runners, "R1 must be addressable by its number"
    positions = {r["name"]: r["position"] for r in runners}
    assert positions["Mighty Rhythm"] == "6th"
    assert positions["Megatothemax"] == "8th"


def test_display_name_and_country_suffix_still_match(tracker):
    assert len(tracker._monitor_cached_results("Ffos Las", DAY)) == 1
    assert len(tracker._monitor_cached_results("Ffos Las (GB)", DAY)) == 1


def test_other_day_and_other_track_stay_empty(tracker):
    """No cross-day and no cross-track leakage — evidence must be the same race."""
    assert tracker._monitor_cached_results("ffos_las", "2026-12-06") == []
    assert tracker._monitor_cached_results("kenilworth", DAY) == []


def test_country_flag_no_longer_blocks_a_single_word_runner():
    assert _clean_runner_name("Selhurst (FR) (6)") == "Selhurst"
    assert _clean_runner_name("Wedding (IRE) (4)") == "Wedding"
    assert _norm_name("Selhurst (FR) (6)") == "selhurst"
    assert _norm_name("Wedding (IRE) (4)") == "wedding"


def test_blank_placing_reads_as_unplaced_when_the_card_covers_top_four(tracker):
    """Selhurst ran (listed, no placing) on a card publishing 1st-4th => LOST."""
    races = tracker._monitor_cached_results("wolverhampton", DAY)
    assert len(races) == 1
    runners = _race_runners_by_number(races, 2) or []
    assert runners

    rt = tracker
    hit = next(
        (r for r in runners if rt._fuzzy_match(str(r.get("name", "")), "Selhurst") >= 0.55),
        None,
    )
    assert hit is not None, "the (FR) flag must not push the score under the 0.55 bar"
    assert hit["position"] == ""
    placed = {str(r.get("position", "")).strip() for r in runners}
    assert {"1st", "2nd", "3rd", "4th"} <= placed
