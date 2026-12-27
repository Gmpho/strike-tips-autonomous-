"""Comprehensive tests for AI Football Copy-Agents (gatekeeper, solver, settlement, routes)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core_agent.routes.football import router as football_router
from core_agent.skills.football.copy_agents import (
    AGENT_PERSONAS,
    PERSONA_BY_SLUG,
    SLATE_EXPOSURE_CAP_PCT,
    AgentStoreReadError,
    auto_lock_open_slips,
    build_agent_slips,
    get_persona,
    load_store,
    passes_gatekeeper,
    run_agent_sweep,
    save_store,
    settle_slips_from_results,
)


def _make_fixture(
    fixture_id: str = "fx-1",
    league: str = "EPL",
    home: str = "Arsenal",
    away: str = "Chelsea",
    status: str = "scheduled",
    phase: str = "",
    minute: int = 0,
    strength_quality: str = "matched_both",
    home_played: int = 22,
    away_played: int = 22,
    kickoff: str = "2026-12-27T15:00:00Z",
    edges: List[Dict[str, Any]] | None = None,
    **extra: Any,
) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "id": fixture_id,
        "league": league,
        "home": {"name": home},
        "away": {"name": away},
        "kickoff": kickoff,
        "status": status,
        "phase": phase,
        "minute": minute,
        "modelMeta": {
            "strengthQuality": strength_quality,
            "homePlayed": home_played,
            "awayPlayed": away_played,
        },
        "edges": edges or [],
    }
    payload.update(extra)
    return payload


def _make_edge(
    market: str = "HOME_WIN",
    category: str = "1x2",
    book_odds: float = 2.10,
    fair_odds: float = 1.90,
    edge_pct: float = 6.0,
    expected_value: float = 0.105,
    confidence: str = "VALUE",
) -> Dict[str, Any]:
    return {
        "market": market,
        "market_key": market,
        "category": category,
        "book_odds": book_odds,
        "fair_odds": fair_odds,
        "fair_prob": round(1.0 / fair_odds, 4),
        "implied_prob": round(1.0 / book_odds, 4),
        "edge_pct": edge_pct,
        "expected_value": expected_value,
        "confidence": confidence,
    }


def test_five_personas_registered():
    assert len(AGENT_PERSONAS) == 5
    assert set(PERSONA_BY_SLUG.keys()) == {
        "value_sniper",
        "goals_btts_quant",
        "psl_local_edge",
        "correlated_sgp",
        "ht_sniper",
    }


def test_gatekeeper_pre_match_strict_checks():
    sniper = get_persona("value_sniper")
    edge = _make_edge()

    # Valid scheduled fixture passes
    fx_ok = _make_fixture(edges=[edge])
    assert passes_gatekeeper(fx_ok, edge, sniper).passed is True

    # Rejects live & finished
    assert passes_gatekeeper(_make_fixture(status="live"), edge, sniper).passed is False
    assert passes_gatekeeper(_make_fixture(status="finished"), edge, sniper).passed is False

    # Rejects unmatched strengthQuality
    assert (
        passes_gatekeeper(
            _make_fixture(strength_quality="partial"), edge, sniper
        ).passed
        is False
    )

    # Rejects insufficient sample (<15)
    assert (
        passes_gatekeeper(_make_fixture(home_played=14, away_played=20), edge, sniper).passed
        is False
    )

    # Rejects odds outside 1.60..2.80
    assert (
        passes_gatekeeper(fx_ok, _make_edge(book_odds=1.50), sniper).passed is False
    )
    assert (
        passes_gatekeeper(fx_ok, _make_edge(book_odds=3.10), sniper).passed is False
    )

    # Rejects HOME_CS even though category is dnb_teams (DNB only)
    assert (
        passes_gatekeeper(
            fx_ok, _make_edge(market="HOME_CS", category="dnb_teams"), sniper
        ).passed
        is False
    )
    assert (
        passes_gatekeeper(
            fx_ok, _make_edge(market="DNB_HOME", category="dnb_teams"), sniper
        ).passed
        is True
    )

    # Rejects edge outside global/persona band
    assert passes_gatekeeper(fx_ok, _make_edge(edge_pct=2.5), sniper).passed is False
    assert passes_gatekeeper(fx_ok, _make_edge(edge_pct=11.0), sniper).passed is False


def test_gatekeeper_goals_btts_quant_and_psl_and_sgp():
    quant = get_persona("goals_btts_quant")
    over25 = _make_edge(market="OVER_25", category="goals", book_odds=1.95, fair_odds=1.80, edge_pct=5.0)
    assert (
        passes_gatekeeper(_make_fixture(home_played=19, away_played=22), over25, quant).passed
        is False
    )
    assert (
        passes_gatekeeper(_make_fixture(home_played=20, away_played=22), over25, quant).passed
        is True
    )

    psl_bot = get_persona("psl_local_edge")
    assert passes_gatekeeper(_make_fixture(league="EPL"), _make_edge(), psl_bot).passed is False
    assert passes_gatekeeper(_make_fixture(league="PSL"), _make_edge(), psl_bot).passed is True

    sgp = get_persona("correlated_sgp")
    combo_edge = _make_edge(market="HOME_BTTS_Y", category="combos", book_odds=3.40, fair_odds=2.95, edge_pct=6.5)
    assert passes_gatekeeper(_make_fixture(), combo_edge, sgp).passed is True
    assert passes_gatekeeper(_make_fixture(), _make_edge(), sgp).passed is False


def test_gatekeeper_ht_sniper():
    ht = get_persona("ht_sniper")
    over_edge = _make_edge(market="OVER_25", category="goals", book_odds=2.05, fair_odds=1.85, edge_pct=6.0)

    # Valid HT fixture with red_cards==0 and SoT>=3
    fx_ht = _make_fixture(
        status="live",
        phase="HT",
        minute=45,
        home_played=12,
        away_played=14,
        red_cards=0,
        shots_on_target_total=4,
    )
    dec = passes_gatekeeper(fx_ht, over_edge, ht)
    assert dec.passed is True
    assert "HT Live" in dec.tags

    # Rejects scheduled
    assert passes_gatekeeper(_make_fixture(status="scheduled"), over_edge, ht).passed is False

    # Rejects red_cards > 0
    assert (
        passes_gatekeeper(
            _make_fixture(status="live", phase="HT", red_cards=1, shots_on_target_total=5),
            over_edge,
            ht,
        ).passed
        is False
    )

    # Rejects Over market with SoT < 3
    assert (
        passes_gatekeeper(
            _make_fixture(status="live", phase="HT", red_cards=0, shots_on_target_total=2),
            over_edge,
            ht,
        ).passed
        is False
    )

    # Allows non-Over market with SoT < 3
    btts_edge = _make_edge(market="BTTS_YES", category="btts", book_odds=2.0, fair_odds=1.82, edge_pct=5.5)
    assert (
        passes_gatekeeper(
            _make_fixture(status="live", minute=46, red_cards=0, shots_on_target_total=1),
            btts_edge,
            ht,
        ).passed
        is True
    )


def test_match_center_lineups_and_odds_ticks():
    sniper = get_persona("value_sniper")
    fx = _make_fixture()
    edge = _make_edge(book_odds=2.10, fair_odds=1.85, edge_pct=6.4, expected_value=0.135)

    # Confirmed XIs + shortening steam
    mc_confirmed = {"lineups": {"confirmed": True}}
    dec = passes_gatekeeper(
        fx,
        edge,
        sniper,
        match_center=mc_confirmed,
        odds_ticks=[2.25, 2.18, 2.10],
    )
    assert dec.passed is True
    assert "Confirmed XIs" in dec.tags
    assert "Steam Confirmed" in dec.tags

    # Drifting up >10% against model -> hold
    dec_drift = passes_gatekeeper(
        fx,
        edge,
        sniper,
        odds_ticks=[2.00, 2.25],  # +12.5% drift up
    )
    assert dec_drift.passed is False
    assert "10%" in dec_drift.reason

    # Missing key players -> -15% lambda damping
    dec_damped = passes_gatekeeper(
        fx,
        _make_edge(book_odds=2.10, fair_odds=1.65, edge_pct=12.9),
        sniper,
        match_center={"lineups": {"confirmed": True}},
        missing_key_players=True,
    )
    # 1/1.65 = 0.6061 * 0.85 = 0.5152; implied = 0.4762 -> edge ~ 3.9% (< 4.0% sniper min)
    assert dec_damped.passed is False


def test_simultaneous_kelly_solver_caps_and_doubles():
    now = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)
    fixtures = []
    for i in range(6):
        fixtures.append(
            _make_fixture(
                fixture_id=f"fx-{i}",
                league="PSL" if i < 2 else "EPL",
                home=f"Home{i}",
                away=f"Away{i}",
                edges=[
                    _make_edge(market="HOME_WIN", category="1x2", book_odds=2.20, fair_odds=1.90, edge_pct=7.2, expected_value=0.158, confidence="STRONG_VALUE"),
                    _make_edge(market="DNB_HOME", category="dnb_teams", book_odds=1.75, fair_odds=1.58, edge_pct=6.1, expected_value=0.107, confidence="VALUE"),
                    _make_edge(market="OVER_25", category="goals", book_odds=2.05, fair_odds=1.82, edge_pct=6.2, expected_value=0.126, confidence="STRONG_VALUE"),
                    _make_edge(market="HOME_BTTS_Y", category="combos", book_odds=3.60, fair_odds=3.10, edge_pct=4.5, expected_value=0.161, confidence="VALUE"),
                ],
            )
        )
    # Add 1 HT live fixture
    fixtures.append(
        _make_fixture(
            fixture_id="fx-ht",
            league="EPL",
            status="live",
            phase="HT",
            minute=45,
            red_cards=0,
            shots_on_target_total=5,
            edges=[
                _make_edge(market="OVER_25", category="goals", book_odds=2.10, fair_odds=1.85, edge_pct=6.4, expected_value=0.135)
            ],
        )
    )

    slips_by_agent = build_agent_slips(fixtures, now=now)

    # 1 selection per fixture for value_sniper (max 6) and total slate <= 8.0%
    sniper_slips = slips_by_agent["value_sniper"]
    assert len(sniper_slips) == 6
    assert all(len(s["legs"]) == 1 for s in sniper_slips)
    assert sum(s["recommended_kelly_pct"] for s in sniper_slips) <= 8.0001

    # goals_btts_quant builds a 2-leg double + singles
    quant_slips = slips_by_agent["goals_btts_quant"]
    assert any(s["slip_type"] == "ACCUMULATOR" and len(s["legs"]) == 2 for s in quant_slips)
    assert sum(s["recommended_kelly_pct"] for s in quant_slips) <= 8.0001

    # psl_local_edge only takes PSL fixtures (2)
    assert len(slips_by_agent["psl_local_edge"]) == 2

    # correlated_sgp fixed 1.0% unit
    sgp_slips = slips_by_agent["correlated_sgp"]
    assert all(s["slip_type"] == "SGP" and s["recommended_kelly_pct"] == 1.0 for s in sgp_slips)

    # ht_sniper locks_at == now + 12 min
    ht_slips = slips_by_agent["ht_sniper"]
    assert len(ht_slips) == 1
    assert ht_slips[0]["locks_at"] == (now + timedelta(minutes=12)).isoformat()


def test_auto_lock_and_settlement_metrics(tmp_path: Path):
    store_path = tmp_path / "agent_slips.json"
    now = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)

    fx1 = _make_fixture(
        fixture_id="fx-win",
        league="PSL",
        kickoff="2026-12-27T12:05:00Z",
        edges=[_make_edge(market="HOME_WIN", category="1x2", book_odds=2.20, fair_odds=1.90, edge_pct=7.2, expected_value=0.158)],
    )
    fx2 = _make_fixture(
        fixture_id="fx-void",
        league="EPL",
        kickoff="2026-12-27T14:00:00Z",
        edges=[_make_edge(market="DNB_HOME", category="dnb_teams", book_odds=1.80, fair_odds=1.62, edge_pct=6.2, expected_value=0.111)],
    )

    run_agent_sweep([fx1, fx2], store_path=store_path, now=now)
    store = load_store(store_path)

    # Advance time past fx1 kickoff -> LOCKED_LIVE
    locked = auto_lock_open_slips(store, now=now + timedelta(minutes=10))
    assert locked >= 1

    # Settle fx-win (2-1) and fx-void (1-1 -> DNB_HOME VOID)
    settled = settle_slips_from_results(
        store,
        [
            {"id": "fx-win", "league": "PSL", "home": {"name": "Arsenal"}, "away": {"name": "Chelsea"}, "score": {"home": 2, "away": 1}},
            {"id": "fx-void", "league": "EPL", "home": {"name": "Arsenal"}, "away": {"name": "Chelsea"}, "score": {"home": 1, "away": 1}},
        ],
        closing_odds_map={"fx-win:HOME_WIN": 2.00},
        now=now + timedelta(hours=3),
    )
    assert settled >= 2
    psl_agent = store["agents"]["psl_local_edge"]
    assert psl_agent["win_streak"] == 1
    assert psl_agent["total_roi_pct"] > 0.0
    assert psl_agent["avg_clv_pct"] == 10.0


def test_football_agents_api_routes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    store_path = tmp_path / "api_slips.json"
    monkeypatch.setenv("FOOTBALL_AGENT_STORE_PATH", str(store_path))
    monkeypatch.setenv("STRIKE_TIPS_API_KEY", "secret-key")

    app = FastAPI()
    app.include_router(football_router)
    client = TestClient(app)

    fx = _make_fixture(
        fixture_id="fx-api-1",
        league="PSL",
        # Far-future kickoff so /feed's real-clock auto-lock doesn't move the
        # slip to LOCKED_LIVE while this test runs late in the day.
        kickoff="2030-01-01T15:00:00Z",
        edges=[_make_edge(market="HOME_WIN", category="1x2", book_odds=2.10, fair_odds=1.85, edge_pct=6.4, expected_value=0.135)],
    )

    # Unauthorized /run rejected when STRIKE_TIPS_API_KEY is set
    res_unauth = client.post("/api/football/agents/run", json={"fixtures": [fx], "results": []})
    assert res_unauth.status_code == 401

    # Authorized /run succeeds
    res_run = client.post(
        "/api/football/agents/run",
        headers={"x-api-key": "secret-key"},
        json={"fixtures": [fx], "results": []},
    )
    assert res_run.status_code == 200
    body_run = res_run.json()
    assert body_run["ok"] is True
    assert body_run["created"] >= 1

    # /feed returns all 5 personas with open slips
    res_feed = client.get("/api/football/agents/feed")
    assert res_feed.status_code == 200
    feed = res_feed.json()
    assert len(feed["agents"]) == 5
    sniper = next(a for a in feed["agents"] if a["slug"] == "value_sniper")
    assert len(sniper["open_slips"]) == 1
    slip = sniper["open_slips"][0]

    # /copy scales user bankroll
    res_copy = client.post(
        "/api/football/agents/copy",
        json={"agent_slip_id": slip["id"], "user_bankroll_zar": 5000.0},
    )
    assert res_copy.status_code == 200
    copied = res_copy.json()
    expected_stake = round(5000.0 * slip["recommended_kelly_pct"] / 100.0, 2)
    assert copied["scaled_stake_zar"] == expected_stake

    # /copy unknown slip returns 404
    res_404 = client.post(
        "/api/football/agents/copy",
        json={"agent_slip_id": "non-existent", "user_bankroll_zar": 5000.0},
    )
    assert res_404.status_code == 404


def test_load_store_raises_when_existing_file_corrupt(tmp_path: Path):
    path = tmp_path / "broken_agents.json"
    path.write_text("{not valid json", encoding="utf-8")

    with pytest.raises(AgentStoreReadError):
        load_store(path)


def test_store_roundtrip_syncs_and_commits_volume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    import core_agent.core.volume_sync as volume_sync

    calls = {"sync": 0, "commit": 0}

    def fake_sync(max_age_secs: int = 30) -> bool:
        calls["sync"] += 1
        return True

    def fake_commit() -> bool:
        calls["commit"] += 1
        return True

    monkeypatch.setattr(volume_sync, "sync_volume", fake_sync)
    monkeypatch.setattr(volume_sync, "commit_volume", fake_commit)

    path = tmp_path / "agents_store.json"
    store = load_store(path)
    assert calls["sync"] >= 1
    assert store["slips"] == []

    store["slips"].append({"id": "slip-1", "status": "OPEN"})
    assert save_store(store, path) is True
    assert calls["commit"] == 1

    reloaded = load_store(path)
    assert calls["sync"] >= 2
    assert reloaded["slips"] == [{"id": "slip-1", "status": "OPEN"}]


def test_football_agents_feed_503_on_corrupt_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    path = tmp_path / "corrupt_api_store.json"
    path.write_text("not-json", encoding="utf-8")
    monkeypatch.setenv("FOOTBALL_AGENT_STORE_PATH", str(path))

    app = FastAPI()
    app.include_router(football_router)
    client = TestClient(app)

    res = client.get("/api/football/agents/feed")
    assert res.status_code == 503
    assert "temporarily unreadable" in res.json()["detail"]

def test_settlement_parses_espn_score_string_and_team_aliases():
    """Live ESPN results use "1–3" strings and fuller club names than Betway."""
    from core_agent.skills.football.copy_agents import _empty_store

    store = _empty_store()
    now = datetime(2026, 12, 27, 21, 10, 0, tzinfo=timezone.utc)
    slip = {
        "id": "slip-cov-che",
        "agent_slug": "ht_sniper",
        "status": "LOCKED_LIVE",
        "slip_type": "SINGLE",
        "combined_book_odds": 1.9,
        "combined_fair_odds": 1.6961,
        "net_ev_pct": 12.02,
        "recommended_kelly_pct": 2.0,
        "agent_stake_zar": 200.0,
        "reasoning_tags": ["HT Live"],
        "locks_at": "2026-12-27T15:04:39+00:00",
        "settled_at": None,
        "pnl_zar": None,
        "created_at": "2026-12-27T14:30:00+00:00",
        "legs": [
            {
                "id": "leg-cov-che",
                "fixture_id": "72221518",
                "league": "EPL",
                "home_team": "Coventry",
                "away_team": "Chelsea",
                "market_code": "BTTS_YES",
                "market_key": "BTTS Y",
                "selection_label": "Coventry vs Chelsea — BTTS Y",
                "book_odds": 1.9,
                "fair_odds": 1.6961,
                "edge_pct": 6.33,
                "kickoff_iso": "2026-12-27T14:00:00+00:00",
                "result": "PENDING",
            }
        ],
    }
    store["slips"].append(slip)
    results = [
        {
            "id": "401878736",  # ESPN id, differs from Betway fixture_id
            "league": "EPL",
            "dateLabel": "2026-12-27",
            "home": {"name": "Coventry City"},
            "away": {"name": "Chelsea"},
            "score": "1–3",  # en-dash string, not a dict
        }
    ]

    settled = settle_slips_from_results(store, results, now=now)

    assert settled == 1
    assert slip["status"] == "SETTLED"
    assert slip["legs"][0]["result"] == "WON"
    assert slip["pnl_zar"] == 180.0
    agent = store["agents"]["ht_sniper"]
    assert agent["bankroll_balance"] == 10180.0
    assert agent["win_streak"] == 1
    assert agent["total_roi_pct"] == 90.0


def test_settlement_handles_hyphen_score_and_accented_team():
    from core_agent.skills.football.copy_agents import _empty_store

    store = _empty_store()
    slip = {
        "id": "slip-malaga",
        "agent_slug": "value_sniper",
        "status": "OPEN",
        "slip_type": "SINGLE",
        "combined_book_odds": 2.5,
        "combined_fair_odds": 2.1888,
        "net_ev_pct": 14.22,
        "recommended_kelly_pct": 1.5861,
        "agent_stake_zar": 158.61,
        "locks_at": "2027-01-03T17:30:00+00:00",
        "settled_at": None,
        "pnl_zar": None,
        "legs": [
            {
                "id": "leg-malaga",
                "fixture_id": "72478814",
                "league": "LA_LIGA",
                "home_team": "Malaga",
                "away_team": "Elche",
                "market_code": "AWAY_WIN",
                "market_key": "2",
                "selection_label": "Malaga vs Elche — 2",
                "book_odds": 2.5,
                "fair_odds": 2.1888,
                "edge_pct": 5.69,
                "kickoff_iso": "2027-01-03T17:30:00+00:00",
                "result": "PENDING",
            }
        ],
    }
    store["slips"].append(slip)
    results = [
        {
            "id": "espn-malaga-elche",
            "league": "LA_LIGA",
            "dateLabel": "2027-01-03",
            "home": {"name": "Málaga"},
            "away": {"name": "Elche"},
            "score": "1-2",
        }
    ]

    settled = settle_slips_from_results(
        store, results, now=datetime(2027, 1, 3, 20, 0, tzinfo=timezone.utc)
    )

    assert settled == 1
    assert slip["status"] == "SETTLED"
    assert slip["legs"][0]["result"] == "WON"
    assert slip["pnl_zar"] == round(158.61 * (2.5 - 1.0), 2)


def test_settlement_skips_ambiguous_partial_team_match():
    from core_agent.skills.football.copy_agents import _empty_store

    store = _empty_store()
    slip = {
        "id": "slip-ambiguous",
        "agent_slug": "value_sniper",
        "status": "OPEN",
        "slip_type": "SINGLE",
        "combined_book_odds": 2.0,
        "combined_fair_odds": 1.9,
        "net_ev_pct": 5.0,
        "recommended_kelly_pct": 1.0,
        "agent_stake_zar": 100.0,
        "locks_at": "2026-12-27T14:00:00+00:00",
        "settled_at": None,
        "pnl_zar": None,
        "legs": [
            {
                "id": "leg-ambiguous",
                "fixture_id": "unknown-id",
                "league": "EPL",
                "home_team": "Manchester",
                "away_team": "Chelsea",
                "market_code": "HOME_WIN",
                "market_key": "1",
                "selection_label": "Manchester vs Chelsea — 1",
                "book_odds": 2.0,
                "fair_odds": 1.9,
                "edge_pct": 5.0,
                "kickoff_iso": "2026-12-27T14:00:00+00:00",
                "result": "PENDING",
            }
        ],
    }
    store["slips"].append(slip)
    results = [
        {
            "id": "mci-che",
            "league": "EPL",
            "dateLabel": "2026-12-27",
            "home": {"name": "Manchester City"},
            "away": {"name": "Chelsea"},
            "score": "1–0",
        },
        {
            "id": "mun-che",
            "league": "EPL",
            "dateLabel": "2026-12-27",
            "home": {"name": "Manchester United"},
            "away": {"name": "Chelsea"},
            "score": "2–0",
        },
    ]

    settled = settle_slips_from_results(
        store, results, now=datetime(2026, 12, 27, 21, 0, tzinfo=timezone.utc)
    )

    assert settled == 0
    assert slip["status"] == "OPEN"
    assert slip["legs"][0]["result"] == "PENDING"


def test_sweep_caps_cumulative_exposure_across_existing_open_slips(tmp_path: Path):
    """New slips must fit inside the 8% cap after existing open exposure."""
    from core_agent.skills.football.copy_agents import _empty_store, save_store

    store_path = tmp_path / "exposure_cap.json"
    now = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)
    store = _empty_store()
    store["slips"].append(
        {
            "id": "existing-open",
            "agent_slug": "value_sniper",
            "status": "OPEN",
            "slip_type": "SINGLE",
            "combined_book_odds": 2.0,
            "combined_fair_odds": 1.8,
            "net_ev_pct": 11.1,
            "recommended_kelly_pct": 7.5,
            "agent_stake_zar": 750.0,
            "locks_at": "2026-12-28T15:00:00+00:00",
            "settled_at": None,
            "pnl_zar": None,
            "legs": [
                {
                    "id": "leg-existing",
                    "fixture_id": "existing-fx",
                    "league": "EPL",
                    "home_team": "Arsenal",
                    "away_team": "Chelsea",
                    "market_code": "HOME_WIN",
                    "market_key": "1",
                    "selection_label": "Arsenal vs Chelsea — 1",
                    "book_odds": 2.0,
                    "fair_odds": 1.8,
                    "edge_pct": 11.1,
                    "kickoff_iso": "2026-12-28T15:00:00+00:00",
                    "result": "PENDING",
                }
            ],
        }
    )
    save_store(store, store_path)

    fx = _make_fixture(
        fixture_id="new-fx-1",
        league="EPL",
        kickoff="2026-12-29T15:00:00Z",
        edges=[
            _make_edge(
                market="HOME_WIN",
                category="1x2",
                book_odds=2.10,
                fair_odds=1.85,
                edge_pct=6.4,
                expected_value=0.135,
            )
        ],
    )
    summary = run_agent_sweep([fx], store_path=store_path, now=now)

    reloaded = load_store(store_path)
    value_slips = [s for s in reloaded["slips"] if s["agent_slug"] == "value_sniper"]
    assert summary["created"] >= 1
    assert len(value_slips) == 2
    total_pct = sum(
        float(s.get("recommended_kelly_pct") or 0.0)
        for s in value_slips
        if s.get("status") in ("OPEN", "LOCKED_LIVE")
    )
    assert total_pct <= SLATE_EXPOSURE_CAP_PCT + 1e-6
    new_slip = next(s for s in value_slips if s["id"] != "existing-open")
    assert new_slip["recommended_kelly_pct"] <= 0.5 + 1e-6
    assert new_slip["agent_stake_zar"] <= 50.0 + 1e-6


def test_sweep_creates_no_new_slips_when_exposure_cap_is_already_full(tmp_path: Path):
    from core_agent.skills.football.copy_agents import _empty_store, save_store

    store_path = tmp_path / "exposure_full.json"
    now = datetime(2026, 12, 27, 12, 0, 0, tzinfo=timezone.utc)
    store = _empty_store()
    store["slips"].append(
        {
            "id": "existing-full",
            "agent_slug": "value_sniper",
            "status": "OPEN",
            "slip_type": "SINGLE",
            "combined_book_odds": 2.0,
            "combined_fair_odds": 1.8,
            "net_ev_pct": 11.1,
            "recommended_kelly_pct": 8.0,
            "agent_stake_zar": 800.0,
            "locks_at": "2026-12-28T15:00:00+00:00",
            "settled_at": None,
            "pnl_zar": None,
            "legs": [
                {
                    "id": "leg-full",
                    "fixture_id": "existing-full-fx",
                    "league": "EPL",
                    "home_team": "Arsenal",
                    "away_team": "Chelsea",
                    "market_code": "HOME_WIN",
                    "market_key": "1",
                    "selection_label": "Arsenal vs Chelsea — 1",
                    "book_odds": 2.0,
                    "fair_odds": 1.8,
                    "edge_pct": 11.1,
                    "kickoff_iso": "2026-12-28T15:00:00+00:00",
                    "result": "PENDING",
                }
            ],
        }
    )
    save_store(store, store_path)

    fx = _make_fixture(
        fixture_id="over-cap-fx",
        league="EPL",
        kickoff="2026-12-29T15:00:00Z",
        edges=[
            _make_edge(
                market="HOME_WIN",
                category="1x2",
                book_odds=2.10,
                fair_odds=1.85,
                edge_pct=6.4,
                expected_value=0.135,
            )
        ],
    )
    run_agent_sweep([fx], store_path=store_path, now=now)

    reloaded = load_store(store_path)
    value_slips = [s for s in reloaded["slips"] if s["agent_slug"] == "value_sniper"]
    assert [s["id"] for s in value_slips] == ["existing-full"]


def test_feed_background_sweep_settles_stale_locked_slip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Stale /feed sweeps must fetch results too, not just fixtures."""
    from core_agent.routes import football_agents as route_mod
    from core_agent.skills.football.copy_agents import _empty_store, save_store

    store_path = tmp_path / "feed_settle.json"
    monkeypatch.setenv("FOOTBALL_AGENT_STORE_PATH", str(store_path))
    store = _empty_store()
    store["last_sweep_at"] = "2020-01-01T00:00:00+00:00"
    store["slips"].append(
        {
            "id": "stale-ht-slip",
            "agent_slug": "ht_sniper",
            "status": "LOCKED_LIVE",
            "slip_type": "SINGLE",
            "combined_book_odds": 1.9,
            "combined_fair_odds": 1.6961,
            "net_ev_pct": 12.02,
            "recommended_kelly_pct": 2.0,
            "agent_stake_zar": 200.0,
            "locks_at": "2026-12-27T15:04:39+00:00",
            "settled_at": None,
            "pnl_zar": None,
            "legs": [
                {
                    "id": "stale-leg",
                    "fixture_id": "72221518",
                    "league": "EPL",
                    "home_team": "Coventry",
                    "away_team": "Chelsea",
                    "market_code": "BTTS_YES",
                    "market_key": "BTTS Y",
                    "selection_label": "Coventry vs Chelsea — BTTS Y",
                    "book_odds": 1.9,
                    "fair_odds": 1.6961,
                    "edge_pct": 6.33,
                    "kickoff_iso": "2026-12-27T14:00:00+00:00",
                    "result": "PENDING",
                }
            ],
        }
    )
    save_store(store, store_path)

    async def fake_fixtures(*args: Any, **kwargs: Any) -> Dict[str, Any]:
        return {"fixtures": []}

    async def fake_results(*args: Any, **kwargs: Any) -> Dict[str, Any]:
        return {
            "results": [
                {
                    "id": "401878736",
                    "league": "EPL",
                    "dateLabel": "2026-12-27",
                    "home": {"name": "Coventry City"},
                    "away": {"name": "Chelsea"},
                    "score": "1–3",
                }
            ]
        }

    monkeypatch.setattr(route_mod, "fetch_all_fixtures", fake_fixtures)
    monkeypatch.setattr(route_mod, "fetch_recent_results", fake_results)

    app = FastAPI()
    app.include_router(football_router)
    client = TestClient(app)

    res = client.get("/api/football/agents/feed")
    assert res.status_code == 200
    feed = res.json()
    ht = next(a for a in feed["agents"] if a["slug"] == "ht_sniper")
    assert len(ht["locked_slips"]) == 0
    assert len(ht["recent_settled_slips"]) == 1
    assert ht["recent_settled_slips"][0]["pnl_zar"] == 180.0
    assert ht["win_streak"] == 1
    assert ht["bankroll_balance"] == 10180.0
