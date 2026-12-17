"""Cloudflare worker pushes (KV odds snapshot + D1 form insights).

Single-key design (2026-09-13 rotation): the worker's BACKEND_API_KEY and
Modal's STRIKE_TIPS_API_KEY hold the SAME value. CLOUDFLARE_API_KEY /
CLOUDFLARE_MCP_URL env vars still work as overrides, but the STRIKE key
and the hardcoded worker URL are the fallback so a two-key drift (Sep-2026:
stale CF key 401'd every push for hours) can never recur.

All helpers are best-effort and never raise — a failed push must not break
scans, settles, or monitor cycles.
"""

import logging
import os
from typing import Optional

logger = logging.getLogger("cf-push")

CF_WORKER_URL = "https://striketips-mcp.gmphorg379.workers.dev"


def _cf_config():
    """(worker_url, api_key) with single-key discipline.

    STRIKE_TIPS_API_KEY is canonical (rotation keeps it fresh everywhere);
    CLOUDFLARE_API_KEY is a legacy override and must equal it when set.
    STRIKE-first ordering guarantees a stale legacy var can never 401 all
    pushes again (Sep-2026: stale CF var bypassed the fallback for hours).
    """
    url = (os.environ.get("CLOUDFLARE_MCP_URL", "") or "").rstrip("/") or CF_WORKER_URL
    key = os.environ.get("STRIKE_TIPS_API_KEY", "") or os.environ.get("CLOUDFLARE_API_KEY", "")
    return url, key


async def _post(path: str, payload: dict, extra_headers: Optional[dict] = None) -> bool:
    url, key = _cf_config()
    if not key:
        logger.debug("Cloudflare push skipped (no API key configured)")
        return False
    headers = {"x-api-key": key, "content-type": "application/json"}
    if extra_headers:
        headers.update(extra_headers)
    try:
        import httpx

        async def _try(k: str):
            h = dict(headers)
            h["x-api-key"] = k
            async with httpx.AsyncClient(timeout=10) as client:
                return await client.post(
                    f"{url}{path}",
                    headers=h,
                    json=payload,
                )

        resp = await _try(key)
        if resp.status_code == 401:
            # Secret shadowing (e.g. overlapping Modal secrets): retry once
            # with the alternate configured key before giving up.
            alt = os.environ.get("CLOUDFLARE_API_KEY", "")
            if alt and alt != key:
                logger.warning("Cloudflare push 401, retrying with alternate key")
                resp = await _try(alt)
        if resp.status_code not in (200, 201):
            logger.warning("Cloudflare push %s returned %d: %.100s", path, resp.status_code, resp.text)
            return False
        return True
    except Exception as exc:
        logger.debug("Cloudflare push %s skipped: %s", path, exc)
        return False


def _home_publish_enabled() -> bool:
    """True when this writer is allowed to publish a non-default snapshot key.

    Local Docker / home-network runs must be opted in explicitly
    (``CF_PUBLISH_HOME=1``) so a forgotten container can never push its card —
    stale images included — into the KV slot the prod Worker serves.
    """
    return os.environ.get("CF_PUBLISH_HOME", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


async def push_snapshot(state: dict) -> bool:
    """Push the odds snapshot to KV (180-300s TTL server-side).

    ``CF_SNAPSHOT_KEY`` lets a second writer (e.g. the home-network odds
    monitor, whose IP Betway actually accepts) publish under its own key
    instead of overwriting Modal's card. The Worker serves the fresher one.

    That second channel is **opt-in**: it only publishes when
    ``CF_PUBLISH_HOME`` is truthy. A local ``docker compose up`` used to push
    its card to prod on every cycle (2026-11-23: a stale local image served
    a 420-race card with Saturday's races and 101 duplicate course+R# pairs,
    and the Worker flipped prod between that and the real 37-race card).
    """
    if not isinstance(state, dict) or not state.get("events"):
        return False
    kv_key = os.environ.get("CF_SNAPSHOT_KEY") or "odds:full_snapshot"
    if kv_key != "odds:full_snapshot" and not _home_publish_enabled():
        logger.debug(
            "Snapshot push skipped: %s is opt-in (set CF_PUBLISH_HOME=1 to enable)",
            kv_key,
        )
        return False
    pushed = await _post(
        "/api/ingest-snapshot", state, extra_headers={"x-snapshot-key": kv_key}
    )
    if pushed:
        return True
    # Modal colos are frequently blocked from *.workers.dev while the
    # Cloudflare REST API answers fine (see core_agent.core.cf_kv). Fall back
    # to writing the KV key directly so a blocked Worker hostname cannot stop
    # the monitor from publishing the card the HUD reads.
    try:
        from core_agent.core import cf_kv

        if cf_kv.configured():
            ttl = 1800 if kv_key == "odds:full_snapshot_home" else 300
            if await cf_kv.kv_put_json(kv_key, state, ttl_secs=ttl):
                logger.info("Snapshot published to KV via REST fallback (%s)", kv_key)
                return True
    except Exception as exc:
        logger.debug("Snapshot REST fallback skipped: %s", exc)
    return False


async def push_insight(
    doc_id: str,
    horse: str,
    content: str,
    insight_type: str = "form_insight",
    track: str = "",
    race_number=None,
    date: str = "",
    metadata: dict = None,
) -> bool:
    """Store one form-insight row in D1 (INSERT OR REPLACE on doc_id)."""
    if not doc_id or not horse or not content:
        return False
    return await _post("/api/ingest-insight", {
        "doc_id": str(doc_id)[:200],
        "horse": str(horse)[:200],
        "content": str(content)[:10000],
        "type": insight_type,
        "track": track or "",
        "race_number": race_number,
        "date": date or "",
        "metadata": metadata or {},
    })
