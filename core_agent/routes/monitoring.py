"""
Strike Tips - Monitoring Routes
Endpoints for system health, performance, and monitoring.
"""

import asyncio
import hashlib
import json
import os
import subprocess
from datetime import datetime
from typing import Any
from fastapi import Query
from fastapi.responses import Response
from core_agent.config.paths import DATA_DIR, ATR_MOVERS_PATH, ATR_PREDICTOR_PATH, ATR_RESULTS_PATH, NEWS_PATH, NEWS_IMAGES_DIR, NEWS_PATH, NEWS_IMAGES_DIR

import logging
import psutil
from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

logger = logging.getLogger("monitoring-routes")

router = APIRouter(prefix="/api", tags=["monitoring"])


def _course_key(name: Any) -> str:
    """Course key that lines the two sources up: ATR says "Kenilworth (RSA)",
    Raceform says "Kenilworth"."""
    import re as _re

    return _re.sub(r"\([^)]*\)", " ", str(name or "")).strip().lower()


def _race_no(title: Any) -> str:
    """Race number from an ATR-style title ("3 11:45 - ...")."""
    import re as _re

    m = _re.match(r"\s*(\d+)", str(title or ""))
    return m.group(1) if m else ""


def _attach_form(races: Any) -> Any:
    """Attach the Betfair form string to the result cards.

    Neither ATR's results page nor Raceform publishes a form line — it
    lives in the Betfair enrichment the monitor already keeps (form, gear,
    days since run, trainer). Without this the results tab printed "· —"
    in the Form column for every runner, while the live race cards showed
    form fine.
    """
    import re as _re

    if not isinstance(races, list):
        return races
    try:
        from core_agent.core.strike_tips import _bf_form_index

        index = _bf_form_index(str(DATA_DIR))
    except Exception as exc:
        logger.debug("Betfair form index unavailable: %s", exc)
        return races
    if not index:
        return races

    def _norm(value: Any) -> str:
        return _re.sub(r"[^a-z0-9 ]", " ", _re.sub(r"\([^)]*\)", " ", str(value or "").lower())).strip()

    for race in races:
        if not isinstance(race, dict):
            continue
        try:
            key = (_course_key(race.get("course")), int(_race_no(race.get("title")) or 0))
        except (TypeError, ValueError):
            continue
        bf_runners = index.get(key) or []
        if not bf_runners:
            continue
        by_name = {_norm(b.get("name")): b for b in bf_runners if isinstance(b, dict)}
        for runner in race.get("runners") or []:
            if not isinstance(runner, dict) or runner.get("form"):
                continue
            hit = by_name.get(_norm(runner.get("name")))
            if not hit:
                continue
            form = str(hit.get("form") or "").strip()
            if form:
                runner["form"] = form
    return races


def _merge_results_with_confirmed(atr_blob: Any) -> Any:
    """Serve ATR's results together with the SA cards Raceform confirmed.

    ATR covers South Africa only while its browser tier is allowed through,
    and it is blocked for long stretches (Nov-2026: the results tab went
    silent mid-meeting and the card froze at the races already run). The
    Raceform cards are plain HTML, always work, and carry the full finishing
    order plus SP — so the SA meeting is served from them, and the fuller
    card wins for any race both sources have.
    """
    try:
        from core_agent.skills.league.results_feed import confirmed_results_as_races

        confirmed = confirmed_results_as_races(str(DATA_DIR))
    except Exception as e:
        logger.debug("confirmed results not merged: %s", e)
        return atr_blob
    if not confirmed:
        return atr_blob
    blob = atr_blob if isinstance(atr_blob, dict) else {}
    races = list(blob.get("results") or [])
    index = {
        (str(r.get("date") or "")[:10], _course_key(r.get("course")),
         _race_no(r.get("title"))): r
        for r in races if isinstance(r, dict)
    }
    for r in confirmed:
        key = (r.get("date", ""), _course_key(r.get("course")), _race_no(r.get("title")))
        prev = index.get(key)
        if prev is None:
            index[key] = r
            races.append(r)
        elif len(r.get("runners") or []) > len(prev.get("runners") or []):
            races[races.index(prev)] = r
            index[key] = r
    merged = dict(blob)
    merged["results"] = _attach_form(races)
    return merged


@router.get("/monitoring/stream")
async def stream_snapshot(request: Request):
    """SSE endpoint — pushes snapshot + ATR updates the moment they change."""
    async def event_stream():
        last_hash = ""
        last_movers_hash = ""
        last_pred_hash = ""
        last_results_hash = ""
        last_news_hash = ""
        last_telemetry_count = 0

        while True:
            try:
                if await request.is_disconnected():
                    break

                # Keep this long-lived stream on fresh volume state (threaded:
                # blocking_reload must not run on the event loop).
                try:
                    from core_agent.core.volume_sync import sync_volume
                    await asyncio.to_thread(sync_volume)
                except Exception:
                    pass

                # Check snapshot for changes
                cache = request.app.state.snapshot_cache or {}
                current = dict(cache)
                current["snapshot_hash"] = hashlib.md5(
                    json.dumps(current, sort_keys=True).encode()
                ).hexdigest()

                if current["snapshot_hash"] != last_hash:
                    last_hash = current["snapshot_hash"]
                    current["alerts"] = _load_recent_alerts(20)
                    yield f"event: snapshot\ndata: {json.dumps(current)}\n\n"

                # Check ATR movers for changes
                if ATR_MOVERS_PATH.exists():
                    movers_data = json.loads(ATR_MOVERS_PATH.read_text())
                    m_hash = hashlib.md5(json.dumps(movers_data, sort_keys=True).encode()).hexdigest()
                    if m_hash != last_movers_hash:
                        last_movers_hash = m_hash
                        yield f"event: market-movers\ndata: {json.dumps(movers_data.get('movers', []))}\n\n"

                # Check ATR predictor for changes
                if ATR_PREDICTOR_PATH.exists():
                    pred_data = json.loads(ATR_PREDICTOR_PATH.read_text())
                    p_hash = hashlib.md5(json.dumps(pred_data, sort_keys=True).encode()).hexdigest()
                    if p_hash != last_pred_hash:
                        last_pred_hash = p_hash
                        yield f"event: predictor\ndata: {json.dumps(pred_data.get('predictions', []))}\n\n"

                # Check ATR results for changes
                if ATR_RESULTS_PATH.exists():
                    res_data = json.loads(ATR_RESULTS_PATH.read_text())
                    r_hash = hashlib.md5(json.dumps(res_data, sort_keys=True).encode()).hexdigest()
                    if r_hash != last_results_hash:
                        last_results_hash = r_hash
                        yield f"event: results\ndata: {json.dumps(res_data.get('results', []))}\n\n"

                # Check news for changes — use in-memory cache first (refreshed
                # every 15s by news_mtime_refresh_loop), fall back to disk.
                try:
                    from core_agent.core.snapshot_cache import get_news as _get_news_cache
                    _news_items = _get_news_cache()
                    if _news_items:
                        news_data = _news_items
                    elif NEWS_PATH.exists():
                        news_data = json.loads(NEWS_PATH.read_text())
                    else:
                        news_data = None
                except Exception:
                    news_data = json.loads(NEWS_PATH.read_text()) if NEWS_PATH.exists() else None
                if news_data is not None:
                    n_hash = hashlib.md5(json.dumps(news_data, sort_keys=True).encode()).hexdigest()
                    if n_hash != last_news_hash:
                        last_news_hash = n_hash
                        payload = news_data if isinstance(news_data, list) else news_data
                        yield f"event: news\ndata: {json.dumps(payload)}\n\n"

                # Check engine telemetry for new events
                try:
                    from core_agent.core.telemetry import get_events
                    events_now = get_events(30)
                    if len(events_now) > last_telemetry_count:
                        fresh = events_now[: len(events_now) - last_telemetry_count]
                        last_telemetry_count = len(events_now)
                        yield f"event: telemetry\ndata: {json.dumps(fresh)}\n\n"
                except Exception:
                    pass

                await asyncio.sleep(2)
            except asyncio.CancelledError:
                break
            except Exception:
                await asyncio.sleep(5)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


def _read_json_file(path) -> Any:
    """Best-effort JSON read for bundled side feeds (missing/corrupt -> None)."""
    try:
        with open(str(path)) as f:
            return json.load(f)
    except Exception:
        return None


def _snapshot_freshness(state: dict) -> float:
    """Wall-clock stamp used to choose between the local and Worker card."""
    try:
        from core_agent.core.worker_snapshot import _stamp

        return _stamp(state.get("timestamp"))
    except Exception:
        return 0.0


async def _effective_snapshot(request: Request) -> dict:
    """Local volume card, unless the Worker has a genuinely newer one.

    The home-network monitor can quote Betway when Modal's datacenter IP is
    blocked. Prefer its card only when its timestamp wins by more than a
    minute, so a clock-skewed or half-written remote snapshot cannot win.
    """
    local = request.app.state.snapshot_cache or {}
    try:
        from core_agent.core.worker_snapshot import fetch_best_snapshot

        remote = await fetch_best_snapshot()
    except Exception:
        remote = None
    if remote and _snapshot_freshness(remote) > _snapshot_freshness(local) + 60.0:
        logger.info(
            "Serving Worker snapshot: %d race(s) (local %d)",
            len(remote.get("events") or {}), len(local.get("events") or {}),
        )
        return dict(remote, snapshot_source="worker-home")
    return local


@router.get("/monitoring/snapshot-hash")
async def get_snapshot_hash(request: Request):
    """Tiny poll target: hash + counts only, so clients download the full
    snapshot solely when something changed (10s polling without the bytes)."""
    cache = await _effective_snapshot(request)
    if not cache:
        return {"snapshot_hash": "none", "event_count": 0}
    digest = hashlib.md5(json.dumps(cache, sort_keys=True).encode()).hexdigest()
    try:
        n = len((cache.get("events") or {}))
    except Exception:
        n = 0
    result = {"snapshot_hash": digest, "event_count": n}
    try:
        from core_agent.core.snapshot_cache import get_snapshot_meta

        meta = get_snapshot_meta()
        if result.get("snapshot_source") == "worker-home":
            # Age must describe the card we are actually serving, not the
            # stale local file we chose not to use.
            import time as _time

            result["snapshot_age_secs"] = max(
                0.0, _time.time() - _snapshot_freshness(result)
            )
        else:
            result["snapshot_age_secs"] = meta.get("age_secs")
            result["snapshot_source"] = meta.get("source")
    except Exception:
        pass
    return result


def _side_feeds_payload() -> dict:
    """Bundle the slow-moving ATR side feeds shared by the snapshot and the
    standalone hydration endpoint (movers, predictor, results).

    Kept separate so a HUD that renders its racecard from the Worker KV card
    can still hydrate these three feeds without downloading the ~1.2 MB
    racecard copy from Modal.
    """
    try:
        from core_agent.core import market_events

        # Our own snapshot diffs are primary; ATR's page is a tagged
        # fallback carrying its age, not the primary feed it used to be.
        movers = market_events.movers_for_hud(
            60, atr_blob=_read_json_file(ATR_MOVERS_PATH)
        )
    except Exception:
        movers = _read_json_file(ATR_MOVERS_PATH)
    return {
        "movers": movers,
        "predictor": _read_json_file(ATR_PREDICTOR_PATH),
        "results": _merge_results_with_confirmed(
            _read_json_file(ATR_RESULTS_PATH)
        ),
    }


@router.get("/monitoring/side-feeds")
async def get_side_feeds():
    """Movers, predictor and results without the racecard payload.

    Keyless read (see SAFE_PATHS) because the HUD loads it direct from the
    Modal origin alongside the Worker racecard snapshot.
    """
    return _side_feeds_payload()


@router.get("/monitoring/snapshot")
async def get_monitoring_snapshot(request: Request):
    """Get latest zero-hallucination snapshot from in-memory cache with hash for differential sync"""
    cache = await _effective_snapshot(request)
    if not cache:
        cache = {"status": "no_snapshot_available"}

    # Return a copy so we don't mutate shared app state
    result = dict(cache)

    # Calculate hash for frontend differential sync
    result["snapshot_hash"] = hashlib.md5(
        json.dumps(result, sort_keys=True).encode()
    ).hexdigest()

    # Freshness: how long ago the monitor/scan wrote this card. The HUD uses
    # it to badge a stalled feed instead of rendering stale races as live.
    try:
        from core_agent.core.snapshot_cache import get_snapshot_meta

        meta = get_snapshot_meta()
        if result.get("snapshot_source") == "worker-home":
            # Age must describe the card we are actually serving, not the
            # stale local file we chose not to use.
            import time as _time

            result["snapshot_age_secs"] = max(
                0.0, _time.time() - _snapshot_freshness(result)
            )
        else:
            result["snapshot_age_secs"] = meta.get("age_secs")
            result["snapshot_source"] = meta.get("source")
    except Exception:
        pass

    # Alerts and movers both come from the canonical market event store.
    # Before this, "a price moved" was derived three more times from three
    # other sources and the surfaces disagreed. Now the Logs audit reads the
    # store, the Movers feed reads the store, and neither can drift.
    try:
        from core_agent.core import market_events

        # An empty store means it has not learned anything yet (fresh deploy),
        # not that nothing happened — so the alert engine's own history keeps
        # the audit trail unbroken until the store has events of its own.
        result["alerts"] = market_events.alerts_for_hud(20) or _load_recent_alerts(20)
    except Exception:
        # Never let the store break the dashboard: the alert engine's own
        # history is a strictly worse fallback, but it is still a feed.
        result["alerts"] = _load_recent_alerts(20)

    # Bundle the slow-moving side feeds so one poll replaces the SSE fan-out
    # (retiring SSE eliminates 24/7 billed executions per open tab).
    result.update(_side_feeds_payload())
    # News: serve from in-memory cache (refreshed every 15s by
    # news_mtime_refresh_loop) — avoids a disk read per snapshot poll.
    try:
        from core_agent.core.snapshot_cache import get_news as _get_news_cache
        _news = _get_news_cache()
        result["news"] = _news if _news else _read_json_file(NEWS_PATH)
    except Exception:
        result["news"] = _read_json_file(NEWS_PATH)
    try:
        from core_agent.core.telemetry import get_events

        result["telemetry"] = get_events(30)
    except Exception:
        pass
    return result


def _load_recent_alerts(limit: int = 20) -> list:
    """Load last N triggered alerts from alert_history.json (JSONL)."""
    alerts = []
    try:
        hist_path = str(DATA_DIR / "alert_history.json")
        if os.path.exists(hist_path):
            with open(hist_path) as f:
                for line in f:
                    line = line.strip()
                    if line:
                        try:
                            alerts.append(json.loads(line))
                        except json.JSONDecodeError:
                            continue
            return alerts[-limit:]
    except Exception:
        pass
    return alerts


@router.get("/system/health")
async def get_system_health():
    """L7 Diagnostics endpoint for the Next.js Frontend"""
    mem = psutil.virtual_memory()
    return {
        "cpu_usage_percent": psutil.cpu_percent(interval=0.1),
        "memory_usage_percent": mem.percent,
        "available_memory_mb": round(mem.available / (1024 * 1024), 1),
        "status": (
            "HEALTHY"
            if mem.percent < 90 and psutil.cpu_percent(interval=0.1) < 95
            else "DEGRADED"
        ),
        "timestamp": datetime.now().isoformat(),
    }


@router.get("/monitoring/performance")
async def get_performance_summary():
    """Get AI performance metrics"""
    from core_agent.core.performance_tracker import tracker

    return tracker.get_summary()


@router.get("/logs")
async def get_logs(tail: int = 50):
    """Get last N log lines from monitor.log"""
    log_lines = []
    try:
        # Try multiple log locations
        log_paths = [
            str(DATA_DIR / "strike.log"),
            "monitor.log",
            "ollama.log",
        ]

        for log_path in log_paths:
            if os.path.exists(log_path):
                with open(log_path, "r") as f:
                    lines = f.readlines()
                    log_lines = [line.strip() for line in lines[-tail:] if line.strip()]
                break

        if not log_lines:
            return {"logs": [], "count": 0, "source": "no_log_file"}
    except Exception as e:
        return {"logs": [], "count": 0, "error": str(e)}

    return {
        "logs": log_lines,
        "count": len(log_lines),
        "source": log_path if log_lines else "none",
    }


@router.get("/system/vitals")
async def get_intelligence_vitals():
    """Get real-time AI performance and host statistics (Intelligence Pulse)"""
    from core_agent.core.performance_tracker import tracker

    ai_metrics = tracker.get_summary()
    mem = psutil.virtual_memory()

    vitals = []
    # Convert AI metrics to the 'vitals' format for the frontend
    for model_name, metrics in ai_metrics.items():
        vitals.append(
            {
                "id": f"ai-{model_name}",
                "name": model_name.upper(),
                "cpu": metrics["success_rate"],  # Success rate as progress
                "mem": "100%",  # Active status
                "mem_usage": f"Latency: {metrics['avg_latency']} | {metrics['requests']} reqs",
            }
        )

    # Always include the host bot process
    vitals.append(
        {
            "id": "host-bot",
            "name": "STRIKE-BOT (ORCHESTRATOR)",
            "cpu": f"{psutil.cpu_percent()}%",
            "mem": f"{mem.percent}%",
            "mem_usage": f"{round(mem.used/(1024**3), 1)}GB / {round(mem.total/(1024**3), 1)}GB",
        }
    )

    # Monitor liveness: the odds monitor is a separate cron container, so its
    # cadence is only observable through the snapshot it writes. Surfacing the
    # age here is what makes "is the feed current?" answerable on the Vitals
    # page instead of "vitals only shows the orchestrator".
    #
    # The 5-min monitor cron is the primary writer; the scheduler's 15-min
    # BHM-time scan is a legit fallback source. LIVE threshold = 45min (3 scan
    # intervals + margin) so the badge only flips when BOTH writers are dead.
    try:
        from core_agent.core.snapshot_cache import get_snapshot_meta

        meta = get_snapshot_meta()
        age = meta.get("age_secs")
        ev_count = 0
        try:
            from core_agent.core.snapshot_cache import get_snapshot

            ev_count = len((get_snapshot().get("events") or {}))
        except Exception:
            pass
        vitals.append(
            {
                "id": "odds-monitor",
                "name": "ODDS MONITOR (5-MIN CRON)",
                "cpu": f"{ev_count} races",
                "mem": "LIVE" if age is not None and age < 2700 else "STALE",
                "mem_usage": (
                    f"snapshot {age / 60:.1f} min old · source {meta.get('source')}"
                    if age is not None
                    else "no snapshot yet"
                ),
            }
        )
    except Exception:
        pass

    return {"success": True, "vitals": vitals, "timestamp": datetime.now().isoformat()}


@router.get("/news")
async def get_news_route():
    """Latest horse-racing news from free RSS feeds (BBC/Guardian/Mirror).

    Serves from the in-memory news cache (refreshed every 15s by
    news_mtime_refresh_loop) rather than reading news_latest.json on every
    request. Falls back to a direct disk read when the cache is empty
    (e.g. fresh container before first refresh tick).
    """
    try:
        from core_agent.core.snapshot_cache import get_news as _get_news_cache
        items = _get_news_cache()
        return {"items": items, "count": len(items)}
    except Exception as e:
        logger.warning(f"News cache read failed, falling back to disk: {e}")
        if not NEWS_PATH.exists():
            return {"items": [], "count": 0}
        try:
            with open(NEWS_PATH) as f:
                items = json.load(f)
            return {"items": items, "count": len(items)}
        except Exception as e2:
            logger.warning(f"News disk fallback failed: {e2}")
            return {"items": [], "count": 0, "error": str(e2)}


@router.get("/telemetry")
async def get_telemetry():
    """Recent engine telemetry events (swarm/news/dream/governor), newest-first."""
    try:
        from core_agent.core.telemetry import get_events
        return {"events": get_events(30)}
    except Exception as e:
        return {"events": [], "error": str(e)}


@router.get("/news/images")
async def proxy_news_image(url: str = Query(...)):
    """Lazy image proxy — fetch on first view, cache to disk, serve with long TTL."""
    import hashlib
    from core_agent.core.http_client import get_async_client

    # Validate URL: must be from our known feed CDNs
    allowed_hosts = (
        "ichef.bbci.co.uk",
        "i.guim.co.uk",
        "i2-prod.mirror.co.uk",
        "i2-prod.dailystar.co.uk",
        "i.dailymail.co.uk",
        "www.justhorseracing.com.au",
        # RSS feed image hosts (Sep-2026: every SA-feed image 400'd —
        # substring match covers their subdomains/CDN paths too).
        "thoroughbreddailynews.com",
        "sportingpost.co.za",
        "goldcircle.co.za",
        "dubairacingclub.com",
        "scmp.com",
    )
    if not any(h in url for h in allowed_hosts):
        return Response(status_code=400, content="Disallowed image source")

    cache_key = hashlib.sha256(url.encode()).hexdigest()[:24] + ".jpg"
    cache_path = NEWS_IMAGES_DIR / cache_key

    # Serve cached if fresh (7 days)
    if cache_path.exists() and (os.path.getmtime(cache_path) > (datetime.now().timestamp() - 7 * 86400)):
        with open(cache_path, "rb") as f:
            return Response(content=f.read(), media_type="image/jpeg", headers={
                "Cache-Control": "public, max-age=86400, stale-while-revalidate=604800",
            })

    # Fetch fresh
    try:
        client = get_async_client(timeout=15.0)
        resp = await client.get(url, headers={"User-Agent": "StrikeTips/1.0 (+news image proxy)"})
        if resp.status_code != 200:
            return Response(status_code=404, content="Image not found")
        content = resp.content
        # Cache
        try:
            with open(cache_path, "wb") as f:
                f.write(content)
        except Exception:
            pass
        return Response(content=content, media_type="image/jpeg", headers={
            "Cache-Control": "public, max-age=86400, stale-while-revalidate=604800",
        })
    except Exception as e:
        logger.warning(f"Image proxy failed for {url}: {e}")
        return Response(status_code=502, content="Image fetch failed")
