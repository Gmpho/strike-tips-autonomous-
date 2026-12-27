import asyncio
import difflib
import glob
import json
import logging
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional, Dict, Any, List

from core_agent.config.paths import MARKET_SNAPSHOT_PATH, INTEL_CACHE_DIR, ATR_RESULTS_PATH, ATR_MOVERS_PATH, ATR_PREDICTOR_PATH, DATA_DIR
from core_agent.core.alert_engine import AlertEngine
from core_agent.core.alert_digester import AlertDigester
from core_agent.skills.parsers.betway_api import BetwayAPI
try:
    from core_agent.skills.swarm_researcher import (
        enrich_snapshot_with_insights,
        run_swarm_loop,
    )
    _HAS_SWARM = True
    _SWARM_IMPORT_ERROR = None
except Exception as _swarm_exc:  # noqa: BLE001 - recorded, never swallowed
    _HAS_SWARM = False
    _SWARM_IMPORT_ERROR = _swarm_exc

    def enrich_snapshot_with_insights(state):  # no-op fallback
        return None

    async def run_swarm_loop(interval=600):
        return None
try:
    from core_agent.skills.parsers.racing_odds_api import RacingOddsAPI, _normalise
    _HAS_RACING_ODDS = True
except ImportError:
    _HAS_RACING_ODDS = False

    def _normalise(name: str) -> str:
        import re
        return re.sub(r"[^a-zA-Z0-9]", "", name).lower()

    class RacingOddsAPI:
        async def get_snapshot_format(self, target_date=None):
            return {"events": {}, "count": 0}

try:
    from core_agent.skills.parsers.attheraces_api import AtTheRacesAPI
    _HAS_ATR = True
except ImportError:
    _HAS_ATR = False

    class AtTheRacesAPI:
        async def get_results(self, date): return []
        async def get_market_movers(self): return []
        async def get_predictor(self): return []
try:
    from core_agent.skills.parsers.betfair_sa import BetfairSA, _normalise as _bf_normalise
    _HAS_BETFAIR_SA = True
except ImportError:
    _HAS_BETFAIR_SA = False

    def _bf_normalise(name: str) -> str:
        return "".join(c for c in name.lower() if c.isalnum())

    class BetfairSA:
        async def get_form_format(self) -> dict:
            return {"events": {}, "count": 0}
try:
    from core_agent.skills.parsers.soccershop_api import SoccerShopAPI
    _HAS_SOCCERSHOP = True
except ImportError:
    _HAS_SOCCERSHOP = False

    class SoccerShopAPI:
        async def get_snapshot_format(self, country_code: str = "ZA", target_date: str = None) -> dict:
            return {"events": {}, "count": 0, "fetch_ok": True}
try:
    from core_agent.skills.parsers.sportybet_api import SportyBetAPI
    _HAS_SPORTYBET = True
except ImportError:
    _HAS_SPORTYBET = False

    class SportyBetAPI:
        async def get_snapshot_format(self, country_code=None, target_date=None) -> dict:
            return {"events": {}, "count": 0, "fetch_ok": True}
from core_agent.core.intelligence_cache_manager import IntelligenceCacheManager
try:
    from core_agent.core import cf_kv as _cf_kv
except ImportError:  # pragma: no cover - bridge is optional locally
    _cf_kv = None

HEALING_EVENTS_PATH = os.path.join("data", "healing_events.json")


def _norm_time(t: str) -> str:
    """Normalise race time to HH:MM format."""
    return t.replace("-", ":").replace(".", ":").strip()


def _parse_race_off_time(t_str: str, race_date: datetime = None) -> Optional[datetime]:
    """Parse HH:MM race time into a datetime for off-time comparison.

    ``t``/``st``/``bf_off_time`` carry a wall clock with no date, so the day
    must be inferred from ``base``. The candidate day that lands *nearest*
    ``base`` wins, which covers both directions of the midnight wrap:

    * back a day — a persisted "23:44" seen at 00:14 belongs to yesterday's
      card, not tonight's (without this, zombie events linger ~24h).
    * forward a day — a card built at 23:35 for a race at "01:09" is 1.5h
      away, not 22.5h overdue. Reading it backwards pruned live races on
      sight (2026-12-01: every "recent race" snapshot test collapsed to an
      empty card between 23:00 and 01:00 UTC).
    """
    if not t_str or ":" not in t_str:
        return None
    try:
        parts = t_str.strip().split(":")
        h, m = int(parts[0]), int(parts[1])
        base = race_date or datetime.now()
        parsed = base.replace(hour=h, minute=m, second=0, microsecond=0)
        best = parsed
        for shift in (timedelta(days=-1), timedelta(days=1)):
            candidate = parsed + shift
            if abs((candidate - base).total_seconds()) < abs(
                (best - base).total_seconds()
            ):
                best = candidate
        return best
    except (ValueError, IndexError):
        return None


# Races whose off-time cannot be parsed from any source are dropped once they
# have been observed (first_seen stamp) for longer than this — prevents
# unfinished/unparseable races from hoarding the dashboard all day.
UNPARSEABLE_RACE_TTL_SECS = 6 * 60 * 60

# Absolute ceiling on how long one race may sit on the card. ``t`` carries no
# date, so carry-forward can re-anchor an old race to today's clock; this stamp
# (``card_since``, set once, never cleared) is what actually expires it.
RACE_MAX_LIFETIME_SECS = 26 * 60 * 60

# Betfair form cache manager: a market stays in the rolling cache while its
# race is upcoming and is dropped once its off-time passes (grace mirrors
# ``betfair_sa._EXPIRED_MARKET_GRACE_SECS``); an entry that stops refreshing
# entirely ages out after BF_ENTRY_TTL_SECS.
BF_GHOST_GRACE_SECS = 5 * 60
BF_ENTRY_TTL_SECS = 6 * 60 * 60

# Gap between the previous snapshot's timestamp and the current cycle beyond
# which a MONITOR_STALL healing event is recorded (cron stalled or missed).
MONITOR_STALL_SECS = 15 * 60

# Deadline for the whole upstream fetch phase (Betway + Racing-Odds +
# Betfair). Oct-2026 odds freeze: ``state = await bw_task`` had no deadline and
# curl_cffi could keep one socket open forever, so the cycle blocked with no
# snapshot write until Modal killed the container at 900s on every tick.
# Must stay below the 900s cron timeout to leave room for the write, the ATR
# refresh and the alert flush that follow the fetch.
SOURCE_PHASE_TIMEOUT_SECS = 480


# The monitor sleeps only 15s while races are live. Fetching SportyBet every
# cycle means 13 batched GraphQL calls per 15s (~52/min) against a host that
# already throttles us with "not authorized to perform this action". These are
# *fallback* prices, so 2-minute resolution is plenty and keeps us well clear
# of anything that looks like scraping.
# The edge cron parks SportyBet prices here; Modal cannot reach the Worker
# itself (error 1010 from workers.dev) but can reach api.cloudflare.com.
SPORTYBET_KV_KEY = "sportybet:prices:v1"
# Betfair SA form rides the same edge bridge, but it is read inside
# BetfairSA.get_form_format (the raw payload is parsed there so the gear/day
# normalisation lives in one place) — see betfair_sa.BETFAIR_FORM_KV_KEY.
FALLBACK_SNAPSHOT_TTL_SECS = 120
# A repeated failed refresh must not pin a stale price table to the card
# forever: after this age the fallback reports "no prices" instead. Matches
# the existing 3h window used for Betway KV price reuse.
FALLBACK_MAX_STALE_SECS = 3 * 3600
_FALLBACK_CACHE: Dict[str, Any] = {}


def _fallback_disk_path(name: str) -> str:
    """Durable cache: Modal starts a fresh container each cron run, so an
    in-memory cache alone resets every cycle and the card alternates."""
    return os.path.join(str(DATA_DIR), f"fallback_{name}_latest.json")


def _load_fallback_disk(name: str):
    try:
        with open(_fallback_disk_path(name)) as f:
            data = json.load(f)
        ts = float(data.get("ts") or 0)
        snap = data.get("snapshot")
        if isinstance(snap, dict) and snap.get("events"):
            return ts, snap
    except Exception:
        pass
    return None, None


def _save_fallback_disk(name: str, snap: dict, ts: float) -> None:
    try:
        _atomic_write_json(
            _fallback_disk_path(name),
            {"ts": ts, "snapshot": snap},
        )
    except Exception as exc:  # noqa: BLE001 - cache write is best effort
        logger.debug("Could not persist %s fallback cache: %s", name, exc)


def _fallback_has_prices(snap) -> bool:
    """A throttled cycle can return meetings whose runners are all SP."""
    if not isinstance(snap, dict):
        return False
    return any(
        isinstance(r.get("odds"), (int, float)) and r["odds"] > 1.0
        for e in (snap.get("events") or {}).values()
        if isinstance(e, dict)
        for r in (e.get("runners") or [])
        if isinstance(r, dict)
    )


async def _cached_fallback(name: str, factory) -> dict:
    """Return a fallback snapshot, refreshing at most every TTL.

    The last good table is held in memory *and* on the data volume. Modal runs
    each cron tick in a fresh container, so without the disk copy a blocked
    cycle started with an empty cache and stripped every fallback price; the
    next successful cycle put them back — the alternation seen on the HUD.
    Stale data is dropped after FALLBACK_MAX_STALE_SECS so it cannot masquerade
    as live.
    """
    now = time.time()
    hit = _FALLBACK_CACHE.get(name)
    disk_ts, disk_snap = _load_fallback_disk(name)

    candidates = []
    if hit:
        candidates.append(hit)
    if disk_snap:
        candidates.append((disk_ts, disk_snap))
    best = max(candidates, key=lambda x: x[0]) if candidates else None
    age = (now - best[0]) if best else float("inf")

    if best and age < FALLBACK_SNAPSHOT_TTL_SECS:
        _FALLBACK_CACHE[name] = best
        return best[1]

    def stale_or_empty():
        if best and age < FALLBACK_MAX_STALE_SECS:
            _FALLBACK_CACHE[name] = best
            return best[1]
        if best:
            logger.warning(
                "%s fallback data is %.0f min old and now discarded",
                name, age / 60,
            )
            _FALLBACK_CACHE.pop(name, None)
        return {"events": {}, "count": 0}

    try:
        snap = await factory()
    except Exception as exc:  # noqa: BLE001 - a fallback must never kill a cycle
        logger.warning("%s fallback fetch failed: %s", name, exc)
        return stale_or_empty()

    if _fallback_has_prices(snap):
        _FALLBACK_CACHE[name] = (now, snap)
        _save_fallback_disk(name, snap, now)
        return snap

    if isinstance(snap, dict) and snap.get("events"):
        logger.debug("%s returned events but no prices — keeping last good table", name)
    return stale_or_empty()

async def _collect_sources(
    pending: Dict[str, "asyncio.Task"],
    timeout: float = SOURCE_PHASE_TIMEOUT_SECS,
) -> Dict[str, Any]:
    """Await every upstream source under one overall deadline.

    Returns ``{name: value}`` for sources that answered and ``{name: None}``
    for sources that failed or overran. Unfinished tasks are cancelled and
    awaited so a stuck curl_cffi socket cannot outlive the fetch phase. A
    source that legitimately reports zero events keeps its value, so callers
    can still tell "no racing today" from "no answer".
    """
    if not pending:
        return {}
    done, not_done = await asyncio.wait(set(pending.values()), timeout=timeout)
    results: Dict[str, Any] = {}
    for name, task in pending.items():
        if task in done:
            if task.cancelled():
                results[name] = None
                continue
            exc = task.exception()
            results[name] = None if exc is not None else task.result()
        else:
            task.cancel()
            results[name] = None
    if not_done:
        await asyncio.gather(*not_done, return_exceptions=True)
    return results


def _sast_to_utc(off_time: Optional[datetime]) -> Optional[datetime]:
    """Convert a SAST wall-clock datetime to the container's UTC frame (-2h).

    Betfair stamps ``bf_off_time`` as a SAST wall clock; the monitor container
    runs UTC. SA has no DST, so a flat -2h shift is exact (mirrors the inverse
    of ``_sast_wall``).
    """
    if off_time is None:
        return None
    try:
        return off_time - timedelta(hours=2)
    except (TypeError, ValueError, OverflowError):
        return None


def _resolve_race_off_utc(event: dict, now_utc: datetime) -> Optional[datetime]:
    """Best UTC off-time for a race, from Betway ``t``/``st`` and Betfair.

    Betway's ``t``/``st`` are UTC wall-clock (verified against GetDaily's
    ``expectedStartEpoch``). Betfair provides an exact UTC epoch
    (``bf_off_epoch_ms`` / ``offTimeEpochMs``) for every market; prefer it.
    The SAST wall-clock string (``bf_off_time``) is only a fallback for older
    snapshots — it is SAST by conversion so subtracting 2h recovers UTC for SA,
    but midnight-sentinel/rollover edges made AU/international races look
    unparseable and kept them open for hours.
    """
    bf_off = None
    epoch = event.get("bf_off_epoch_ms") or event.get("offTimeEpochMs")
    if epoch:
        try:
            bf_off = datetime.fromtimestamp(int(epoch) / 1000, tz=timezone.utc).replace(tzinfo=None)
        except (TypeError, ValueError, OSError):
            bf_off = None

    if bf_off is None:
        bf_raw = event.get("bf_off_time")
        # Betfair's wall-clock must resolve against the SAME "now" as Betway's,
        # otherwise the day base silently falls back to the host clock and the
        # result drifts a whole day on any machine whose date differs.
        bf_off = (
            _sast_to_utc(_parse_race_off_time(bf_raw, race_date=now_utc))
            if bf_raw
            else None
        )

    bw_raw = event.get("t") or event.get("st")
    # Force the parser's "today" base to UTC so the result does not depend on
    # which timezone the host/container happens to be running in.
    bw_off = _parse_race_off_time(bw_raw, race_date=now_utc) if bw_raw else None
    if bw_off is not None:
        delta = (bw_off - now_utc).total_seconds()
        hhmm = str(bw_raw).strip()[:5]
        # Only midnight sentinels and far-FUTURE times are placeholders.
        # A time hours in the PAST is a legitimate finished race — rejecting
        # it sends the closer down the first_seen TTL path and keeps a ghost
        # alive for 6h (Australia/NZ races on the HUD, 2026-11-22).
        if hhmm in {"00:00", "00:01", "23:59"} or delta > 6 * 3600:
            bw_off = None

    # Exact Betway epoch wins over the wall-clock guess above. A day card
    # legitimately holds races up to ~18h ahead (the evening UK/US meetings,
    # listed from early morning), which the 6h placeholder guard rejects and
    # the nearest-day parse can fold into yesterday — closing them as overdue
    # ~11h before post time (15 Dec 2026: Wolverhampton's whole card). The
    # epoch needs neither guard nor rollback.
    bw_epoch = event.get("bw_start_epoch")
    if bw_epoch:
        try:
            secs = float(bw_epoch)
            if secs > 1e11:  # milliseconds
                secs /= 1000.0
            bw_off = datetime.fromtimestamp(
                secs, tz=timezone.utc
            ).replace(tzinfo=None)
        except (TypeError, ValueError, OSError):
            pass

    if bw_off and bf_off:
        if abs((bw_off - bf_off).total_seconds()) > 3 * 3600:
            # Wild disagreement: one of them is a placeholder/stamp error.
            # Pick the one nearer to now rather than stranding a live race
            # or resurrecting a finished one.
            return min((bw_off, bf_off), key=lambda d: abs((d - now_utc).total_seconds()))
        # Both plausible: the earlier off-time clears ghosts promptly.
        return min(bw_off, bf_off)
    return bw_off or bf_off


def _close_overdue_races(
    events: dict,
    max_minutes_after_off: int = 5,
    now_utc: datetime = None,
) -> dict:
    """Remove races whose scheduled off-time has passed by > max_minutes_after_off.

    Off-time source preference: the earlier of Betway's UTC ``t``/``st`` and
    Betfair's SAST ``bf_off_time`` (converted to UTC) — see
    :func:`_resolve_race_off_utc`. Catches races where Betway never sets
    ``isFinished`` (common for UK/Ireland tracks) and where Betway display
    times are placeholders. Races with no parseable time from any source are
    stamped ``first_seen`` and dropped once older than
    ``UNPARSEABLE_RACE_TTL_SECS`` so they cannot persist indefinitely.

    Betfair-only events (bf_off_time present but no Betway t/st) that are
    older than 2h are also dropped — these are ghost markets that Betfair
    keeps open for settlement but Betway never listed.

    Surviving races are stamped ``expires_at`` (epoch secs = off-time + grace)
    so readers that see a snapshot minutes later (HUD, worker KV, Telegram)
    can still drop a race that finished in the meantime.
    """
    # Naive UTC throughout: bf_off_time is converted to UTC and Betway's t/st
    # are UTC, so comparing against a local-clock "now" was another source of
    # 2-hour drift when this ran outside the UTC container.
    now = (
        now_utc.replace(tzinfo=None)
        if isinstance(now_utc, datetime)
        else datetime.now(timezone.utc).replace(tzinfo=None)
    )
    now_ts = now.replace(tzinfo=timezone.utc).timestamp()
    grace_secs = max_minutes_after_off * 60
    filtered = {}
    for eid, e in events.items():
        # Lifetime guard. ``t`` is a wall clock with no date, so a race carried
        # forward from Saturday re-parses as *today* at the same HH:MM and looks
        # upcoming forever (2026-11-23: 15 Scottsville races on a Monday with no
        # SA meeting). ``card_since`` is an absolute epoch stamped once and never
        # cleared, so no race can outlive a day on the card. It is deliberately
        # separate from ``first_seen``, which only tracks unparseable off-times.
        since = e.get("card_since")
        try:
            lifetime = now_ts - float(since) if since is not None else None
        except (TypeError, ValueError):
            lifetime = None
        if lifetime is not None and lifetime > RACE_MAX_LIFETIME_SECS:
            logger.info(
                "Race dropped by card lifetime: %s R%s (first seen %.1fh ago)",
                e.get("en", "?"), e.get("raceNumber", "?"), lifetime / 3600,
            )
            continue
        e.setdefault("card_since", now_ts)

        off_time = _resolve_race_off_utc(e, now)
        if off_time:
            # A race starting after SAST midnight belongs to tomorrow's card.
            # Betway's "Today" (timeZoneOffset=2) includes late US meetings
            # that cross midnight, and Betfair's TODAY bucket does too — the
            # HUD must show one SAST day at a time (2026-11-23).
            sast_day = (off_time + timedelta(hours=2)).date()
            now_sast_day = (now + timedelta(hours=2)).date()
            if sast_day > now_sast_day:
                logger.info(
                    "Race deferred to tomorrow's card: %s R%s (off %s UTC)",
                    e.get("en", "?"), e.get("raceNumber", "?"),
                    off_time.strftime("%H:%M"),
                )
                continue
            if (now - off_time).total_seconds() > grace_secs:
                logger.info(f"Race auto-closed by off-time: {e.get('en','?')} R{e.get('raceNumber','?')} (off {e.get('bf_off_time') or e.get('t') or e.get('st')}, now {now.strftime('%H:%M')}Z)")
                continue
            e.pop("first_seen", None)
            e["expires_at"] = off_time.replace(tzinfo=timezone.utc).timestamp() + grace_secs
            filtered[eid] = e
            continue
        # No parseable time from any source: stamp first sight, TTL-drop old ones.
        first_seen = e.get("first_seen")
        try:
            age = now_ts - float(first_seen) if first_seen is not None else None
        except (TypeError, ValueError):
            age = None
        if age is None:
            e["first_seen"] = now_ts
            filtered[eid] = e
            continue
        if age > UNPARSEABLE_RACE_TTL_SECS:
            logger.info(f"Race dropped by first-seen TTL: {e.get('en','?')} R{e.get('raceNumber','?')} (unparseable off-time, seen {age / 3600:.1f}h)")
            continue
        filtered[eid] = e

    # Second pass: drop Betfair-only ghost events. These are races that
    # Betfair keeps open for settlement (often 2h+) but Betway never listed
    # (no Betway-native t/st field). Without this pass they re-inflate the
    # dashboard count on every cycle via the last-good fallback cache.
    _BF_ONLY_GHOST_SECS = 2 * 60 * 60  # 2 hours
    cleaned = {}
    for eid, e in filtered.items():
        if (e.get("bf_off_time") or e.get("bf_off_epoch_ms") or e.get("offTimeEpochMs")) and not (e.get("t") or e.get("st")):
            # Betfair-injected only — check age via exact epoch, then SAST string.
            bf_off2 = None
            epoch = e.get("bf_off_epoch_ms") or e.get("offTimeEpochMs")
            if epoch:
                try:
                    bf_off2 = datetime.fromtimestamp(int(epoch) / 1000, tz=timezone.utc).replace(tzinfo=None)
                except (TypeError, ValueError, OSError):
                    bf_off2 = None
            if bf_off2 is None and e.get("bf_off_time"):
                bf_off2 = _sast_to_utc(_parse_race_off_time(e.get("bf_off_time"), race_date=now))
            if bf_off2 and (now - bf_off2).total_seconds() > _BF_ONLY_GHOST_SECS:
                logger.info(
                    "Betfair-only ghost dropped: %s R%s (off %s, age %.1fh)",
                    e.get("en", "?"), e.get("raceNumber", "?"),
                    e.get("bf_off_time") or epoch,
                    (now - bf_off2).total_seconds() / 3600,
                )
                continue
        cleaned[eid] = e
    return cleaned


def _outage_start(previous: object = None) -> str:
    """ISO stamp for the *start* of a feed outage.

    A failed cycle used to stamp ``stale_since`` with "now", so a four-hour
    outage always read as "4 min" in the HUD — the age reset every five
    minutes and the banner looked like a random blip. When the previous
    snapshot was already stale, keep its (older) start; otherwise start now.
    Never returns a future timestamp.
    """
    now = datetime.now()
    if isinstance(previous, str) and previous:
        try:
            prev_dt = datetime.fromisoformat(previous)
            return min(prev_dt, now).isoformat()
        except Exception:
            pass
    return now.isoformat()


def _log_feed_health(state: dict) -> None:
    """Emit one greppable freshness record per monitor cycle.

    Ops should be able to answer "how stale is the card right now?" from the
    logs alone, without correlating betway-api, L7-Monitor and snapshot-writer
    lines. The HUD banner is the user-facing half of the same fact.
    """
    events = state.get("events") or {}
    down = state.get("fetch_ok") is False or state.get("stale") is True
    cache_note = "daily_cache=true" if state.get("daily_from_cache") else "daily_cache=false"
    if down:
        logger.warning(
            "Feed health: fetch_ok=%s races=%d stale=true %s since=%s error=%s",
            state.get("fetch_ok"),
            len(events),
            cache_note,
            state.get("stale_since"),
            str(state.get("fetch_error") or "")[:120],
        )
    else:
        logger.info(
            "Feed health: fetch_ok=%s races=%d %s",
            state.get("fetch_ok"), len(events), cache_note,
        )


def _recover_empty_snapshot(state: dict) -> dict:
    """Guard against persisting a 0-race card.

    A cycle can legitimately prune to zero at the end of the racing day, but a
    *sudden* empty result while the previous snapshot's races are still current
    is almost always an upstream hiccup (Betway returns HTTP 200 with an empty
    card, a parse miss, a partial feed). Persisting that blanks the HUD, the KV
    odds cache and Telegram at once — the "data keeps disappearing" symptom.

    Recovery: re-sanitize the previous file's events (so expired/finished races
    are still dropped) and reuse the survivors, stamped ``stale`` with a
    ``SNAPSHOT_EMPTY_GUARD`` healing event. When the previous card has genuinely
    expired, the sanitizer returns nothing and the empty state stands.
    """
    try:
        with open(MARKET_SNAPSHOT_PATH) as f:
            prev = json.load(f)
    except Exception as exc:
        logger.debug("Empty-snapshot guard: no previous file (%s)", exc)
        return state

    prev_events = prev.get("events") if isinstance(prev, dict) else None
    if not prev_events:
        return state

    try:
        from core_agent.core.snapshot_writer import sanitize_snapshot

        recovered = sanitize_snapshot({"events": prev_events}, source="monitor")["events"]
    except Exception as exc:  # pragma: no cover - defensive
        logger.debug("Empty-snapshot guard: sanitize failed (%s)", exc)
        return state

    if not recovered:
        # Previous card is genuinely over — accept the empty result.
        return state

    guarded = dict(state)
    guarded["events"] = recovered
    guarded["stale"] = True
    # Continue the outage clock instead of restarting it every cycle (Nov-21:
    # a 2h40m Betway block displayed as "4 min" because each failed cycle
    # re-stamped stale_since with the current time).
    prev_stale_since = prev.get("stale_since") if isinstance(prev, dict) else None
    prev_was_stale = isinstance(prev, dict) and (
        prev.get("stale") is True or prev.get("fetch_ok") is False
    )
    guarded["stale_since"] = _outage_start(
        prev_stale_since if prev_was_stale else guarded.get("stale_since")
    )
    _write_healing_event(
        "SNAPSHOT_EMPTY_GUARD",
        f"Cycle pruned to 0 races while {len(recovered)} previous race(s) were still current — reusing them (stale)",
        status="WARN",
    )
    logger.warning(
        "Empty-snapshot guard: cycle produced 0 races, reusing %d still-current race(s)",
        len(recovered),
    )
    return guarded


def _race_num_from_text(text) -> int:
    """Best-effort race number from a race-name string ("R5 1800m Mdn" -> 5).

    Used by the Betfair merge fallback when the event carries no explicit
    ``raceNumber`` (stale caches, bet-type market names). Returns -1 when
    unparseable so callers can skip without raising.
    """
    if not isinstance(text, str):
        return -1
    import re as _re

    m = _re.search(r"\bR(\d{1,2})\b", text)
    if not m:
        return -1
    try:
        return int(m.group(1))
    except (ValueError, TypeError):
        return -1


def _norm_course(c: str) -> str:
    """Normalise course name for cross-source matching."""
    n = c.lower().strip()
    n = n.replace(" racecourse", "").replace(" park", "").strip()
    # Also normalise hyphens: "Lingfield Park" vs "lingfield-park"
    n = n.replace("-", " ").replace("_", " ").strip()
    # SportyBet suffixes UK courses ("Newcastle Uk") while the card says
    # "Newcastle". Without this the two never matched and every runner stayed
    # SP even though the same book had real prices for those races.
    n = re.sub(r"\s+(uk|england|scotland|wales|ireland)$", "", n, flags=re.I).strip()
    return _normalise(n)


def _sast_today_str() -> str:
    """Return today's date in SAST (Africa/Johannesburg), not container UTC."""
    try:
        from zoneinfo import ZoneInfo

        return datetime.now(ZoneInfo("Africa/Johannesburg")).strftime("%Y-%m-%d")
    except Exception:
        # Fallback: preserve previous behavior if tzdata/ZoneInfo unavailable.
        return datetime.now().strftime("%Y-%m-%d")


def _merge_ro_into(betway_state: dict, ro_snapshot: dict):
    """Inject racing-odds.com data into matching Betway events/runners.

    Matches by (date, course, time) with fuzzy fallbacks for
    date offsets (±1 day), course name variations, and horse name
    variations via difflib.
    """
    ro_events = ro_snapshot.get("events", {})
    if not ro_events:
        logger.info("Racing-Odds returned no events -- skipping merge")
        return

    # Build lookup keyed by (date, course)
    ro_lookup: Dict[str, Dict] = {}
    for e in ro_events.values():
        date = e.get("date", "")
        key = f"{date}|{_norm_course(e.get('course',''))}|{_norm_time(e.get('t',''))}"
        ro_lookup[key] = {
            "horses": {_normalise(r["name"]): r for r in e.get("runners", [])},
            "horse_names": [_normalise(r["name"]) for r in e.get("runners", [])],
            "original_horses": {_normalise(r["name"]): r["name"] for r in e.get("runners", [])},
        }

    today_str = _sast_today_str()
    # Also try yesterday / tomorrow for date-offset matching
    date_candidates = [today_str]
    try:
        dt = datetime.strptime(today_str, "%Y-%m-%d")
        date_candidates.append((dt - timedelta(days=1)).strftime("%Y-%m-%d"))
        date_candidates.append((dt + timedelta(days=1)).strftime("%Y-%m-%d"))
    except ValueError:
        pass

    merged_races = 0
    fuzzy_horse_matches = 0
    for event in betway_state.get("events", {}).values():
        bw_course = _norm_course(event.get("course", ""))
        bw_time = _norm_time(event.get("t", ""))
        ro_match = None

        # Try exact match across candidate dates
        for d in date_candidates:
            key = f"{d}|{bw_course}|{bw_time}"
            ro_match = ro_lookup.get(key)
            if ro_match:
                break

        # Fallback: try fuzzy course matching (strip more aggressively)
        if not ro_match:
            bw_course_stripped = bw_course.replace("park", "").replace("racecourse", "").replace(" ", "").strip()
            for d in date_candidates:
                for rok, rov in ro_lookup.items():
                    rok_course = _norm_course(rok.split("|")[1]) if "|" in rok else ""
                    rok_stripped = rok_course.replace("park", "").replace("racecourse", "").replace(" ", "").strip()
                    if rok_stripped == bw_course_stripped and rok.endswith(f"|{bw_time}"):
                        ro_match = rov
                        break
                if ro_match:
                    break

        if not ro_match:
            continue

        merged_races += 1
        for runner in event.get("runners", []):
            rn = _normalise(runner.get("name", ""))
            ro_horse = ro_match["horses"].get(rn)
            if not ro_horse:
                # Fuzzy horse name matching
                matches = difflib.get_close_matches(rn, ro_match["horse_names"], n=1, cutoff=0.6)
                if matches:
                    ro_horse = ro_match["horses"].get(matches[0])
                    fuzzy_horse_matches += 1
            if not ro_horse:
                continue
            ro_odds = ro_horse.get("odds") or ro_horse.get("odds_decimal") or 0
            try:
                ro_odds = float(ro_odds)
            except (TypeError, ValueError):
                ro_odds = 0.0
            if ro_odds > 1.0:
                try:
                    current = float(runner.get("odds") or 0)
                except (TypeError, ValueError):
                    current = 0.0
                # Additive only: never overwrite a real Betway/Betfair/SportyBet
                # price. racing-odds fills the "no market" gap (USA SP runners)
                # and carries provenance so the report can name the source.
                if current <= 1.0:
                    runner["odds"] = ro_odds
                    runner["price_source"] = "racing-odds"
                runner["ro_odds"] = ro_odds
                runner["ro_bookmakers"] = ro_horse.get("ro_bookmakers") or ro_horse.get("bookmakers") or {}

    logger.info(
        "Racing-Odds merged into %d/%d Betway races (fuzzy horse matches: %d)",
        merged_races, len(betway_state.get("events", {})), fuzzy_horse_matches,
    )


def _sast_wall(time_hhmm: str) -> str:
    """Shift a UTC wall-clock HH:MM to SAST wall-clock (+2h, no DST in SA).

    Betway display times are UTC walls (epoch rendered in UTC containers)
    while Betfair stamps SAST walls (epoch rendered with tz=_SAST) — the
    same instant reads 2h apart ("12:40" vs "14:40"). Comparing in one
    frame is what makes UK/IRE cards (whose race names carry no R-number
    for the raceNumber fallback) merge at all. Returns "" when unparseable.
    """
    try:
        parts = str(time_hhmm or "").strip().split(":")
        h, m = int(parts[0]), int(parts[1])
        return f"{(h + 2) % 24:02d}:{m:02d}"
    except (ValueError, TypeError, IndexError):
        return ""


def _fill_missing_runner_fields(target: dict, source: dict) -> bool:
    """Copy only genuinely-missing descriptive fields, never a real value.

    The Betfair spine has no jockey or draw and names the trainer ``trainer``;
    SoccerShop and SportyBet carry all three. Their racecards already matched
    by course/race/horse for price hydration, so the same match can safely
    enrich the empty columns without guessing anything.
    """
    filled = False
    for key in ("jockeyName", "trainerName", "draw", "age", "weight", "timeForm", "topTip"):
        value = source.get(key)
        if value in (None, "", "TBA", "U", "0", 0):
            continue
        if target.get(key) in (None, "", "TBA", "U", "0", 0):
            target[key] = value
            filled = True
    return filled


def _merge_soccershop_into(state: dict, ss_snapshot: dict) -> None:
    """Hydrate unpriced runners ('SP', 0, or missing) in state with SoccerShop/Ambernet prices.

    Matches by normalized course and runner name. Never overwrites an existing
    valid price (> 1.0) from Betway.
    """
    if not isinstance(state, dict) or not isinstance(ss_snapshot, dict):
        return
    ss_events = ss_snapshot.get("events")
    if not isinstance(ss_events, dict) or not ss_events:
        return

    odds_by_course: dict = {}
    for ev in ss_events.values():
        if not isinstance(ev, dict):
            continue
        course = _norm_course(ev.get("course"))
        if not course:
            continue
        priced = {}
        for r in ev.get("runners") or []:
            if not isinstance(r, dict):
                continue
            o = r.get("odds")
            if isinstance(o, (int, float)) and o > 1.0 and r.get("name"):
                priced[_spine_horse_key(r["name"])] = r
        if priced:
            odds_by_course.setdefault(course, {}).update(priced)

    if not odds_by_course:
        return

    hydrated = 0
    for ev in (state.get("events") or {}).values():
        if not isinstance(ev, dict):
            continue
        course = _norm_course(ev.get("course") or str(ev.get("en") or "").split(":")[-1])
        if not course:
            continue
        course_odds = odds_by_course.get(course)
        if not course_odds:
            continue
        for r in ev.get("runners") or []:
            if not isinstance(r, dict):
                continue
            curr_odds = r.get("odds")
            if curr_odds in (None, "", "SP", 0, "0"):
                hkey = _spine_horse_key(r.get("name") or r.get("outcomeName"))
                source_runner = course_odds.get(hkey)
                if source_runner:
                    r["odds"] = source_runner["odds"]
                    r["price_source"] = "soccershop"
                    _fill_missing_runner_fields(r, source_runner)
                    hydrated += 1

    if hydrated:
        logger.info("SoccerShop fallback hydrated %d unpriced runner(s)", hydrated)


def _merge_sportybet_into(state: dict, sb_snapshot: dict) -> None:
    """Hydrate unpriced runners from SportyBet (BetMakers Apollo).

    Matched on (course, race number) first, because a fallback book can list a
    meeting Betway never returned and its race numbering is the only stable
    link. Horse-name matching then fills the runners. Never overwrites a real
    price.
    """
    if not isinstance(state, dict) or not isinstance(sb_snapshot, dict):
        return
    sb_events = sb_snapshot.get("events")
    if not isinstance(sb_events, dict) or not sb_events:
        return

    by_race: dict = {}
    by_course: dict = {}
    for ev in sb_events.values():
        if not isinstance(ev, dict):
            continue
        course = _norm_course(ev.get("course"))
        if not course:
            continue
        try:
            num = int(ev.get("raceNumber") or 0)
        except (TypeError, ValueError):
            num = 0
        priced = {}
        for r in ev.get("runners") or []:
            if not isinstance(r, dict):
                continue
            o = r.get("odds")
            if isinstance(o, (int, float)) and o > 1.0 and r.get("name"):
                priced[_spine_horse_key(r["name"])] = r
        if not priced:
            continue
        if num:
            by_race.setdefault((course, num), {}).update(priced)
        by_course.setdefault(course, {}).update(priced)

    if not by_race and not by_course:
        return

    hydrated = 0
    for ev in (state.get("events") or {}).values():
        if not isinstance(ev, dict):
            continue
        course = _norm_course(ev.get("course") or str(ev.get("en") or "").split(":")[-1])
        if not course:
            continue
        try:
            num = int(ev.get("raceNumber") or 0)
        except (TypeError, ValueError):
            num = 0
        # With a race number we match strictly: a course-only fallback could
        # put race 3's prices on race 7. Course-wide is used only when the
        # number is unknown, and the horse name must still agree.
        card_keys = {
            _spine_horse_key(r.get("name") or r.get("outcomeName"))
            for r in (ev.get("runners") or []) if isinstance(r, dict)
        }
        horse_map = by_race.get((course, num)) if num else by_course.get(course)
        direct_hits = len(card_keys & set(horse_map or {}))

        # A matching race number is NOT proof of a matching race: Newcastle
        # card R7 and SportyBet R7 hold entirely different fields. Only accept
        # the direct match when the horse names agree; otherwise look for the
        # race with the strongest overlap and copy prices for agreeing names
        # only, so a wrong race can never contaminate the card.
        if num and (not horse_map or direct_hits < 3):
            best, best_hits = None, 0
            for (rc, _rn), candidates in by_race.items():
                if rc != course:
                    continue
                hits = len(card_keys & set(candidates))
                if hits > best_hits:
                    best, best_hits = candidates, hits
            if best is not None and best_hits >= 3 and best_hits >= len(card_keys) / 2:
                logger.info(
                    "SportyBet race-number offset: %s R%d matched by %d/%d horse names",
                    course, num, best_hits, len(card_keys),
                )
                horse_map = best

        if not horse_map:
            continue
        for r in ev.get("runners") or []:
            if not isinstance(r, dict):
                continue
            if r.get("odds") not in (None, "", "SP", 0, "0"):
                continue
            source_runner = horse_map.get(_spine_horse_key(r.get("name") or r.get("outcomeName")))
            if source_runner:
                r["odds"] = source_runner["odds"]
                r["price_source"] = "sportybet"
                _fill_missing_runner_fields(r, source_runner)
                hydrated += 1

    if hydrated:
        logger.info("SportyBet fallback hydrated %d unpriced runner(s)", hydrated)

# SportyBet lists Hong Kong meetings (Happy Valley / Sha Tin) that neither
# Betway nor Betfair's horse-racing feed returns at all. These are real races
# with real fixed prices, so they are added to the card the same additive way
# as the Betfair spine: only when not already present, never replacing a race
# another book owns.
SPORTYBET_SPINE_COURSES = ("happyvalley", "shatin")


def _apply_sportybet_spine(state: dict, sb_snapshot: dict) -> int:
    """Add missing HK meetings from SportyBet. Returns the number added."""
    if not isinstance(state, dict) or not isinstance(sb_snapshot, dict):
        return 0
    sb_events = sb_snapshot.get("events")
    if not isinstance(sb_events, dict) or not sb_events:
        return 0

    existing = set()
    for key, ev in (state.get("events") or {}).items():
        if not isinstance(ev, dict):
            continue
        course = _norm_course(ev.get("course") or str(ev.get("en") or "").split(":")[-1])
        if not course:
            continue
        try:
            num = int(ev.get("raceNumber") or 0)
        except (TypeError, ValueError):
            num = 0
        if num:
            existing.add((course, num))
        t = _norm_time(str(ev.get("t") or ""))
        if t:
            existing.add((course, t))

    added = 0
    for key, ev in sb_events.items():
        if not isinstance(ev, dict) or key in (state.get("events") or {}):
            continue
        course = _norm_course(ev.get("course") or str(ev.get("en") or "").split(":")[-1])
        if not course or not any(c in course for c in SPORTYBET_SPINE_COURSES):
            continue
        runners = [r for r in (ev.get("runners") or []) if isinstance(r, dict)]
        if not any(
            isinstance(r.get("odds"), (int, float)) and r["odds"] > 1.0
            for r in runners
        ):
            continue
        try:
            num = int(ev.get("raceNumber") or 0)
        except (TypeError, ValueError):
            num = 0
        t = _norm_time(str(ev.get("t") or ""))
        if (course, num) in existing or (course, t) in existing:
            continue
        if num:
            existing.add((course, num))
        if t:
            existing.add((course, t))

        new_ev = dict(ev)
        new_ev["source"] = "sportybet"
        new_ev["price_source"] = "sportybet"
        new_runners = []
        for r in runners:
            nr = dict(r)
            if isinstance(nr.get("odds"), (int, float)) and nr["odds"] > 1.0:
                nr["price_source"] = "sportybet"
            new_runners.append(nr)
        new_ev["runners"] = new_runners
        (state.setdefault("events", {}))[key] = new_ev
        added += 1

    if added:
        state["count"] = len(state.get("events") or {})
        logger.info("SportyBet spine supplied %d missing HK race(s)", added)
    return added


def _apply_fallback_merges(
    state: dict,
    bf_snapshot: dict,
    ss_snapshot: dict,
    sb_snapshot: dict = None,
) -> None:
    """Re-run the fallback merges *after* the spine has built the card.

    The merges used to run before ``_apply_betfair_spine``, so on a day Betway
    is blocked the spine created every race after the merges had finished and
    nothing was ever hydrated — the card showed 126 races, 0 prices, no form.
    These merges only fill gaps, so running them again is safe.
    """
    # The Betfair feed calls it "trainer"; the HUD and league API read
    # "trainerName". Surface the real value instead of showing TBA.
    for ev in (state.get("events") or {}).values():
        if isinstance(ev, dict):
            for r in (ev.get("runners") or []):
                if isinstance(r, dict) and r.get("trainer") and not r.get("trainerName"):
                    r["trainerName"] = r["trainer"]

    _merge_bf_into(state, bf_snapshot)
    _merge_soccershop_into(state, ss_snapshot)
    if sb_snapshot:
        _merge_sportybet_into(state, sb_snapshot)


def _merge_bf_into(betway_state: dict, bf_snapshot: dict) -> None:
    """Inject Betfair SA form data (gear + days since last run) into matching
    Betway events/runners. Adds two optional fields per runner; never modifies
    existing snapshot fields, never raises.

    Matching: scope per (course, time). Horse names: exact-first (whitespace/
    case-normalized) then ``difflib`` fuzzy (0.6 cutoff). One-to-one
    assignment: already-matched Betfair runners are excluded from later
    candidate pools so two SA horses with similar names can't swap gear.
    """
    bf_events = bf_snapshot.get("events") if isinstance(bf_snapshot, dict) else None
    if not bf_events:
        logger.info("Betfair SA returned no events -- skipping merge")
        return

    merged_races = 0
    fuzzy_horse_matches = 0
    for event in betway_state.get("events", {}).values():
        course_key = _norm_course(event.get("course", ""))
        time_key = _norm_time(event.get("t", ""))
        if not course_key or not time_key:
            continue

        bf_match = None
        time_sast = _sast_wall(time_key)
        # Two passes: exact-frame first, UTC->SAST shifted second. A single
        # pass could pair a race with a different race 2h later in meetings
        # where both frames appear.
        for shifted in (False, True):
            for bf in bf_events.values():
                if not isinstance(bf, dict):
                    continue
                if _norm_course(bf.get("course", "")) != course_key:
                    continue
                bf_time = _norm_time(bf.get("t", ""))
                # Exact match (same frame) or UTC->SAST shifted match: Betway
                # times are UTC walls, Betfair times SAST walls ("12:40" UTC
                # is "14:40" SAST — same instant, different wall clock).
                want = time_sast if shifted else time_key
                if not want or bf_time != want:
                    continue
                bf_match = bf
                break
            if bf_match:
                break
        if not bf_match:
            # Fallback: same course + same race number. Betway display times
            # can be placeholders ("12:00") while Betfair carries the exact
            # off-time, which would otherwise block the whole merge.
            try:
                bw_race_num = int(event.get("raceNumber", event.get("race_number", -1)))
            except (ValueError, TypeError):
                bw_race_num = -1
            if bw_race_num > 0:
                for bf in bf_events.values():
                    if not isinstance(bf, dict):
                        continue
                    if _norm_course(bf.get("course", "")) != course_key:
                        continue
                    try:
                        bf_race_num = int(bf.get("raceNumber", -1))
                    except (ValueError, TypeError):
                        bf_race_num = -1
                    if bf_race_num < 0:
                        # Stale caches predate the raceNumber field; the /all
                        # race name ("R5 1800m Mdn") still carries it.
                        bf_race_num = _race_num_from_text(bf.get("raceName"))
                    if bf_race_num == bw_race_num:
                        bf_match = bf
                        break
        if not bf_match:
            continue

        # Stamp the exact Betfair off-time (additive only). Downstream gates
        # prefer this over display times that may be placeholders.
        bf_off = bf_match.get("offTime")
        if bf_off and "bf_off_time" not in event:
            event["bf_off_time"] = bf_off
        bf_epoch = bf_match.get("offTimeEpochMs")
        if bf_epoch and "bf_off_epoch_ms" not in event:
            try:
                event["bf_off_epoch_ms"] = int(bf_epoch)
            except (TypeError, ValueError):
                pass
        bf_date = bf_match.get("eventDate")
        if bf_date and "bf_event_date" not in event:
            event["bf_event_date"] = bf_date
        bf_dist = bf_match.get("distanceM")
        if bf_dist and "distance_m" not in event:
            event["distance_m"] = bf_dist

        bf_runners = bf_match.get("runners") or []
        if not bf_runners:
            continue

        matched_bf_indices: set = set()
        for bw_runner in event.get("runners") or []:
            bw_name = (bw_runner.get("name") or bw_runner.get("outcomeName") or "").strip()
            if not bw_name:
                continue
            bw_norm = _bf_normalise(bw_name)

            # 1. Exact match (case + whitespace insensitive)
            chosen_idx = -1
            for i, r in enumerate(bf_runners):
                if i in matched_bf_indices:
                    continue
                bf_name = (r.get("name") or "").strip()
                if bf_name and _bf_normalise(bf_name) == bw_norm:
                    chosen_idx = i
                    break

            # 2. Fuzzy fallback (0.6 cutoff, one-to-one)
            if chosen_idx < 0:
                candidates = [
                    (i, _bf_normalise(r.get("name") or ""))
                    for i, r in enumerate(bf_runners)
                    if i not in matched_bf_indices and r.get("name")
                ]
                if not candidates:
                    continue
                matches = difflib.get_close_matches(
                    bw_norm,
                    [n for _, n in candidates],
                    n=1,
                    cutoff=0.6,
                )
                if matches:
                    target_norm = matches[0]
                    for i, n in candidates:
                        if n == target_norm:
                            chosen_idx = i
                            fuzzy_horse_matches += 1
                            break

            if chosen_idx < 0:
                continue
            matched_bf_indices.add(chosen_idx)
            bf_runner = bf_runners[chosen_idx]

            # 3. Attach (additive only; never overwrite existing fields)
            for key in (
                "gear",
                "daysSinceRun",
                "runner_comments",
                "jockey_claim",
                "official_rating",
                "pedigree",
                "owner",
                "verdict",
                "trainer",
                "age",
                "weight",
                "form",
            ):
                val = bf_runner.get(key)
                if val is not None and val != "" and key not in bw_runner:
                    bw_runner[key] = val
            # Non-runner flag travels both ways: Betfair REMOVED stamps the
            # Betway runner, and Betfair-only NRs (scratched after Betway
            # cached, or never listed) are injected so the NR signal can't
            # vanish — settlement auto-VOIDs on this, HUD badges it.
            if bf_runner.get("non_runner") and not bw_runner.get("non_runner"):
                bw_runner["non_runner"] = True
        # Inject unmatched Betfair non-runners (they can't win, but the
        # roster must show them as scratched, not silently absent).
        try:
            _existing = {
                _bf_normalise(str(rr.get("name") or rr.get("outcomeName") or ""))
                for rr in (event.get("runners") or []) if isinstance(rr, dict)
            }
            for _i, _br in enumerate(bf_runners):
                if _i in matched_bf_indices or not _br.get("non_runner"):
                    continue
                _bn = str(_br.get("name") or "").strip()
                if not _bn or _bf_normalise(_bn) in _existing:
                    continue
                (event.get("runners") or []).append({
                    "name": _bn,
                    "outcomeName": _bn,
                    "odds": "NR",
                    "non_runner": True,
                })
                _existing.add(_bf_normalise(_bn))
        except Exception:
            pass
        merged_races += 1

    logger.info(
        "Betfair SA merged into %d/%d Betway races (fuzzy horse matches: %d)",
        merged_races, len(betway_state.get("events", {})), fuzzy_horse_matches,
    )


def _spine_horse_key(name: Any) -> str:
    return "".join(c for c in str(name or "").lower() if c.isalnum())


def _apply_betfair_spine(state: dict, bf_snapshot: dict, now_utc: datetime = None) -> dict:
    """Union Betfair's live race list into the card without displacing Betway.

    Betway stays the primary source (it may be unblocked at any time, and it is
    the book we actually price against). Its card is only *incomplete* while
    GetEvent is refused, so Betfair markets that have no Betway counterpart are
    added as extra races. A Betway race always wins its slot — matched on
    (course, race number) and, when numbers differ between the sources, on
    (course, off-time) — so the same race can never appear twice.

    Races added from Betfair inherit Betway prices for the same meeting/race
    when Betway did list it under a different id; otherwise runners stay ``SP``
    and the HUD shows NO PRICES YET.
    """
    try:
        from core_agent.skills.parsers.betfair_sa import build_card_events
    except Exception as exc:  # pragma: no cover - defensive
        logger.debug("Betfair spine unavailable: %s", exc)
        return state

    try:
        spine = build_card_events(bf_snapshot, now_utc=now_utc)
    except Exception as exc:  # pragma: no cover - defensive
        logger.debug("Betfair spine build failed: %s", exc)
        return state
    if not spine:
        return state

    events = state.get("events")
    if not isinstance(events, dict):
        events = {}
        state["events"] = events

    # Index what Betway (or a previous spine) already covers.
    existing: set = set()
    # A horse runs once a day, so prices are matched per meeting rather than
    # per race number — Betway and Betfair sometimes number the same card
    # differently.
    odds_by_course: dict = {}
    for ev in events.values():
        if not isinstance(ev, dict):
            continue
        course = _norm_course(ev.get("course") or str(ev.get("en") or "").split(":")[-1])
        if not course:
            continue
        try:
            race_number = int(ev.get("raceNumber"))
        except (TypeError, ValueError):
            race_number = None
        if race_number:
            existing.add((course, race_number))
        t = _norm_time(str(ev.get("t") or ""))
        if t:
            existing.add((course, t))
        priced = {}
        for r in ev.get("runners") or []:
            if not isinstance(r, dict):
                continue
            o = r.get("odds")
            if isinstance(o, (int, float)) and o > 1 and r.get("name"):
                priced[_spine_horse_key(r["name"])] = o
        if priced:
            odds_by_course.setdefault(course, {}).update(priced)

    added = 0
    priced_races = 0
    for key, ev in spine.items():
        if key in events:
            continue
        course = _norm_course(ev.get("course"))
        race_number = ev.get("raceNumber")
        if course and (course, race_number) in existing:
            continue
        if course and (course, _norm_time(ev.get("t"))) in existing:
            continue
        prices = odds_by_course.get(course) if course else None
        if prices:
            hits = 0
            for r in ev.get("runners") or []:
                o = prices.get(_spine_horse_key(r.get("name")))
                if o:
                    r["odds"] = o
                    hits += 1
            if hits:
                priced_races += 1
        events[key] = ev
        added += 1

    if added:
        state["count"] = len(events)
        state["spine"] = {"source": "betfair", "races": added, "priced": priced_races}
        logger.info(
            "Betfair spine supplied %d race(s) missing from the card (%d with prices)",
            added,
            priced_races,
        )
    return state


def _drop_stale_card_entries(state: dict) -> dict:
    """Remove races that are not on today's GetDaily card.

    ``t`` is a wall clock with no date, so a carried-forward race from an earlier
    day re-parses as today at the same HH:MM and never expires (2026-11-23: 15
    Saturday Scottsville races on a Monday with no SA meeting, and a card that
    swung 349↔31↔272). GetDaily is authoritative for what exists today; Betfair
    spine rows (``bf:`` ids) are validated by their own market list instead.

    The id list alone is not authoritative either: an overnight GetDaily can be
    the previous day's card while the cache is stamped "today" (5 Dec 2026 — the
    abandoned 4 Dec Fairview/Greyville meeting stayed on the card all morning and
    every race re-anchored to today's clock). Each id's own SAST race day decides,
    and a fresh card with *no* race today closes every Betway row instead of
    being read as "no card, leave the gate open".
    """
    try:
        from core_agent.skills.parsers.betway_api import (
            daily_event_days,
            daily_event_ids,
        )

        days = daily_event_days()
    except Exception as exc:  # pragma: no cover - defensive
        logger.debug("Daily card check skipped: %s", exc)
        return state

    today_sast = (datetime.now(timezone.utc) + timedelta(hours=2)).date()
    today_ids: set = set()
    state_ids = state.get("daily_ids")
    if state_ids:
        for raw_id in state_ids:
            try:
                eid = int(raw_id)
            except (TypeError, ValueError):
                continue
            day = days.get(eid)
            # Unknown day is not proof of a ghost; a known earlier day is.
            if day is None or day == today_sast:
                today_ids.add(eid)
    if days:
        today_ids |= {
            eid for eid, day in days.items() if day is None or day == today_sast
        }
    if not today_ids:
        if not days:
            try:
                today_ids = daily_event_ids()
            except Exception:  # pragma: no cover - defensive
                return state
            if not today_ids:
                # No trustworthy card at all. The gate stays open for races we
                # cannot judge, but the last card we ever saw is still evidence
                # that the ids it listed on an earlier day are ghosts — that is
                # the Monday dark-day shape: Sunday's card was the only card on
                # the volume, so nothing was pruned and two Turffontein rows
                # whose UTC clock face had not passed yet stayed on the board.
                return _prune_proven_stale(state, today_sast)
        else:
            # A card exists but every row starts on an earlier day. That used
            # to close every Betway row outright — which is right when the card
            # is genuinely today's GetDaily, and catastrophic when it is a
            # restored/edge copy of yesterday's: 12 Dec 2026 07:02 SAST, the
            # monitor fell back to the Worker KV card, that stale daily list
            # was re-stamped "fresh", and its date gate deleted the whole
            # board (including today's rows the card never listed).
            # Evidence-only pruning keeps the ghost protection: the ids this
            # card *does* list on an earlier day are still dropped.
            logger.info(
                "GetDaily card has no race on %s — pruning only rows it proves are older",
                today_sast,
            )
            return _prune_proven_stale(state, today_sast, evidence=days)

    events = state.get("events") or {}
    kept: dict = {}
    dropped = 0
    for eid, ev in events.items():
        key = str(eid)
        if key.startswith("bf:"):
            # Validate carried-forward exchange rows by their absolute expiry:
            # a market starting after SAST midnight is tomorrow's card, even
            # if an earlier cycle admitted it before the date filter existed.
            exp = ev.get("expires_at") if isinstance(ev, dict) else None
            if isinstance(exp, (int, float)):
                off_day = (
                    datetime.fromtimestamp(exp - 120, timezone.utc)
                    + timedelta(hours=2)
                ).date()
                if off_day != today_sast:
                    dropped += 1
                    continue
            kept[eid] = ev
            continue
        try:
            numeric = int(key)
        except (TypeError, ValueError):
            kept[eid] = ev
            continue
        if numeric in today_ids:
            kept[eid] = ev
        else:
            dropped += 1
    if dropped:
        logger.info(
            "Dropped %d race(s) absent from today's GetDaily card (earlier days)",
            dropped,
        )
        state["events"] = kept
        state["count"] = len(kept)
    return _stamp_race_days(state, days)


def _prune_proven_stale(
    state: dict, today_sast, evidence: Optional[dict] = None
) -> dict:
    """Drop only the rows the last known GetDaily card proves are from another day.

    Used when no *fresh* card exists, which used to mean "gate open, prune
    nothing". An old card is weak authority: it may only condemn the ids it
    listed, never the ids it did not (those can come from SportyBet, Betfair or
    the daily scan). This is the difference between "yesterday's meeting is
    still on the board" and "a Betway outage deleted the card".

    ``evidence`` lets a caller pass a card it already holds (one that lists only
    earlier days) instead of re-reading the disk copy — the same card is still
    the authority for its own ids.
    """
    merged: dict = dict(evidence or {})
    try:
        from core_agent.skills.parsers.betway_api import daily_event_days_any_age

        for eid, day in daily_event_days_any_age().items():
            merged.setdefault(eid, day)
    except Exception as exc:  # pragma: no cover - defensive
        logger.debug("Stale card evidence unavailable: %s", exc)
    if not merged:
        return state
    stale_ids = {
        eid for eid, day in merged.items() if day is not None and day != today_sast
    }
    if not stale_ids:
        return state
    events = state.get("events") or {}
    kept: dict = {}
    dropped = 0
    for eid, ev in events.items():
        key = str(eid)
        if key.startswith("bf:"):
            kept[eid] = ev
            continue
        try:
            numeric = int(key)
        except (TypeError, ValueError):
            kept[eid] = ev
            continue
        if numeric in stale_ids:
            logger.info(
                "Dropped carried-forward race proven stale by the last card: %s R%s",
                ev.get("en", "?") if isinstance(ev, dict) else "?",
                ev.get("raceNumber", "?") if isinstance(ev, dict) else "?",
            )
            dropped += 1
            continue
        kept[eid] = ev
    if dropped:
        state["events"] = kept
        state["count"] = len(kept)
    return _stamp_race_days(state, merged)


def _stamp_race_days(state: dict, days: dict) -> dict:
    """Tag every race with its absolute SAST race day for display and sorting.

    The board shows an off-time clock face with no date, so a carried-forward
    row reads as "later today" forever and a punter cannot tell yesterday's
    meeting from this afternoon's. ``race_day`` is written only from absolute
    stamps — GetDaily's ``expectedStartEpoch`` for numeric rows and Betfair's
    expiry for ``bf:`` rows — never from the wall clock, and never overwritten
    once set.
    """
    events = state.get("events") or {}
    for eid, ev in events.items():
        if not isinstance(ev, dict) or ev.get("race_day"):
            continue
        key = str(eid)
        if key.startswith("bf:"):
            exp = ev.get("expires_at")
            if isinstance(exp, (int, float)) and exp > 0:
                ev["race_day"] = (
                    datetime.fromtimestamp(exp - 300, timezone.utc)
                    + timedelta(hours=2)
                ).date().isoformat()
            continue
        try:
            numeric = int(key)
        except (TypeError, ValueError):
            continue
        day = days.get(numeric)
        if day is not None:
            ev["race_day"] = day.isoformat()
    return state


def _merge_daily_scan_into(state: dict):
    """Merge today's daily scan value bets, favorites, and outsiders into active events."""
    today_str = _sast_today_str()
    daily_scan_file = os.path.join(str(DATA_DIR), f"daily_scan_{today_str}.json")

    scan_data = {}
    if os.path.exists(daily_scan_file):
        try:
            with open(daily_scan_file, "r") as f:
                scan_data = json.load(f)
        except Exception as e:
            logger.debug("Failed to read daily scan JSON: %s", e)

    # Normalize track keys in scan_data
    scan_lookup = {}
    if isinstance(scan_data, dict):
        for track_name, races in scan_data.items():
            if isinstance(races, list):
                scan_lookup[track_name.lower().replace(" ", "")] = races

    for event in state.get("events", {}).values():
        course_norm = _norm_course(event.get("course", ""))
        race_num = event.get("raceNumber")
        if race_num is None:
            continue
        try:
            race_num = int(race_num)
        except ValueError:
            continue

        # Extract runners from event
        runners_list = event.get("runners", [])
        if not runners_list:
            continue

        # 1. Determine Favourite from live market odds (lowest decimal odds > 1.0)
        fav_runner = None
        min_odds = 9999.0
        for r in runners_list:
            try:
                odds_val = float(r.get("odds", 9999.0))
                if 1.0 < odds_val < min_odds:
                    min_odds = odds_val
                    fav_runner = r
            except (ValueError, TypeError):
                pass
        if not fav_runner:
            fav_runner = runners_list[0]

        # 2. Determine Outsider from live market odds (highest decimal odds)
        max_live_odds = -1.0
        live_outsider_runner = None
        for r in runners_list:
            try:
                odds_val = float(r.get("odds", 0.0))
                if odds_val > max_live_odds:
                    max_live_odds = odds_val
                    live_outsider_runner = r
            except (ValueError, TypeError):
                pass
        if not live_outsider_runner:
            live_outsider_runner = runners_list[-1]

        # Look up track and race in scan data
        scanned_race = None
        races_list = scan_lookup.get(course_norm.replace(" ", ""))
        if races_list:
            scanned_race = next((r for r in races_list if r.get("race_number") == race_num), None)

        def _runner_odds(runner: dict) -> float:
            try:
                return float(runner.get("odds") or 0.0)
            except (TypeError, ValueError):
                return 0.0

        def _runner_stars(runner: dict) -> int:
            try:
                return int(runner.get("starRating") or 0)
            except (TypeError, ValueError):
                return 0

        def _outsider_red_flag(runner: dict) -> bool:
            # Only reject when the published note actively rules the horse out.
            # No note is not a red flag — absence of evidence is not evidence.
            text = str(runner.get("timeForm") or runner.get("swarmInsight") or "").lower()
            if not text.strip():
                return False
            red_flags = (
                "of little account",
                "easily passed over",
                "can't be fancied",
                "cannot be fancied",
                "can't be recommended",
                "cannot be recommended",
                "hard to recommend",
                "no chance",
                "tailed off",
                "never a factor",
                "always behind",
                "makes no appeal",
                "nothing to recommend",
                "others preferred",
            )
            return any(flag in text for flag in red_flags)

        def _is_same_runner(a: Optional[dict], b: Optional[dict]) -> bool:
            if not a or not b:
                return False
            return _normalise(a.get("name", "")) == _normalise(b.get("name", ""))

        val_runner = None
        outsider_runner = None
        outsider_from_analyzer = False

        if scanned_race:
            value_bets = scanned_race.get("value_bets", [])
            max_edge = 0.0
            best_outsider_score = None

            for vb in value_bets:
                vb_horse = _normalise(vb.get("horse", ""))
                edge = float(vb.get("edge_percent", 0.0) or vb.get("edge", 0.0))
                odds_dec = float(vb.get("odds_decimal", 0.0) or vb.get("odds", 0.0) or 2.0)

                # Match with runner in event
                matched_r = None
                for r in runners_list:
                    if _normalise(r.get("name", "")) == vb_horse:
                        matched_r = r
                        break
                
                if not matched_r:
                    # Fuzzy fallback
                    import difflib
                    names = [r.get("name", "") for r in runners_list]
                    norm_names = [_normalise(n) for n in names]
                    matches = difflib.get_close_matches(vb_horse, norm_names, n=1, cutoff=0.7)
                    if matches:
                        matched_idx = norm_names.index(matches[0])
                        matched_r = runners_list[matched_idx]

                if matched_r:
                    # Set runner's edge and probability
                    matched_r["edge"] = edge
                    matched_r["winProbability"] = float(vb.get("estimated_probability", 0.0))

                    # Track highest edge for the "Value Bet" option
                    if edge > max_edge:
                        max_edge = edge
                        val_runner = matched_r

                    # "Live outsider" = a real value bet at a price, not just the
                    # longest odds on the board. Must carry positive edge and a
                    # plausible longshot price; prefer the stronger edge first,
                    # then the bigger price (more upside) among equals.
                    if edge > 0 and 7.0 <= odds_dec <= 40.0 and not _outsider_red_flag(matched_r):
                        score = (edge, odds_dec)
                        if best_outsider_score is None or score > best_outsider_score:
                            best_outsider_score = score
                            outsider_runner = matched_r
                            outsider_from_analyzer = True

        # No analyzer-backed value: fall back to the board's strongest supported
        # runner (stars / positive edge) instead of runners_list[0], which is
        # often a random longshot (R2 Wolverhampton: Miss Gold 151/1, 1★, "easily
        # passed over" was first in the list and became "AI BEST VALUE").
        value_from_board = False
        if val_runner is None:
            board_value = []
            for r in runners_list:
                if r.get("non_runner") is True:
                    continue
                odds_val = _runner_odds(r)
                if odds_val <= 1.0:
                    continue
                if _outsider_red_flag(r):
                    continue
                stars = _runner_stars(r)
                edge = float(r.get("edge") or 0.0)
                # Only promote when there is a real signal; otherwise preserve the
                # legacy first-runner fallback (test_selections contract).
                if stars <= 0 and edge <= 0:
                    continue
                # Prefer measured edge, then stars, then a price that offers some
                # value (not an odds-on favourite, not a 100/1 dart).
                value_price = 3.0 <= odds_val <= 26.0
                board_value.append((1 if edge > 0 else 0, stars, 1 if value_price else 0, -odds_val, r))
            if board_value:
                board_value.sort(key=lambda x: (x[0], x[1], x[2], x[3]), reverse=True)
                # Prefer a value pick that isn't just the market favourite when a
                # supported alternative exists.
                val_runner = board_value[0][4]
                if _is_same_runner(val_runner, fav_runner) and len(board_value) > 1:
                    val_runner = board_value[1][4]
                value_from_board = True

        # No analyzer-backed outsider: pick a live danger from the board itself.
        # "Live" means supported (stars/edge) at a real price — never the market
        # basement just because it's long. This keeps the slot honest on UK/star
        # cards where there is no measured edge.
        if outsider_runner is None:
            candidates = []
            for r in runners_list:
                if r.get("non_runner") is True:
                    continue
                if _is_same_runner(r, val_runner) or _is_same_runner(r, fav_runner):
                    continue
                odds_val = _runner_odds(r)
                if not (4.5 <= odds_val <= 34.0):
                    continue
                if _outsider_red_flag(r):
                    continue
                stars = _runner_stars(r)
                edge = float(r.get("edge") or 0.0)
                has_support = stars >= 2 or edge > 0
                if not has_support:
                    continue
                # Prefer real support, then a bigger price (more danger/upside).
                candidates.append((1 if edge > 0 else 0, stars, odds_val, r))
            if candidates:
                candidates.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
                outsider_runner = candidates[0][3]

        # Final fallback: highest-odds runner that isn't the value pick and isn't
        # actively ruled out. Keeps the slot populated for bare-bones snapshots
        # (no stars, no notes) without defaulting to a red-flagged no-hoper.
        if outsider_runner is None:
            fallback = None
            for r in sorted(runners_list, key=_runner_odds, reverse=True):
                if r.get("non_runner") is True or _is_same_runner(r, val_runner):
                    continue
                if _outsider_red_flag(r):
                    continue
                fallback = r
                break
            outsider_runner = fallback or live_outsider_runner or runners_list[-1]

        # Don't publish the same horse as both value and outsider when the
        # outsider was only a board fallback. An analyzer-backed value longshot
        # can legitimately be both (the test_selections contract keeps that case).
        if not outsider_from_analyzer and _is_same_runner(outsider_runner, val_runner):
            alt = None
            for r in sorted(runners_list, key=_runner_odds, reverse=True):
                if _is_same_runner(r, val_runner) or r.get("non_runner") is True:
                    continue
                if _outsider_red_flag(r):
                    continue
                alt = r
                break
            if alt is not None:
                outsider_runner = alt

        # Populate payload with strict fallbacks
        event["aiSelections"] = {
            "value": val_runner or runners_list[0],
            "favourite": fav_runner or runners_list[0],
            "outsider": outsider_runner or live_outsider_runner or runners_list[-1]
        }


# ATR content changes slowly (movers a few times/day, results 1-2x/day) but the
# 5-min cron was hitting 4 ATR pages every cycle (~1150 fetches/day from Modal
# egress IPs). On 2026-09-03 that volume got us rate-limited into Fastly
# challenge shells for 18h straight. Refresh ATR at most every 45 min.
ATR_REFRESH_MIN_GAP_SECS = 45 * 60


def _atr_file_fresh(path, max_age_secs: int = ATR_REFRESH_MIN_GAP_SECS) -> bool:
    """True when a single ATR snapshot file was written within max_age_secs.

    Used for per-file gating: when only one feed (e.g. movers) is stale, retry
    just that feed instead of re-hammering all four ATR pages every cycle.
    """
    import time as _time
    try:
        p = Path(path)
        return p.exists() and (_time.time() - p.stat().st_mtime) < max_age_secs
    except Exception:
        return False


def _atr_predictor_fresh(max_age_secs: int = ATR_REFRESH_MIN_GAP_SECS) -> bool:
    """True when the predictor's last SUCCESS is within max_age_secs.

    A failed predictor attempt still rewrites the snapshot — that is how the HUD
    learns the reason — but keeps the previous `timestamp`. Judging the gate by
    file mtime therefore read "fresh" after every failure and the feed was never
    retried (Nov-2026: 18.8h stale with the file rewritten every cycle). The
    payload's own timestamp is the only honest signal; mtime is the fallback for
    legacy snapshots that have none.
    """
    from datetime import datetime as _dt

    p = Path(ATR_PREDICTOR_PATH)
    if not p.exists():
        return False
    try:
        data = json.loads(p.read_text())
    except Exception:
        return False
    ts = data.get("timestamp") if isinstance(data, dict) else None
    if not ts:
        return _atr_file_fresh(p, max_age_secs)
    try:
        when = _dt.fromisoformat(str(ts).replace("Z", "+00:00"))
        now = _dt.now(when.tzinfo) if when.tzinfo else _dt.now()
        return (now - when).total_seconds() < max_age_secs
    except Exception:
        return _atr_file_fresh(p, max_age_secs)


def _atr_snapshot_fresh(max_age_secs: int = ATR_REFRESH_MIN_GAP_SECS) -> bool:
    """True when ALL three ATR snapshots hold data younger than max_age_secs.

    Predictor freshness comes from its last-success timestamp rather than mtime
    (see _atr_predictor_fresh) — otherwise a rewritten failure record would make
    the whole set look current and short-circuit the retry.
    """
    try:
        if not _atr_file_fresh(ATR_RESULTS_PATH, max_age_secs):
            return False
        if not _atr_file_fresh(ATR_MOVERS_PATH, max_age_secs):
            return False
        return _atr_predictor_fresh(max_age_secs)
    except Exception:
        return False


def _atr_result_key(race: Dict[str, Any]) -> tuple:
    """Identity of one race inside a snapshot: (day, course, race number).

    Days must be absolute. Relative labels ("yesterday") made merged entries
    re-date themselves against the newest snapshot timestamp, so a card two
    days old silently settled as yesterday's.
    """
    title = str(race.get("title") or "")
    m = re.match(r"\s*(\d+)", title)
    race_no = m.group(1) if m else str(race.get("time") or "")
    return (
        str(race.get("date") or "")[:10],
        str(race.get("course") or "").strip().lower(),
        race_no,
    )


def _atr_absolutize(results: List[Dict], snap_ts: Optional[str]) -> List[Dict]:
    """Rewrite relative day labels ("yesterday") as absolute ISO dates.

    Legacy snapshots stored the request label. Merged into a newer snapshot
    those entries re-dated themselves against the new timestamp, so a card two
    days old could settle as yesterday's. Resolve them against the timestamp of
    the snapshot they were captured in, once, then never again.
    """
    from datetime import datetime as _dt

    snap_day = None
    if snap_ts:
        try:
            snap_day = _dt.fromisoformat(str(snap_ts).replace("Z", "+00:00")).date()
        except Exception:
            snap_day = None

    out = []
    for race in results or []:
        if not isinstance(race, dict):
            continue
        day = str(race.get("date") or "").strip().lower()
        if not re.match(r"^\d{4}-\d{2}-\d{2}", day) and snap_day:
            if day in ("today", ""):
                race = {**race, "date": snap_day.isoformat()}
            elif day in ("yesterday", "yday"):
                race = {**race, "date": (snap_day - timedelta(days=1)).isoformat()}
        out.append(race)
    return out


def _atr_snapshot_days(path) -> set:
    """ISO days already captured in a results snapshot."""
    try:
        blob = json.loads(Path(path).read_text())
    except Exception:
        return set()
    results = _atr_absolutize(blob.get("results") or [], blob.get("timestamp"))
    days = set()
    for race in results:
        day = str(race.get("date") or "")[:10]
        if re.match(r"^\d{4}-\d{2}-\d{2}$", day):
            days.add(day)
    return days


def _atr_yesterday_iso(now: Optional[datetime] = None) -> str:
    return ((now or datetime.now()) - timedelta(days=1)).date().isoformat()


# A racing day is not finished when the date rolls over. Meeting dates are
# labels, not clocks: a US card labelled "8 Nov" still runs into 04:00 SAST on
# the 9th. The old rule skipped "yesterday" the moment the day appeared in the
# snapshot at all, so every evening card froze at whatever had finished by the
# rollover (Nov-2026: 2026-11-08 stuck at Gulfstream R1-R3 + Churchill R1 and
# 13 picks could never settle). Keep refetching a day while it is still growing
# and stop once nothing new has landed for this long.
ATR_CARD_QUIET_SECS = 6 * 3600

# What the results feed actually *looked at*, per day.
#
# The snapshot's `captured` map only knows about writes, so a day whose writes
# stopped early (Nov-2026: 2026-11-10 froze at 12:20 with 8 of ~113 races) looked
# "quiet" for 6h and was then declared finished forever — the missing Lingfield
# and Fairyhouse cards could never be captured again and their picks sat PENDING
# until the day-7 expiry. This side file records every successful poll instead,
# and is deliberately NOT the snapshot: rewriting the snapshot every cycle would
# bump its mtime and make the 45-min freshness gate skip fetches during a live
# card.
ATR_RESULTS_CHECKS_PATH = DATA_DIR / "atr_results_checks.json"

# How long a per-day poll record is kept. Long enough to cover the quiet window
# plus the day-7 pick expiry that motivates it; short enough that the file never
# becomes a liability on the volume.
ATR_CHECKS_KEEP_SECS = 14 * 24 * 3600


def _atr_day_end_ts(day: str) -> float:
    """Instant after which a day's card cannot produce new results.

    Meeting dates are labels, not clocks: a US card labelled D still finishes
    around 04:00 SAST on D+1 (= 02:00 UTC). Allow until 06:00 SAST on D+1
    (04:00 UTC) so a late card is never declared finished early.
    """
    from datetime import time as _time_cls, timezone as _tz

    try:
        d = datetime.fromisoformat(str(day)[:10]).date()
    except (TypeError, ValueError):
        return 0.0
    end = datetime.combine(d + timedelta(days=1), _time_cls(4, 0), tzinfo=_tz.utc)
    return end.timestamp()


def _atr_read_checks() -> Dict[str, Any]:
    """Poll bookkeeping written by the results feed (see ATR_RESULTS_CHECKS_PATH)."""
    try:
        blob = json.loads(Path(ATR_RESULTS_CHECKS_PATH).read_text())
    except Exception:
        return {}
    return blob if isinstance(blob, dict) else {}


def _atr_day_last_checked(day: str) -> float:
    """When the feed last successfully looked at this day (0 = never)."""
    try:
        days = _atr_read_checks().get("days") or {}
        entry = days.get(str(day)[:10]) or {}
        return float(entry.get("last_checked_at") or 0.0)
    except Exception:
        return 0.0


def _atr_note_checks(
    days: List[str],
    races_by_day: Optional[Dict[str, int]] = None,
    error: Optional[str] = None,
    now_ts: Optional[float] = None,
) -> None:
    """Record that the feed polled these days, and what the page held.

    ``races_by_day`` is what ATR returned for each day (0 = the page was real
    but nothing had run yet). Only call this for polls that actually saw a
    page — a blocked fetch must never look like a completed check, or a day we
    could not read would get declared finished.
    """
    import time as _time

    now_ts = _time.time() if now_ts is None else now_ts
    races_by_day = races_by_day or {}
    blob = _atr_read_checks()
    days_map = blob.get("days") if isinstance(blob.get("days"), dict) else {}
    days_map = dict(days_map)
    for day in days or []:
        key = str(day)[:10]
        entry = days_map.get(key)
        entry = dict(entry) if isinstance(entry, dict) else {}
        entry["last_checked_at"] = now_ts
        if key in races_by_day:
            entry["races_seen"] = int(races_by_day.get(key) or 0)
        days_map[key] = entry
    blob["days"] = days_map
    blob["last_attempt"] = now_ts
    # Keep the file bounded: one entry per day would otherwise grow forever.
    cutoff = now_ts - ATR_CHECKS_KEEP_SECS
    blob["days"] = {
        key: entry
        for key, entry in days_map.items()
        if isinstance(entry, dict)
        and float(entry.get("last_checked_at") or 0) >= cutoff
    }
    if error:
        blob["last_error"] = str(error)[:200]
    else:
        blob.pop("last_error", None)
        blob["last_success"] = now_ts
    try:
        _atomic_write_json(str(ATR_RESULTS_CHECKS_PATH), blob)
    except Exception:
        pass


def _atr_results_lull(now_ts: Optional[float] = None, horizon_secs: int = 3600) -> bool:
    """True when the feed is polling fine and simply has nothing to show yet.

    Before the first meeting of the day ATR's /results page holds only cards
    (Nov-2026: 143 articles, 0 placings at 08:00 UTC), so an old snapshot is
    correct rather than broken. Alarming every 5 minutes through that lull is
    what drowned the real fault.
    """
    import time as _time

    checks = _atr_read_checks()
    if checks.get("last_error"):
        return False
    try:
        last = float(checks.get("last_success") or 0)
    except (TypeError, ValueError):
        return False
    if not last:
        return False
    now_ts = _time.time() if now_ts is None else now_ts
    if (now_ts - last) > horizon_secs:
        return False  # we are not reaching the page at all — a real problem
    today_iso = datetime.now().date().isoformat()
    try:
        seen = int((checks.get("days") or {}).get(today_iso, {}).get("races_seen") or 0)
    except (TypeError, ValueError):
        return False
    if seen != 0:
        return False
    # "Nothing has run today" is only reassuring if nothing is still owed.
    # Evening cards run into the next SAST morning, so while yesterday still
    # needs finishing an old snapshot is evidence of a problem, not of a quiet
    # morning — do not swallow that alarm.
    try:
        if _atr_day_needs_finishing(ATR_RESULTS_PATH, _atr_yesterday_iso(), now_ts):
            return False
    except Exception:
        return False
    return True


def _atr_day_signature(races: List[Dict]) -> str:
    """Fingerprint of one day's card: meetings, race numbers, result depth."""
    import hashlib as _hashlib

    rows = []
    for race in races or []:
        if not isinstance(race, dict):
            continue
        runners = race.get("runners") or []
        placed = sum(
            1 for r in runners
            if isinstance(r, dict) and str(r.get("position") or "").strip()
        )
        rows.append(
            f"{str(race.get('course') or '').strip().lower()}|"
            f"{_atr_result_key(race)[2]}|{len(runners)}|{placed}"
        )
    return _hashlib.sha1("\n".join(sorted(rows)).encode()).hexdigest()


def _atr_captured(path) -> Dict[str, Dict[str, Any]]:
    """Per-day capture bookkeeping from a results snapshot.

    Legacy snapshots have no ``captured`` map; their file mtime is the honest
    "last time anything landed" for every day they hold.
    """
    try:
        blob = json.loads(Path(path).read_text())
    except Exception:
        return {}
    cap = blob.get("captured") if isinstance(blob, dict) else None
    if isinstance(cap, dict) and cap:
        return {str(k)[:10]: v for k, v in cap.items() if isinstance(v, dict)}

    results = _atr_absolutize(blob.get("results") or [], blob.get("timestamp"))
    try:
        mtime = Path(path).stat().st_mtime
    except Exception:
        mtime = 0.0
    # A legacy snapshot cannot have grown after it was written, so its own
    # timestamp is a tighter bound than mtime (which is "now" right after a
    # deploy and would keep every old day alive for the full quiet window).
    last = mtime
    try:
        last = datetime.fromisoformat(
            str(blob.get("timestamp") or "").replace("Z", "+00:00")
        ).timestamp()
    except Exception:
        pass
    out: Dict[str, Dict[str, Any]] = {}
    for race in results:
        day = str(race.get("date") or "")[:10]
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", day):
            continue
        out.setdefault(day, {"races": 0, "last_grew_at": last})["races"] += 1
    return out


def _atr_update_capture(
    previous: Dict[str, Dict[str, Any]],
    merged: List[Dict],
    now_ts: Optional[float] = None,
) -> Dict[str, Dict[str, Any]]:
    """Refresh the per-day capture map after a merge.

    ``last_grew_at`` only moves when the day's card actually changed — a plain
    re-fetch of an unchanged page must not keep a finished day alive forever.
    """
    import time as _time

    now_ts = _time.time() if now_ts is None else now_ts
    by_day: Dict[str, List[Dict]] = {}
    for race in merged or []:
        if not isinstance(race, dict):
            continue
        day = str(race.get("date") or "")[:10]
        if re.match(r"^\d{4}-\d{2}-\d{2}$", day):
            by_day.setdefault(day, []).append(race)

    out: Dict[str, Dict[str, Any]] = {}
    for day, races in by_day.items():
        sig = _atr_day_signature(races)
        prev = previous.get(day) or {}
        grew_at = prev.get("last_grew_at")
        if prev.get("signature") != sig or not grew_at:
            grew_at = now_ts
        out[day] = {
            "races": len(races),
            "courses": sorted({str(r.get("course") or "").strip() for r in races if r.get("course")}),
            "signature": sig,
            "first_seen_at": prev.get("first_seen_at") or now_ts,
            "last_grew_at": grew_at,
        }
    return out


def _atr_day_needs_finishing(
    path, day: str, now_ts: Optional[float] = None
) -> bool:
    """True while a day's card can still produce new results.

    Never captured -> fetch. Captured but never polled after the card ended ->
    fetch (a day can stop being *written* long before it stops *running*).
    Watched to its end and still growing, or grown within the last
    ATR_CARD_QUIET_SECS -> keep fetching. Otherwise the day is finished.
    """
    import time as _time

    now_ts = _time.time() if now_ts is None else now_ts
    key = str(day)[:10]
    cap = _atr_captured(path).get(key)
    if not cap or not cap.get("races"):
        return True
    # Quiet is only evidence of a finished day if we were still WATCHING the
    # day when it ended. A day whose writes stopped early is quiet for the
    # wrong reason: Nov-2026, 2026-11-10 froze at 12:20 with 8 of ~113 races
    # captured, and the old rule called it finished for good — the evening UK
    # cards were never captured and their picks could not settle.
    if _atr_day_last_checked(key) < _atr_day_end_ts(key):
        return True
    try:
        last = float(cap.get("last_grew_at"))
    except (TypeError, ValueError):
        return True
    if last > now_ts:  # clock skew — treat as "just grew"
        return True
    return (now_ts - last) < ATR_CARD_QUIET_SECS


def _atr_merge_results(existing: List[Dict], fresh: List[Dict], keep_days: int = 3) -> List[Dict]:
    """Merge fresh races over the existing snapshot, newest wins, pruned by age.

    Pruning keeps the file from growing forever (the page duplicates races and
    the merge used to append them indefinitely).
    """
    merged: Dict[tuple, Dict[str, Any]] = {}
    for race in list(existing or []) + list(fresh or []):
        if not isinstance(race, dict):
            continue
        key = _atr_result_key(race)
        prev = merged.get(key)
        # An enriched full card (whole finishing order) must survive a later
        # thin /results summary for the same race — full is a superset of
        # summary for a race that ran, so more runners always wins.
        if prev is None or len(race.get("runners") or []) >= len(prev.get("runners") or []):
            merged[key] = race

    if not keep_days:
        return list(merged.values())

    cutoff = (datetime.now() - timedelta(days=keep_days)).date().isoformat()
    kept = []
    for key, race in merged.items():
        day = key[0]
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", day) or day >= cutoff:
            kept.append(race)
    return kept


def _atomic_write_json(path: str, data: any, indent: int = 2):
    """Write data to a JSON file atomically to prevent corruption on crash"""
    tmp_path = str(path) + ".tmp"
    try:
        with open(tmp_path, "w") as f:
            json.dump(data, f, indent=indent, default=str)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
    except Exception as e:
        print(f"[WARN] Failed atomic write to {path}: {e}")


def _write_healing_event(action: str, details: str, agent: str = "OddsMonitor", status: str = "SUCCESS"):
    """Append a healing event to the shared log file atomically."""
    try:
        events = []
        if os.path.exists(HEALING_EVENTS_PATH):
            with open(HEALING_EVENTS_PATH) as f:
                events = json.load(f)
        events.append({
            "id": f"{action.lower()}-{int(datetime.now().timestamp())}",
            "timestamp": datetime.now().isoformat(),
            "action": action,
            "details": details,
            "agent": agent,
            "status": status,
        })
        _atomic_write_json(HEALING_EVENTS_PATH, events[-50:])  # keep last 50
    except Exception:
        pass

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - [%(levelname)s] - %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger("L7-Monitor")


class AdaptiveOddsMonitor:
    def __init__(self):
        self.intel_cache = IntelligenceCacheManager(
            MARKET_SNAPSHOT_PATH, INTEL_CACHE_DIR
        )
        self._telegram_notifier: Optional[TelegramNotifier] = None
        try:
            from core_agent.skills.notifications.telegram_bot import TelegramNotifier
            self._telegram_notifier = TelegramNotifier()
        except Exception:
            pass

        self._digester: Optional[AlertDigester] = None
        if self._telegram_notifier:
            self._digester = AlertDigester(self._telegram_notifier)
            self._digester.start()

        self.alert_engine = AlertEngine(
            notification_callback=self._on_alert
        )
        self.betway = BetwayAPI()
        self.racing_odds = RacingOddsAPI()
        self.betfair = BetfairSA()
        self.soccershop = SoccerShopAPI()
        self.sportybet = SportyBetAPI()

        self.at_races = AtTheRacesAPI()
        # Last-good cache path for Betfair form data (used when a cycle fails
        # so the snapshot still carries gear/days from the most recent good fetch).
        self._bf_last_good_path = os.path.join(str(DATA_DIR), "betfair_form_last_good.json")

        self.monitoring_active = True
        # Per race+horse alert gate (Sep-2026: the old single *_last_alert_ts*
        # made the first trigger of a sweep suppress every other runner in
        # all ~40 races, so each digest carried ONE horse). ``_last_alert_ts``
        # stays for introspection only — the dict below is the live gate.
        self._last_alert_ts: float = 0
        self._last_alert_by_key: dict = {}
        self._alert_cooldown: float = 120.0

    async def _get_sportybet_snapshot(self, target_date: str = None) -> dict:
        """Read edge-fetched prices from KV on Modal; direct fetch elsewhere.

        SportyBet returns HTTP 403 to Modal's egress but accepts Cloudflare's.
        The Worker cron fetches and parks a compact table in KV; we read it
        through the REST API. A local/home run has no KV credentials and keeps
        the direct path, which works from a residential IP.
        """
        if _cf_kv is not None and _cf_kv.configured():
            try:
                data = await _cf_kv.kv_get_json(SPORTYBET_KV_KEY)
            except Exception as exc:  # noqa: BLE001 - never fail a cycle on KV
                logger.debug("SportyBet KV read failed: %s", exc)
                data = None
            if isinstance(data, dict) and data.get("events"):
                events = data["events"]
                return {
                    "events": events,
                    "count": len(events),
                    "fetch_ok": True,
                    "source": "edge-kv",
                    "fetched_at": data.get("ts"),
                }
            logger.debug("SportyBet KV key empty — trying direct fetch")
        return await self.sportybet.get_snapshot_format(target_date=target_date)

    async def _fetch_betfair_form_safely(self) -> dict:
        """Fetch Betfair SA form data through the rolling per-race cache.

        The live feed itself drops every market at its off-time, so a failed
        or empty cycle used to blank Betfair fields off the whole card while
        a long-lived file cache re-injected finished races ("Betfair data
        blinks / old races come back", Sep-2026).

        Cache discipline (mirrors Betway's snapshot cache):

        1. Success → upsert every fetched market into the rolling cache.
        2. Failure/empty → replay the cache, but prune per race: markets whose
           off-time passed (beyond grace) and entries not refreshed for
           ``BF_ENTRY_TTL_SECS`` are dropped, so a stale cache can never
           resurrect a finished race.
        3. Never raises — an empty snapshot makes the merge a no-op.
        """
        empty = {"events": {}, "count": 0}
        # BetfairSA checks the Worker's raw edge bridge before its own network
        # call, so a Cloudflare-challenged egress still yields gear/age/owner.
        try:
            form = await self.betfair.get_form_format()
        except Exception as e:
            _write_healing_event(
                "BETFAIR_FETCH_FAIL",
                f"Betfair SA fetch raised: {e!r}",
                agent="OddsMonitor",
                status="WARN",
            )
            return self._bf_cache_replay() or empty

        if not form or not form.get("events"):
            _write_healing_event(
                "BETFAIR_EMPTY",
                "Betfair SA returned no events this cycle",
                agent="OddsMonitor",
                status="WARN",
            )
            return self._bf_cache_replay() or empty

        # Upsert the fresh markets into the rolling cache (per-race TTL).
        cache = self._load_bf_cache()
        now_ts = datetime.now().timestamp()
        fresh = {
            mid: {**ev, "_bf_cached_at": now_ts}
            for mid, ev in (form.get("events") or {}).items()
            if isinstance(ev, dict)
        }
        cache.update(fresh)
        cache = self._prune_bf_events(cache)
        self._save_bf_cache(cache)
        return {"events": fresh, "count": len(fresh), "cached_count": len(cache)}

    def _bf_cache_path(self) -> str:
        return os.path.join(str(DATA_DIR), "betfair_form_last_good.json")

    def _load_bf_cache(self) -> dict:
        """Raw read of the rolling Betfair cache (tolerant; {} on any error)."""
        try:
            if not os.path.exists(self._bf_cache_path()):
                return {}
            with open(self._bf_cache_path()) as f:
                cached = json.load(f)
            events = cached.get("events") if isinstance(cached, dict) else None
            if not isinstance(events, dict):
                return {}
            # Back-compat: pre-rolling files have no per-entry stamp — fall
            # back to the file-level saved_at so their entries still age out.
            saved_at = cached.get("saved_at")
            if saved_at:
                try:
                    stamp = datetime.fromisoformat(saved_at).timestamp()
                    for ev in events.values():
                        if isinstance(ev, dict) and "_bf_cached_at" not in ev:
                            ev["_bf_cached_at"] = stamp
                except (TypeError, ValueError):
                    pass
            return events
        except Exception as e:
            logger.debug("Betfair SA cache read failed: %s", e)
            return {}

    def _save_bf_cache(self, events: dict) -> None:
        try:
            _atomic_write_json(
                self._bf_cache_path(),
                {"saved_at": datetime.now().isoformat(), "events": events},
            )
        except Exception as e:
            logger.debug("Betfair SA cache write failed: %s", e)

    @staticmethod
    def _bf_event_off_utc(ev: dict) -> Optional[datetime]:
        """UTC off-time for a Betfair event (epoch first, then SAST wall HH:MM)."""
        try:
            from core_agent.skills.parsers.betfair_sa import _betfair_off_utc

            return _betfair_off_utc(ev)
        except Exception:
            return _sast_to_utc(_parse_race_off_time(ev.get("offTime") or ev.get("t")))

    def _prune_bf_events(self, events: dict, now: Optional[datetime] = None) -> dict:
        """Drop finished Betfair markets and entries that stopped refreshing.

        Per-race — the point of the rolling cache: a market stays usable while
        its race is upcoming and disappears the moment it has run, no matter
        how old the surrounding file is.
        """
        now = now or datetime.now()
        now_ts = now.timestamp()
        kept: Dict[str, Any] = {}
        for mid, ev in events.items():
            if not isinstance(ev, dict):
                continue
            off = self._bf_event_off_utc(ev)
            if off is not None and (now - off).total_seconds() > BF_GHOST_GRACE_SECS:
                continue
            stamp = ev.get("_bf_cached_at")
            try:
                if stamp is not None and now_ts - float(stamp) > BF_ENTRY_TTL_SECS:
                    continue
            except (TypeError, ValueError):
                pass
            kept[mid] = ev
        return kept

    def _bf_cache_replay(self) -> Optional[dict]:
        """Cache replay for a failed cycle: pruned per race, never ghosted."""
        base = self._load_bf_cache()
        if not base:
            return None
        before = len(base)
        pruned = self._prune_bf_events(base)
        if not pruned:
            _write_healing_event(
                "BETFAIR_CACHE_STALE",
                f"Betfair SA cache had {before} entr(ies), all finished/expired — merge skipped",
                agent="OddsMonitor",
                status="WARN",
            )
            return None
        if len(pruned) != before:
            self._save_bf_cache(pruned)
        logger.info(
            "Betfair SA: replaying %d cached market(s) (%d pruned as finished/expired)",
            len(pruned), before - len(pruned),
        )
        return {"events": pruned, "count": len(pruned), "cached": True}

    async def _feed_market_events(self, state: dict) -> None:
        """Feed the canonical market event stream from the snapshot just written.

        The monitor writes its own pruned state straight to the snapshot file
        (it cannot go through ``snapshot_writer``, which would prune and
        restamp state the monitor has already settled). This is where its
        prices join the one event store — otherwise the 5-minute snapshot
        would feed every surface except the canonical one.

        The resulting price moves are also queued for the Telegram digest.
        AlertEngine only alerts on its own journey thresholds, so a genuine
        34->51 drift can be recorded as a move and never reach the digest —
        the "Quiet half hour" with 20 moves in the event store.
        """
        try:
            from core_agent.core.market_events import diff_snapshot

            moved = diff_snapshot(state)
            if moved:
                logger.info(
                    "Market events: %d move(s) recorded — %s",
                    len(moved),
                    ", ".join(
                        f"{(e.get('race') or {}).get('course')} "
                        f"R{(e.get('race') or {}).get('race_number')} "
                        f"{(e.get('runner') or {}).get('name')} "
                        f"{e.get('prev')}->{e.get('price')}"
                        for e in moved[:4]
                    ),
                )
                await self._queue_moves_for_digest(moved)
        except Exception as exc:  # pragma: no cover - defensive
            logger.debug("Market event diff skipped: %s", exc)

    async def _queue_moves_for_digest(self, moves: list) -> None:
        """Put real price moves into the digest with canonical context.

        HTML matches AlertEngine's shape exactly, so the digester's
        (category, html) dedupe prevents a double report when both paths fire.
        """
        if not self._telegram_notifier or not self._digester:
            return
        pushed = 0
        for ev in moves:
            try:
                if not isinstance(ev, dict) or ev.get("kind") != "price_move":
                    continue
                race = ev.get("race") or {}
                runner = ev.get("runner") or {}
                course = race.get("course") or "?"
                name = runner.get("name") or "?"
                price = ev.get("price")
                html = f"🐎 {name} @ {course}\n💰 Odds: {price}"
                meta = {
                    "course": course,
                    "horse": name,
                    "odds": price,
                    "race": race.get("race_number"),
                    "canonical_event": ev,
                }
                await self._digester.push("odds_drop", html, meta=meta)
                pushed += 1
            except Exception as exc:  # pragma: no cover - defensive
                logger.debug("Digest price-move push skipped: %s", exc)
        if pushed:
            logger.info("Digest feed: queued %d price move(s)", pushed)

    async def _on_alert(self, msg: dict):
        """Callback fired by AlertEngine when a condition triggers."""
        # Record the alert in the canonical market event store FIRST, before
        # any delivery gate. The audit trail must not depend on Telegram
        # being configured or on the alert surviving the rate limiter: an
        # alert that fired is a fact, whatever we did with it.
        try:
            from core_agent.core.market_events import record_alert

            _written = record_alert(msg)
            if _written:
                msg = dict(msg)
                msg["canonical_event"] = _written[0]
        except Exception as exc:
            logger.debug("Alert event record skipped: %s", exc)

        if not self._telegram_notifier or not self._digester:
            return
        horse = msg.get("horse", "?")
        course = msg.get("course", "?")
        key = f"{course}::{horse}"
        now = datetime.now().timestamp()
        last = self._last_alert_by_key.get(key, 0.0)
        if now - last < self._alert_cooldown:
            logger.info(f"Alert rate-limited: {msg.get('type')} {horse} @ {course}")
            return
        # Bound the gate dict so a long day can't grow it without limit.
        if len(self._last_alert_by_key) >= 2000:
            newest = sorted(self._last_alert_by_key.items(), key=lambda kv: kv[1])[-1000:]
            self._last_alert_by_key = dict(newest)
        self._last_alert_by_key[key] = now
        tag = msg.get("type", "alert")
        odds = msg.get("odds", "?")
        html = (
            f"🐎 {horse} @ {course}\n"
            f"💰 Odds: {odds}"
        )
        # Alert Digest v2: structured meta rides alongside the legacy HTML
        # so the renderer can build journey rows; HTML stays the fallback.
        meta = {k: msg.get(k) for k in (
            "course", "horse", "odds", "race", "off", "mins_to_off",
            "journey", "enrich", "canonical_event", "timestamp",
        ) if msg.get(k) is not None}
        if tag in ("odds_drop", "value_bet"):
            await self._digester.push(tag, html, meta=meta or None)
        else:
            await self._digester.push_critical(tag, html)

    async def initialize(self):
        await self.alert_engine.initialize()
        self.events_cache = self.intel_cache.rehydrate()

    def _volume_reload(self) -> None:
        """Refresh the mount so ATR mtimes are the last *committed* ones.

        Cron containers mount the volume at the last committed revision. With
        no reload, the previous cycle's write is invisible and the 45-min gate
        reads a stale mtime, so every 5-min cycle re-fetched ATR. On
        2026-11-06 that fetched results three times inside 10 minutes, burned
        the hourly browser allowance and tripped the 6h breaker (ATR frozen
        from 16:25 SAST onward).
        """
        try:
            from core_agent.core.volume_sync import sync_volume

            sync_volume(0)
        except Exception as exc:
            logger.debug("ATR volume reload skipped: %s", exc)

    def _volume_commit(self) -> None:
        """Persist fresh ATR snapshots for sibling containers and the gate."""
        try:
            import os

            if not os.getenv("MODAL_TASK_ID"):
                return
            import modal

            modal.Volume.from_name("strike-tips-data").commit()
        except Exception as exc:
            logger.debug("ATR volume commit skipped: %s", exc)

    async def _refresh_atr_feeds(self, state: dict) -> None:
        """Refresh the three ATR snapshots at most every 45 min, per feed.

        ATR content moves slowly; hammering all four pages every 5-min cycle
        got our egress IPs challenge-walled for 18h on 2026-09-03. A stale
        feed retries alone without re-hammering the fresh ones.
        """
        # The gate is only trustworthy when the mount is current.
        self._volume_reload()
        if _atr_snapshot_fresh():
            logger.debug("ATR snapshots fresh (<45min) — skipping ATR fetch this cycle")
            return

        wrote = False
        # One hourly browser allowance funds every stale page this cycle.
        # Without this the first stale feed (results) took the whole hour and
        # movers/predictor starved for days.
        try:
            stale_pages = 0
            if not _atr_file_fresh(ATR_RESULTS_PATH):
                # The results feed may visit TWO pages (today, then yesterday
                # while its card is still finishing) and the burst must fund
                # both. Counting the feed once meant "today" always ate the
                # single hourly browser slot and a still-running evening card
                # could never be fetched — the day stayed open forever because
                # every cycle starved it.
                stale_pages += 1
                if _atr_day_needs_finishing(ATR_RESULTS_PATH, _atr_yesterday_iso()):
                    stale_pages += 1
            if not _atr_file_fresh(ATR_MOVERS_PATH):
                stale_pages += 1
            if not _atr_predictor_fresh():
                stale_pages += 1
            if stale_pages:
                self.at_races.open_stealth_burst(stale_pages)
        except Exception as exc:
            logger.debug("ATR stealth burst open skipped: %s", exc)

        if _atr_file_fresh(ATR_RESULTS_PATH):
            logger.debug("ATR results fresh — skipping results fetch")
        else:
            results: List[Dict] = []
            # Order is load-bearing. Only the browser tier clears Fastly and it
            # is allowed once per hour, so whichever page is fetched first gets
            # the whole allowance. "today" is the page that changes during the
            # card — fetching "yesterday" first is why the snapshot only ever
            # held yesterday's races and evening results never appeared.
            days = ["today"]
            # A day simply *present* is not a day *captured*. Evening meetings
            # (US cards labelled 8 Nov run to 04:00 SAST on the 9th) keep
            # finishing after ATR's "today" has rolled over, so "yesterday" is
            # refetched until the card stops growing for ATR_CARD_QUIET_SECS.
            if _atr_day_needs_finishing(ATR_RESULTS_PATH, _atr_yesterday_iso()):
                days.append("yesterday")
            # Record what we actually looked at (see ATR_RESULTS_CHECKS_PATH).
            # Only a poll that SAW a page counts as a check: a blocked fetch
            # marked as checked is exactly how a day gets declared finished
            # while it is still missing results.
            _today_key = datetime.now().date().isoformat()
            _seen_days: List[str] = []
            _races_by_day: Dict[str, int] = {}
            _fetch_err: Optional[str] = None
            for day in days:
                try:
                    got = await self.at_races.get_results(day) or []
                except Exception as exc:
                    logger.debug("ATR %s results fetch skipped: %s", day, exc)
                    _fetch_err = f"{day}: {exc}"
                    continue
                if not getattr(self.at_races, "_last_results_page_ok", True):
                    _fetch_err = f"{day}: no page (blocked or throttled)"
                    continue
                _day_key = _today_key if day == "today" else _atr_yesterday_iso()
                _seen_days.append(_day_key)
                _races_by_day[_day_key] = len(got)
                results.extend(got)
            if _seen_days or _fetch_err:
                _atr_note_checks(_seen_days, _races_by_day, error=_fetch_err)
                # Persist the poll bookkeeping. The next cycle may run in a
                # different cron container and mounts the last *committed*
                # revision, so an uncommitted check would make every day look
                # unwatched (and keep re-fetching yesterday forever). This
                # commits the volume without rewriting the results snapshot,
                # so the 45-min freshness gate still holds.
                wrote = True
            if results:
                existing_results: List[Dict] = []
                old_ts = None
                try:
                    if Path(ATR_RESULTS_PATH).exists():
                        blob = json.loads(Path(ATR_RESULTS_PATH).read_text())
                        existing_results = blob.get("results") or []
                        old_ts = blob.get("timestamp")
                except Exception:
                    existing_results = []
                # Legacy snapshots carry "yesterday" labels; date them against
                # the snapshot they came from before merging into this one.
                existing_results = _atr_absolutize(existing_results, old_ts)
                merged = _atr_merge_results(existing_results, results)
                captured = _atr_update_capture(
                    _atr_captured(ATR_RESULTS_PATH), merged
                )
                _atomic_write_json(ATR_RESULTS_PATH, {
                    "results": merged,
                    "captured": captured,
                    "timestamp": datetime.now().isoformat(),
                })
                wrote = True

        if _atr_file_fresh(ATR_MOVERS_PATH):
            logger.debug("ATR movers fresh — skipping movers fetch")
        else:
            try:
                movers = await self.at_races.get_market_movers()
                if movers:
                    try:
                        from core_agent.skills.parsers.atr_enrich import attach_snapshot_context

                        movers = attach_snapshot_context(movers, state.get("events", {}))
                    except Exception:
                        pass
                    _atomic_write_json(ATR_MOVERS_PATH, {
                        "movers": movers,
                        "timestamp": datetime.now().isoformat(),
                    })
                    wrote = True
            except Exception as exc:
                logger.debug("ATR movers fetch skipped: %s", exc)

        if _atr_predictor_fresh():
            logger.debug("ATR predictor fresh — skipping predictor fetch")
        else:
            # Predictor is the one ATR feed that historically failed silently:
            # get_predictor() returns [] on timeout / empty scrape / throttle
            # and the snapshot kept its stale `timestamp` forever. Record the
            # attempt (and any failure reason) without clobbering the last good
            # prediction set, so the HUD and /racing/predictor/status can show
            # "stale + why" instead of an eternal "analysing...".
            reason = None
            predictions = None
            try:
                predictions = await self.at_races.get_predictor()
            except Exception as exc:
                reason = f"exception: {exc}"
                logger.warning("ATR predictor fetch raised: %s", exc)

            if getattr(self.at_races, "_self_throttled", False):
                throttled = True
                reason = reason or "browser tier throttled (retry after cooldown)"
            else:
                throttled = False

            # Read existing snapshot to preserve last-good predictions.
            existing: dict = {}
            try:
                if Path(ATR_PREDICTOR_PATH).exists():
                    existing = json.loads(Path(ATR_PREDICTOR_PATH).read_text())
            except Exception:
                existing = {}

            now_iso = datetime.now().isoformat()
            if predictions:
                try:
                    from core_agent.skills.parsers.atr_enrich import attach_snapshot_context

                    predictions = attach_snapshot_context(predictions, state.get("events", {}))
                except Exception:
                    pass
                payload = {
                    "predictions": predictions,
                    "timestamp": now_iso,          # last SUCCESS
                    "last_attempt": now_iso,
                    "last_error": None,
                }
                _atomic_write_json(ATR_PREDICTOR_PATH, payload)
                wrote = True
                logger.info("ATR predictor refreshed: %d predictions", len(predictions))
            else:
                if reason is None:
                    reason = "empty scrape (0 predictions parsed)"
                payload = {
                    "predictions": existing.get("predictions", []),
                    "timestamp": existing.get("timestamp"),   # last success unchanged
                    "last_attempt": now_iso,
                    "last_error": reason,
                }
                _atomic_write_json(ATR_PREDICTOR_PATH, payload)
                wrote = True
                logger.warning("ATR predictor fetch produced no data: %s", reason)

        if wrote:
            self._volume_commit()

    async def run_single_cycle(self):
        """Execute ONE odds sync cycle — for Modal scheduled cron (no infinite loop)."""
        try:
            today_str = _sast_today_str()
            # Stall detection: if the previous snapshot is older than
            # MONITOR_STALL_SECS the cron has been missing cycles — record it
            # in the healing log (internal only, no Telegram).
            try:
                with open(MARKET_SNAPSHOT_PATH) as f:
                    _prev = json.load(f)
                _prev_ts = _prev.get("timestamp") if isinstance(_prev, dict) else None
                if _prev_ts:
                    _gap = (datetime.now() - datetime.fromisoformat(_prev_ts)).total_seconds()
                    if _gap > MONITOR_STALL_SECS:
                        _write_healing_event(
                            "MONITOR_STALL",
                            f"Previous snapshot was {_gap / 60:.0f} min old at cycle start",
                            status="WARN",
                        )
            except Exception:
                pass
            bw_task = asyncio.create_task(self.betway.get_snapshot_format())
            ro_task = asyncio.create_task(self.racing_odds.get_snapshot_format(target_date=today_str))
            bf_task = asyncio.create_task(self._fetch_betfair_form_safely())
            ss_task = asyncio.create_task(
                _cached_fallback(
                    "soccershop",
                    lambda: self.soccershop.get_snapshot_format(target_date=today_str),
                )
            )
            sb_task = asyncio.create_task(
                _cached_fallback(
                    "sportybet",
                    lambda: self._get_sportybet_snapshot(today_str),
                )
            )
            sources = await _collect_sources(
                {"betway": bw_task, "racing_odds": ro_task, "betfair": bf_task,
                 "soccershop": ss_task, "sportybet": sb_task},
                timeout=SOURCE_PHASE_TIMEOUT_SECS,
            )
            betway_state = sources["betway"]
            state = betway_state if isinstance(betway_state, dict) else {"events": {}, "count": 0}
            ro_snapshot = sources["racing_odds"] or {"events": {}, "count": 0}
            bf_snapshot = sources["betfair"] or {"events": {}, "count": 0}
            ss_snapshot = sources.get("soccershop") or {"events": {}, "count": 0}
            sb_snapshot = sources.get("sportybet") or {"events": {}, "count": 0}
            _merge_ro_into(state, ro_snapshot)
            _merge_bf_into(state, bf_snapshot)
            _merge_soccershop_into(state, ss_snapshot)
            active = {
                eid: {**e, "en": " ".join(e.get("en", "").split())}
                for eid, e in state.get("events", {}).items()
                if not e.get("isFinished")
            }
            state["events"] = _close_overdue_races(active)
            # Betway is primary; its missing races come from Betfair's exchange
            # list (which answers from IPs Betway refuses). Adding after the
            # closer keeps Betway's closure decisions authoritative.
            state = _apply_betfair_spine(state, bf_snapshot)
            # Re-run the gap-filling merges now the spine has built the card:
            # otherwise races added by the spine never receive form or prices.
            _apply_fallback_merges(state, bf_snapshot, ss_snapshot, sb_snapshot)
            _apply_sportybet_spine(state, sb_snapshot)
            # Spine sources (HK SportyBet/Betfair) can re-add races after the
            # first close pass; re-close so a stale/yesterday card cannot survive.
            state["events"] = _close_overdue_races(state.get("events") or {})
            if not state["events"]:
                state = _recover_empty_snapshot(state)
            state["count"] = len(state["events"])
            # Provenance for the cron's meeting gate: "no events" from a failed
            # fetch must never be cached as a dark day (2026-11-04: Betway 403
            # emptied the card, the gate read it as a dark day and stood down).
            state["fetch_ok"] = bool(
                isinstance(betway_state, dict) and betway_state.get("fetch_ok", True)
            )
            # Did this cycle have the edge KV bridge? An empty card from a
            # writer that did NOT could not have seen today's meetings, so the
            # dark-day gate must fail open on it (15 Dec 2026: a bridge-less
            # writer kept stamping an empty card and starved the bridged cron
            # that held 57 races).
            state["edge_kv_available"] = bool(
                isinstance(betway_state, dict) and betway_state.get("edge_kv_available")
            )
            state["timestamp"] = datetime.now().isoformat()
            active_ids = list(state["events"].keys())
            _merge_daily_scan_into(state)
            # Stabilise: carry forward still-live races missed by this cycle's
            # partial per-event fetch so the card doesn't oscillate (26↔30↔18).
            try:
                from core_agent.core.snapshot_writer import (
                    _merge_previous_live_events, merge_registry_events,
                    carry_forward_fields, carry_forward_prices,
                )
                state = _merge_previous_live_events(state)
                # Restore a known field before the registry refresh: GetDaily
                # can re-add a skipped far-off US race with racers: [].
                state = carry_forward_fields(state)
                state = merge_registry_events(state)
                # A blocked GetEvent leaves every runner at SP; restore the
                # last real price/field detail for the same race (26 Nov 2026).
                state = carry_forward_prices(state)
            except Exception:
                pass
            state = _drop_stale_card_entries(state)
            # Final gate: sanitise AFTER the id-based merges so the published
            # card is always pruned + deduped (see the continuous loop).
            try:
                from core_agent.core.snapshot_writer import sanitize_snapshot
                state = sanitize_snapshot(state, source="monitor")
            except Exception:
                pass
            state["count"] = len(state.get("events") or {})
            active_ids = list((state.get("events") or {}).keys())
            _log_feed_health(state)
            _atomic_write_json(MARKET_SNAPSHOT_PATH, state)
            await self._feed_market_events(state)
            try:
                enrich_snapshot_with_insights(state)
            except Exception as e:
                logger.debug(f"Swarm enrichment skipped: {e}")
            try:
                from core_agent.core.snapshot_cache import set_snapshot, publish_snapshot
                from core_agent.core.task_queue import get_redis
                set_snapshot(state)
                redis_client = await get_redis()
                await publish_snapshot(redis_client, state)
            except Exception:
                pass
            try:
                from core_agent.core.cf_push import push_snapshot
                await push_snapshot(state)
            except Exception as exc:
                logger.debug("Cloudflare push skipped: %s", exc)
            await self._refresh_atr_feeds(state)
            await self._check_atr_staleness()
            await self._cleanup_atr_snapshots()
            for event_id in active_ids:
                self.intel_cache.update_baseline(event_id, state["events"][event_id].get("runners", []))
            self.intel_cache.prune_stale_data(active_ids)
            logger.info(f"👻 Single cycle synced {state.get('count')} races.")
            for event in state.get("events", {}).values():
                await self.alert_engine.evaluate_odds_update(event, cache=self.intel_cache)
            # Alert digests: cron containers die at cycle end — ship due
            # entries now or they die with the queue (Sep-2026: odds-drop
            # digests never left the monitor cron).
            if self._digester:
                try:
                    # Surface what the cooldowns suppressed, so a thin digest
                    # is explainable instead of looking like lost alerts.
                    try:
                        self._digester.note_suppressed(self.alert_engine.stats)
                    except Exception:
                        pass
                    await self._digester.flush_due()
                except Exception as exc:
                    logger.debug("Digest flush skipped: %s", exc)
            return state
        except Exception as e:
            logger.warning(f"⚠️ Single cycle error: {e}")
            import traceback
            logger.debug(traceback.format_exc())
            return None

    async def run(self):
        await self.initialize()
        if self._digester:
            await self._digester.start_async()

        # Start heartbeat loop — generates dreams + saves to ChromaDB every 5min
        from core_agent.core.heartbeat import run_heartbeat_loop
        from core_agent.skills.memory.chroma_memory import RacingMemory
        _memory = RacingMemory()
        asyncio.create_task(run_heartbeat_loop(_memory))

        # Start swarm researcher — fills missing form insights across all regions + polls news
        if _HAS_SWARM:
            asyncio.create_task(run_swarm_loop(interval=600))
        else:
            # Silence here cost 32h of stale news: the task simply never
            # started and nothing said so.
            logger.warning(
                "Swarm researcher unavailable (%s) — news polling and form "
                "backfill are OFF for this run",
                _SWARM_IMPORT_ERROR,
            )

        logger.info("🚀 L7 Monitor Active (Refactored: Pure Python Mode)")
        self._atr_cycle = 0

        active_count = 0

        while self.monitoring_active:
            self._atr_cycle += 1
            try:
                today_str = _sast_today_str()
                # 1. Fetch Betway + Racing-Odds in parallel
                bw_task = asyncio.create_task(self.betway.get_snapshot_format())
                ro_task = asyncio.create_task(self.racing_odds.get_snapshot_format(target_date=today_str))
                bf_task = asyncio.create_task(self._fetch_betfair_form_safely())
                ss_task = asyncio.create_task(
                    _cached_fallback(
                        "soccershop",
                        lambda: self.soccershop.get_snapshot_format(target_date=today_str),
                    )
                )
                sb_task = asyncio.create_task(
                    _cached_fallback(
                        "sportybet",
                        lambda: self._get_sportybet_snapshot(today_str),
                    )
                )
                sources = await _collect_sources(
                    {"betway": bw_task, "racing_odds": ro_task, "betfair": bf_task,
                     "soccershop": ss_task, "sportybet": sb_task},
                    timeout=SOURCE_PHASE_TIMEOUT_SECS,
                )
                betway_state = sources["betway"]
                state = betway_state if isinstance(betway_state, dict) else {"events": {}, "count": 0}
                ro_snapshot = sources["racing_odds"]
                if ro_snapshot is None:
                    ro_snapshot = {"events": {}, "count": 0}
                    logger.debug("Racing-Odds snapshot failed, skipping merge")
                bf_snapshot = sources["betfair"]
                if bf_snapshot is None:
                    bf_snapshot = {"events": {}, "count": 0}
                    logger.debug("Betfair SA form fetch failed, skipping merge")
                ss_snapshot = sources.get("soccershop")
                if ss_snapshot is None:
                    ss_snapshot = {"events": {}, "count": 0}
                    logger.debug("SoccerShop snapshot failed, skipping merge")
                sb_snapshot = sources.get("sportybet")
                if sb_snapshot is None:
                    sb_snapshot = {"events": {}, "count": 0}
                    logger.debug("SportyBet snapshot failed, skipping merge")

                # 1b. Merge Racing-Odds data into Betway events where race/horse match
                _merge_ro_into(state, ro_snapshot)

                # 1c. Merge Betfair SA form (gear + days since last run) -- additive only
                _merge_bf_into(state, bf_snapshot)

                # 1d. Hydrate unpriced runners with SoccerShop prices
                _merge_soccershop_into(state, ss_snapshot)

                # 2. Persistence & Pruning
                # Remove Betway-finished races and normalize names
                active = {
                    eid: {**e, "en": " ".join(e.get("en", "").split())}
                    for eid, e in state.get("events", {}).items()
                    if not e.get("isFinished")
                }
                # Off-time closure — catches races Betway never flags (common for UK/Ireland)
                state["events"] = _close_overdue_races(active)
                # Betway is primary; races it could not deliver come from
                # Betfair's exchange list. Adding after the closer keeps
                # Betway's closure decisions authoritative.
                state = _apply_betfair_spine(state, bf_snapshot)
                # See the continuous-loop call site: gap merges must run after
                # the spine or spine-only races stay unpriced and unformed.
                _apply_fallback_merges(state, bf_snapshot, ss_snapshot, sb_snapshot)
                _apply_sportybet_spine(state, sb_snapshot)
                # Re-close after spine adds (prevents stale HK SportyBet cards
                # from being reintroduced after the pre-spine close pass).
                state["events"] = _close_overdue_races(state.get("events") or {})
                if not state["events"]:
                    state = _recover_empty_snapshot(state)
                state["count"] = len(state["events"])
                state["fetch_ok"] = bool(
                    isinstance(betway_state, dict) and betway_state.get("fetch_ok", True)
                )
                # See the continuous-loop call site above.
                state["edge_kv_available"] = bool(
                    isinstance(betway_state, dict) and betway_state.get("edge_kv_available")
                )
                state["timestamp"] = datetime.now().isoformat()
                active_ids = list(state["events"].keys())
                active_count = len(active_ids)

                _merge_daily_scan_into(state)
                # Stabilise: carry forward still-live races missed by this cycle's
                # partial per-event fetch so the card doesn't oscillate (26↔30↔18).
                try:
                    from core_agent.core.snapshot_writer import (
                        _merge_previous_live_events, merge_registry_events,
                        carry_forward_fields, carry_forward_prices,
                    )
                    state = _merge_previous_live_events(state)
                    # Restore a known field before the registry refresh: GetDaily
                    # can re-add a skipped far-off US race with racers: [].
                    state = carry_forward_fields(state)
                    state = merge_registry_events(state)
                    # A blocked GetEvent leaves every runner at SP; restore the
                    # last real price/field detail for the same race (26 Nov 2026).
                    state = carry_forward_prices(state)
                except Exception:
                    pass
                state = _drop_stale_card_entries(state)
                # Final gate. The merges above are id-based: they re-add rows the
                # dedupe just dropped and can re-anchor old races to today's
                # clock. Sanitising LAST is what stops the 349↔31↔272 oscillation
                # (2026-11-23) — the published file is always pruned + deduped.
                try:
                    from core_agent.core.snapshot_writer import sanitize_snapshot
                    state = sanitize_snapshot(state, source="monitor")
                except Exception:
                    pass
                state["count"] = len(state.get("events") or {})
                active_ids = list((state.get("events") or {}).keys())
                active_count = len(active_ids)
                _log_feed_health(state)
                _atomic_write_json(MARKET_SNAPSHOT_PATH, state)
                await self._feed_market_events(state)
                # Swarm enrichment: zero-cost field insights for every region without
                # Betway timeForm (USA/Japan/SA/...). Runs inline, never blocks the loop.
                try:
                    enrich_snapshot_with_insights(state)
                except Exception as e:
                    logger.debug(f"Swarm enrichment skipped: {e}")
                try:
                    from core_agent.core.snapshot_cache import set_snapshot, publish_snapshot
                    from core_agent.core.task_queue import get_redis
                    set_snapshot(state)
                    redis_client = await get_redis()
                    await publish_snapshot(redis_client, state)
                except Exception:
                    pass

                # Push snapshot to Cloudflare KV (free, always-on reads for HUD/Telegram)
                try:
                    from core_agent.core.cf_push import push_snapshot
                    await push_snapshot(state)
                except Exception as exc:
                    logger.debug("Cloudflare push skipped: %s", exc)

                # ATR data — per-file, at most every 45 min (see
                # ATR_REFRESH_MIN_GAP_SECS). Fetching every cycle got our egress
                # IPs challenge-walled for 18h on 2026-09-03.
                await self._refresh_atr_feeds(state)

                # Check ATR snapshot staleness and alert if needed
                await self._check_atr_staleness()

                # TTL-based cleanup of old ATR snapshots (keep last 7 days)
                await self._cleanup_atr_snapshots()

                # Update Intelligence Cache for AlertEngine baselines
                for event_id in active_ids:
                    self.intel_cache.update_baseline(
                        event_id, state["events"][event_id].get("runners", [])
                    )

                # Prune old data
                self.intel_cache.prune_stale_data(active_ids)

                logger.info(
                    f"👻 Synchronized {state.get('count')} races ({len(active_ids)} active)."
                )

                # Write healing event for this sync
                _write_healing_event(
                    action="SYNC_COMPLETE",
                    details=f"Synchronized {state.get('count')} races across {len(set(e.get('en','').split(':')[0].strip() for e in state['events'].values()))} regions.",
                    agent="OddsMonitor",
                )

                # 4. Alert Evaluation
                for event in state.get("events", {}).values():
                    await self.alert_engine.evaluate_odds_update(
                        event, cache=self.intel_cache
                    )

            except Exception as e:
                logger.warning(f"⚠️ Sync error: {e}")
                import traceback

                logger.debug(traceback.format_exc())

            # Dynamic sleep — poll aggressively when races are live, back off when idle
            sleep_secs = 15 if active_count > 0 else 300
            logger.debug("Monitor sleep %ds (active_races=%d)", sleep_secs, active_count)
            await asyncio.sleep(sleep_secs)

    async def _check_atr_staleness(self, max_age_hours: int = 3) -> None:
        """Alert if ATR snapshots haven't been updated within max_age_hours."""
        from core_agent.config.paths import ATR_RESULTS_PATH, ATR_MOVERS_PATH, ATR_PREDICTOR_PATH
        import json

        # While the fetch breaker is open the host is blocking us outright, so
        # the snapshots cannot refresh. Alarming on that every 5 minutes is pure
        # noise — the breaker already logged the trip once.
        try:
            from core_agent.skills.parsers.attheraces_api import atr_circuit_open

            if atr_circuit_open():
                logger.debug("ATR staleness check skipped — circuit breaker open")
                return
        except Exception:
            pass

        now = datetime.now()
        stale_alerts = []
        for path, name in [
            (ATR_RESULTS_PATH, "ATR Results"),
            (ATR_MOVERS_PATH, "ATR Market Movers"),
            (ATR_PREDICTOR_PATH, "ATR Predictor"),
        ]:
            if (
                path == ATR_RESULTS_PATH
                and not stale_alerts
                and _atr_results_lull()
            ):
                # The feed is polling fine and simply has no finished races
                # yet today; the snapshot *should* be old right now.
                logger.debug("ATR results look old but the feed is healthy (pre-race lull)")
                continue
            if path.exists():
                try:
                    data = json.loads(path.read_text())
                    ts_str = data.get("timestamp")
                    if ts_str:
                        ts = datetime.fromisoformat(ts_str)
                        age_hours = (now - ts).total_seconds() / 3600
                        if age_hours > max_age_hours:
                            stale_alerts.append(f"{name} stale ({age_hours:.1f}h old, last: {ts_str[:19]})")
                    else:
                        stale_alerts.append(f"{name} missing timestamp")
                except Exception:
                    stale_alerts.append(f"{name} unreadable")
            else:
                stale_alerts.append(f"{name} missing file")
        if stale_alerts:
            msg = " | ".join(stale_alerts)
            logger.warning(f"🚨 ATR STALENESS: {msg}")
            try:
                from core_agent.core.alert_engine import AlertEngine
                if not hasattr(self, "_staleness_alerted"):
                    self._staleness_alerted = set()
                alert_key = f"atr_staleness_{hash(msg)}"
                if alert_key not in self._staleness_alerted:
                    self._staleness_alerted.add(alert_key)
                    # Fire a one-time alert via alert engine (non-blocking)
                    from core_agent.core.alert_engine import AlertEngine
                    alert_engine = AlertEngine()
                    await alert_engine._fire_async(
                        "atr_staleness", msg, {"max_age_hours": max_age_hours, "details": stale_alerts}
                    )
            except Exception:
                pass

    async def _cleanup_atr_snapshots(self, ttl_days: int = 7) -> None:
        """Remove ATR snapshot files older than ttl_days (keeps latest, removes backup copies if any)."""
        from core_agent.config.paths import DATA_DIR
        import glob
        from datetime import datetime
        now = datetime.now()
        for pattern in ["atr_*_snapshot.json", "atr_*_snapshot.json.*"]:
            for path_str in glob.glob(str(DATA_DIR / pattern)):
                try:
                    path = Path(path_str)
                    # Keep the main snapshot files
                    if path.name in ["atr_results_snapshot.json", "atr_movers_snapshot.json", "atr_predictor_snapshot.json"]:
                        continue
                    # Remove backup/old copies older than TTL
                    mtime = datetime.fromtimestamp(path.stat().st_mtime)
                    age_days = (now - mtime).days
                    if age_days > ttl_days:
                        path.unlink()
                        logger.info(f"🧹 Cleaned up old ATR snapshot: {path.name} ({age_days}d old)")
                except Exception as e:
                    logger.debug(f"ATR cleanup skipped {path_str}: {e}")

    async def close(self):
        """Clean up resources (digester, etc.)."""
        self.monitoring_active = False
        if self._digester:
            await self._digester.stop()


if __name__ == "__main__":
    monitor = AdaptiveOddsMonitor()
    asyncio.run(monitor.run())
