"""Paid Football intelligence package for Strike Tips.

Isolated from horse-racing modules so racing settlement and bankroll
governor paths stay untouched.
"""

from core_agent.skills.football.alerts import evaluate_alert_rules
from core_agent.skills.football.entitlements import (
    ENTITLEMENT_FEATURES,
    has_active_entitlement,
    parse_paystack_event,
    verify_paystack_signature,
)
from core_agent.skills.football.models import (
    AlertRule,
    EdgeConfidence,
    Fixture,
    FootballLeague,
    FootballMarket,
    MarketEvaluation,
    MarketOdds,
    TeamStrength,
    TriggeredAlert,
)
from core_agent.skills.football.poisson import (
    DEFAULT_MAX_GOALS,
    HALF_KELLY_FRACTION,
    MAX_STAKE_PCT,
    MIN_EDGE_VALUE,
    evaluate_fixture,
    evaluate_market_edge,
    expected_goals,
    market_probabilities,
    score_matrix,
)

__all__ = [
    "AlertRule",
    "DEFAULT_MAX_GOALS",
    "ENTITLEMENT_FEATURES",
    "EdgeConfidence",
    "Fixture",
    "FootballLeague",
    "FootballMarket",
    "HALF_KELLY_FRACTION",
    "MAX_STAKE_PCT",
    "MIN_EDGE_VALUE",
    "MarketEvaluation",
    "MarketOdds",
    "TeamStrength",
    "TriggeredAlert",
    "evaluate_alert_rules",
    "evaluate_fixture",
    "evaluate_market_edge",
    "expected_goals",
    "has_active_entitlement",
    "market_probabilities",
    "parse_paystack_event",
    "score_matrix",
    "verify_paystack_signature",
]
