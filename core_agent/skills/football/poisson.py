"""Dixon-Coles adjusted Poisson goals model and Half-Kelly edge calculator.

Pure stdlib implementation (no numpy/scipy needed) so it runs identically
in Docker, Modal, and minimal local Python environments.
"""

from __future__ import annotations

import math
from typing import Dict, List

from core_agent.skills.football.models import (
    EdgeConfidence,
    Fixture,
    FootballMarket,
    MarketEvaluation,
    MarketOdds,
    TeamStrength,
)

DEFAULT_MAX_GOALS = 8
MIN_EDGE_VALUE = 0.05
STRONG_EDGE_VALUE = 0.10
MARGINAL_EDGE_VALUE = 0.02
HALF_KELLY_FRACTION = 0.5
MAX_STAKE_PCT = 0.05


def _poisson_pmf(k: int, lam: float) -> float:
    """Compute Poisson probability mass P(X = k | lam)."""
    if lam <= 0:
        return 1.0 if k == 0 else 0.0
    return (math.exp(-lam) * (lam**k)) / math.factorial(k)


def _dixon_coles_tau(x: int, y: int, lam_h: float, lam_a: float, rho: float) -> float:
    """Low-score correlation adjustment factor (Dixon & Coles, 1997)."""
    if x == 0 and y == 0:
        return max(0.0, 1.0 - (lam_h * lam_a * rho))
    if x == 0 and y == 1:
        return max(0.0, 1.0 + (lam_h * rho))
    if x == 1 and y == 0:
        return max(0.0, 1.0 + (lam_a * rho))
    if x == 1 and y == 1:
        return max(0.0, 1.0 - rho)
    return 1.0


def expected_goals(
    home: TeamStrength,
    away: TeamStrength,
    league_avg_goals: float = 2.65,
    home_advantage: float = 1.18,
) -> tuple[float, float]:
    """Estimate expected goals (lambda_home, lambda_away) for a fixture.

    Args:
        home: Home team attack/defense strengths (1.0 = league average).
        away: Away team attack/defense strengths (1.0 = league average).
        league_avg_goals: Total average goals per match in the competition.
        home_advantage: Multiplicative home scoring boost.

    Returns:
        Tuple of (home_xg, away_xg).
    """
    if league_avg_goals <= 0 or home_advantage <= 0:
        raise ValueError("league_avg_goals and home_advantage must be > 0")
    base_per_team = league_avg_goals / 2.0
    lam_h = max(0.15, base_per_team * home.attack * away.defense * home_advantage)
    lam_a = max(0.15, base_per_team * away.attack * home.defense)
    return lam_h, lam_a


def score_matrix(
    lam_home: float,
    lam_away: float,
    max_goals: int = DEFAULT_MAX_GOALS,
    rho: float = -0.05,
) -> List[List[float]]:
    """Build normalized (max_goals+1) x (max_goals+1) scoreline probability grid.

    Args:
        lam_home: Home expected goals.
        lam_away: Away expected goals.
        max_goals: Maximum goals modeled per team.
        rho: Dixon-Coles correlation term (typically -0.15 to 0.05).

    Returns:
        Normalized matrix where entry [h][a] is P(home=h, away=a).
    """
    if max_goals < 3:
        raise ValueError("max_goals must be >= 3")
    if not (-0.25 <= rho <= 0.25):
        raise ValueError("rho must be within [-0.25, 0.25]")

    raw: List[List[float]] = []
    total = 0.0
    for h in range(max_goals + 1):
        p_h = _poisson_pmf(h, lam_home)
        row: List[float] = []
        for a in range(max_goals + 1):
            p = p_h * _poisson_pmf(a, lam_away)
            p *= _dixon_coles_tau(h, a, lam_home, lam_away, rho)
            row.append(p)
            total += p
        raw.append(row)

    if total <= 0:
        raise ValueError("score matrix summed to zero")
    return [[cell / total for cell in row] for row in raw]


def market_probabilities(matrix: List[List[float]]) -> Dict[FootballMarket, float]:
    """Derive fair probabilities for 1X2, Over/Under 2.5, and BTTS from matrix.

    Args:
        matrix: Normalized scoreline probability matrix.

    Returns:
        Mapping from FootballMarket to fair probability in [0.0, 1.0].
    """
    home_win = 0.0
    draw = 0.0
    away_win = 0.0
    over_25 = 0.0
    btts_yes = 0.0

    for h, row in enumerate(matrix):
        for a, prob in enumerate(row):
            if h > a:
                home_win += prob
            elif h == a:
                draw += prob
            else:
                away_win += prob
            if h + a >= 3:
                over_25 += prob
            if h >= 1 and a >= 1:
                btts_yes += prob

    return {
        FootballMarket.HOME_WIN: home_win,
        FootballMarket.DRAW: draw,
        FootballMarket.AWAY_WIN: away_win,
        FootballMarket.OVER_25: over_25,
        FootballMarket.UNDER_25: max(0.0, 1.0 - over_25),
        FootballMarket.BTTS_YES: btts_yes,
        FootballMarket.BTTS_NO: max(0.0, 1.0 - btts_yes),
    }


def _classify_edge(edge: float) -> EdgeConfidence:
    if edge >= STRONG_EDGE_VALUE:
        return EdgeConfidence.STRONG_VALUE
    if edge >= MIN_EDGE_VALUE:
        return EdgeConfidence.VALUE
    if edge >= MARGINAL_EDGE_VALUE:
        return EdgeConfidence.MARGINAL
    return EdgeConfidence.NO_EDGE


def _half_kelly_stake(fair_prob: float, book_odds: float) -> float:
    """Compute conservative Half-Kelly stake capped at MAX_STAKE_PCT (5%)."""
    b = book_odds - 1.0
    if b <= 0:
        return 0.0
    q = 1.0 - fair_prob
    full_kelly = ((b * fair_prob) - q) / b
    if full_kelly <= 0:
        return 0.0
    return min(MAX_STAKE_PCT, round(full_kelly * HALF_KELLY_FRACTION, 4))


def evaluate_market_edge(
    fixture_id: str,
    market: FootballMarket,
    fair_prob: float,
    book_odds: float,
    bookmaker: str = "consensus",
) -> MarketEvaluation:
    """Compare model fair probability against decimal bookmaker odds.

    Args:
        fixture_id: Identifier for the fixture.
        market: Market being priced.
        fair_prob: Model win probability in (0, 1).
        book_odds: Decimal odds (> 1.0).
        bookmaker: Source bookmaker label.

    Returns:
        MarketEvaluation with edge, EV, Half-Kelly fraction, and confidence tier.
    """
    if not (0.0 < fair_prob < 1.0):
        raise ValueError("fair_prob must be strictly between 0 and 1")
    if book_odds <= 1.0:
        raise ValueError("book_odds must be > 1.0")

    implied = 1.0 / book_odds
    edge = fair_prob - implied
    ev = (fair_prob * book_odds) - 1.0
    fair_odds = 1.0 / fair_prob
    confidence = _classify_edge(edge)
    stake = _half_kelly_stake(fair_prob, book_odds) if edge >= MIN_EDGE_VALUE else 0.0

    return MarketEvaluation(
        fixture_id=fixture_id,
        market=market,
        bookmaker=bookmaker,
        book_odds=round(book_odds, 4),
        fair_odds=round(fair_odds, 4),
        fair_prob=round(fair_prob, 4),
        implied_prob=round(implied, 4),
        edge=round(edge, 4),
        expected_value=round(ev, 4),
        kelly_fraction=stake,
        confidence=confidence,
    )


def evaluate_fixture(
    fixture: Fixture,
    odds: MarketOdds,
    max_goals: int = DEFAULT_MAX_GOALS,
) -> List[MarketEvaluation]:
    """Evaluate all priced markets on a fixture, sorted highest edge first.

    Args:
        fixture: Fixture with team strengths and league baseline.
        odds: Bookmaker decimal odds snapshot.
        max_goals: Goal grid ceiling per team.

    Returns:
        List of MarketEvaluation sorted descending by edge.
    """
    lam_h, lam_a = expected_goals(
        home=fixture.home_strength,
        away=fixture.away_strength,
        league_avg_goals=fixture.league_avg_goals,
        home_advantage=fixture.home_advantage,
    )
    matrix = score_matrix(lam_h, lam_a, max_goals=max_goals, rho=fixture.dixon_coles_rho)
    probs = market_probabilities(matrix)

    evaluations: List[MarketEvaluation] = []
    for market, fair_prob in probs.items():
        book_odds = odds.price_for(market)
        if book_odds is None:
            continue
        clamped = min(0.9999, max(0.0001, fair_prob))
        evaluations.append(
            evaluate_market_edge(
                fixture_id=fixture.fixture_id,
                market=market,
                fair_prob=clamped,
                book_odds=book_odds,
                bookmaker=odds.bookmaker,
            )
        )

    evaluations.sort(key=lambda item: item.edge, reverse=True)
    return evaluations
