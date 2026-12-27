"""AI Football Copy-Agents API routes.

Mounted under ``/api/football`` in ``core_agent/routes/football.py``:
- ``GET  /api/football/agents/feed`` — 5 personas with ROI, CLV, win_streak & slips
- ``POST /api/football/agents/copy`` — record user copy with bankroll-scaled stake
- ``POST /api/football/agents/run``  — trigger sweep + auto-lock + auto-settle
"""

from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from core_agent.skills.football.copy_agents import (
    AgentStoreReadError,
    auto_lock_open_slips,
    build_feed_payload,
    load_store,
    record_user_copied_slip,
    run_agent_sweep,
    save_store,
)
from core_agent.skills.football.sources import fetch_all_fixtures, fetch_recent_results

logger = logging.getLogger("football-agents-routes")

router = APIRouter(prefix="/agents", tags=["football-agents"])

_SWEEP_CACHE_TTL_SECONDS = 300


class CopySlipRequest(BaseModel):
    agent_slip_id: str = Field(..., min_length=1, max_length=128)
    user_bankroll_zar: float = Field(..., gt=0.0)
    user_id: Optional[str] = Field(default=None, max_length=128)


class RunAgentsRequest(BaseModel):
    fixtures: Optional[List[Dict[str, Any]]] = None
    results: Optional[List[Dict[str, Any]]] = None


def _is_sweep_stale(last_sweep_at: Optional[str], now: datetime) -> bool:
    if not last_sweep_at:
        return True
    try:
        dt = datetime.fromisoformat(str(last_sweep_at).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return (now - dt.astimezone(timezone.utc)).total_seconds() >= _SWEEP_CACHE_TTL_SECONDS
    except Exception:
        return True


def _resolve_user_id(authorization: Optional[str], body_user_id: Optional[str]) -> str:
    if authorization:
        try:
            from core_agent.routes.telegram_link import _user_id_from_token

            return _user_id_from_token(authorization)
        except Exception:
            pass
    return (body_user_id or "").strip() or "anonymous"


async def _load_store_async() -> Dict[str, Any]:
    """Load the store off the event loop (includes blocking Modal volume reload)."""
    try:
        return await asyncio.to_thread(load_store)
    except AgentStoreReadError as exc:
        raise HTTPException(
            status_code=503,
            detail="Agent store temporarily unreadable — try again shortly.",
        ) from exc


@router.get("/feed")
async def get_agents_feed():
    """Return the 5 AI copy-agent personas with ROI, CLV, win_streak, and slips."""
    now = datetime.now(timezone.utc)
    store = await _load_store_async()

    if _is_sweep_stale(store.get("last_sweep_at"), now):
        try:
            fx_payload = await fetch_all_fixtures(include_prices=True)
            fixtures = fx_payload.get("fixtures") or []
            results: List[Dict[str, Any]] = []
            try:
                res_payload = await fetch_recent_results(days_back=3)
                results = res_payload.get("results") or []
            except Exception as exc:
                logger.warning("fetch_recent_results failed during feed sweep: %r", exc)
            if fixtures or results:
                await asyncio.to_thread(
                    run_agent_sweep, fixtures, results=results, now=now
                )
                store = await _load_store_async()
        except HTTPException:
            raise
        except Exception as exc:
            logger.warning("Background agent feed sweep skipped: %r", exc)

    if auto_lock_open_slips(store, now=now) > 0:
        await asyncio.to_thread(save_store, store)

    return build_feed_payload(store)


@router.post("/copy")
async def copy_agent_slip(
    body: CopySlipRequest,
    authorization: Optional[str] = Header(default=None),
):
    """Record a copied slip and return bankroll-scaled stake in ZAR."""
    user_id = _resolve_user_id(authorization, body.user_id)
    try:
        copied = await asyncio.to_thread(
            record_user_copied_slip,
            agent_slip_id=body.agent_slip_id,
            user_bankroll_zar=body.user_bankroll_zar,
            user_id=user_id,
        )
    except AgentStoreReadError as exc:
        raise HTTPException(
            status_code=503,
            detail="Agent store temporarily unreadable — try again shortly.",
        ) from exc
    if copied is None:
        raise HTTPException(status_code=404, detail="Agent slip not found.")
    return {
        "ok": True,
        "scaled_stake_zar": copied["scaled_stake_zar"],
        "copied_slip": copied,
    }


@router.post("/run")
async def run_agents_cycle(
    body: Optional[RunAgentsRequest] = None,
    x_api_key: Optional[str] = Header(default=None),
):
    """Trigger agent sweep + auto-lock + auto-settle.

    Gated by ``x-api-key`` when ``STRIKE_TIPS_API_KEY`` is configured; open in dev otherwise.
    """
    expected_key = os.getenv("STRIKE_TIPS_API_KEY", "").strip()
    if expected_key and x_api_key != expected_key:
        raise HTTPException(status_code=401, detail="Invalid or missing x-api-key")

    fixtures: List[Dict[str, Any]] = []
    results: List[Dict[str, Any]] = []

    if body and body.fixtures is not None:
        fixtures = body.fixtures
    else:
        try:
            fx_payload = await fetch_all_fixtures(include_prices=True)
            fixtures = fx_payload.get("fixtures") or []
        except Exception as exc:
            logger.warning("fetch_all_fixtures failed during /agents/run: %r", exc)

    if body and body.results is not None:
        results = body.results
    else:
        try:
            res_payload = await fetch_recent_results(days_back=3)
            results = res_payload.get("results") or []
        except Exception as exc:
            logger.warning("fetch_recent_results failed during /agents/run: %r", exc)

    try:
        summary = await asyncio.to_thread(run_agent_sweep, fixtures, results=results)
    except AgentStoreReadError as exc:
        raise HTTPException(
            status_code=503,
            detail="Agent store temporarily unreadable — try again shortly.",
        ) from exc
    store_after = await _load_store_async()
    feed = build_feed_payload(store_after)
    return {
        **summary,
        "agents": feed["agents"],
    }
