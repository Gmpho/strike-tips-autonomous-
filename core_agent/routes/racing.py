"""
Strike Tips - Racing Routes
API endpoints for scanning tracks and gathering racing intelligence.
"""

import os
import asyncio
import time
from fastapi import APIRouter, HTTPException, Query
from typing import List, Optional
import logging
from core_agent.services.racing_service import RacingService
from core_agent.config.settings import TRACKS
from core_agent.config.paths import DATA_DIR, ATR_RESULTS_PATH, ATR_MOVERS_PATH, ATR_PREDICTOR_PATH
from core_agent.core.strike_brain import brain
from datetime import date, timedelta
import json

logger = logging.getLogger("racing-routes")

router = APIRouter(prefix="/api", tags=["racing"])
racing_service = RacingService()

ALLOWED_TRACKS = {
    "turffontein", "vaal", "fairview", "scottsville", "kenilworth",
    "durbanville", "greyville", "flamingo", "flamingopark", "scottburgh"
}


def _validate_track(track: str) -> str:
    clean = track.lower().replace(" ", "").replace("/", "").replace("..", "")
    if clean not in ALLOWED_TRACKS:
        raise HTTPException(status_code=400, detail=f"Unknown track: {track}")
    return clean


@router.get("/tracks")
async def get_tracks():
    """Get all supported tracks and dynamic today's schedule"""
    try:
        active_tracks = []
        if brain.strike and brain.strike.scraper:
            active = brain.strike.scraper.get_active_tracks()
            active_tracks = [t.lower() for t in active]
        else:
            active_tracks = ["turffontein"]
        return {"tracks": TRACKS, "today_tracks": active_tracks}
    except Exception as e:
        print(f"[WARN] Dynamic track discovery failed: {e}")
        return {"tracks": TRACKS, "today_tracks": ["turffontein"]}


from datetime import date, timedelta, datetime
import pytz


@router.get("/scan_all")
async def scan_all(days_ahead: int = 0):
    """Scan all tracks with local SAST date."""
    sa_tz = pytz.timezone("Africa/Johannesburg")
    today_local = datetime.now(sa_tz).date()
    target_date = (today_local + timedelta(days=days_ahead)).isoformat()
    results = {}

    try:
        active_tracks = brain.strike.scraper.get_active_tracks()
        print(
            f"[SCAN] Found {len(active_tracks)} active tracks for {target_date}: {active_tracks}"
        )
    except Exception as e:
        print(f"[ERR] Dynamic track discovery failed: {e}")
        active_tracks = list(TRACKS.keys())

    for track in active_tracks:
        try:
            results[track] = await racing_service.scan_and_analyze(
                track, date_str=target_date
            )
        except Exception as e:
            print(f"Error scanning {track}: {e}")
            results[track] = []

    return {"date": target_date, "results": results}


@router.get("/scan/{track}")
async def scan_track(track: str):
    """Scan a specific track and analyze races."""
    track_clean = _validate_track(track)
    try:
        results = await racing_service.scan_and_analyze(track_clean)
        return {"track": track_clean, "results": results}
    except Exception as e:
        logger.error(f"Failed to scan track {track_clean}: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to scan track: {e}")


@router.get("/racing/intelligence")
async def get_racing_intelligence(
    track: str = "Turffontein",
    intelligence_type: str = "Computaform SA",
    date: Optional[str] = None,
):
    """Get PDF racing intelligence directly."""
    track_clean = _validate_track(track)
    try:
        data = await racing_service.get_intelligence(track_clean, intelligence_type, date)
        return {"success": True, "data": data}
    except Exception as e:
        return {"success": False, "error": "Failed to retrieve intelligence"}


@router.get("/racing/analyze/{track}/{race_number}")
async def analyze_specific_race(track: str, race_number: int):
    """Trigger the AI Agent to evaluate a specific race for value."""
    track_clean = _validate_track(track)
    try:
        result = await brain.strike.evaluate_race(track_clean, race_number)
        return {"success": True, "result": result}
    except Exception as e:
        return {"success": False, "error": "Failed to analyze race"}


@router.get("/racing/market-movers")
async def get_market_movers():
    """Return latest market movers from ATR disk snapshot."""
    p = ATR_MOVERS_PATH
    if p.exists():
        data = json.loads(p.read_text())
        return data.get("movers", [])
    return []


@router.get("/racing/predictor")
async def get_predictor():
    """Return latest AI predictions from ATR disk snapshot."""
    p = ATR_PREDICTOR_PATH
    if p.exists():
        data = json.loads(p.read_text())
        return data.get("predictions", [])
    return []


@router.get("/racing/predictor/status")
async def get_predictor_status():
    """Diagnostic for the ATR predictor feed.

    Returns last success / last attempt timestamps, the last failure reason (if
    any), the prediction count, and a `stale` flag. The predictor feed used to
    fail silently (empty scrape / timeout / throttle) and leave the snapshot
    frozen with only a debug log; this endpoint makes that visible.
    """
    p = ATR_PREDICTOR_PATH
    if not p.exists():
        return {"exists": False, "count": 0, "last_success": None,
                "last_attempt": None, "last_error": "snapshot missing",
                "stale": True}
    try:
        data = json.loads(p.read_text())
    except Exception as exc:
        return {"exists": True, "count": 0, "last_success": None,
                "last_attempt": None, "last_error": f"unreadable: {exc}",
                "stale": True}
    preds = data.get("predictions") or []
    last_success = data.get("timestamp")
    last_attempt = data.get("last_attempt") or last_success
    last_error = data.get("last_error")
    stale = True
    if last_success:
        try:
            age = (datetime.now() - datetime.fromisoformat(last_success)).total_seconds()
            stale = age > 3 * 3600
        except Exception:
            stale = True
    return {
        "exists": True,
        "count": len(preds),
        "last_success": last_success,
        "last_attempt": last_attempt,
        "last_error": last_error,
        "stale": stale,
    }


@router.get("/racing/results")
async def get_results():
    """Return latest race results from ATR disk snapshot."""
    p = ATR_RESULTS_PATH
    if p.exists():
        data = json.loads(p.read_text())
        return data.get("results", [])
    return []


@router.get("/racing/exotics")
async def get_latest_exotics():
    """Return latest computed exotic plays from exotics_latest.json.

    serve_api containers never idle, so their volume mount stays at the
    snapshot taken at boot; the scan writes this file from a sibling
    container (Oct-2026: the 09:30 value plays never reached the HUD while
    the volume itself was current). Pull fresh state first.
    """
    try:
        from core_agent.core.volume_sync import sync_volume
        await asyncio.to_thread(sync_volume, 15)
    except Exception as e:
        logger.debug(f"Volume sync skipped for exotics: {e}")
    path = str(DATA_DIR / "exotics_latest.json")
    if os.path.exists(path):
        with open(path, "r") as f:
            return json.load(f)
    return []


def _normalize_enrichment_track(track: str) -> str:
    """Normalize track name for Computaform cache lookup & harvesting."""
    import re

    raw = (track or "").strip()
    if not raw or ".." in raw or "/" in raw or "\\" in raw:
        raise HTTPException(status_code=400, detail=f"Invalid track: {track}")
    cleaned = raw.lower()
    cleaned = re.sub(r"\((uk|ire|fra|usa|aus|sa|ex)\)", "", cleaned)
    for prefix in ("hollywoodbets ",):
        if cleaned.startswith(prefix):
            cleaned = cleaned[len(prefix):]
    for suffix in (" polytrack", " standside", " inside", " summer", " winter", " park"):
        if cleaned.endswith(suffix) and cleaned not in ("flamingo park", "flamingopark", "kempton park"):
            cleaned = cleaned[: -len(suffix)]
    cleaned = re.sub(r"[^a-z0-9_ -]", "", cleaned).strip()
    if not cleaned:
        raise HTTPException(status_code=400, detail=f"Invalid track: {track}")
    return cleaned


def _format_enrichment_payload(payload: dict, fallback_date: str) -> dict:
    """Format a PDFHarvester payload into the /api/racing/pdf-enrichment contract."""
    races_out = {}
    for rn, rdata in (payload.get("races") or {}).items():
        if not isinstance(rdata, dict):
            continue
        races_out[str(rn)] = {
            "top_speed_horse": rdata.get("top_speed_horse"),
            "top_cform": rdata.get("top_cform") or [],
            "cform_ratings": rdata.get("cform_ratings") or [],
            "cf_speed_ratings": rdata.get("cf_speed_ratings") or [],
            "top_1st3_this_dc": rdata.get("top_1st3_this_dc") or [],
            "top_1st3_at_track": rdata.get("top_1st3_at_track") or [],
            "best_vs_ave_this_dc": rdata.get("best_vs_ave_this_dc") or [],
            "best_weighted": rdata.get("best_weighted") or [],
            "tipster": rdata.get("tipster"),
            "draw_bias": rdata.get("draw_bias"),
            "wins_runs_from_draw": rdata.get("wins_runs_from_draw") or [],
            "collateral_formlines": rdata.get("collateral_formlines") or [],
            "down_in_class": rdata.get("down_in_class"),
            "betting": rdata.get("betting"),
        }

    runners_out = {}
    for runner in payload.get("runners") or []:
        if not isinstance(runner, dict):
            continue
        rn = runner.get("race_number")
        name = str(runner.get("name") or "").strip()
        if rn is None or not name:
            continue
        key = f"{rn}::{name.upper()}"
        runners_out[key] = {
            "speed_rating": runner.get("speed_rating"),
            "cf_rating": runner.get("cf_rating"),
            "hr": runner.get("hr"),
            "jockey_win_pct": runner.get("jockey_win_pct"),
            "trainer_win_pct": runner.get("trainer_win_pct"),
            "jt_stat": runner.get("jt_stat"),
            "jockey_stats": runner.get("jockey_stats"),
            "trainer_stats": runner.get("trainer_stats"),
            "pdf_comment": runner.get("pdf_comment"),
        }

    return {
        "available": True,
        "source_pdf": payload.get("source") or "Computaform SA",
        "meeting_date": payload.get("meeting_date") or payload.get("date") or fallback_date,
        "races": races_out,
        "runners": runners_out,
        "meeting_stats": payload.get("meeting_stats")
        or {"top_jockeys": [], "whos_hot": [], "top_trainers": []},
    }


_WINNING_FORM_SECTIONS = (
    "magic_tips",
    "money_horses",
    "whos_hot",
    "wf_predicts",
    "jt_combos",
)
_WF_REFRESH_ATTEMPTS: dict[str, float] = {}
_WF_REFRESH_COOLDOWN_S = 30 * 60


def _format_winning_form_payload(cached: dict) -> Optional[dict]:
    """Shape a cached Winning Form payload for the PDF Picks contract.

    Source attribution is fixed to "Winning Form" (never a bookmaker name), and
    only sections that actually parsed are included.
    """
    if not isinstance(cached, dict) or not cached.get("available"):
        return None
    sections = {
        key: cached[key]
        for key in _WINNING_FORM_SECTIONS
        if cached.get(key)
    }
    if not sections:
        return None
    as_of = cached.get("as_of") or cached.get("fetched_at")
    return {
        "available": True,
        "source": "Winning Form",
        "as_of": as_of,
        "stale": bool(cached.get("stale")),
        "degraded_sections": list(cached.get("degraded_sections") or []),
        **sections,
    }


def _queue_winning_form_refresh(track: str, race_day: str, cache_dir: str) -> bool:
    """Queue a one-off Winning Form refresh for SA tracks when cache is missing.

    Cache-only reads stay fast; the refresh runs in the background and the next
    PDF enrichment request picks up the written cache.
    """
    try:
        from core_agent.skills.parsers.winning_form_legacy import (
            _region_for_track,
            fetch_winning_form_intel,
        )

        if not _region_for_track(track):
            return False
        key = f"{track.lower().strip()}::{race_day}"
        now = time.time()
        last = _WF_REFRESH_ATTEMPTS.get(key, 0)
        if now - last < _WF_REFRESH_COOLDOWN_S:
            return False
        _WF_REFRESH_ATTEMPTS[key] = now

        async def _run() -> None:
            try:
                await fetch_winning_form_intel(track, race_day, cache_dir=cache_dir)
                logger.info("Winning Form background refresh completed for %s %s", track, race_day)
            except Exception as exc:
                logger.debug("Winning Form background refresh failed for %s %s: %s", track, race_day, exc)

        asyncio.get_running_loop().create_task(_run())
        return True
    except Exception as exc:
        logger.debug("Winning Form refresh queue failed for %s %s: %s", track, race_day, exc)
        return False


def _read_cached_winning_form(
    track: str, race_day: str, cache_dir: str
) -> Optional[dict]:
    """Read Winning Form enrichment from cache only. Never fetches live.

    On a cache miss for a supported SA track, queue a background refresh so the
    next request can serve the cached result without blocking this response.
    """
    try:
        from core_agent.skills.parsers.winning_form_legacy import (
            _region_for_track,
            get_cached_meeting_intel,
        )

        cached = get_cached_meeting_intel(track, race_day, cache_dir=cache_dir)
        formatted = _format_winning_form_payload(cached) if cached else None
        if formatted:
            return formatted

        supported = bool(_region_for_track(track))
        if not supported:
            return None

        refresh_queued = _queue_winning_form_refresh(track, race_day, cache_dir)
        return {
            "available": False,
            "source": "Winning Form",
            "as_of": None,
            "stale": False,
            "degraded_sections": [],
            "reason": "not_cached",
            "refresh_queued": refresh_queued,
        }
    except Exception as exc:
        logger.debug("Winning Form cache read failed for %s %s: %s", track, race_day, exc)
        return None


def _find_cached_enrichment(
    cache_dir: str, track_norm: str, race_day: str, harvester
) -> Optional[dict]:
    """Find and optionally upgrade a cached Computaform payload for track + race_day."""
    if not os.path.isdir(cache_dir):
        return None
    slug_variants = {
        track_norm.replace(" ", "_"),
        track_norm.replace(" ", ""),
    }
    exact_meeting_match: Optional[dict] = None
    date_match: Optional[dict] = None

    for fname in sorted(os.listdir(cache_dir)):
        if not fname.endswith(".json") or fname.startswith("any_daily_tips"):
            continue
        if "computaform" not in fname.lower():
            continue
        fpath = os.path.join(cache_dir, fname)
        try:
            with open(fpath, "r") as f:
                data = json.load(f)
        except Exception:
            continue
        if not isinstance(data, dict) or data.get("source") == "stub":
            continue

        file_track = str(data.get("track") or "").lower().strip()
        file_slugs = {file_track.replace(" ", "_"), file_track.replace(" ", "")}
        fname_prefix = fname.lower().split("_computaform_")[0]
        if not (
            slug_variants & file_slugs
            or any(s in fname_prefix or fname_prefix in s for s in slug_variants if s)
        ):
            continue

        m_date = data.get("meeting_date")
        c_date = data.get("date")
        if m_date != race_day and c_date != race_day:
            continue

        if harvester._needs_enrichment_upgrade(data):
            data = harvester._apply_enrichment(
                data,
                data.get("raw_text") or "",
                data.get("track") or track_norm,
                data.get("source") or "Computaform SA",
            )
            try:
                with open(fpath, "w") as wf:
                    json.dump(data, wf, indent=2)
                try:
                    from core_agent.core.volume_sync import commit_volume

                    commit_volume()
                except Exception:
                    pass
            except OSError:
                pass

        if m_date == race_day:
            exact_meeting_match = data
            break
        date_match = data

    return exact_meeting_match or date_match


@router.get("/racing/pdf-enrichment")
async def get_pdf_enrichment(
    track: str = Query(..., description="Track name (e.g. Kenilworth, Wolverhampton)"),
    race_day: Optional[str] = Query(
        default=None, description="Meeting date in YYYY-MM-DD (default SAST today)"
    ),
):
    """Return Computaform SA/UK PDF enrichment for a track and race_day."""
    from core_agent.skills.parsers.pdf_harvester import PDFHarvester

    track_norm = _normalize_enrichment_track(track)
    if race_day is None:
        sa_tz = pytz.timezone("Africa/Johannesburg")
        target_day = datetime.now(sa_tz).date().isoformat()
    else:
        try:
            target_day = date.fromisoformat(race_day.strip()).isoformat()
        except ValueError:
            raise HTTPException(
                status_code=400, detail=f"Invalid race_day (expected YYYY-MM-DD): {race_day}"
            )

    cache_dir = str(DATA_DIR / "pdf_cache")
    harvester = PDFHarvester(cache_dir=cache_dir)
    winning_form = _read_cached_winning_form(track_norm, target_day, cache_dir)

    def _with_winning_form(result: dict) -> dict:
        if winning_form:
            result["winning_form"] = winning_form
        return result

    cached = _find_cached_enrichment(cache_dir, track_norm, target_day, harvester)
    if cached and (cached.get("races") or cached.get("runners")):
        return _with_winning_form(_format_enrichment_payload(cached, target_day))

    track_compact = track_norm.replace(" ", "").replace("_", "")
    is_sa = track_compact in ALLOWED_TRACKS
    intel_type = "Computaform SA" if is_sa else "Computaform UK"

    payload = await harvester.get_latest_racing_intelligence(
        track=track_norm,
        intelligence_type=intel_type,
        specific_date=target_day,
    )
    if is_sa and (not payload or payload.get("source") == "stub"):
        # SA cards can be published under an earlier harvest date with meeting_date == target_day
        ahead_payload = await harvester.get_latest_racing_intelligence(
            track=track_norm,
            intelligence_type="Computaform SA",
        )
        if ahead_payload and ahead_payload.get("source") != "stub":
            if ahead_payload.get("meeting_date") in (target_day, None):
                payload = ahead_payload

    if (
        not payload
        or payload.get("source") == "stub"
        or (not payload.get("races") and not payload.get("runners"))
    ):
        if winning_form and winning_form.get("available"):
            # No Computaform card yet, but the cached Winning Form intel is a
            # real published source and must still reach the PDF.
            return _with_winning_form(
                {
                    "available": True,
                    "source_pdf": None,
                    "meeting_date": target_day,
                    "races": {},
                    "runners": {},
                    "meeting_stats": {
                        "top_jockeys": [],
                        "whos_hot": [],
                        "top_trainers": [],
                    },
                }
            )
        if winning_form:
            return {"available": False, "winning_form": winning_form}
        return {"available": False}

    return _with_winning_form(_format_enrichment_payload(payload, target_day))
