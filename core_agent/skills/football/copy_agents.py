"""Autonomous AI Football Copy-Agent Personas, Gatekeeper, Portfolio Solver & Store.

Implements:
- 5 specialized football betting agent personas
- Strict pre-match and halftime live Gatekeeper
- Match Center lineup & odds-tick steam telemetry helpers
- Simultaneous Kelly Portfolio Solver with 8.0% slate exposure cap
- Auto-lock (OPEN -> LOCKED_LIVE) and auto-settlement (ROI%, CLV%, win streak)
- Supabase persistence with local JSON fallback (`data/football_agent_slips.json`)
"""

from __future__ import annotations

import json
import logging
import os
import re
import unicodedata
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

logger = logging.getLogger("football-copy-agents")

GLOBAL_EDGE_MIN_PCT = 3.0
GLOBAL_EDGE_MAX_PCT = 12.0
SLATE_EXPOSURE_CAP_PCT = 8.0
DEFAULT_AGENT_BANKROLL_ZAR = 10000.0
DEFAULT_STORE_PATH = Path("data/football_agent_slips.json")


class AgentStoreReadError(RuntimeError):
    """Raised when an existing agent store file cannot be decoded.

    A transient unreadable Modal volume view must surface as an error instead
    of silently seeding an empty store — that blanked the HUD to 0/0/0 while
    the real slips were still on the volume.
    """


def _sync_store_volume() -> None:
    """Reload the shared Modal volume view before reading the agent store."""
    try:
        from core_agent.core.volume_sync import sync_volume

        sync_volume(max_age_secs=0)
    except Exception as exc:  # no-op outside Modal
        logger.debug("Agent store volume reload skipped: %r", exc)


def _commit_store_volume(retries: int = 2) -> bool:
    """Publish agent store writes so sibling Modal containers can see them."""
    try:
        from core_agent.core.volume_sync import commit_volume
    except Exception as exc:  # pragma: no cover - import always present
        logger.debug("Agent store volume commit skipped: %r", exc)
        return False
    for attempt in range(max(1, retries)):
        if commit_volume():
            return True
        logger.warning(
            "Agent store volume commit failed (attempt %d/%d)", attempt + 1, retries
        )
    return False


_CONFIDENCE_WEIGHTS: Dict[str, float] = {
    "STRONG_VALUE": 1.0,
    "VALUE": 0.85,
    "MARGINAL": 0.70,
    "NO_EDGE": 0.0,
}

_OVER_MARKETS = frozenset(
    {
        "OVER_15",
        "OVER_25",
        "OVER_35",
        "HOME_O25",
        "DRAW_O25",
        "AWAY_O25",
    }
)


@dataclass(frozen=True)
class AgentPersona:
    """Configuration for a copy-trading football AI agent persona."""

    slug: str
    name: str
    description: str
    risk_profile: str
    edge_min: float
    edge_max: float
    kelly_multiplier: float
    max_legs: int
    max_stake_pct: float
    min_sample: int = 15
    odds_min: Optional[float] = None
    odds_max: Optional[float] = None
    allowed_leagues: Tuple[str, ...] = ()
    allowed_categories: Tuple[str, ...] = ()
    allowed_markets: Tuple[str, ...] = ()
    fixed_stake_pct: Optional[float] = None
    is_live_persona: bool = False


AGENT_PERSONAS: Tuple[AgentPersona, ...] = (
    AgentPersona(
        slug="value_sniper",
        name="The Value Sniper",
        description="High-precision pre-match singles targeting mispriced 1X2 and Draw No Bet lines.",
        risk_profile="CONSERVATIVE",
        edge_min=4.0,
        edge_max=10.0,
        odds_min=1.60,
        odds_max=2.80,
        allowed_categories=("1x2", "dnb_teams"),
        allowed_markets=("HOME_WIN", "DRAW", "AWAY_WIN", "DNB_HOME", "DNB_AWAY"),
        max_legs=1,
        kelly_multiplier=0.25,
        max_stake_pct=2.5,
        min_sample=15,
        is_live_persona=False,
    ),
    AgentPersona(
        slug="goals_btts_quant",
        name="Goals & BTTS Quant",
        description="Poisson total-goals and BTTS modeler firing calibrated singles and 2-leg doubles.",
        risk_profile="MODERATE",
        edge_min=3.5,
        edge_max=9.0,
        allowed_categories=("goals", "btts"),
        allowed_markets=("OVER_25", "UNDER_35", "BTTS_YES", "BTTS_NO"),
        max_legs=2,
        kelly_multiplier=0.25,
        max_stake_pct=2.5,
        min_sample=20,
        is_live_persona=False,
    ),
    AgentPersona(
        slug="psl_local_edge",
        name="PSL Local Edge Bot",
        description="South African Betway Premiership specialist exploiting local pricing inefficiencies.",
        risk_profile="CONSERVATIVE",
        edge_min=3.0,
        edge_max=12.0,
        allowed_leagues=("PSL",),
        max_legs=1,
        kelly_multiplier=0.20,
        max_stake_pct=2.0,
        min_sample=15,
        is_live_persona=False,
    ),
    AgentPersona(
        slug="correlated_sgp",
        name="Correlated SGP Builder",
        description="Same-Game Parlay builder combining correlated 1X2 & BTTS / Total 2.5 outcomes.",
        risk_profile="AGGRESSIVE",
        edge_min=3.0,
        edge_max=12.0,
        allowed_categories=("combos",),
        allowed_markets=(
            "HOME_BTTS_Y",
            "HOME_BTTS_N",
            "DRAW_BTTS_Y",
            "DRAW_BTTS_N",
            "AWAY_BTTS_Y",
            "AWAY_BTTS_N",
            "HOME_O25",
            "HOME_U25",
            "DRAW_O25",
            "DRAW_U25",
            "AWAY_O25",
            "AWAY_U25",
        ),
        max_legs=1,
        kelly_multiplier=0.25,
        max_stake_pct=1.0,
        fixed_stake_pct=1.0,
        min_sample=15,
        is_live_persona=False,
    ),
    AgentPersona(
        slug="ht_sniper",
        name="Halftime (HT) Sniper",
        description="In-play halftime specialist targeting live Over/BTTS/1X2 edges with clean discipline.",
        risk_profile="MODERATE",
        edge_min=4.0,
        edge_max=11.0,
        max_legs=1,
        kelly_multiplier=0.20,
        max_stake_pct=2.0,
        min_sample=12,
        is_live_persona=True,
    ),
)

PERSONA_BY_SLUG: Dict[str, AgentPersona] = {p.slug: p for p in AGENT_PERSONAS}


def get_persona(slug: str) -> AgentPersona:
    """Return an AgentPersona by slug or raise KeyError."""
    if slug not in PERSONA_BY_SLUG:
        raise KeyError(f"Unknown football agent persona: {slug}")
    return PERSONA_BY_SLUG[slug]


@dataclass(frozen=True)
class GatekeeperDecision:
    """Result of evaluating a fixture + edge candidate against a persona gatekeeper."""

    passed: bool
    reason: str = ""
    tags: Tuple[str, ...] = ()
    adjusted_edge_pct: Optional[float] = None
    adjusted_fair_odds: Optional[float] = None
    adjusted_expected_value: Optional[float] = None

    def __bool__(self) -> bool:
        return self.passed


def _now_utc(now: Optional[datetime] = None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc)


def _parse_iso(ts: str) -> Optional[datetime]:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def _extract_red_cards(
    fixture_payload: Dict[str, Any],
    match_center: Optional[Dict[str, Any]] = None,
) -> int:
    """Extract total red cards from fixture payload or match_center."""
    if "red_cards" in fixture_payload:
        return int(fixture_payload.get("red_cards") or 0)
    if "redCards" in fixture_payload:
        return int(fixture_payload.get("redCards") or 0)
    if match_center:
        if "red_cards" in match_center:
            return int(match_center.get("red_cards") or 0)
        events = match_center.get("events") or []
        rc = 0
        for ev in events:
            ev_type = str(ev.get("type") or ev.get("eventType") or "").lower()
            if "red" in ev_type:
                rc += 1
        return rc
    return 0


def _extract_shots_on_target_total(
    fixture_payload: Dict[str, Any],
    match_center: Optional[Dict[str, Any]] = None,
) -> int:
    """Extract combined shots on target from fixture payload or match_center."""
    if "shots_on_target_total" in fixture_payload:
        return int(fixture_payload.get("shots_on_target_total") or 0)
    if "shotsOnTargetTotal" in fixture_payload:
        return int(fixture_payload.get("shotsOnTargetTotal") or 0)
    if "shots_on_target_home" in fixture_payload or "shots_on_target_away" in fixture_payload:
        return int(fixture_payload.get("shots_on_target_home") or 0) + int(
            fixture_payload.get("shots_on_target_away") or 0
        )
    if match_center:
        if "shots_on_target_total" in match_center:
            return int(match_center.get("shots_on_target_total") or 0)
        stats = match_center.get("stats") or {}
        if isinstance(stats, dict):
            total = 0
            found = False
            for side in ("home", "away"):
                for item in stats.get(side) or []:
                    label = str(item.get("label") or item.get("name") or "").lower()
                    if "shots on target" in label or "shots on goal" in label:
                        try:
                            total += int(float(item.get("value") or 0))
                            found = True
                        except Exception:
                            pass
            if found:
                return total
    return 0


def apply_lineup_telemetry(
    edge_entry: Dict[str, Any],
    match_center: Optional[Dict[str, Any]] = None,
    *,
    missing_key_players: bool = False,
) -> Tuple[List[str], float, float, float]:
    """Apply Match Center lineup confirmation & key-player lambda damping.

    Returns (tags, adjusted_fair_odds, adjusted_edge_pct, adjusted_expected_value).
    """
    tags: List[str] = []
    book_odds = float(edge_entry.get("book_odds") or 0.0)
    fair_odds = float(edge_entry.get("fair_odds") or 0.0)
    edge_pct = float(edge_entry.get("edge_pct") or 0.0)
    expected_value = float(edge_entry.get("expected_value") or 0.0)
    fair_prob = float(edge_entry.get("fair_prob") or (1.0 / fair_odds if fair_odds > 1.0 else 0.0))
    implied_prob = float(
        edge_entry.get("implied_prob") or (1.0 / book_odds if book_odds > 1.0 else 0.0)
    )

    lineups = (match_center or {}).get("lineups") or {}
    if isinstance(lineups, dict) and lineups.get("confirmed") is True:
        tags.append("Confirmed XIs")

    mc_missing = bool(
        missing_key_players
        or (match_center or {}).get("missing_key_players")
        or (isinstance(lineups, dict) and lineups.get("missing_key_players"))
    )
    if mc_missing and fair_prob > 0.0:
        damped_prob = max(0.01, min(0.99, fair_prob * 0.85))
        fair_odds = round(1.0 / damped_prob, 4)
        edge_pct = round((damped_prob - implied_prob) * 100.0, 2)
        if book_odds > 1.0:
            expected_value = round(damped_prob * book_odds - 1.0, 4)
        tags.append("Key Player Damping (-15%)")

    return tags, fair_odds, edge_pct, expected_value


def evaluate_odds_ticks(
    odds_ticks: Optional[Sequence[Any]],
    book_odds: float,
    fair_odds: float,
) -> Tuple[bool, str, List[str]]:
    """Inspect recent odds ticks for steam confirmation or adverse drift (>10% up).

    Returns (should_hold, reason, tags).
    """
    if not odds_ticks:
        return False, "", []

    prices: List[float] = []
    for tick in odds_ticks:
        if isinstance(tick, (int, float)):
            p = float(tick)
        elif isinstance(tick, dict):
            p = float(tick.get("price") or tick.get("odds") or tick.get("current") or 0.0)
        else:
            p = 0.0
        if p > 1.0:
            prices.append(p)

    if not prices:
        return False, "", []

    first_p = prices[0]
    last_p = prices[-1] if len(prices) >= 2 else book_odds
    if first_p <= 1.0 or last_p <= 1.0:
        return False, "", []

    drift_up_pct = ((last_p - first_p) / first_p) * 100.0
    if drift_up_pct > 10.0:
        return True, f"Odds drifted up {drift_up_pct:.1f}% (>10% against model)", []

    if last_p < first_p and abs(last_p - fair_odds) <= abs(first_p - fair_odds):
        return False, "", ["Steam Confirmed"]

    return False, "", []


def passes_gatekeeper(
    fixture_payload: Dict[str, Any],
    edge_entry: Dict[str, Any],
    persona: AgentPersona,
    match_center: Optional[Dict[str, Any]] = None,
    odds_ticks: Optional[Sequence[Any]] = None,
    *,
    missing_key_players: bool = False,
) -> GatekeeperDecision:
    """Strictly validate a fixture + edge candidate against persona and global rules."""
    status = str(fixture_payload.get("status") or "").lower()
    model_meta = fixture_payload.get("modelMeta") or {}
    strength_quality = str(model_meta.get("strengthQuality") or "")
    home_played = int(model_meta.get("homePlayed") or 0)
    away_played = int(model_meta.get("awayPlayed") or 0)
    min_played = min(home_played, away_played)

    market = str(edge_entry.get("market") or "").upper()
    category = str(edge_entry.get("category") or "").lower()
    book_odds = float(edge_entry.get("book_odds") or 0.0)

    if book_odds <= 1.0:
        return GatekeeperDecision(False, "Invalid book_odds <= 1.0")

    # League filter
    league = str(fixture_payload.get("league") or "").upper()
    if persona.allowed_leagues and league not in persona.allowed_leagues:
        return GatekeeperDecision(False, f"League {league} not allowed for {persona.slug}")

    # Market & category filter
    if persona.allowed_markets and market not in persona.allowed_markets:
        return GatekeeperDecision(False, f"Market {market} not allowed for {persona.slug}")
    if persona.allowed_categories and category and category not in persona.allowed_categories:
        return GatekeeperDecision(False, f"Category {category} not allowed for {persona.slug}")

    # Odds bounds
    if persona.odds_min is not None and book_odds < persona.odds_min:
        return GatekeeperDecision(False, f"Book odds {book_odds} < {persona.odds_min}")
    if persona.odds_max is not None and book_odds > persona.odds_max:
        return GatekeeperDecision(False, f"Book odds {book_odds} > {persona.odds_max}")

    # Status / sample / live-HT checks
    if persona.is_live_persona:
        if status != "live":
            return GatekeeperDecision(False, f"HT sniper requires live status, got '{status}'")
        phase = str(fixture_payload.get("phase") or "").upper()
        minute = int(fixture_payload.get("minute") or 0)
        if phase != "HT" and not (44 <= minute <= 47):
            return GatekeeperDecision(
                False, f"HT sniper requires phase=='HT' or 44<=minute<=47 (got phase={phase!r}, minute={minute})"
            )
        red_cards = _extract_red_cards(fixture_payload, match_center)
        if red_cards != 0:
            return GatekeeperDecision(False, f"HT sniper requires red_cards==0 (got {red_cards})")
        if min_played < persona.min_sample:
            return GatekeeperDecision(
                False, f"Sample {min_played} < min_sample {persona.min_sample}"
            )
        if market in _OVER_MARKETS:
            sot_total = _extract_shots_on_target_total(fixture_payload, match_center)
            if sot_total < 3:
                return GatekeeperDecision(
                    False, f"Over market requires shots_on_target_total >= 3 (got {sot_total})"
                )
    else:
        if status != "scheduled":
            return GatekeeperDecision(
                False, f"Pre-match persona requires status=='scheduled', got '{status}'"
            )
        if strength_quality != "matched_both":
            return GatekeeperDecision(
                False, f"Requires strengthQuality=='matched_both', got '{strength_quality}'"
            )
        if min_played < persona.min_sample:
            return GatekeeperDecision(
                False, f"Sample {min_played} < min_sample {persona.min_sample}"
            )

    # Lineup telemetry & key-player damping
    lineup_tags, adj_fair_odds, adj_edge_pct, adj_ev = apply_lineup_telemetry(
        edge_entry, match_center, missing_key_players=missing_key_players
    )

    if adj_fair_odds <= 1.0:
        return GatekeeperDecision(False, "Invalid fair_odds <= 1.0")

    # Edge band check (global 3%..12% and persona-specific)
    if not (GLOBAL_EDGE_MIN_PCT <= adj_edge_pct <= GLOBAL_EDGE_MAX_PCT):
        return GatekeeperDecision(
            False,
            f"Edge {adj_edge_pct:.2f}% outside global band [{GLOBAL_EDGE_MIN_PCT}%, {GLOBAL_EDGE_MAX_PCT}%]",
        )
    if not (persona.edge_min <= adj_edge_pct <= persona.edge_max):
        return GatekeeperDecision(
            False,
            f"Edge {adj_edge_pct:.2f}% outside persona band [{persona.edge_min}%, {persona.edge_max}%]",
        )

    # Odds-tick steam / drift check
    should_hold, hold_reason, tick_tags = evaluate_odds_ticks(
        odds_ticks, book_odds, adj_fair_odds
    )
    if should_hold:
        return GatekeeperDecision(False, hold_reason)

    tags = list(lineup_tags) + list(tick_tags)
    if persona.is_live_persona:
        tags.append("HT Live")
    if market in _OVER_MARKETS and persona.is_live_persona:
        tags.append("SoT>=3")

    return GatekeeperDecision(
        passed=True,
        reason="ok",
        tags=tuple(dict.fromkeys(tags)),
        adjusted_edge_pct=adj_edge_pct,
        adjusted_fair_odds=adj_fair_odds,
        adjusted_expected_value=adj_ev,
    )


def _calibration_confidence(edge_entry: Dict[str, Any], tags: Tuple[str, ...]) -> float:
    base = _CONFIDENCE_WEIGHTS.get(str(edge_entry.get("confidence") or "VALUE"), 0.85)
    bonus = 1.0
    if "Confirmed XIs" in tags:
        bonus += 0.05
    if "Steam Confirmed" in tags:
        bonus += 0.05
    return round(base * bonus, 4)


def _fractional_kelly_pct(
    book_odds: float,
    fair_odds: float,
    kelly_multiplier: float,
    max_stake_pct: float,
) -> float:
    if book_odds <= 1.0 or fair_odds <= 1.0:
        return 0.0
    b = book_odds - 1.0
    p = 1.0 / fair_odds
    q = 1.0 - p
    full_kelly = (b * p - q) / b
    if full_kelly <= 0.0:
        return 0.0
    scaled_pct = full_kelly * kelly_multiplier * 100.0
    return round(min(max_stake_pct, scaled_pct), 4)


def _selection_label(fixture_payload: Dict[str, Any], edge_entry: Dict[str, Any]) -> str:
    home = str((fixture_payload.get("home") or {}).get("name") or fixture_payload.get("home_team") or "")
    away = str((fixture_payload.get("away") or {}).get("name") or fixture_payload.get("away_team") or "")
    market_key = str(edge_entry.get("market_key") or edge_entry.get("market") or "")
    return f"{home} vs {away} — {market_key}"


def _make_leg(
    fixture_payload: Dict[str, Any],
    edge_entry: Dict[str, Any],
    decision: GatekeeperDecision,
) -> Dict[str, Any]:
    home = str((fixture_payload.get("home") or {}).get("name") or fixture_payload.get("home_team") or "")
    away = str((fixture_payload.get("away") or {}).get("name") or fixture_payload.get("away_team") or "")
    return {
        "id": str(uuid.uuid4()),
        "fixture_id": str(fixture_payload.get("id") or fixture_payload.get("fixture_id") or ""),
        "league": str(fixture_payload.get("league") or ""),
        "home_team": home,
        "away_team": away,
        "market_code": str(edge_entry.get("market") or ""),
        "market_key": str(edge_entry.get("market_key") or edge_entry.get("market") or ""),
        "selection_label": _selection_label(fixture_payload, edge_entry),
        "book_odds": round(float(edge_entry.get("book_odds") or 0.0), 4),
        "fair_odds": round(float(decision.adjusted_fair_odds or edge_entry.get("fair_odds") or 0.0), 4),
        "edge_pct": round(float(decision.adjusted_edge_pct if decision.adjusted_edge_pct is not None else edge_entry.get("edge_pct") or 0.0), 2),
        "kickoff_iso": str(fixture_payload.get("kickoff") or fixture_payload.get("kickoff_iso") or ""),
        "result": "PENDING",
    }


def build_agent_slips(
    fixtures: Sequence[Dict[str, Any]],
    *,
    personas: Optional[Sequence[AgentPersona]] = None,
    bankrolls: Optional[Dict[str, float]] = None,
    match_centers: Optional[Dict[str, Dict[str, Any]]] = None,
    odds_ticks_map: Optional[Dict[str, Sequence[Any]]] = None,
    now: Optional[datetime] = None,
) -> Dict[str, List[Dict[str, Any]]]:
    """Build portfolio-optimized slips per persona using Simultaneous Kelly scaling.

    - Caps 1 selection per fixture (except SGP).
    - Sorts candidates by `expected_value * calibration_confidence`.
    - Caps total slate exposure <= 8.0% per agent.
    """
    ref_now = _now_utc(now)
    active_personas = personas or AGENT_PERSONAS
    mc_map = match_centers or {}
    ticks_map = odds_ticks_map or {}
    bankroll_map = bankrolls or {}
    result: Dict[str, List[Dict[str, Any]]] = {}

    for persona in active_personas:
        bankroll = float(bankroll_map.get(persona.slug, DEFAULT_AGENT_BANKROLL_ZAR))
        candidates: List[Tuple[float, Dict[str, Any], Dict[str, Any], GatekeeperDecision]] = []

        for fx in fixtures:
            fx_id = str(fx.get("id") or fx.get("fixture_id") or "")
            mc = mc_map.get(fx_id)
            best_for_fixture: Optional[Tuple[float, Dict[str, Any], Dict[str, Any], GatekeeperDecision]] = None

            for edge in fx.get("edges") or []:
                tick_key = f"{fx_id}:{edge.get('market')}"
                ticks = ticks_map.get(tick_key) or ticks_map.get(fx_id)
                decision = passes_gatekeeper(
                    fx,
                    edge,
                    persona,
                    match_center=mc,
                    odds_ticks=ticks,
                )
                if not decision.passed:
                    continue
                ev = float(
                    decision.adjusted_expected_value
                    if decision.adjusted_expected_value is not None
                    else edge.get("expected_value") or 0.0
                )
                conf = _calibration_confidence(edge, decision.tags)
                score = ev * conf

                if persona.slug == "correlated_sgp":
                    # SGP allows multiple candidates or best SGP per fixture
                    if best_for_fixture is None or score > best_for_fixture[0]:
                        best_for_fixture = (score, fx, edge, decision)
                else:
                    if best_for_fixture is None or score > best_for_fixture[0]:
                        best_for_fixture = (score, fx, edge, decision)

            if best_for_fixture is not None:
                candidates.append(best_for_fixture)

        candidates.sort(key=lambda item: item[0], reverse=True)
        slips: List[Dict[str, Any]] = []

        if persona.max_legs == 2 and len(candidates) >= 2:
            # Build a 2-leg Double from the top 2 distinct fixtures, plus Singles for the rest.
            c1, c2 = candidates[0], candidates[1]
            leg1 = _make_leg(c1[1], c1[2], c1[3])
            leg2 = _make_leg(c2[1], c2[2], c2[3])
            comb_book = round(leg1["book_odds"] * leg2["book_odds"], 4)
            comb_fair = round(leg1["fair_odds"] * leg2["fair_odds"], 4)
            net_ev = round(((comb_book / comb_fair) - 1.0) * 100.0, 2)
            k_pct = _fractional_kelly_pct(
                comb_book, comb_fair, persona.kelly_multiplier, persona.max_stake_pct
            )
            tags = list(dict.fromkeys(list(c1[3].tags) + list(c2[3].tags) + ["2-Leg Double"]))
            k1 = _parse_iso(leg1["kickoff_iso"]) or ref_now
            k2 = _parse_iso(leg2["kickoff_iso"]) or ref_now
            locks_at = min(k1, k2).isoformat()
            slips.append(
                {
                    "id": str(uuid.uuid4()),
                    "agent_slug": persona.slug,
                    "status": "OPEN",
                    "slip_type": "ACCUMULATOR",
                    "combined_book_odds": comb_book,
                    "combined_fair_odds": comb_fair,
                    "net_ev_pct": net_ev,
                    "recommended_kelly_pct": k_pct,
                    "agent_stake_zar": 0.0,
                    "reasoning_tags": tags,
                    "locks_at": locks_at,
                    "settled_at": None,
                    "pnl_zar": None,
                    "created_at": ref_now.isoformat(),
                    "legs": [leg1, leg2],
                }
            )
            remaining = candidates[2:]
        else:
            remaining = candidates

        for _, fx, edge, decision in remaining:
            leg = _make_leg(fx, edge, decision)
            book_o = leg["book_odds"]
            fair_o = leg["fair_odds"]
            net_ev = round(((book_o / fair_o) - 1.0) * 100.0, 2)
            if persona.fixed_stake_pct is not None:
                k_pct = float(persona.fixed_stake_pct)
            else:
                k_pct = _fractional_kelly_pct(
                    book_o, fair_o, persona.kelly_multiplier, persona.max_stake_pct
                )
            if persona.is_live_persona:
                locks_at = (ref_now + timedelta(minutes=12)).isoformat()
            else:
                locks_at = leg["kickoff_iso"] or (ref_now + timedelta(minutes=15)).isoformat()
            slip_type = "SGP" if persona.slug == "correlated_sgp" else "SINGLE"
            slips.append(
                {
                    "id": str(uuid.uuid4()),
                    "agent_slug": persona.slug,
                    "status": "OPEN",
                    "slip_type": slip_type,
                    "combined_book_odds": book_o,
                    "combined_fair_odds": fair_o,
                    "net_ev_pct": net_ev,
                    "recommended_kelly_pct": k_pct,
                    "agent_stake_zar": 0.0,
                    "reasoning_tags": list(decision.tags),
                    "locks_at": locks_at,
                    "settled_at": None,
                    "pnl_zar": None,
                    "created_at": ref_now.isoformat(),
                    "legs": [leg],
                }
            )

        # Simultaneous Kelly portfolio cap <= 8.0% daily/slate exposure
        total_pct = sum(s["recommended_kelly_pct"] for s in slips)
        if total_pct > SLATE_EXPOSURE_CAP_PCT and total_pct > 0.0:
            scale = SLATE_EXPOSURE_CAP_PCT / total_pct
            for s in slips:
                s["recommended_kelly_pct"] = round(s["recommended_kelly_pct"] * scale, 4)

        for s in slips:
            s["agent_stake_zar"] = round(bankroll * s["recommended_kelly_pct"] / 100.0, 2)

        result[persona.slug] = slips

    return result


# ---------------------------------------------------------------------------
# Local JSON Fallback Store + Supabase Sync
# ---------------------------------------------------------------------------

def _resolve_store_path(store_path: Optional[Path] = None) -> Path:
    if store_path is not None:
        return Path(store_path)
    env_path = os.getenv("FOOTBALL_AGENT_STORE_PATH", "").strip()
    if env_path:
        return Path(env_path)
    return DEFAULT_STORE_PATH


def _default_agent_record(persona: AgentPersona) -> Dict[str, Any]:
    return {
        "id": str(uuid.uuid5(uuid.NAMESPACE_DNS, f"strike-tips.agent.{persona.slug}")),
        "slug": persona.slug,
        "name": persona.name,
        "description": persona.description,
        "risk_profile": persona.risk_profile,
        "kelly_multiplier": persona.kelly_multiplier,
        "max_legs": persona.max_legs,
        "max_stake_pct": persona.max_stake_pct,
        "edge_min_pct": persona.edge_min,
        "edge_max_pct": persona.edge_max,
        "bankroll_balance": DEFAULT_AGENT_BANKROLL_ZAR,
        "total_roi_pct": 0.0,
        "avg_clv_pct": 0.0,
        "win_streak": 0,
        "active": True,
    }


def _empty_store() -> Dict[str, Any]:
    return {
        "agents": {p.slug: _default_agent_record(p) for p in AGENT_PERSONAS},
        "slips": [],
        "copied_slips": [],
        "last_sweep_at": None,
    }


def load_store(store_path: Optional[Path] = None) -> Dict[str, Any]:
    """Load the local JSON agent store, seeding missing personas.

    Reloads the shared Modal volume first so writes committed by a sibling
    container are visible. An existing but unreadable/corrupt file raises
    ``AgentStoreReadError`` instead of silently reseeding an empty store.
    """
    _sync_store_volume()
    path = _resolve_store_path(store_path)
    if path.exists():
        data: Optional[Dict[str, Any]] = None
        last_exc: Optional[Exception] = None
        for attempt in range(2):
            try:
                parsed = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(parsed, dict):
                    raise ValueError("agent store root must be a JSON object")
                data = parsed
                break
            except Exception as exc:
                last_exc = exc
                if attempt == 0:
                    _sync_store_volume()
                    if path.exists():
                        continue
                break
        if data is None:
            logger.warning(
                "Failed reading %s (%r); refusing to reseed empty store",
                path,
                last_exc,
            )
            raise AgentStoreReadError(f"Agent store unreadable: {path}") from last_exc
    else:
        data = _empty_store()

    agents = data.setdefault("agents", {})
    for p in AGENT_PERSONAS:
        if p.slug not in agents:
            agents[p.slug] = _default_agent_record(p)
    data.setdefault("slips", [])
    data.setdefault("copied_slips", [])
    data.setdefault("last_sweep_at", None)
    return data


def save_store(store: Dict[str, Any], store_path: Optional[Path] = None) -> bool:
    """Persist the local JSON agent store atomically and commit the volume.

    Returns True when the write is published to sibling Modal containers
    (always True outside Modal).
    """
    path = _resolve_store_path(store_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        fh.write(json.dumps(store, indent=2, default=str))
        fh.flush()
        os.fsync(fh.fileno())
    tmp.replace(path)
    committed = _commit_store_volume()
    if not committed:
        logger.warning("Agent store saved locally but volume commit failed: %s", path)
    return committed


def auto_lock_open_slips(
    store: Dict[str, Any],
    *,
    now: Optional[datetime] = None,
) -> int:
    """Transition OPEN slips whose locks_at <= now to LOCKED_LIVE."""
    ref_now = _now_utc(now)
    locked = 0
    for slip in store.get("slips", []):
        if slip.get("status") != "OPEN":
            continue
        locks_at = _parse_iso(str(slip.get("locks_at") or ""))
        if locks_at is not None and locks_at <= ref_now:
            slip["status"] = "LOCKED_LIVE"
            locked += 1
    return locked


_CLUB_AFFIX_TOKENS = {
    "fc",
    "afc",
    "cf",
    "sc",
    "ac",
    "club",
    "the",
    "city",
    "united",
    "utd",
    "hotspur",
    "albion",
    "hove",
    "rovers",
    "athletic",
    "thistle",
    "county",
    "town",
    "wanderers",
}


def _strip_accents(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _team_tokens(name: str) -> List[str]:
    return re.findall(r"[a-z0-9]+", _strip_accents(name).lower())


def _norm_team(name: str) -> str:
    return "".join(_team_tokens(name))


def _team_names_match(a: str, b: str) -> bool:
    """Match team names across feed spellings (ESPN vs Betway).

    Examples handled:
    - "Coventry" vs "Coventry City"
    - "Tottenham" vs "Tottenham Hotspur"
    - "Brighton" vs "Brighton & Hove Albion"
    - "Bournemouth" vs "AFC Bournemouth"
    - "Malaga" vs "Málaga"

    Distinguishing tokens (e.g. City vs United) are never stripped, so
    "Manchester City" and "Manchester United" stay distinct.
    """
    ta = _team_tokens(a)
    tb = _team_tokens(b)
    ca = "".join(ta)
    cb = "".join(tb)
    if not ca or not cb:
        return False
    if ca == cb:
        return True
    # Make `ta` the shorter token list while keeping ca paired with ta.
    if len(ca) > len(cb):
        ta, tb, ca, cb = tb, ta, cb, ca
    if len(ta) >= len(tb):
        # Same length compact strings would already be equal; different tokens
        # are a genuine mismatch.
        return False
    # Shorter name followed by generic club affixes, e.g. Coventry + City.
    if tb[: len(ta)] == ta:
        extra = tb[len(ta) :]
        if extra and all(tok in _CLUB_AFFIX_TOKENS for tok in extra):
            return True
    # Shorter name preceded by generic club affixes, e.g. AFC + Bournemouth.
    if tb[-len(ta) :] == ta:
        extra = tb[: len(tb) - len(ta)]
        if extra and all(tok in _CLUB_AFFIX_TOKENS for tok in extra):
            return True
    return False


def _as_int(value: Any) -> Optional[int]:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(round(float(str(value).strip())))
    except (TypeError, ValueError):
        return None


def _parse_score_pair(row: Optional[Dict[str, Any]]) -> Optional[Tuple[int, int]]:
    """Parse live result scores in dict, list, or string forms.

    ESPN results arrive as ``"1–3"`` (en-dash) while internal/mocked feeds use
    ``{"home": 1, "away": 3}`` or ``home_score``/``away_score``.
    """
    if not isinstance(row, dict):
        return None
    score = row.get("score")
    hs: Optional[int] = None
    as_: Optional[int] = None
    if isinstance(score, dict):
        hs = _as_int(score.get("home", score.get("home_score")))
        as_ = _as_int(score.get("away", score.get("away_score")))
    elif isinstance(score, (list, tuple)) and len(score) == 2:
        hs = _as_int(score[0])
        as_ = _as_int(score[1])
    elif isinstance(score, str):
        match = re.search(r"(\d+)\s*[–—−\-:]\s*(\d+)", score)
        if match:
            hs = _as_int(match.group(1))
            as_ = _as_int(match.group(2))
    if hs is None or as_ is None:
        hs = _as_int(row.get("home_score"))
        as_ = _as_int(row.get("away_score"))
    if hs is None or as_ is None:
        return None
    return hs, as_


def _league_key(value: Any) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(value or "").upper())


def _result_date(row: Dict[str, Any]) -> Optional[datetime]:
    raw = str(row.get("dateLabel") or row.get("date") or row.get("kickoff") or "")
    if len(raw) >= 10:
        try:
            return datetime.strptime(raw[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    parsed = _parse_iso(raw)
    return parsed


def _evaluate_market_outcome(market: str, home_score: int, away_score: int) -> str:
    """Evaluate a FootballMarket against final full-time score: WON, LOST, or VOID."""
    total = home_score + away_score
    btts = home_score > 0 and away_score > 0
    m = market.upper()

    if m == "HOME_WIN":
        return "WON" if home_score > away_score else "LOST"
    if m == "DRAW":
        return "WON" if home_score == away_score else "LOST"
    if m == "AWAY_WIN":
        return "WON" if away_score > home_score else "LOST"
    if m == "DC_1X":
        return "WON" if home_score >= away_score else "LOST"
    if m == "DC_12":
        return "WON" if home_score != away_score else "LOST"
    if m == "DC_X2":
        return "WON" if away_score >= home_score else "LOST"
    if m == "DNB_HOME":
        if home_score == away_score:
            return "VOID"
        return "WON" if home_score > away_score else "LOST"
    if m == "DNB_AWAY":
        if home_score == away_score:
            return "VOID"
        return "WON" if away_score > home_score else "LOST"
    if m == "OVER_15":
        return "WON" if total > 1 else "LOST"
    if m == "UNDER_15":
        return "WON" if total < 2 else "LOST"
    if m == "OVER_25":
        return "WON" if total > 2 else "LOST"
    if m == "UNDER_25":
        return "WON" if total < 3 else "LOST"
    if m == "OVER_35":
        return "WON" if total > 3 else "LOST"
    if m == "UNDER_35":
        return "WON" if total < 4 else "LOST"
    if m == "BTTS_YES":
        return "WON" if btts else "LOST"
    if m == "BTTS_NO":
        return "WON" if not btts else "LOST"
    if m == "HOME_CS":
        return "WON" if away_score == 0 else "LOST"
    if m == "AWAY_CS":
        return "WON" if home_score == 0 else "LOST"
    if m == "HOME_WTN":
        return "WON" if home_score > away_score and away_score == 0 else "LOST"
    if m == "AWAY_WTN":
        return "WON" if away_score > home_score and home_score == 0 else "LOST"
    if m == "HOME_BTTS_Y":
        return "WON" if home_score > away_score and btts else "LOST"
    if m == "HOME_BTTS_N":
        return "WON" if home_score > away_score and not btts else "LOST"
    if m == "DRAW_BTTS_Y":
        return "WON" if home_score == away_score and btts else "LOST"
    if m == "DRAW_BTTS_N":
        return "WON" if home_score == away_score and not btts else "LOST"
    if m == "AWAY_BTTS_Y":
        return "WON" if away_score > home_score and btts else "LOST"
    if m == "AWAY_BTTS_N":
        return "WON" if away_score > home_score and not btts else "LOST"
    if m == "HOME_O25":
        return "WON" if home_score > away_score and total > 2 else "LOST"
    if m == "HOME_U25":
        return "WON" if home_score > away_score and total < 3 else "LOST"
    if m == "DRAW_O25":
        return "WON" if home_score == away_score and total > 2 else "LOST"
    if m == "DRAW_U25":
        return "WON" if home_score == away_score and total < 3 else "LOST"
    if m == "AWAY_O25":
        return "WON" if away_score > home_score and total > 2 else "LOST"
    if m == "AWAY_U25":
        return "WON" if away_score > home_score and total < 3 else "LOST"
    return "VOID"


def _match_result_for_leg(
    leg: Dict[str, Any],
    results_by_id: Dict[str, Dict[str, Any]],
    results_by_teams: Dict[Tuple[str, str, str], Dict[str, Any]],
    results: Sequence[Dict[str, Any]] = (),
) -> Optional[Tuple[int, int]]:
    """Find a finished match for a slip leg and return (home_score, away_score).

    Resolution order:
    1. exact fixture id (same-source feeds)
    2. exact normalized league + home + away names
    3. team-name fallback across feed naming differences (ESPN vs Betway),
       guarded by league, kickoff date proximity, and uniqueness so an
       ambiguous partial name never settles the wrong match.
    """
    fx_id = str(leg.get("fixture_id") or "")
    row = results_by_id.get(fx_id)
    if row is not None:
        pair = _parse_score_pair(row)
        if pair is not None:
            return pair

    home_team = str(leg.get("home_team") or "")
    away_team = str(leg.get("away_team") or "")
    league_key = _league_key(leg.get("league"))
    key = (
        str(leg.get("league") or "").upper(),
        _norm_team(home_team),
        _norm_team(away_team),
    )
    row = results_by_teams.get(key)
    if row is not None:
        pair = _parse_score_pair(row)
        if pair is not None:
            return pair

    if not results:
        results = list(results_by_id.values())
    leg_dt = _parse_iso(str(leg.get("kickoff_iso") or ""))
    matches: List[Dict[str, Any]] = []
    seen_ids: set[str] = set()
    for candidate in results:
        if not isinstance(candidate, dict):
            continue
        cand_id = str(candidate.get("id") or candidate.get("fixture_id") or "")
        if cand_id and cand_id in seen_ids:
            continue
        row_league = _league_key(candidate.get("league"))
        if league_key and row_league and row_league != league_key:
            continue
        row_dt = _result_date(candidate)
        if leg_dt is not None and row_dt is not None:
            if abs((row_dt.date() - leg_dt.date()).days) > 1:
                continue
        cand_home = str(
            (candidate.get("home") or {}).get("name")
            or candidate.get("home_team")
            or ""
        )
        cand_away = str(
            (candidate.get("away") or {}).get("name")
            or candidate.get("away_team")
            or ""
        )
        if not _team_names_match(home_team, cand_home):
            continue
        if not _team_names_match(away_team, cand_away):
            continue
        if _parse_score_pair(candidate) is None:
            continue
        if cand_id:
            seen_ids.add(cand_id)
        matches.append(candidate)

    if len(matches) != 1:
        # Zero matches means not finished / unknown; more than one is ambiguous.
        return None
    return _parse_score_pair(matches[0])


def _recompute_agent_stats(store: Dict[str, Any]) -> None:
    """Recompute bankroll_balance, total_roi_pct, avg_clv_pct, and win_streak per agent."""
    for slug, agent in store.get("agents", {}).items():
        agent_slips = [
            s
            for s in store.get("slips", [])
            if s.get("agent_slug") == slug and s.get("status") in ("SETTLED", "VOID")
        ]
        agent_slips.sort(key=lambda s: str(s.get("settled_at") or s.get("created_at") or ""))

        total_staked = 0.0
        total_pnl = 0.0
        clv_values: List[float] = []
        win_streak = 0

        for s in agent_slips:
            if s.get("status") == "VOID":
                continue
            stake = float(s.get("agent_stake_zar") or 0.0)
            pnl = float(s.get("pnl_zar") or 0.0)
            total_staked += stake
            total_pnl += pnl
            if pnl > 0:
                win_streak += 1
            elif pnl < 0:
                win_streak = 0

            # CLV% = (book_odds / fair_odds - 1) * 100 or stored clv_pct
            if s.get("clv_pct") is not None:
                clv_values.append(float(s["clv_pct"]))
            else:
                bo = float(s.get("combined_book_odds") or 1.0)
                fo = float(s.get("combined_fair_odds") or 1.0)
                if fo > 1.0:
                    clv_values.append(((bo / fo) - 1.0) * 100.0)

        agent["bankroll_balance"] = round(DEFAULT_AGENT_BANKROLL_ZAR + total_pnl, 2)
        agent["total_roi_pct"] = (
            round((total_pnl / total_staked) * 100.0, 2) if total_staked > 0 else 0.0
        )
        agent["avg_clv_pct"] = (
            round(sum(clv_values) / len(clv_values), 2) if clv_values else 0.0
        )
        agent["win_streak"] = win_streak


def settle_slips_from_results(
    store: Dict[str, Any],
    results: Sequence[Dict[str, Any]],
    *,
    closing_odds_map: Optional[Dict[str, float]] = None,
    now: Optional[datetime] = None,
) -> int:
    """Settle OPEN/LOCKED_LIVE slips against finished match results."""
    ref_now = _now_utc(now)
    closing_map = closing_odds_map or {}
    results_by_id: Dict[str, Dict[str, Any]] = {}
    results_by_teams: Dict[Tuple[str, str, str], Dict[str, Any]] = {}

    for r in results:
        rid = str(r.get("id") or r.get("fixture_id") or "")
        if rid:
            results_by_id[rid] = r
        h_name = str((r.get("home") or {}).get("name") or r.get("home_team") or "")
        a_name = str((r.get("away") or {}).get("name") or r.get("away_team") or "")
        lg = str(r.get("league") or "").upper()
        if h_name and a_name:
            results_by_teams[(lg, _norm_team(h_name), _norm_team(a_name))] = r

    settled_count = 0
    for slip in store.get("slips", []):
        if slip.get("status") not in ("OPEN", "LOCKED_LIVE"):
            continue
        legs = slip.get("legs") or []
        if not legs:
            continue

        for leg in legs:
            if leg.get("result") != "PENDING":
                continue
            score_pair = _match_result_for_leg(leg, results_by_id, results_by_teams, results)
            if score_pair is not None:
                leg["result"] = _evaluate_market_outcome(
                    str(leg.get("market_code") or ""), score_pair[0], score_pair[1]
                )

        leg_results = [leg.get("result") for leg in legs]
        if any(res == "LOST" for res in leg_results):
            slip["status"] = "SETTLED"
            slip["settled_at"] = ref_now.isoformat()
            slip["pnl_zar"] = round(-float(slip.get("agent_stake_zar") or 0.0), 2)
            settled_count += 1
        elif any(res == "PENDING" for res in leg_results):
            continue
        elif all(res == "VOID" for res in leg_results):
            slip["status"] = "VOID"
            slip["settled_at"] = ref_now.isoformat()
            slip["pnl_zar"] = 0.0
            settled_count += 1
        else:
            effective_odds = 1.0
            for leg in legs:
                if leg.get("result") == "WON":
                    effective_odds *= float(leg.get("book_odds") or 1.0)
            stake = float(slip.get("agent_stake_zar") or 0.0)
            slip["status"] = "SETTLED"
            slip["settled_at"] = ref_now.isoformat()
            slip["pnl_zar"] = round(stake * (effective_odds - 1.0), 2)
            settled_count += 1

        # Optional CLV calculation if closing odds provided
        if slip.get("status") == "SETTLED":
            clv_legs: List[float] = []
            for leg in legs:
                ck = f"{leg.get('fixture_id')}:{leg.get('market_code')}"
                if ck in closing_map and float(closing_map[ck]) > 1.0:
                    clv_legs.append(
                        ((float(leg["book_odds"]) / float(closing_map[ck])) - 1.0) * 100.0
                    )
            if clv_legs:
                slip["clv_pct"] = round(sum(clv_legs) / len(clv_legs), 2)

    if settled_count > 0:
        _recompute_agent_stats(store)
    return settled_count


def _existing_open_keys(store: Dict[str, Any]) -> set[Tuple[str, str, str]]:
    """Return (agent_slug, fixture_id, market_code) for existing active/settled slips to avoid dupes."""
    keys: set[Tuple[str, str, str]] = set()
    for slip in store.get("slips", []):
        slug = str(slip.get("agent_slug") or "")
        for leg in slip.get("legs") or []:
            keys.add((slug, str(leg.get("fixture_id") or ""), str(leg.get("market_code") or "")))
    return keys


def _try_sync_supabase_sweep(store: Dict[str, Any], new_slips: List[Dict[str, Any]]) -> None:
    """Best-effort sync to Supabase when configured; never fails local execution."""
    if not os.getenv("SUPABASE_SERVICE_ROLE_KEY", ""):
        return
    try:
        from core_agent.db.client import get_service_client

        sb = get_service_client()
        for agent in store.get("agents", {}).values():
            sb.table("ai_agents").upsert(
                {
                    "id": agent["id"],
                    "slug": agent["slug"],
                    "name": agent["name"],
                    "description": agent["description"],
                    "risk_profile": agent["risk_profile"],
                    "kelly_multiplier": agent["kelly_multiplier"],
                    "max_legs": agent["max_legs"],
                    "max_stake_pct": agent["max_stake_pct"],
                    "edge_min_pct": agent["edge_min_pct"],
                    "edge_max_pct": agent["edge_max_pct"],
                    "bankroll_balance": agent["bankroll_balance"],
                    "total_roi_pct": agent["total_roi_pct"],
                    "avg_clv_pct": agent["avg_clv_pct"],
                    "win_streak": agent["win_streak"],
                    "active": agent["active"],
                },
                on_conflict="slug",
            ).execute()

        for slip in new_slips:
            agent = store["agents"][slip["agent_slug"]]
            sb.table("agent_slips").upsert(
                {
                    "id": slip["id"],
                    "agent_id": agent["id"],
                    "status": slip["status"],
                    "slip_type": slip["slip_type"],
                    "combined_book_odds": slip["combined_book_odds"],
                    "combined_fair_odds": slip["combined_fair_odds"],
                    "net_ev_pct": slip["net_ev_pct"],
                    "recommended_kelly_pct": slip["recommended_kelly_pct"],
                    "agent_stake_zar": slip["agent_stake_zar"],
                    "reasoning_tags": slip["reasoning_tags"],
                    "locks_at": slip["locks_at"],
                    "settled_at": slip["settled_at"],
                    "pnl_zar": slip["pnl_zar"],
                },
                on_conflict="id",
            ).execute()
            for leg in slip.get("legs") or []:
                sb.table("agent_slip_legs").upsert(
                    {
                        "id": leg["id"],
                        "slip_id": slip["id"],
                        "fixture_id": leg["fixture_id"],
                        "league": leg["league"],
                        "home_team": leg["home_team"],
                        "away_team": leg["away_team"],
                        "market_code": leg["market_code"],
                        "market_key": leg["market_key"],
                        "selection_label": leg["selection_label"],
                        "book_odds": leg["book_odds"],
                        "fair_odds": leg["fair_odds"],
                        "edge_pct": leg["edge_pct"],
                        "kickoff_iso": leg["kickoff_iso"],
                        "result": leg["result"],
                    },
                    on_conflict="id",
                ).execute()
    except Exception as exc:
        logger.debug("Supabase sync skipped/unavailable: %r", exc)


def run_agent_sweep(
    fixtures: Sequence[Dict[str, Any]],
    *,
    results: Optional[Sequence[Dict[str, Any]]] = None,
    match_centers: Optional[Dict[str, Dict[str, Any]]] = None,
    odds_ticks_map: Optional[Dict[str, Sequence[Any]]] = None,
    closing_odds_map: Optional[Dict[str, float]] = None,
    store_path: Optional[Path] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Run lock -> settle -> generate new slips -> persist."""
    ref_now = _now_utc(now)
    store = load_store(store_path)

    locked = auto_lock_open_slips(store, now=ref_now)
    settled = 0
    if results:
        settled = settle_slips_from_results(
            store, results, closing_odds_map=closing_odds_map, now=ref_now
        )

    bankrolls = {
        slug: float(agent.get("bankroll_balance") or DEFAULT_AGENT_BANKROLL_ZAR)
        for slug, agent in store["agents"].items()
    }
    generated = build_agent_slips(
        fixtures,
        bankrolls=bankrolls,
        match_centers=match_centers,
        odds_ticks_map=odds_ticks_map,
        now=ref_now,
    )

    existing_keys = _existing_open_keys(store)
    # Total slate exposure already at risk (OPEN + LOCKED_LIVE) counts toward
    # the 8.0% per-agent cap so successive sweeps cannot stack past it.
    existing_exposure: Dict[str, float] = {}
    for existing in store.get("slips", []):
        if existing.get("status") in ("OPEN", "LOCKED_LIVE"):
            slug = str(existing.get("agent_slug") or "")
            existing_exposure[slug] = existing_exposure.get(slug, 0.0) + float(
                existing.get("recommended_kelly_pct") or 0.0
            )

    created_slips: List[Dict[str, Any]] = []
    for slug, slips in generated.items():
        new_for_agent: List[Dict[str, Any]] = []
        staged_keys: List[Tuple[str, str, str]] = []
        for slip in slips:
            leg_keys = [
                (slug, str(leg.get("fixture_id") or ""), str(leg.get("market_code") or ""))
                for leg in slip.get("legs") or []
            ]
            if any(k in existing_keys for k in leg_keys):
                continue
            if any(k in staged_keys for k in leg_keys):
                continue
            new_for_agent.append(slip)
            staged_keys.extend(leg_keys)
            existing_keys.update(leg_keys)

        if not new_for_agent:
            continue
        remaining = max(
            0.0, SLATE_EXPOSURE_CAP_PCT - existing_exposure.get(slug, 0.0)
        )
        if remaining <= 0.0:
            continue
        requested = sum(
            float(s.get("recommended_kelly_pct") or 0.0) for s in new_for_agent
        )
        if requested > remaining and requested > 0.0:
            scale = remaining / requested
            bankroll = float(
                bankrolls.get(slug, DEFAULT_AGENT_BANKROLL_ZAR)
            )
            for s in new_for_agent:
                scaled_pct = round(
                    float(s.get("recommended_kelly_pct") or 0.0) * scale, 4
                )
                s["recommended_kelly_pct"] = scaled_pct
                s["agent_stake_zar"] = round(bankroll * scaled_pct / 100.0, 2)

        for slip in new_for_agent:
            store["slips"].append(slip)
            created_slips.append(slip)

    store["last_sweep_at"] = ref_now.isoformat()
    save_store(store, store_path)
    _try_sync_supabase_sweep(store, created_slips)

    return {
        "ok": True,
        "locked": locked,
        "settled": settled,
        "created": len(created_slips),
        "last_sweep_at": store["last_sweep_at"],
    }


def build_feed_payload(store: Dict[str, Any]) -> Dict[str, Any]:
    """Format the 5 personas with stats and open/locked/recent settled slips."""
    slips_by_agent: Dict[str, List[Dict[str, Any]]] = {p.slug: [] for p in AGENT_PERSONAS}
    for slip in store.get("slips", []):
        slug = str(slip.get("agent_slug") or "")
        if slug in slips_by_agent:
            slips_by_agent[slug].append(slip)

    agents_out: List[Dict[str, Any]] = []
    for p in AGENT_PERSONAS:
        agent_rec = dict(store.get("agents", {}).get(p.slug) or _default_agent_record(p))
        agent_slips = slips_by_agent.get(p.slug, [])
        open_slips = [s for s in agent_slips if s.get("status") == "OPEN"]
        locked_slips = [s for s in agent_slips if s.get("status") == "LOCKED_LIVE"]
        settled_slips = [
            s for s in agent_slips if s.get("status") in ("SETTLED", "VOID")
        ][-10:]
        agent_rec["open_slips"] = open_slips
        agent_rec["locked_slips"] = locked_slips
        agent_rec["recent_settled_slips"] = settled_slips
        agents_out.append(agent_rec)

    return {
        "ok": True,
        "agents": agents_out,
        "last_sweep_at": store.get("last_sweep_at"),
    }


def record_user_copied_slip(
    agent_slip_id: str,
    user_bankroll_zar: float,
    *,
    user_id: str = "anonymous",
    store_path: Optional[Path] = None,
    now: Optional[datetime] = None,
) -> Optional[Dict[str, Any]]:
    """Record a user copying an agent slip with bankroll-scaled stake."""
    ref_now = _now_utc(now)
    store = load_store(store_path)
    target_slip = next(
        (s for s in store.get("slips", []) if s.get("id") == agent_slip_id), None
    )
    if target_slip is None:
        return None

    kelly_pct = float(target_slip.get("recommended_kelly_pct") or 0.0)
    scaled_stake_zar = round(float(user_bankroll_zar) * kelly_pct / 100.0, 2)
    copied = {
        "id": str(uuid.uuid4()),
        "user_id": user_id,
        "agent_slip_id": agent_slip_id,
        "agent_slug": target_slip.get("agent_slug"),
        "user_bankroll_zar": round(float(user_bankroll_zar), 2),
        "recommended_kelly_pct": kelly_pct,
        "scaled_stake_zar": scaled_stake_zar,
        "created_at": ref_now.isoformat(),
    }
    store.setdefault("copied_slips", []).append(copied)
    save_store(store, store_path)

    if os.getenv("SUPABASE_SERVICE_ROLE_KEY", "") and user_id != "anonymous":
        try:
            from core_agent.db.client import get_service_client

            get_service_client().table("user_copied_slips").insert(
                {
                    "id": copied["id"],
                    "user_id": user_id,
                    "agent_slip_id": agent_slip_id,
                    "user_bankroll_zar": copied["user_bankroll_zar"],
                    "scaled_stake_zar": scaled_stake_zar,
                }
            ).execute()
        except Exception as exc:
            logger.debug("Supabase copied_slip insert skipped: %r", exc)

    return copied
