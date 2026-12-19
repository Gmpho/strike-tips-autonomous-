"""Offtrackbetting.com results parser — the fallback when ATR is quiet.

Nov-2026: ZERO Hong Kong races had ever been captured by ATR, so every HK
league pick hung until it expired, and four UK/IRE races never appeared at
all. Offtrackbetting serves the same cards from a plain JSON endpoint; these
tests pin the mapping (positions, unplaced runners, scratches, prices) and
the TTL/backoff behaviour so a failing endpoint is not hammered.
"""
import json
import os

import pytest

from core_agent.skills.parsers import offtrackbetting as otb


def _payload():
    """One finished race plus the runners who did not place."""
    return {
        "events": [
            {
                "eventNo": {"$numberDouble": "1"},
                "postTime": "2026-11-11 12:15:00",
                "distance": "1200",
                "conditions": "Handicap",
                "runners": [{"programNumber": "5"}],
                "results": {
                    "finisher": [
                        {"runnerName": "Lovely Miles", "finishPosition": {"$numberDouble": "1"},
                         "winAmount": "21.80", "placeAmount": "6.60", "programNumber": "5"},
                        {"runnerName": "Fortune Kingo", "finishPosition": {"$numberDouble": "2"},
                         "placeAmount": "3.40", "programNumber": "6"},
                        {"runnerName": "Only U", "finishPosition": {"$numberDouble": "3"},
                         "placeAmount": "5.40", "programNumber": "11"},
                        {"runnerName": "Cyber Hero", "finishPosition": {"$numberDouble": "4"},
                         "placeAmount": "8.10", "programNumber": "9"},
                    ],
                    "alsoRan": ["Circuit Century", "Amo Ergo Sum"],
                    "scratches": ["Among The Willows"],
                    "dividends": {"POOL": {"JP": "1000"}},
                },
            },
            {
                # A race that has not run yet: no results at all.
                "eventNo": {"$numberDouble": "2"},
                "postTime": "2026-11-11 12:50:00",
                "runners": [{"programNumber": "1"}],
                "results": {},
            },
        ]
    }


def test_num_reads_mongo_extended_json():
    assert otb._num({"$numberDouble": "1"}) == 1.0
    assert otb._num({"$numberInt": "7"}) == 7.0
    assert otb._num("21.80") == 21.8
    assert otb._num(None) is None
    assert otb._num({"other": 1}) is None


def test_parse_meeting_maps_finishers_placers_and_scratches():
    races = otb._parse_meeting(_payload(), "2026-11-11")
    # The race that has not run is never a result.
    assert len(races) == 1
    race = races[0]
    assert race["race_number"] == "1"
    assert race["off_time"] == "12:15"
    names = {r["name"]: r for r in race["runners"]}

    assert names["Lovely Miles"]["position"] == 1
    assert names["Lovely Miles"]["odds_decimal"] == 21.8
    assert names["Fortune Kingo"]["position"] == 2
    assert names["Cyber Hero"]["position"] == 4

    # Ran but did not place: on the card, no position, not a non-runner.
    assert names["Circuit Century"]["position"] is None
    assert names["Circuit Century"]["non_runner"] is False

    # Scratched: never ran, so the pick is refunded rather than lost.
    assert names["Among The Willows"]["non_runner"] is True


def test_parse_meeting_returns_nothing_without_a_finished_race():
    assert otb._parse_meeting({"events": [{"eventNo": 1, "results": {}}]}, "2026-11-11") == []
    assert otb._parse_meeting({}, "2026-11-11") == []
    assert otb._parse_meeting({"events": "nonsense"}, "2026-11-11") == []


def test_course_id_matches_by_base_name(monkeypatch):
    courses = [
        {"id": 451, "name": "Happy Valley (Hong Kong)", "base": "happy valley", "country": "hong kong"},
        {"id": 446, "name": "Fairview (SAF)", "base": "fairview", "country": "saf"},
        {"id": 300, "name": "Aintree (UK)", "base": "aintree", "country": "uk"},
    ]
    monkeypatch.setattr(otb, "course_index", lambda refresh=False: courses)
    assert otb.course_id_for("Happy Valley") == 451
    assert otb.course_id_for("fairview") == 446
    assert otb.course_id_for("Aintree") == 300
    assert otb.course_id_for("Nowhere Racecourse") is None
    assert otb.course_id_for("") is None


def test_fetch_meeting_caches_a_finished_card(tmp_path, monkeypatch):
    """A finished card is immutable: the second call must not re-fetch."""
    monkeypatch.setattr(otb, "_data_dir", lambda: str(tmp_path))
    calls = []

    def fake_fetch(url):
        calls.append(url)
        return _payload()

    monkeypatch.setattr(otb, "_fetch_json", fake_fetch)
    first = otb.fetch_meeting(451, "2026-11-10")
    second = otb.fetch_meeting(451, "2026-11-10")
    assert len(first) == 1 and len(second) == 1
    assert len(calls) == 1  # served from the cache


def test_fetch_meeting_remembers_a_failure(tmp_path, monkeypatch):
    """A failing endpoint must not be retried every cycle."""
    monkeypatch.setattr(otb, "_data_dir", lambda: str(tmp_path))
    calls = []

    def fake_fetch(url):
        calls.append(url)
        return None

    monkeypatch.setattr(otb, "_fetch_json", fake_fetch)
    assert otb.fetch_meeting(451, "2026-11-10") == []
    after_first = len(calls)
    assert after_first >= 1
    assert otb.fetch_meeting(451, "2026-11-10") == []
    assert len(calls) == after_first  # the retry window swallowed the second attempt


def test_fetch_meeting_rejects_a_bad_date(tmp_path, monkeypatch):
    monkeypatch.setattr(otb, "_data_dir", lambda: str(tmp_path))
    monkeypatch.setattr(otb, "_fetch_json", lambda url: (_ for _ in ()).throw(AssertionError("no fetch")))
    assert otb.fetch_meeting(451, "not-a-date") == []
    assert otb.fetch_meeting(0, "2026-11-10") == []


# ── live schema drift (Dec-2026): embedded catalogue + snake_case payload ───

_EMBEDDED_INDEX_HTML = """
<html><body>
  <a href="/results/1/aqueduct.html">Aqueduct</a>
  <script>
  window.__COURSES__ = [
    {"e":"Thoroughbred","m":"357","n":"Wolverhampton UK","s":"wolverhampton-uk","tc":"WVD"},
    {"e":"Thoroughbred","m":"1051","n":"Wolverhampton UK","s":"wolverhampton-uk","tc":"WLV"},
    {"e":"Thoroughbred","m":"327","n":"Kempton Park UK","s":"kempton-park-uk","tc":"KTD"},
    {"e":"Thoroughbred","m":"752","n":"Ascot (AUS)","s":"ascot-%28aus%29","tc":"A04"},
    {"e":"Thoroughbred","m":"301","n":"Ascot UK","s":"ascot-uk","tc":"AOD"},
    {"e":"Thoroughbred","m":"451","n":"Happy Valley (Hong Kong)","s":"happy-valley-%28hong-kong%29","tc":"HKH"},
    {"e":"Harness","m":"411","n":"Aby (SWE)","s":"aby-%28swe%29","tc":"ABY"}
  ];
  </script>
</body></html>
"""


def _snake_payload():
    """Live OTB archive shape: snake_case keys, not the legacy camelCase."""
    return {
        "program_code": "WLV",
        "program_name": "Wolverhampton UK",
        "events": [
            {
                "event_no": "2",
                "post_time": "2026-12-14 16:40:00",
                "distance": "1200",
                "results": {
                    "finisher": [
                        {"runner_name": "WINNER HORSE", "finish_position": "1",
                         "win_amount": "4.00", "program_number": "5"},
                        {"runner_name": "MACAU", "finish_position": "2",
                         "program_number": "2"},
                        {"runner_name": "STAR RUN", "finish_position": "3",
                         "program_number": "7"},
                        {"runner_name": "FOURTH HORSE", "finish_position": "4",
                         "program_number": "9"},
                    ],
                    "also_ran": ["UNPLACED HORSE"],
                    "scratches": ["SCRATCHED HORSE"],
                },
            },
            {
                # Not run yet: never a result.
                "event_no": "3",
                "post_time": "2026-12-14 17:10:00",
                "results": {},
            },
        ],
    }


def test_embedded_catalogue_parses_uk_and_keeps_duplicate_ids(monkeypatch):
    courses = otb._parse_embedded_courses(_EMBEDDED_INDEX_HTML)
    assert len(courses) == 6  # harness entry excluded
    assert all(c["name"] != "Aby" for c in courses)
    wolverhampton = [c for c in courses if c["base"] == "wolverhampton"]
    assert sorted(c["id"] for c in wolverhampton) == [357, 1051]
    kempton = [c for c in courses if c["base"] == "kempton park"]
    assert kempton == [{
        "id": 327, "name": "Kempton Park", "base": "kempton park", "country": "uk",
    }]

    monkeypatch.setattr(otb, "course_index", lambda refresh=False: courses)
    assert otb.course_id_for("Wolverhampton", "UK_IE") == 1051
    assert otb.course_id_for("Kempton", "UK_IE") == 327
    assert otb.course_id_for("Ascot", "UK_IE") == 301
    assert otb.course_id_for("Ascot", "AUS") == 752
    assert otb.course_id_for("Happy Valley", "HK") == 451


def test_parse_meeting_reads_live_snake_case_payload():
    races = otb._parse_meeting(_snake_payload(), "2026-12-14")
    assert len(races) == 1
    race = races[0]
    assert race["race_number"] == "2"
    assert race["off_time"] == "16:40"
    assert race["off_time_utc"] == "16:40"
    names = {r["name"]: r for r in race["runners"]}
    assert names["WINNER HORSE"]["position"] == 1
    assert names["WINNER HORSE"]["odds_decimal"] == 4.0
    assert names["MACAU"]["position"] == 2
    assert names["STAR RUN"]["position"] == 3
    assert names["FOURTH HORSE"]["position"] == 4
    assert names["UNPLACED HORSE"]["position"] is None
    assert names["UNPLACED HORSE"]["non_runner"] is False
    assert names["SCRATCHED HORSE"]["non_runner"] is True


def test_get_results_for_track_falls_back_to_an_older_duplicate_id(monkeypatch):
    monkeypatch.setattr(otb, "course_index", lambda refresh=False: [
        {"id": 1051, "name": "Wolverhampton", "base": "wolverhampton", "country": "uk"},
        {"id": 357, "name": "Wolverhampton", "base": "wolverhampton", "country": "uk"},
    ])
    calls = []

    def fake_fetch(meetno, day):
        calls.append(meetno)
        if meetno == 1051:
            return []
        return [{
            "date": day, "course": "", "race_number": "2",
            "off_time": "16:40", "off_time_utc": "16:40",
            "runners": [{"name": "MACAU", "position": 2,
                         "odds_decimal": None, "non_runner": False}],
            "source": "otb",
        }]

    monkeypatch.setattr(otb, "fetch_meeting", fake_fetch)
    races = otb.get_results_for_track("Wolverhampton", "2026-12-14", "UK_IE")
    assert calls == [1051, 357]
    assert len(races) == 1
    assert races[0]["course"] == "Wolverhampton"
