"""SA racing-hours helpers (Oct-2026 cost work).

No South African meeting runs 23:00-05:00 SAST (night cards end ~21:30),
so overnight cron cycles are pure credit burn. Pure functions for tests.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Optional

QUIET_START_HOUR = 23  # 23:00 SAST: monitors stand down
QUIET_END_HOUR = 5     # 05:00 SAST: monitors resume

# A zero-race snapshot older than this is an upstream hiccup, not a dark day:
# fail OPEN so the only writer that can refill it actually runs. Kept well
# above the 5-minute cron cadence so a genuine dark day still skips.
#
# Nov-2026: 6h was too long. Quiet hours are 23:00-05:00 SAST (6h), so the
# last card of the night was still "recent" when monitors resumed — the gate
# honoured a snapshot whose every race had already run, and the dashboard sat
# empty from 01:00 until 07:00 SAST. A dark day needs no such grace: the
# monitor writes a fresh empty card on its first cycle and stands down again.
# 90 minutes is ~a sixth of a racing day and still 18x the cron cadence.
#
# Dec-2026: 90 minutes was still catastrophic in the other direction. On
# Saturday 12 Dec every upstream (Betway, Betfair, SportyBet, racing-odds)
# refused Modal's egress at 07:02 SAST, the cycle wrote an empty but
# "successful" card, and the gate then starved the board until 08:32 SAST on a
# day with 390 priced races. 20 minutes is still far longer than the 5-minute
# cadence (a genuine dark day costs ~3 cycles/hour, not 12) while a broken
# source wave recovers within one punter-visible pause.
DARK_DAY_MAX_AGE_SECS = 20 * 60


def in_quiet_hours(hour: int) -> bool:
    """True when a SAST hour falls in the overnight dead window."""
    return hour < QUIET_END_HOUR or hour >= QUIET_START_HOUR


def sast_hour() -> int:
    from zoneinfo import ZoneInfo
    return datetime.now(ZoneInfo("Africa/Johannesburg")).hour


def _cache_age_secs(now: float) -> Optional[float]:
    """Age of the cache's writer time (epoch secs), or None when unknown."""
    try:
        from core_agent.core import snapshot_cache as sc

        written = getattr(sc, "_snapshot_written_at", 0.0) or 0.0
        if written <= 0:
            return None
        return max(0.0, now - written)
    except Exception:
        return None


def _snapshot_age_secs(snapshot: dict, now: float) -> Optional[float]:
    """Real age of a snapshot payload.

    ``sanitize_snapshot`` restamps ``timestamp`` on every read, so a payload
    carrying ``snapshot_source`` looks fresh even when the file behind it is
    hours old — its true age comes from the cache's writer time instead.
    """
    if snapshot.get("snapshot_source"):
        return _cache_age_secs(now)

    raw = snapshot.get("timestamp")
    if not isinstance(raw, str) or not raw:
        return None
    try:
        then = datetime.fromisoformat(raw)
    except (TypeError, ValueError):
        return None
    try:
        if then.tzinfo is None:
            delta = datetime.now() - then
        else:
            delta = datetime.now(timezone.utc) - then
        return max(0.0, delta.total_seconds())
    except Exception:
        return None


def has_meetings_today(
    snapshot: dict | None,
    max_age_secs: Optional[float] = None,
) -> bool:
    """True when a monitor cycle should run.

    ``None``/empty/missing events normally mean a dark day, but the gate must
    never starve the only writer that can refill an empty card. It fails open
    when:

    * the empty card is stale (``DARK_DAY_MAX_AGE_SECS``) — the Oct-2026 odds
      freeze: ``sanitize_snapshot`` pruned the monitor's own file to zero at
      the end of a card, the gate honoured that copy and returned before the
      fetch, and the file stayed frozen for 14h (see
      ``tests/test_dark_day_gate.py``);
    * the last cycle recorded an upstream failure (``fetch_ok`` False) — an
      empty card from a 403/timeout is an outage, not a dark day, and skipping
      it would hide the outage until the card aged out;
    * the last cycle ran without the edge KV bridge (``edge_kv_available``
      False) — that writer could not see the races the bridge was serving, so
      its empty card is evidence about our own reachability, not about the
      racing day;
    * the card's age cannot be determined at all (no timestamp, no cache
      writer time). Nov-2026: an unknown age used to skip, which turned a
      bookkeeping gap into the same multi-hour freeze — no evidence of a dark
      day is not evidence of one.

    Skip (return False) only with positive evidence: a fresh, successfully
    fetched, genuinely empty card.
    """
    if not isinstance(snapshot, dict):
        return False
    if snapshot.get("events"):
        return True

    if snapshot.get("fetch_ok") is False:
        # Upstream failed on the last cycle: run again, this is not evidence
        # of a dark day — it is evidence that we have no data.
        return True

    if snapshot.get("edge_kv_available") is False:
        # The card was built by a writer that could not consult the edge KV
        # bridge, so "0 races" describes that writer's egress, not today's
        # meetings. Dec-2026: a bridge-less writer (serve_api's scheduler)
        # stamped an empty card every ~25 min; the gate honoured it as a dark
        # day and skipped the bridged 5-min cron that held 57 priced races, so
        # the board stayed empty on a day whose only card was a UK evening
        # meeting. Fail open: let the writer that CAN see the card run.
        # Absent means a legacy card, which keeps the age rule below.
        return True

    limit = DARK_DAY_MAX_AGE_SECS if max_age_secs is None else max_age_secs
    age = _snapshot_age_secs(snapshot, time.time())
    if age is None:
        # Unknown age: run the cycle. The monitor is the only writer that can
        # prove a dark day, and one wasted cycle is far cheaper than a frozen
        # board (Nov-2026: the dashboard sat empty from 01:00 to 07:00 SAST).
        return True
    return age > limit
