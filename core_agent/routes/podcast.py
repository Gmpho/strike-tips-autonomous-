"""Swarm Podcast API routes — persistent episode library, script generation, and autonomous daily runs."""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel

from core_agent.services.podcast_service import (
    gather_swarm_pdf_and_scan_context,
    generate_daily_autonomous_podcast,
    generate_podcast_script,
    load_episodes,
    save_episode,
)

logger = logging.getLogger("podcast-routes")

router = APIRouter(prefix="/api/podcast", tags=["podcast"])


def _optional_user_id(authorization: Optional[str]) -> Optional[str]:
    """Best-effort user identity for scoping custom podcasts. Never raises."""
    if not authorization:
        return None
    try:
        from core_agent.routes.league import _user_from_token

        uid, _name, _avatar = _user_from_token(authorization)
        return uid
    except Exception:
        return None


class GeneratePodcastRequest(BaseModel):
    track: str = "Kenilworth"
    raceNumber: str = "Race 7"
    topic: str = "Feature Value Edge & Exotic Bankroll Permutations"
    engine: str = "gemini"
    runners: List[Dict[str, Any]] = []
    distanceM: Optional[int] = None
    raceTime: Optional[str] = None
    save: bool = True


class SaveEpisodeRequest(BaseModel):
    episode: Dict[str, Any]
    kind: str = "manual"
    regions: Optional[List[str]] = None


@router.get("/episodes")
async def get_podcast_episodes(authorization: Optional[str] = Header(None)):
    """Return autonomous episodes (global) and this user's own custom episodes."""
    episodes = load_episodes()
    uid = _optional_user_id(authorization)
    visible = []
    for ep in episodes:
        kind = str(ep.get("kind") or "manual")
        if kind == "autonomous":
            visible.append(ep)
            continue
        owner = ep.get("owner_user_id")
        # Custom/manual episodes are private to their creator.
        if uid and owner and str(owner) == str(uid):
            visible.append(ep)
    return {"episodes": visible, "count": len(visible)}


@router.get("/context")
async def get_podcast_context(track: Optional[str] = None, raceNumber: Optional[str] = None):
    """Return cached SA/UK PDF form, Daily Tipping Sheet, Telegram scan, and ATR signals."""
    return gather_swarm_pdf_and_scan_context(track=track, race_number=raceNumber)


@router.post("/episodes")
async def save_podcast_episode(req: SaveEpisodeRequest, authorization: Optional[str] = Header(None)):
    """Persist an episode created via the edge function or client."""
    if not req.episode or not req.episode.get("dialogue"):
        raise HTTPException(status_code=400, detail="Episode with dialogue is required.")
    owner = _optional_user_id(authorization)
    saved = save_episode(req.episode, kind=req.kind, regions=req.regions, owner_user_id=owner)
    return {"saved": True, "episode": saved}


@router.post("/generate")
async def generate_podcast_endpoint(req: GeneratePodcastRequest, authorization: Optional[str] = Header(None)):
    """Generate a Swarm Podcast episode (Gemini 3.8 Flash / Gemma 4 / Groq) and persist it."""
    try:
        episode = await generate_podcast_script(
            track=req.track,
            race_number=req.raceNumber,
            topic=req.topic,
            runners=req.runners,
            engine=req.engine,
        )
        if req.save:
            owner = _optional_user_id(authorization)
            episode = save_episode(episode, kind="manual", owner_user_id=owner)
        return episode
    except Exception as exc:
        logger.exception("Podcast generation failed")
        raise HTTPException(status_code=500, detail=str(exc))


@router.post("/autonomous/run")
async def trigger_autonomous_podcast(force: bool = False):
    """Trigger today's autonomous SA + UK + USA (or UK + USA on SA dark days) podcast."""
    try:
        ep = await generate_daily_autonomous_podcast(force=force)
        if ep is None:
            return {"generated": False, "reason": "No SA/UK/USA races available in snapshot"}
        return {"generated": True, "episode": ep}
    except Exception as exc:
        logger.exception("Autonomous podcast generation failed")
        raise HTTPException(status_code=500, detail=str(exc))
