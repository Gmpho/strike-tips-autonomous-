"""Dead-heat placings: a joint winner also holds the rank it absorbed.

Live evidence (2026-11-29, Kenilworth R2): two horses dead-heated for 1st and
the tote published BOTH orders — Exacta 1/8 R9.50 and 8/1 R13.60, Trifecta
1/8/9 and 8/1/9. The scorer read the raw strings ("1st", "1st", "3rd"), found
no "2nd" anywhere, and treated that as "placing not published yet", so every
single-race exotic on a dead-heat race hung PENDING forever (2 tickets, ~370
sweep cycles each, 742 diagnostic events).

The fix is rank coverage, not label matching: k runners sharing a placing
occupy ranks r..r+k-1 and each of them holds all of them, because the tote
pays every permutation of the group. A rank that no runner holds is still
"not published" and must stay PENDING — never a fabricated LOST.
"""
import asyncio
import json
import sys
from datetime import date, datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from core_agent.skills.result_tracker import (
    ResultTracker,
    _covered_ranks,
    _dead_heat_ranks,
    _placings_cover,
    _placing_rank,
)

_SAST = timezone(timedelta(hours=2))

# Kenilworth R2 as the archive published it: a genuine dead heat for 1st.
DEAD_HEAT_RUNNERS = [
    {"name": "Cairn William", "position": "1st"},
    {"name": "Fractal", "position": "1st"},
    {"name": "Life Story", "position": "3rd"},
    {"name": "Green Sensation", "position": "4th"},
    {"name": "Scotland Yard", "position": "5th"},
    {"name": "Mighty Maximus", "position": "6th"},
    {"name": "Eyecatcher", "position": "7th"},
    {"name": "Confirmed", "position": "8th"},
    {"name": "March Madness", "position": "9th"},
    {"name": "Lantern Jack", "position": "10th"},
    {"name": "Musical Sword", "position": "11th"},
]


def _bet(**kw):
    b = MagicMock()
    b.bet_id = kw.get("bet_id", "20261129_EXA_R2")
    b.track = kw.get("track", "kenilworth")
    b.race_number = kw.get("race_number", 2)
    b.horse = kw.get("horse", "EXACTA:2")
    b.confidence = "EXOTIC"
    b.stake = kw.get("stake", 1.2)
    b.actual_return = 0.0
    b.date = kw.get("date", date.today().isoformat())
    b.notes = kw.get("notes", "")
    return b


def _ticket_notes(pool_type, legs):
    """legs: [(race, banker, [savers])]"""
    return json.dumps({
        "pool_type": pool_type,
        "pool_legs": [r for r, _, _ in legs],
        "combinations": [
            {"race": r, "banker": b, "savers": s} for r, b, s in legs
        ],
        "ticket_cost": 1.2,
    })


def _races(race_number, runners):
    return [{
        "course": "kenilworth",
        "date": date.today().isoformat(),
        "title": f"{race_number} 13:07 Kenilworth Maiden",
        "runners": runners,
    }]


@pytest.fixture()
def gov():
    g = MagicMock()
    g.settle_exotic_bet.return_value = True
    return g


@pytest.fixture(autouse=True)
def hermetic():
    """No live snapshot, no ATR import, off-time in the past."""
    atr_stub = MagicMock(name="attheraces_api_stub")

    class _FakeATR:
        async def get_results_for_track(self, track, date="yesterday"):
            return []

    atr_stub.AtTheRacesAPI = _FakeATR
    with patch.dict(sys.modules, {
        "core_agent.skills.parsers.attheraces_api": atr_stub,
    }), patch(
        "core_agent.skills.result_tracker._snapshot_favourite",
        return_value=None,
    ), patch.object(
        ResultTracker, "_race_off_datetime",
        return_value=datetime.now(_SAST) - timedelta(hours=5),
    ), patch.object(
        ResultTracker, "_monitor_cached_results", return_value=[],
    ):
        yield


def _settle(bet, gov, races, dividend=None):
    with patch.object(ResultTracker, "_raceform_results",
                      new=AsyncMock(return_value=races)), patch.object(
        ResultTracker, "_raceform_dividend",
        new=AsyncMock(return_value=dividend)), patch.object(
        ResultTracker, "_scrape_sa_results_direct",
        new=AsyncMock(return_value="")):
        tracker = ResultTracker(bankroll_governor=gov)
        return asyncio.run(tracker._settle_exotic_ticket(bet, gov, None))


# --- rank helpers -----------------------------------------------------------
def test_placing_rank_reads_ordinals_and_bare_numbers():
    assert _placing_rank("1st") == 1
    assert _placing_rank("3") == 3
    assert _placing_rank(" 4th ") == 4
    assert _placing_rank("") is None
    assert _placing_rank(None) is None
    assert _placing_rank("NR") is None      # scratched, not a placing
    assert _placing_rank("PU") is None      # pulled up, not a placing


def test_dead_heat_ranks_expand_a_joint_win():
    ranks = _dead_heat_ranks(DEAD_HEAT_RUNNERS)
    # Both joint winners hold 1st AND the 2nd they absorbed.
    assert ranks["Cairn William"] == {1, 2}
    assert ranks["Fractal"] == {1, 2}
    assert ranks["Life Story"] == {3}
    assert ranks["Mighty Maximus"] == {6}


def test_covered_ranks_includes_the_absorbed_rank():
    covered = _covered_ranks(DEAD_HEAT_RUNNERS)
    assert {1, 2, 3, 4} <= covered
    assert _placings_cover(DEAD_HEAT_RUNNERS, {2, 3}) is True


def test_partial_feed_does_not_cover_a_missing_rank():
    # Winner and 3rd only: 2nd is genuinely unpublished, not a dead heat.
    partial = [
        {"name": "Cairn William", "position": "1st"},
        {"name": "Life Story", "position": "3rd"},
    ]
    assert _placings_cover(partial, {1}) is True
    assert _placings_cover(partial, {2}) is False


# --- single-race pools ------------------------------------------------------
def test_exacta_on_dead_heat_pays_when_both_winners_are_held(gov):
    """1st dead heat: the saver IS the other joint winner, so the exacta
    stands — this is the combination the tote actually paid (1/8)."""
    bet = _bet(notes=_ticket_notes(
        "EXACTA", [(2, "CAIRN WILLIAM", ["FRACTAL"])]))
    rec = _settle(bet, gov, _races(2, DEAD_HEAT_RUNNERS), dividend=9.50)
    assert rec is not None and rec["won"] is True


def test_exacta_on_dead_heat_loses_when_saver_ran_sixth(gov):
    """The real Kenilworth ticket: banker joint-1st, saver 6th. The absorbed
    2nd belongs to the other dead-heater, so this ticket never won."""
    bet = _bet(notes=_ticket_notes(
        "EXACTA", [(2, "CAIRN WILLIAM", ["MIGHTY MAXIMUS"])]))
    rec = _settle(bet, gov, _races(2, DEAD_HEAT_RUNNERS))
    assert rec is not None and rec["won"] is False


def test_trifecta_on_dead_heat_loses_when_savers_miss(gov):
    bet = _bet(horse="TRIFECTA:2", notes=_ticket_notes(
        "TRIFECTA", [(2, "CAIRN WILLIAM", ["MIGHTY MAXIMUS", "MUSICAL SWORD"])]))
    rec = _settle(bet, gov, _races(2, DEAD_HEAT_RUNNERS))
    assert rec is not None and rec["won"] is False


def test_trifecta_on_dead_heat_pays_when_orders_are_held(gov):
    bet = _bet(horse="TRIFECTA:2", notes=_ticket_notes(
        "TRIFECTA", [(2, "CAIRN WILLIAM", ["FRACTAL", "LIFE STORY"])]))
    rec = _settle(bet, gov, _races(2, DEAD_HEAT_RUNNERS), dividend=33.50)
    assert rec is not None and rec["won"] is True


def test_exacta_stays_pending_when_second_is_unpublished(gov):
    """No dead heat and no 2nd in the feed: unpublished, never a LOST."""
    partial = [
        {"name": "Cairn William", "position": "1st"},
        {"name": "Life Story", "position": "3rd"},
    ]
    bet = _bet(notes=_ticket_notes(
        "EXACTA", [(2, "CAIRN WILLIAM", ["MIGHTY MAXIMUS"])]))
    rec = _settle(bet, gov, _races(2, partial))
    assert rec is None


def test_exacta_stays_pending_when_the_saver_is_absent(gov):
    """A saver missing from a truncated field proves nothing — stay pending."""
    truncated = [
        {"name": "Cairn William", "position": "1st"},
        {"name": "Fractal", "position": "1st"},
        {"name": "Life Story", "position": "3rd"},
    ]
    bet = _bet(notes=_ticket_notes(
        "EXACTA", [(2, "CAIRN WILLIAM", ["MIGHTY MAXIMUS"])]))
    rec = _settle(bet, gov, _races(2, truncated))
    assert rec is None


# --- multi-leg pools --------------------------------------------------------
def test_bipot_leg_passes_on_a_joint_win(gov):
    """BIPOT pays 1st/2nd; a joint winner satisfies either."""
    bet = _bet(horse="BIPOT:2", notes=_ticket_notes(
        "BIPOT", [(2, "FRACTAL", [])]))
    rec = _settle(bet, gov, _races(2, DEAD_HEAT_RUNNERS), dividend=339.60)
    assert rec is not None and rec["won"] is True


def test_bipot_leg_dies_once_the_absorbed_rank_is_covered(gov):
    """Joint win covers 1st+2nd, so a candidate back in 3rd is provably dead
    — before the fix this leg could never be judged."""
    bet = _bet(horse="BIPOT:2", notes=_ticket_notes(
        "BIPOT", [(2, "LIFE STORY", [])]))
    rec = _settle(bet, gov, _races(2, DEAD_HEAT_RUNNERS))
    assert rec is not None and rec["won"] is False


def test_bipot_leg_stays_pending_when_place_pool_rank_missing(gov):
    """Place accumulator needs 1st/2nd/3rd; a two-horse feed proves nothing."""
    thin = [
        {"name": "Cairn William", "position": "1st"},
        {"name": "Fractal", "position": "2nd"},
    ]
    bet = _bet(horse="PA:2", notes=_ticket_notes(
        "PA", [(2, "MIGHTY MAXIMUS", [])]))
    rec = _settle(bet, gov, _races(2, thin))
    assert rec is None
