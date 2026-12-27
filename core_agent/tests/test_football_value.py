"""Unit tests for Strike Tips Paid Football engine, alerts, and entitlements.

Written with unittest.TestCase so it runs both under pytest (Docker/local) and
under stdlib `python3 -m unittest` with zero external dependencies.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import unittest
from datetime import datetime, timedelta, timezone

from core_agent.skills.football.alerts import evaluate_alert_rules
from core_agent.skills.football.entitlements import (
    has_active_entitlement,
    is_entitlement_row_active,
    parse_paystack_event,
    verify_paystack_signature,
)
from core_agent.skills.football.models import (
    AlertRule,
    EdgeConfidence,
    Fixture,
    FootballLeague,
    FootballMarket,
    MarketOdds,
    TeamStrength,
)
from core_agent.skills.football.poisson import (
    MAX_STAKE_PCT,
    evaluate_fixture,
    evaluate_market_edge,
    expected_goals,
    market_probabilities,
    remaining_time_score_matrix,
    score_matrix,
)


def _sample_fixture(**overrides) -> Fixture:
    defaults = dict(
        fixture_id="epl-2026-ars-che",
        league=FootballLeague.EPL,
        home_team="Arsenal",
        away_team="Chelsea",
        kickoff_iso="2026-12-20T15:00:00Z",
        home_strength=TeamStrength(attack=1.25, defense=0.80),
        away_strength=TeamStrength(attack=1.05, defense=0.95),
        league_avg_goals=2.70,
        home_advantage=1.18,
    )
    defaults.update(overrides)
    return Fixture(**defaults)


class TestPoissonModel(unittest.TestCase):
    def test_expected_goals_respects_home_advantage(self) -> None:
        avg = TeamStrength(attack=1.0, defense=1.0)
        lam_h, lam_a = expected_goals(avg, avg, league_avg_goals=2.6, home_advantage=1.2)
        self.assertGreater(lam_h, lam_a)
        self.assertAlmostEqual(lam_a, 1.3, places=4)

    def test_score_matrix_and_market_probs_sum_to_one(self) -> None:
        matrix = score_matrix(1.6, 1.1, max_goals=8, rho=-0.05)
        total = sum(sum(row) for row in matrix)
        self.assertAlmostEqual(total, 1.0, places=6)

        probs = market_probabilities(matrix)
        self.assertAlmostEqual(
            probs[FootballMarket.HOME_WIN]
            + probs[FootballMarket.DRAW]
            + probs[FootballMarket.AWAY_WIN],
            1.0,
            places=6,
        )
        self.assertAlmostEqual(
            probs[FootballMarket.OVER_25] + probs[FootballMarket.UNDER_25],
            1.0,
            places=6,
        )
        self.assertAlmostEqual(
            probs[FootballMarket.BTTS_YES] + probs[FootballMarket.BTTS_NO],
            1.0,
            places=6,
        )

    def test_equal_teams_home_win_exceeds_away_win(self) -> None:
        avg = TeamStrength(attack=1.0, defense=1.0)
        fixture = _sample_fixture(home_strength=avg, away_strength=avg)
        odds = MarketOdds(
            prices={
                FootballMarket.HOME_WIN: 2.30,
                FootballMarket.AWAY_WIN: 3.10,
                FootballMarket.DRAW: 3.40,
            }
        )
        evals = {e.market: e for e in evaluate_fixture(fixture, odds)}
        self.assertGreater(
            evals[FootballMarket.HOME_WIN].fair_prob,
            evals[FootballMarket.AWAY_WIN].fair_prob,
        )

    def test_kelly_capped_at_five_percent(self) -> None:
        ev = evaluate_market_edge(
            fixture_id="fix-1",
            market=FootballMarket.HOME_WIN,
            fair_prob=0.80,
            book_odds=4.00,
            bookmaker="betway",
        )
        self.assertEqual(ev.confidence, EdgeConfidence.STRONG_VALUE)
        self.assertEqual(ev.kelly_fraction, MAX_STAKE_PCT)
        self.assertGreater(ev.edge, 0.5)

    def test_no_stake_when_edge_below_five_percent(self) -> None:
        ev = evaluate_market_edge(
            fixture_id="fix-2",
            market=FootballMarket.BTTS_YES,
            fair_prob=0.52,
            book_odds=2.00,  # implied 0.50 -> edge 0.02 (MARGINAL)
        )
        self.assertEqual(ev.confidence, EdgeConfidence.MARGINAL)
        self.assertEqual(ev.kelly_fraction, 0.0)

    def test_evaluate_fixture_sorted_descending_and_skips_invalid_odds(self) -> None:
        fixture = _sample_fixture()
        odds = MarketOdds(
            prices={
                FootballMarket.HOME_WIN: 1.40,  # likely negative edge
                FootballMarket.AWAY_WIN: 8.50,  # likely positive edge
                FootballMarket.DRAW: 1.00,  # invalid <= 1.0, must skip
            }
        )
        results = evaluate_fixture(fixture, odds)
        self.assertEqual(len(results), 2)
        self.assertGreaterEqual(results[0].edge, results[1].edge)

    def test_invalid_strengths_raise(self) -> None:
        with self.assertRaises(ValueError):
            TeamStrength(attack=0.0, defense=1.0)
        with self.assertRaises(ValueError):
            score_matrix(1.5, 1.2, rho=0.9)


class TestAlertRules(unittest.TestCase):
    def test_touchline_late_tied_pressure_triggers(self) -> None:
        live = _sample_fixture(
            is_live=True,
            minute=75,
            home_score=1,
            away_score=1,
            shots_on_target_home=5,
            shots_on_target_away=4,
        )
        rule = AlertRule(
            rule_id="late-goal-pressure",
            name="Late Tied Pressure",
            min_edge_pct=0.0,
            min_minute=70,
            max_minute=90,
            require_tied=True,
            min_total_shots_on_target=8,
            leagues=(FootballLeague.EPL,),
        )
        alerts = evaluate_alert_rules([live], [rule])
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0].rule_id, "late-goal-pressure")
        self.assertIn("9 SOT", alerts[0].reason)

    def test_prematch_edge_rule_filters_league_and_edge(self) -> None:
        psl = _sample_fixture(
            fixture_id="psl-1",
            league=FootballLeague.PSL,
            home_team="Mamelodi Sundowns",
            away_team="Orlando Pirates",
        )
        high_edge = evaluate_market_edge(
            fixture_id="psl-1",
            market=FootballMarket.HOME_WIN,
            fair_prob=0.60,
            book_odds=2.10,
        )
        rule_psl = AlertRule(
            rule_id="psl-value",
            name="PSL 5% Value",
            min_edge_pct=5.0,
            markets=(FootballMarket.HOME_WIN,),
            leagues=(FootballLeague.PSL,),
        )
        rule_epl = AlertRule(
            rule_id="epl-only",
            name="EPL Only",
            min_edge_pct=5.0,
            leagues=(FootballLeague.EPL,),
        )
        alerts = evaluate_alert_rules([psl], [rule_psl, rule_epl], {"psl-1": [high_edge]})
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0].rule_id, "psl-value")
        self.assertEqual(alerts[0].market, FootballMarket.HOME_WIN)


class _FakeQuery:
    def __init__(self, rows=None, boom: Exception | None = None):
        self._rows = rows or []
        self._boom = boom

    def select(self, *_args):
        return self

    def eq(self, *_args):
        return self

    def in_(self, *_args):
        return self

    def execute(self):
        if self._boom:
            raise self._boom
        return type("Res", (), {"data": self._rows})()


class _FakeSupabase:
    def __init__(self, rows=None, boom: Exception | None = None):
        self._rows = rows or []
        self._boom = boom

    def table(self, name: str):
        assert name == "premium_entitlements"
        return _FakeQuery(self._rows, self._boom)


class TestEntitlementsAndPaystack(unittest.TestCase):
    def test_verify_paystack_signature_valid_and_tampered(self) -> None:
        secret = "test_secret_key_for_hmac"
        body = json.dumps({"event": "charge.success"}).encode("utf-8")
        good_sig = hmac.new(secret.encode("utf-8"), body, hashlib.sha512).hexdigest()

        self.assertTrue(verify_paystack_signature(body, good_sig, secret_key=secret))
        self.assertFalse(verify_paystack_signature(body, "bad_sig", secret_key=secret))
        self.assertFalse(verify_paystack_signature(body + b" ", good_sig, secret_key=secret))
        self.assertFalse(verify_paystack_signature(body, good_sig, secret_key=""))
        self.assertFalse(verify_paystack_signature(body, None, secret_key=secret))

    def test_parse_paystack_charge_success_and_disable(self) -> None:
        event_ok = {
            "event": "charge.success",
            "data": {
                "reference": "ref_123",
                "next_payment_date": "2027-01-19T12:00:00Z",
                "metadata": {"user_id": "user-uuid-1", "feature": "football"},
            },
        }
        parsed = parse_paystack_event(event_ok)
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed["status"], "active")
        self.assertEqual(parsed["provider"], "paystack")
        self.assertEqual(parsed["provider_ref"], "ref_123")

        event_cancel = {
            "event": "subscription.disable",
            "data": {
                "subscription_code": "SUB_999",
                "metadata": {"user_id": "user-uuid-1", "feature": "pro_bundle"},
            },
        }
        parsed_cancel = parse_paystack_event(event_cancel)
        assert parsed_cancel is not None
        self.assertEqual(parsed_cancel["status"], "canceled")
        self.assertEqual(parsed_cancel["feature"], "pro_bundle")

    def test_parse_paystack_ignores_unknown_feature_or_missing_user(self) -> None:
        bad = {
            "event": "charge.success",
            "data": {"reference": "r1", "metadata": {"feature": "admin"}},
        }
        self.assertIsNone(parse_paystack_event(bad))

    def test_entitlement_expiry_and_fail_closed(self) -> None:
        now = datetime(2026, 12, 19, 12, 0, 0, tzinfo=timezone.utc)
        future_iso = (now + timedelta(days=10)).isoformat()
        past_iso = (now - timedelta(days=1)).isoformat()

        self.assertTrue(
            is_entitlement_row_active(
                {"feature": "football", "status": "active", "current_period_end": future_iso},
                now=now,
            )
        )
        self.assertFalse(
            is_entitlement_row_active(
                {"feature": "football", "status": "active", "current_period_end": past_iso},
                now=now,
            )
        )
        self.assertFalse(
            is_entitlement_row_active(
                {"feature": "football", "status": "canceled", "current_period_end": future_iso},
                now=now,
            )
        )

        # pro_bundle grants football access
        sb_ok = _FakeSupabase(
            rows=[
                {
                    "feature": "pro_bundle",
                    "status": "active",
                    "current_period_end": (
                        datetime.now(timezone.utc) + timedelta(days=5)
                    ).isoformat(),
                }
            ]
        )
        self.assertTrue(has_active_entitlement("u1", "football", client=sb_ok))

        # DB failure fails closed
        sb_err = _FakeSupabase(boom=RuntimeError("db down"))
        self.assertFalse(has_active_entitlement("u1", "football", client=sb_err))
        self.assertFalse(has_active_entitlement("", "football", client=sb_ok))


class TestLiveConditioningAndH2HFallback(unittest.IsolatedAsyncioTestCase):
    def test_remaining_time_score_matrix_1_2_ht_locks_totals(self) -> None:
        matrix = remaining_time_score_matrix(
            1.6, 1.2, minute=45, home_score=1, away_score=2, is_live=True
        )
        self.assertAlmostEqual(sum(sum(row) for row in matrix), 1.0, places=6)

        probs = market_probabilities(matrix)
        self.assertAlmostEqual(probs[FootballMarket.OVER_15], 1.0, places=6)
        self.assertAlmostEqual(probs[FootballMarket.OVER_25], 1.0, places=6)

        # Home trails by 1 goal, so home remaining rate gets +10% boost.
        tau_rem = (90 - 45) / 90.0
        rem = score_matrix(1.6 * tau_rem * 1.10, 1.2 * tau_rem)
        self.assertAlmostEqual(probs[FootballMarket.OVER_35], 1.0 - rem[0][0], places=6)

        # Pre-match falls back to standard score_matrix.
        pre_matrix = remaining_time_score_matrix(
            1.6, 1.2, minute=0, home_score=0, away_score=0, is_live=False
        )
        self.assertEqual(pre_matrix, score_matrix(1.6, 1.2))

    def test_remaining_time_score_matrix_live_missing_minute_conditions_nonzero_score(self) -> None:
        matrix = remaining_time_score_matrix(
            1.6, 1.2, minute=0, home_score=1, away_score=2, is_live=True
        )
        self.assertAlmostEqual(sum(sum(row) for row in matrix), 1.0, places=6)

        probs = market_probabilities(matrix)
        self.assertAlmostEqual(probs[FootballMarket.OVER_15], 1.0, places=6)
        self.assertAlmostEqual(probs[FootballMarket.OVER_25], 1.0, places=6)

        pre = market_probabilities(
            remaining_time_score_matrix(1.6, 1.2, minute=0, home_score=0, away_score=0, is_live=False)
        )
        self.assertNotAlmostEqual(probs[FootballMarket.HOME_WIN], pre[FootballMarket.HOME_WIN], places=6)

        # 0-0 live with unknown minute keeps pre-match full-time distribution.
        kickoff_unknown = remaining_time_score_matrix(
            1.6, 1.2, minute=0, home_score=0, away_score=0, is_live=True
        )
        self.assertEqual(kickoff_unknown, score_matrix(1.6, 1.2))

    def test_evaluate_fixture_uses_live_conditioning(self) -> None:
        live = _sample_fixture(is_live=True, minute=45, home_score=1, away_score=2)
        odds = MarketOdds(
            prices={
                FootballMarket.OVER_25: 1.50,
                FootballMarket.HOME_WIN: 4.50,
            }
        )
        evals = {e.market: e for e in evaluate_fixture(live, odds)}
        self.assertGreaterEqual(evals[FootballMarket.OVER_25].fair_prob, 0.9999)

    def test_event_payload_sets_is_live_conditioned_flag(self) -> None:
        from core_agent.skills.football.sources import _event_to_fixture_payload

        live_ev = {
            "eventId": "ev-live-1",
            "homeTeam": "Arsenal",
            "awayTeam": "Chelsea",
            "expectedStartEpoch": 1798300800,
            "gameStateTimeScore": {
                "state": "2nd Half",
                "score": [1, 2],
                "time": 45,
                "timePeriod": "minutes",
            },
        }
        live_payload = _event_to_fixture_payload(live_ev, FootballLeague.EPL, {}, {})
        self.assertTrue(live_payload["modelMeta"]["isLiveConditioned"])
        self.assertEqual(live_payload["modelMarkets"]["goalLines"]["over15"]["prob"], 1.0)
        self.assertEqual(live_payload["modelMarkets"]["goalRanges"]["0-1"]["prob"], 0.0)

        pre_ev = {
            "eventId": "ev-pre-1",
            "homeTeam": "Arsenal",
            "awayTeam": "Chelsea",
            "expectedStartEpoch": 1798300800,
        }
        pre_payload = _event_to_fixture_payload(pre_ev, FootballLeague.EPL, {}, {})
        self.assertFalse(pre_payload["modelMeta"]["isLiveConditioned"])

    def test_normalize_match_center_reads_head_to_head(self) -> None:
        from core_agent.skills.football import sources

        summary = {
            "header": {"id": "999", "competitions": [{"competitors": []}]},
            "boxscore": {"teams": []},
            "rosters": [],
            "keyEvents": [],
            "seasonseries": [],
            "headToHead": [
                {
                    "summary": "Premier League",
                    "events": [
                        {
                            "date": "2025-11-02T15:00:00Z",
                            "competitions": [
                                {
                                    "competitors": [
                                        {"homeAway": "home", "team": {"displayName": "Arsenal"}, "score": "2"},
                                        {"homeAway": "away", "team": {"displayName": "Chelsea"}, "score": "0"},
                                    ]
                                }
                            ],
                        }
                    ],
                }
            ],
            "gameInfo": {},
        }
        mc = sources._normalize_match_center(summary, FootballLeague.EPL, "Arsenal", "Chelsea")
        self.assertEqual(len(mc["h2h"]["recent"]), 1)
        self.assertEqual(mc["h2h"]["homeWins"], 1)
        self.assertEqual(mc["h2h"]["recent"][0]["score"], "2-0")

    async def test_fetch_match_center_falls_back_to_prior_season_schedules(self) -> None:
        from unittest.mock import patch
        from core_agent.skills.football import sources

        sources._CACHE.clear()
        seen_seasons: list[int | None] = []

        async def fake_resolve(_client, _league, _home, _away, _kickoff=""):
            return "espn-555"

        async def fake_summary(_client, _league, _eid):
            return {
                "header": {
                    "id": "espn-555",
                    "competitions": [
                        {
                            "competitors": [
                                {"homeAway": "home", "team": {"id": "359", "displayName": "Arsenal"}},
                                {"homeAway": "away", "team": {"id": "363", "displayName": "Chelsea"}},
                            ]
                        }
                    ],
                },
                "boxscore": {"teams": []},
                "rosters": [],
                "keyEvents": [],
                "seasonseries": [],
                "gameInfo": {},
            }

        async def fake_get_json(_client, url, *, params=None):
            season = (params or {}).get("season")
            seen_seasons.append(season)
            if season == 2025 and "/teams/359/" in url:
                return {
                    "events": [
                        {
                            "id": "old-h2h-1",
                            "date": "2026-02-14T15:00:00Z",
                            "league": {"abbreviation": "EPL"},
                            "competitions": [
                                {
                                    "status": {"type": {"state": "post", "name": "STATUS_FULL_TIME"}},
                                    "competitors": [
                                        {"homeAway": "home", "team": {"id": "359", "displayName": "Arsenal"}, "score": "3"},
                                        {"homeAway": "away", "team": {"id": "363", "displayName": "Chelsea"}, "score": "1"},
                                    ],
                                }
                            ],
                        }
                    ]
                }
            return {"events": []}

        with (
            patch.object(sources, "resolve_espn_event_id", fake_resolve),
            patch.object(sources, "fetch_espn_summary", fake_summary),
            patch.object(sources, "_get_json", fake_get_json),
        ):
            mc = await sources.fetch_match_center(
                FootballLeague.EPL, "Arsenal", "Chelsea", "2026-12-26T15:00:00Z"
            )

        sources._CACHE.clear()
        self.assertIn(2025, seen_seasons)
        self.assertEqual(len(mc["h2h"]["recent"]), 1)
        self.assertEqual(mc["h2h"]["homeWins"], 1)
        self.assertEqual(mc["h2h"]["recent"][0]["score"], "3-1")


if __name__ == "__main__":
    unittest.main()
