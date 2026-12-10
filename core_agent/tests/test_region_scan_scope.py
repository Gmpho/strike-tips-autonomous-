"""Region-scan staking scope (Dec-2026 decision).

A single scan can cover several regions (`--region UK,IRE,USA`), and the two
legs are treated differently by design:

* **UK/IRE stakes paper.** The leg used to be appended to the ledger by hand
  with ``stake: 0.0``, bypassing the governor and the daily cap — every UK
  ticket showed R0.00 and returned R0.00. It now goes through ``place_bet``:
  real Kelly sizing from the real book, the shared R2,500 paper day, the same
  edge/duplicate gates, ``is_paper`` so no real money moves.
* **USA is analysis-only.** Reported, never staked, never recorded — no R0
  tickets in the ledger.
"""

import json

import pytest

from core_agent.skills.bankroll_manager.governor import BankrollGovernor
from core_agent.skills.league.regions import region_of


def _scan_results(track: str, horse: str = "Test Horse", odds: float = 4.0) -> dict:
    return {
        track: [
            {
                "race_number": 3,
                "race_time": "22:20",
                "distance": 1207,
                "value_bets": [
                    {
                        "horse": horse,
                        "odds_decimal": odds,
                        "edge_percent": 12.0,
                        "confidence": "VALUE",
                    }
                ],
            }
        ]
    }


def _settings(tmp_path, **overrides):
    data = {
        "paper_mode": True,
        "paper_balance": 3799.56,
        "auto_bet_enabled": True,
        "auto_bet_min_edge": 5.5,
    }
    data.update(overrides)
    (tmp_path / "settings.json").write_text(json.dumps(data))
    return data


@pytest.fixture()
def strike(tmp_path):
    from core_agent.core.strike_tips import StrikeTips

    obj = StrikeTips.__new__(StrikeTips)  # no network/router setup
    obj.data_dir = str(tmp_path)
    obj.telegram = None
    obj.bankroll = BankrollGovernor(data_dir=str(tmp_path), starting_bankroll=3799.56)
    _settings(tmp_path)
    return obj


def _ledger(strike):
    path = f"{strike.data_dir}/bet_history.json"
    try:
        with open(path) as f:
            return json.load(f)
    except FileNotFoundError:
        return []


def test_usa_track_resolves_to_usa_region():
    assert region_of("Gulfstream") == "USA"
    assert region_of("Gulfstream Park") == "USA"
    assert region_of("Turfway") == "USA"
    assert region_of("Turfway Park") == "USA"
    assert region_of("Fair Grounds") == "USA"


def test_usa_value_bet_is_never_staked_or_recorded(strike):
    placed = strike._stake_region_paper_bets(
        _scan_results("Gulfstream", "Parnassus"),
        jurisdictions={"gulfstream": "USA"},
    )
    assert placed == {}
    assert _ledger(strike) == []


def test_uk_value_bet_is_staked_as_a_real_paper_ticket(strike):
    placed = strike._stake_region_paper_bets(
        _scan_results("Warwick", "Northern Boy"),
        jurisdictions={"warwick": "UK"},
    )
    rows = _ledger(strike)
    assert len(rows) == 1
    row = rows[0]
    assert row["track"] == "Warwick"
    assert row["is_paper"] is True
    # Real money sizing band, never R0 and never the old paper-ledger blowout.
    assert 1.0 < row["stake"] < 200.0
    assert row["potential_return"] == pytest.approx(row["stake"] * row["odds"], rel=0.01)
    assert placed[("warwick", 3, "northern boy")] == row["stake"]


def test_shared_paper_daily_cap_trims_and_then_blocks(tmp_path):
    """The R2,500 day is shared with SA: UK tickets are trimmed to the room
    left and refused outright once it is spent."""
    from core_agent.core.strike_tips import StrikeTips

    obj = StrikeTips.__new__(StrikeTips)
    obj.data_dir = str(tmp_path)
    obj.telegram = None
    obj.bankroll = BankrollGovernor(data_dir=str(tmp_path), starting_bankroll=3799.56)
    _settings(tmp_path, paper_daily_stake_cap=25)

    results = {
        "Warwick": [
            {
                "race_number": 3,
                "race_time": "15:20",
                "value_bets": [
                    {"horse": "First", "odds_decimal": 4.0, "edge_percent": 12.0},
                    {"horse": "Second", "odds_decimal": 4.0, "edge_percent": 12.0},
                ],
            }
        ]
    }
    placed = obj._stake_region_paper_bets(results, jurisdictions={"warwick": "UK"})
    # First ticket trimmed to the remaining room, second has none left.
    assert placed == {("warwick", 3, "first"): 25.0}
    assert sum(r["stake"] for r in _ledger(obj)) == pytest.approx(25.0)


def test_rescan_does_not_stack_duplicate_tickets(strike):
    first = strike._stake_region_paper_bets(
        _scan_results("Warwick", "Northern Boy"), jurisdictions={"warwick": "UK"}
    )
    second = strike._stake_region_paper_bets(
        _scan_results("Warwick", "Northern Boy"), jurisdictions={"warwick": "UK"}
    )
    assert first and second == {}
    assert len(_ledger(strike)) == 1


def test_auto_bet_switch_off_leaves_the_leg_unstaked(tmp_path):
    from core_agent.core.strike_tips import StrikeTips

    obj = StrikeTips.__new__(StrikeTips)
    obj.data_dir = str(tmp_path)
    obj.telegram = None
    obj.bankroll = BankrollGovernor(data_dir=str(tmp_path), starting_bankroll=3799.56)
    _settings(tmp_path, auto_bet_enabled=False)

    placed = obj._stake_region_paper_bets(
        _scan_results("Warwick", "Northern Boy"), jurisdictions={"warwick": "UK"}
    )
    assert placed == {}
    assert _ledger(obj) == []


def test_unbettable_odds_are_never_assumed(strike):
    """No price on the flag = no ticket (an assumed 2.0 corrupts settlement)."""
    results = {
        "Warwick": [
            {
                "race_number": 3,
                "race_time": "15:20",
                "value_bets": [{"horse": "Mystery", "edge_percent": 12.0}],
            }
        ]
    }
    assert strike._stake_region_paper_bets(results, jurisdictions={"warwick": "UK"}) == {}
    assert _ledger(strike) == []


def test_edge_below_the_auto_bet_floor_is_not_staked(strike):
    results = {
        "Warwick": [
            {
                "race_number": 3,
                "race_time": "15:20",
                "value_bets": [
                    {"horse": "Thin Edge", "odds_decimal": 4.0, "edge_percent": 5.1}
                ],
            }
        ]
    }
    assert strike._stake_region_paper_bets(results, jurisdictions={"warwick": "UK"}) == {}


def test_mixed_scan_stakes_only_the_uk_leg(strike):
    results = {}
    results.update(_scan_results("Warwick", "Northern Boy"))
    results.update(_scan_results("Gulfstream", "Parnassus"))
    placed = strike._stake_region_paper_bets(
        results, jurisdictions={"warwick": "UK", "gulfstream": "USA"}
    )
    rows = _ledger(strike)
    assert [r["track"] for r in rows] == ["Warwick"]
    assert set(placed) == {("warwick", 3, "northern boy")}


def test_manifest_region_wins_over_a_stale_track_map(strike):
    """A meeting named like a UK track but carded as USA is not staked."""
    placed = strike._stake_region_paper_bets(
        _scan_results("Newmarket", "Sneaky"), jurisdictions={"newmarket": "USA"}
    )
    assert placed == {}
    assert _ledger(strike) == []


def test_no_bankroll_manager_means_nothing_is_staked():
    from core_agent.core.strike_tips import StrikeTips

    obj = StrikeTips.__new__(StrikeTips)
    obj.data_dir = "/tmp"
    obj.telegram = None
    assert obj._stake_region_paper_bets(
        _scan_results("Warwick", "A"), jurisdictions={"warwick": "UK"}
    ) == {}
