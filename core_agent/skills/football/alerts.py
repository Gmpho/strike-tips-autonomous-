"""Touchline-style rule evaluator for pre-match value and live football alerts."""

from __future__ import annotations

from typing import Iterable, List, Optional

from core_agent.skills.football.models import (
    AlertRule,
    Fixture,
    MarketEvaluation,
    TriggeredAlert,
)


def _match_label(fixture: Fixture) -> str:
    return f"{fixture.home_team} vs {fixture.away_team}"


def _best_matching_edge(
    rule: AlertRule,
    evaluations: Iterable[MarketEvaluation],
) -> Optional[MarketEvaluation]:
    allowed = set(rule.markets)
    best: Optional[MarketEvaluation] = None
    for ev in evaluations:
        if allowed and ev.market not in allowed:
            continue
        if (ev.edge * 100.0) < rule.min_edge_pct:
            continue
        if best is None or ev.edge > best.edge:
            best = ev
    return best


def evaluate_alert_rules(
    fixtures: Iterable[Fixture],
    rules: Iterable[AlertRule],
    evaluations_by_fixture: Optional[dict[str, List[MarketEvaluation]]] = None,
) -> List[TriggeredAlert]:
    """Evaluate Touchline-style alert rules against fixtures and model edges.

    Args:
        fixtures: Pre-match or live fixture snapshots.
        rules: User-configured alert rules.
        evaluations_by_fixture: Optional map of fixture_id -> MarketEvaluation list.

    Returns:
        List of TriggeredAlert objects ready for HUD or Telegram delivery.
    """
    edge_map = evaluations_by_fixture or {}
    rule_list = list(rules)
    triggered: List[TriggeredAlert] = []

    for fixture in fixtures:
        total_sot = fixture.shots_on_target_home + fixture.shots_on_target_away
        is_tied = fixture.home_score == fixture.away_score
        evals = edge_map.get(fixture.fixture_id, [])

        for rule in rule_list:
            if rule.leagues and fixture.league not in rule.leagues:
                continue

            if rule.require_tied and not is_tied:
                continue

            if total_sot < rule.min_total_shots_on_target:
                continue

            if fixture.is_live or rule.min_minute > 0 or rule.max_minute < 95:
                if not (rule.min_minute <= fixture.minute <= rule.max_minute):
                    continue

            if rule.min_edge_pct > 0:
                best = _best_matching_edge(rule, evals)
                if best is None:
                    continue
                edge_pct = round(best.edge * 100.0, 2)
                reason = (
                    f"{best.market.value} edge {edge_pct:.2f}% "
                    f"(fair {best.fair_odds:.2f} vs book {best.book_odds:.2f})"
                )
                triggered.append(
                    TriggeredAlert(
                        rule_id=rule.rule_id,
                        rule_name=rule.name,
                        fixture_id=fixture.fixture_id,
                        match_label=_match_label(fixture),
                        league=fixture.league,
                        reason=reason,
                        market=best.market,
                        edge_pct=edge_pct,
                    )
                )
            else:
                reason = (
                    f"{fixture.minute}' score {fixture.home_score}-{fixture.away_score}, "
                    f"{total_sot} SOT"
                )
                triggered.append(
                    TriggeredAlert(
                        rule_id=rule.rule_id,
                        rule_name=rule.name,
                        fixture_id=fixture.fixture_id,
                        match_label=_match_label(fixture),
                        league=fixture.league,
                        reason=reason,
                    )
                )

    return triggered
