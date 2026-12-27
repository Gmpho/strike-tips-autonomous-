"""Paid Football API routes for Strike Tips.

Auth model:
- Public teaser: GET /api/football/fixtures, /results, /standings, /free-pick
- Paid routes:   Supabase Bearer JWT + active ``premium_entitlements`` row
                 (``football`` or ``pro_bundle``) — never trust client flags.
- Webhook:       POST /api/football/webhooks/paystack verified via HMAC-SHA512
                 using PAYSTACK_SECRET_KEY (fails closed if unset or invalid).

Data sources (real, no mock):
- Betway ZA public feeds (fixtures + odds) — primary
- ESPN public APIs (standings + scoreboard results/stats) — enrichment/fallback
"""

from __future__ import annotations

import logging
import os
from dataclasses import asdict
from typing import Dict, List, Optional

from fastapi import APIRouter, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field

from core_agent.routes.football_agents import router as agents_router
from core_agent.skills.football.alerts import evaluate_alert_rules
from core_agent.skills.football.entitlements import (
    has_active_entitlement,
    parse_paystack_event,
    verify_paystack_signature,
)
from core_agent.skills.football.models import (
    AlertRule,
    Fixture,
    FootballLeague,
    FootballMarket,
    MarketOdds,
    TeamStrength,
)
from core_agent.skills.football.poisson import evaluate_fixture
from core_agent.skills.football.sources import (
    DEFAULT_LEAGUES,
    fetch_all_fixtures,
    fetch_event_full_markets,
    fetch_match_center,
    fetch_recent_results,
    fetch_standings_payload,
    fetch_team_form_batch,
)

logger = logging.getLogger("football-routes")

router = APIRouter(prefix="/api/football", tags=["football"])
router.include_router(agents_router)


class StrengthIn(BaseModel):
    attack: float = Field(..., gt=0.0, le=5.0)
    defense: float = Field(..., gt=0.0, le=5.0)


class FixtureIn(BaseModel):
    fixture_id: str = Field(..., min_length=1, max_length=128)
    league: FootballLeague
    home_team: str = Field(..., min_length=1, max_length=120)
    away_team: str = Field(..., min_length=1, max_length=120)
    kickoff_iso: str = Field(..., min_length=1, max_length=64)
    home_strength: StrengthIn
    away_strength: StrengthIn
    league_avg_goals: float = Field(default=2.65, gt=0.5, le=6.0)
    home_advantage: float = Field(default=1.18, gt=0.5, le=2.0)
    dixon_coles_rho: float = Field(default=-0.05, ge=-0.25, le=0.25)
    is_live: bool = False
    minute: int = Field(default=0, ge=0, le=130)
    home_score: int = Field(default=0, ge=0, le=30)
    away_score: int = Field(default=0, ge=0, le=30)
    shots_on_target_home: int = Field(default=0, ge=0, le=60)
    shots_on_target_away: int = Field(default=0, ge=0, le=60)


class EvaluateRequest(BaseModel):
    fixture: FixtureIn
    bookmaker: str = Field(default="consensus", min_length=1, max_length=64)
    odds: Dict[FootballMarket, float] = Field(..., min_length=1)


class AlertRuleIn(BaseModel):
    rule_id: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=120)
    min_edge_pct: float = Field(default=5.0, ge=0.0, le=50.0)
    min_minute: int = Field(default=0, ge=0, le=130)
    max_minute: int = Field(default=95, ge=0, le=130)
    require_tied: bool = False
    min_total_shots_on_target: int = Field(default=0, ge=0, le=60)
    markets: List[FootballMarket] = Field(default_factory=list)
    leagues: List[FootballLeague] = Field(default_factory=list)


class AlertCheckRequest(BaseModel):
    items: List[EvaluateRequest] = Field(..., min_length=1, max_length=50)
    rules: List[AlertRuleIn] = Field(..., min_length=1, max_length=25)


def _to_fixture(data: FixtureIn) -> Fixture:
    return Fixture(
        fixture_id=data.fixture_id,
        league=data.league,
        home_team=data.home_team,
        away_team=data.away_team,
        kickoff_iso=data.kickoff_iso,
        home_strength=TeamStrength(
            attack=data.home_strength.attack,
            defense=data.home_strength.defense,
        ),
        away_strength=TeamStrength(
            attack=data.away_strength.attack,
            defense=data.away_strength.defense,
        ),
        league_avg_goals=data.league_avg_goals,
        home_advantage=data.home_advantage,
        dixon_coles_rho=data.dixon_coles_rho,
        is_live=data.is_live,
        minute=data.minute,
        home_score=data.home_score,
        away_score=data.away_score,
        shots_on_target_home=data.shots_on_target_home,
        shots_on_target_away=data.shots_on_target_away,
    )


def _require_football_entitlement(authorization: Optional[str]) -> str:
    """Verify Supabase JWT and confirm active ``football`` or ``pro_bundle`` access."""
    from core_agent.routes.telegram_link import _user_id_from_token

    user_id = _user_id_from_token(authorization)
    if not has_active_entitlement(user_id, feature="football"):
        raise HTTPException(
            status_code=402,
            detail="Active Football Pro entitlement required.",
        )
    return user_id


def _resolve_leagues(league: Optional[str]) -> Optional[List[FootballLeague]]:
    if not league or league.upper() in {"ALL", "*"}:
        return None
    parts = [p.strip().upper() for p in league.split(",") if p.strip()]
    resolved: List[FootballLeague] = []
    for p in parts:
        try:
            resolved.append(FootballLeague(p))
        except Exception:
            continue
    return resolved or None


def _load_fixtures_db(league: Optional[str], limit: int) -> List[dict]:
    from core_agent.db.client import get_service_client

    query = (
        get_service_client()
        .table("football_fixtures")
        .select(
            "fixture_id,league,home_team,away_team,kickoff_iso,status,"
            "home_score,away_score,home_form_json,away_form_json"
        )
        .order("kickoff_iso", desc=False)
        .limit(limit)
    )
    if league:
        query = query.eq("league", league.upper())
    res = query.execute()
    return list(getattr(res, "data", None) or [])


@router.get("/fixtures")
async def list_fixtures(
    league: Optional[str] = Query(default=None, max_length=64),
    limit: int = Query(default=200, ge=1, le=500),
    source: str = Query(default="live", pattern="^(live|db)$"),
    include_prices: bool = Query(default=True),
):
    """Public fixtures feed (real Betway ZA odds + ESPN standings enrichment)."""
    if source == "db":
        try:
            rows = _load_fixtures_db(league, limit)
        except Exception as exc:
            logger.warning("fixtures DB lookup unavailable: %r", exc)
            return {"fixtures": [], "source": "db", "note": "Football DB not configured yet."}
        return {"fixtures": rows[:limit], "source": "db"}

    try:
        leagues = _resolve_leagues(league)
        payload = await fetch_all_fixtures(leagues=leagues, include_prices=include_prices)
        # Trim to limit while preserving per-league structure.
        fixtures = (payload.get("fixtures") or [])[:limit]
        payload["fixtures"] = fixtures
        payload["count"] = len(fixtures)
        return payload
    except Exception as exc:
        logger.exception("live fixtures failed: %r", exc)
        # Honest empty response (never mock data).
        return {
            "ok": False,
            "fixtures": [],
            "leagues": [],
            "source": "live",
            "error": "Football feed temporarily unavailable.",
        }


@router.get("/results")
async def list_results(
    league: Optional[str] = Query(default=None, max_length=64),
    days: int = Query(default=5, ge=1, le=14),
    limit: int = Query(default=60, ge=1, le=200),
):
    """Public recent results feed (real ESPN scoreboard data)."""
    try:
        leagues = _resolve_leagues(league)
        payload = await fetch_recent_results(leagues=leagues, days_back=days)
        payload["results"] = (payload.get("results") or [])[:limit]
        payload["count"] = len(payload["results"])
        return payload
    except Exception as exc:
        logger.exception("results fetch failed: %r", exc)
        return {"ok": False, "results": [], "source": "espn_scoreboard", "error": "Results temporarily unavailable."}


@router.get("/standings")
async def list_standings(
    league: Optional[str] = Query(default=None, max_length=64),
):
    """Public standings feed (real ESPN standings)."""
    try:
        leagues = _resolve_leagues(league)
        return await fetch_standings_payload(leagues=leagues)
    except Exception as exc:
        logger.exception("standings fetch failed: %r", exc)
        return {"ok": False, "standings": [], "source": "espn_standings", "error": "Standings temporarily unavailable."}


@router.get("/match-center")
async def get_match_center(
    league: str = Query(..., min_length=2, max_length=20),
    home: str = Query(..., min_length=1, max_length=120),
    away: str = Query(..., min_length=1, max_length=120),
    kickoff: str = Query(default="", max_length=64),
):
    """Public match-center details (real ESPN summary: stats/timeline/lineups)."""
    try:
        lg = FootballLeague(league.upper())
    except Exception:
        return {"ok": False, "error": f"Unknown league '{league}'."}
    try:
        return await fetch_match_center(lg, home=home, away=away, kickoff_iso=kickoff)
    except Exception as exc:
        logger.warning("match-center failed for %s %s v %s: %r", league, home, away, exc)
        return {"ok": False, "source": "espn_summary", "error": "Match center temporarily unavailable."}


@router.get("/event-markets")
async def get_event_markets(
    league: str = Query(..., min_length=2, max_length=20),
    fixture_id: str = Query(..., min_length=1, max_length=64),
    home: str = Query(default="", max_length=120),
    away: str = Query(default="", max_length=120),
):
    """Public lazy-loaded full market board grouped into 10 categories."""
    try:
        lg = FootballLeague(league.upper())
    except Exception:
        return {"ok": False, "markets": [], "error": f"Unknown league '{league}'."}
    try:
        return await fetch_event_full_markets(lg, fixture_id, home=home, away=away)
    except Exception as exc:
        logger.warning("event-markets failed for %s %s: %r", league, fixture_id, exc)
        return {
            "ok": False,
            "fixtureId": fixture_id,
            "markets": [],
            "error": "Full market board temporarily unavailable.",
        }


@router.get("/team-form")
async def get_team_form(
    pairs: Optional[str] = Query(
        default=None,
        max_length=2500,
        description="Semicolon-separated LEAGUE|Home|Away entries (max 16).",
    ),
    league: Optional[str] = Query(default=None, max_length=20),
    home: Optional[str] = Query(default=None, max_length=120),
    away: Optional[str] = Query(default=None, max_length=120),
):
    """Public real last-5 form, active streak, and H2H from ESPN team schedules."""
    resolved: list[tuple[FootballLeague, str, str]] = []
    if pairs:
        for raw_item in pairs.split(";"):
            parts = [p.strip() for p in raw_item.split("|")]
            if len(parts) != 3 or not parts[1] or not parts[2]:
                continue
            try:
                lg = FootballLeague(parts[0].upper())
            except Exception:
                continue
            resolved.append((lg, parts[1], parts[2]))
            if len(resolved) >= 16:
                break
    elif league and home and away:
        try:
            lg = FootballLeague(league.upper())
            resolved.append((lg, home.strip(), away.strip()))
        except Exception:
            return {"ok": False, "pairs": [], "error": f"Unknown league '{league}'."}

    if not resolved:
        return {"ok": True, "source": "espn_team_schedule", "pairs": [], "count": 0}

    try:
        return await fetch_team_form_batch(resolved)
    except Exception as exc:
        logger.warning("team-form fetch failed: %r", exc)
        return {
            "ok": False,
            "source": "espn_team_schedule",
            "pairs": [],
            "error": "Team form temporarily unavailable.",
        }


@router.get("/free-pick")
async def get_free_pick():
    """Public daily free value pick (honest null when none is published)."""
    try:
        from core_agent.db.client import get_service_client

        res = (
            get_service_client()
            .table("football_edges")
            .select(
                "fixture_id,market,bookmaker,book_odds,fair_odds,edge,"
                "confidence,created_at"
            )
            .eq("is_free_pick", True)
            .order("created_at", desc=True)
            .limit(1)
            .execute()
        )
        rows = getattr(res, "data", None) or []
        return {"free_pick": rows[0] if rows else None}
    except Exception as exc:
        logger.warning("free-pick lookup unavailable: %r", exc)
        return {"free_pick": None}


@router.get("/entitlement")
async def check_entitlement(authorization: Optional[str] = Header(default=None)):
    """Check whether the signed-in caller has active Football Pro access."""
    from core_agent.routes.telegram_link import _user_id_from_token

    user_id = _user_id_from_token(authorization)
    return {"feature": "football", "active": has_active_entitlement(user_id, "football")}


@router.post("/evaluate")
async def evaluate_fixture_edges(
    body: EvaluateRequest,
    authorization: Optional[str] = Header(default=None),
):
    """Paid endpoint: Dixon-Coles Poisson fair odds, edge %, and Half-Kelly stake."""
    _require_football_entitlement(authorization)
    fixture = _to_fixture(body.fixture)
    odds = MarketOdds(prices=body.odds, bookmaker=body.bookmaker)
    evals = evaluate_fixture(fixture, odds)
    return {
        "fixture_id": fixture.fixture_id,
        "evaluations": [
            {
                **asdict(item),
                "market": item.market.value,
                "confidence": item.confidence.value,
            }
            for item in evals
        ],
    }


@router.post("/alerts/check")
async def check_alerts(
    body: AlertCheckRequest,
    authorization: Optional[str] = Header(default=None),
):
    """Paid endpoint: evaluate Touchline-style alert rules on fixture snapshots."""
    _require_football_entitlement(authorization)
    fixtures: List[Fixture] = []
    edges_map: Dict[str, list] = {}
    for item in body.items:
        fixture = _to_fixture(item.fixture)
        fixtures.append(fixture)
        edges_map[fixture.fixture_id] = evaluate_fixture(
            fixture,
            MarketOdds(prices=item.odds, bookmaker=item.bookmaker),
        )
    rules = [
        AlertRule(
            rule_id=r.rule_id,
            name=r.name,
            min_edge_pct=r.min_edge_pct,
            min_minute=r.min_minute,
            max_minute=r.max_minute,
            require_tied=r.require_tied,
            min_total_shots_on_target=r.min_total_shots_on_target,
            markets=tuple(r.markets),
            leagues=tuple(r.leagues),
        )
        for r in body.rules
    ]
    alerts = evaluate_alert_rules(fixtures, rules, edges_map)
    return {
        "alerts": [
            {
                **asdict(alert),
                "league": alert.league.value,
                "market": alert.market.value if alert.market else None,
            }
            for alert in alerts
        ]
    }


@router.post("/webhooks/paystack")
async def paystack_webhook(
    request: Request,
    x_paystack_signature: Optional[str] = Header(default=None),
):
    """Verify Paystack HMAC-SHA512 webhook and upsert ``premium_entitlements``."""
    if not os.getenv("PAYSTACK_SECRET_KEY", ""):
        raise HTTPException(status_code=503, detail="Payment webhook not configured")

    raw_body = await request.body()
    if not verify_paystack_signature(raw_body, x_paystack_signature):
        raise HTTPException(status_code=401, detail="Invalid webhook signature")

    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON payload")

    update = parse_paystack_event(payload)
    if update is None:
        return {"ok": True, "ignored": True}

    try:
        from core_agent.db.client import get_service_client

        get_service_client().table("premium_entitlements").upsert(
            update,
            on_conflict="user_id,feature",
        ).execute()
    except Exception as exc:
        logger.error("entitlement upsert failed: %r", exc)
        raise HTTPException(status_code=500, detail="Failed to persist entitlement")

    return {"ok": True, "feature": update["feature"], "status": update["status"]}
