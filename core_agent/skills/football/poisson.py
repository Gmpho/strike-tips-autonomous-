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


def remaining_time_score_matrix(
    lam_home: float,
    lam_away: float,
    minute: int = 0,
    home_score: int = 0,
    away_score: int = 0,
    is_live: bool = False,
    rho: float = -0.05,
    max_goals: int = DEFAULT_MAX_GOALS,
) -> List[List[float]]:
    """Condition the Dixon-Coles scoreline matrix on live match state.

    When ``is_live`` is False, returns the standard pre-match ``score_matrix``.
    When live, scales expected goals by the remaining match fraction and shifts
    the remaining-goal distribution onto final scorelines ``(home_score + dh,
    away_score + da)`` clamped into ``[0, max_goals]``.

    If the live clock is missing (``minute <= 0``), a 0-0 live fixture falls back
    to the pre-match full-time matrix, but a live fixture with a non-zero score
    is still conditioned on that score using a conservative 50% remaining-time
    fallback so already-decided totals (e.g. Over 1.5 at 1-2) cannot leak from a
    0-0 pre-match grid.
    """
    if not is_live:
        return score_matrix(lam_home, lam_away, max_goals=max_goals, rho=rho)

    if minute <= 0:
        # Unknown clock at 0-0: keep pre-match full-time distribution.
        if max(0, int(home_score)) <= 0 and max(0, int(away_score)) <= 0:
            return score_matrix(lam_home, lam_away, max_goals=max_goals, rho=rho)
        # Unknown clock but score already moved: condition on score with a
        # conservative half-remaining fallback to lock decided totals.
        tau_rem = 0.50
    else:
        tau_rem = max(0.02, (90 - min(89, minute)) / 90.0)

    lam_rem = lam_home * tau_rem
    mu_rem = lam_away * tau_rem

    if home_score - away_score == -1:
        lam_rem *= 1.10
    elif away_score - home_score == -1:
        mu_rem *= 1.10

    rem_matrix = score_matrix(lam_rem, mu_rem, max_goals=max_goals, rho=rho)
    h_base = max(0, int(home_score))
    a_base = max(0, int(away_score))

    conditioned: List[List[float]] = [
        [0.0 for _ in range(max_goals + 1)] for _ in range(max_goals + 1)
    ]
    for dh, row in enumerate(rem_matrix):
        fh = min(max_goals, h_base + dh)
        for da, prob in enumerate(row):
            fa = min(max_goals, a_base + da)
            conditioned[fh][fa] += prob
    return conditioned


def market_probabilities(matrix: List[List[float]]) -> Dict[FootballMarket, float]:
    """Derive fair probabilities for all modeled full-time markets from matrix.

    Args:
        matrix: Normalized scoreline probability matrix.

    Returns:
        Mapping from FootballMarket to fair probability in [0.0, 1.0].
    """
    home_win = 0.0
    draw = 0.0
    away_win = 0.0
    over_15 = 0.0
    over_25 = 0.0
    over_35 = 0.0
    btts_yes = 0.0
    home_cs = 0.0
    away_cs = 0.0
    home_wtn = 0.0
    away_wtn = 0.0
    home_btts_y = home_btts_n = 0.0
    draw_btts_y = draw_btts_n = 0.0
    away_btts_y = away_btts_n = 0.0
    home_o25 = home_u25 = 0.0
    draw_o25 = draw_u25 = 0.0
    away_o25 = away_u25 = 0.0

    for h, row in enumerate(matrix):
        for a, prob in enumerate(row):
            total = h + a
            btts = h >= 1 and a >= 1
            is_o25 = total >= 3
            if h > a:
                home_win += prob
                if a == 0:
                    home_wtn += prob
                if btts:
                    home_btts_y += prob
                else:
                    home_btts_n += prob
                if is_o25:
                    home_o25 += prob
                else:
                    home_u25 += prob
            elif h == a:
                draw += prob
                if btts:
                    draw_btts_y += prob
                else:
                    draw_btts_n += prob
                if is_o25:
                    draw_o25 += prob
                else:
                    draw_u25 += prob
            else:
                away_win += prob
                if h == 0:
                    away_wtn += prob
                if btts:
                    away_btts_y += prob
                else:
                    away_btts_n += prob
                if is_o25:
                    away_o25 += prob
                else:
                    away_u25 += prob
            if total >= 2:
                over_15 += prob
            if is_o25:
                over_25 += prob
            if total >= 4:
                over_35 += prob
            if btts:
                btts_yes += prob
            if a == 0:
                home_cs += prob
            if h == 0:
                away_cs += prob

    decisive = home_win + away_win
    dnb_home = home_win / decisive if decisive > 0 else 0.5
    dnb_away = away_win / decisive if decisive > 0 else 0.5

    return {
        FootballMarket.HOME_WIN: home_win,
        FootballMarket.DRAW: draw,
        FootballMarket.AWAY_WIN: away_win,
        FootballMarket.DC_1X: min(1.0, home_win + draw),
        FootballMarket.DC_12: min(1.0, home_win + away_win),
        FootballMarket.DC_X2: min(1.0, draw + away_win),
        FootballMarket.DNB_HOME: dnb_home,
        FootballMarket.DNB_AWAY: dnb_away,
        FootballMarket.OVER_15: over_15,
        FootballMarket.UNDER_15: max(0.0, 1.0 - over_15),
        FootballMarket.OVER_25: over_25,
        FootballMarket.UNDER_25: max(0.0, 1.0 - over_25),
        FootballMarket.OVER_35: over_35,
        FootballMarket.UNDER_35: max(0.0, 1.0 - over_35),
        FootballMarket.BTTS_YES: btts_yes,
        FootballMarket.BTTS_NO: max(0.0, 1.0 - btts_yes),
        FootballMarket.HOME_CS: home_cs,
        FootballMarket.AWAY_CS: away_cs,
        FootballMarket.HOME_WTN: home_wtn,
        FootballMarket.AWAY_WTN: away_wtn,
        FootballMarket.HOME_BTTS_Y: home_btts_y,
        FootballMarket.HOME_BTTS_N: home_btts_n,
        FootballMarket.DRAW_BTTS_Y: draw_btts_y,
        FootballMarket.DRAW_BTTS_N: draw_btts_n,
        FootballMarket.AWAY_BTTS_Y: away_btts_y,
        FootballMarket.AWAY_BTTS_N: away_btts_n,
        FootballMarket.HOME_O25: home_o25,
        FootballMarket.HOME_U25: home_u25,
        FootballMarket.DRAW_O25: draw_o25,
        FootballMarket.DRAW_U25: draw_u25,
        FootballMarket.AWAY_O25: away_o25,
        FootballMarket.AWAY_U25: away_u25,
    }


def _fair_quote(prob: float) -> Dict[str, float | None]:
    """Return rounded probability in [0, 1] and fair decimal odds (None if ~0)."""
    p = max(0.0, min(1.0, prob))
    return {
        "prob": round(p, 4),
        "fairOdds": round(1.0 / p, 2) if p >= 0.005 else None,
    }


def derived_markets(
    matrix: List[List[float]],
    lam_home: float,
    lam_away: float,
    top_scores_limit: int = 6,
) -> Dict[str, object]:
    """Derive exact Model Fair probabilities and odds from the Dixon-Coles matrix.

    Includes Double Chance, Draw No Bet, O/U 1.5/3.5, Goal Ranges (0-1, 2-3,
    4-5, 6+), Handicaps (-1.5, -0.5, +0.5, +1.5), Team to Score First,
    Clean Sheet / Win to Nil, and top Correct Scores.
    """
    home_win = draw = away_win = 0.0
    over_15 = over_35 = 0.0
    range_01 = range_23 = range_45 = range_6p = 0.0
    exact_goals: Dict[str, float] = {str(k): 0.0 for k in range(6)}
    exact_goals["6+"] = 0.0
    home_cs = away_cs = home_wtn = away_wtn = 0.0
    h_minus_15 = h_plus_15 = a_minus_15 = a_plus_15 = 0.0
    # 3-Way European Handicap: Home starts (-1) or (+1)
    eh_m1_home = eh_m1_draw = eh_m1_away = 0.0
    eh_p1_home = eh_p1_draw = eh_p1_away = 0.0
    # Which team to score
    wt_none = wt_home_only = wt_away_only = wt_both = 0.0
    # Combos: 1X2 & BTTS, 1X2 & O/U 2.5
    combo_btts = {
        "homeYes": 0.0, "homeNo": 0.0,
        "drawYes": 0.0, "drawNo": 0.0,
        "awayYes": 0.0, "awayNo": 0.0,
    }
    combo_ou25 = {
        "homeOver": 0.0, "homeUnder": 0.0,
        "drawOver": 0.0, "drawUnder": 0.0,
        "awayOver": 0.0, "awayUnder": 0.0,
    }
    scorelines: List[Dict[str, object]] = []

    for h, row in enumerate(matrix):
        for a, prob in enumerate(row):
            total = h + a
            diff = h - a
            btts = h >= 1 and a >= 1
            over25 = total >= 3

            if diff > 0:
                home_win += prob
                if a == 0:
                    home_wtn += prob
                combo_btts["homeYes" if btts else "homeNo"] += prob
                combo_ou25["homeOver" if over25 else "homeUnder"] += prob
            elif diff == 0:
                draw += prob
                combo_btts["drawYes" if btts else "drawNo"] += prob
                combo_ou25["drawOver" if over25 else "drawUnder"] += prob
            else:
                away_win += prob
                if h == 0:
                    away_wtn += prob
                combo_btts["awayYes" if btts else "awayNo"] += prob
                combo_ou25["awayOver" if over25 else "awayUnder"] += prob

            if h == 0 and a == 0:
                wt_none += prob
            elif h >= 1 and a == 0:
                wt_home_only += prob
            elif h == 0 and a >= 1:
                wt_away_only += prob
            else:
                wt_both += prob

            if total >= 2:
                over_15 += prob
            if total >= 4:
                over_35 += prob

            if total <= 5:
                exact_goals[str(total)] += prob
            else:
                exact_goals["6+"] += prob

            if total <= 1:
                range_01 += prob
            elif total <= 3:
                range_23 += prob
            elif total <= 5:
                range_45 += prob
            else:
                range_6p += prob

            if a == 0:
                home_cs += prob
            if h == 0:
                away_cs += prob

            if diff >= 2:
                h_minus_15 += prob
                eh_m1_home += prob
            elif diff == 1:
                eh_m1_draw += prob
            else:
                eh_m1_away += prob

            if diff >= 0:
                eh_p1_home += prob
            elif diff == -1:
                eh_p1_draw += prob
            else:
                eh_p1_away += prob

            if diff >= -1:
                h_plus_15 += prob
            if diff <= -2:
                a_minus_15 += prob
            if diff <= 1:
                a_plus_15 += prob

            if h <= 5 and a <= 5:
                scorelines.append({
                    "score": f"{h}-{a}",
                    "prob": round(prob, 4),
                    "fairOdds": round(1.0 / prob, 2) if prob >= 0.005 else None,
                })

    scorelines.sort(key=lambda item: float(item["prob"]), reverse=True)

    # Draw No Bet conditions on a decisive result (removes draw mass).
    decisive = home_win + away_win
    dnb_home = home_win / decisive if decisive > 0 else 0.5
    dnb_away = away_win / decisive if decisive > 0 else 0.5

    # Team to Score First / Last from competing Poisson arrival rates.
    p_no_goal = matrix[0][0] if matrix and matrix[0] else 0.0
    p_at_least_one = max(0.0, 1.0 - p_no_goal)
    lam_total = lam_home + lam_away
    if lam_total > 0:
        p_home_first = (lam_home / lam_total) * p_at_least_one
        p_away_first = (lam_away / lam_total) * p_at_least_one
    else:
        p_home_first = 0.0
        p_away_first = 0.0

    return {
        "doubleChance": {
            "1X": _fair_quote(home_win + draw),
            "12": _fair_quote(home_win + away_win),
            "X2": _fair_quote(draw + away_win),
        },
        "drawNoBet": {
            "home": _fair_quote(dnb_home),
            "away": _fair_quote(dnb_away),
        },
        "goalLines": {
            "over15": _fair_quote(over_15),
            "under15": _fair_quote(max(0.0, 1.0 - over_15)),
            "over35": _fair_quote(over_35),
            "under35": _fair_quote(max(0.0, 1.0 - over_35)),
        },
        "goalRanges": {
            "0-1": _fair_quote(range_01),
            "2-3": _fair_quote(range_23),
            "4-5": _fair_quote(range_45),
            "6+": _fair_quote(range_6p),
        },
        "exactGoals": {k: _fair_quote(v) for k, v in exact_goals.items()},
        "whichTeamToScore": {
            "none": _fair_quote(wt_none),
            "homeOnly": _fair_quote(wt_home_only),
            "awayOnly": _fair_quote(wt_away_only),
            "both": _fair_quote(wt_both),
        },
        "handicaps": {
            "homeMinus15": _fair_quote(h_minus_15),
            "homeMinus05": _fair_quote(home_win),
            "homePlus05": _fair_quote(home_win + draw),
            "homePlus15": _fair_quote(h_plus_15),
            "awayMinus15": _fair_quote(a_minus_15),
            "awayMinus05": _fair_quote(away_win),
            "awayPlus05": _fair_quote(draw + away_win),
            "awayPlus15": _fair_quote(a_plus_15),
        },
        "euroHandicaps": {
            "home0_1": {
                "home": _fair_quote(eh_m1_home),
                "draw": _fair_quote(eh_m1_draw),
                "away": _fair_quote(eh_m1_away),
            },
            "home1_0": {
                "home": _fair_quote(eh_p1_home),
                "draw": _fair_quote(eh_p1_draw),
                "away": _fair_quote(eh_p1_away),
            },
        },
        "firstGoal": {
            "home": _fair_quote(p_home_first),
            "away": _fair_quote(p_away_first),
            "noGoal": _fair_quote(p_no_goal),
        },
        "lastGoal": {
            "home": _fair_quote(p_home_first),
            "away": _fair_quote(p_away_first),
            "noGoal": _fair_quote(p_no_goal),
        },
        "cleanSheet": {
            "home": _fair_quote(home_cs),
            "away": _fair_quote(away_cs),
            "homeWinToNil": _fair_quote(home_wtn),
            "awayWinToNil": _fair_quote(away_wtn),
        },
        "bttsAndResult": {k: _fair_quote(v) for k, v in combo_btts.items()},
        "resultAndTotal25": {k: _fair_quote(v) for k, v in combo_ou25.items()},
        "correctScores": scorelines[:top_scores_limit],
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
    matrix = remaining_time_score_matrix(
        lam_h,
        lam_a,
        minute=fixture.minute,
        home_score=fixture.home_score,
        away_score=fixture.away_score,
        is_live=fixture.is_live,
        rho=fixture.dixon_coles_rho,
        max_goals=max_goals,
    )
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
