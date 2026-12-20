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


if __name__ == "__main__":
    unittest.main()
