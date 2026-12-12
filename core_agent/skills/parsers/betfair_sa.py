"""
Betfair Form-Data Parser -- enriched runner fields per market.

Public JSON API (no auth cookies needed):
    GET /api/horse-racing/7/all?timeRange=TODAY|TOMORROW   -> regional groups -> events -> markets
    GET /api/market/{marketId}                             -> runners[].metadata (gear, days, comments, rating, pedigree, owner, verdict...)

Integration:
    api = BetfairSA()
    form = await api.get_form_format()
    # form["events"] returns the same (course,time)->runners shape the merge expects,
    # so _merge_bf_into() can fuzzy-match horses and attach enriched fields.
"""

import asyncio
import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from core_agent.config.paths import DATA_DIR
from core_agent.core.http_client import get_async_client

logger = logging.getLogger("betfair-sa")

BASE_URL = "https://exchange.betfairsa.co.za/customer"
# Worker-KV slot holding the raw `/api/market/{id}` payloads fetched from the
# edge (Cloudflare colo) because this host's egress is CF-challenged.
BETFAIR_FORM_KV_KEY = "betfair:form:v1"

# Canonical gear tokens (normalized at parse time, per design.md).
_CANONICAL_GEAR = [
    "Hood",
    "Blinkers",
    "Tongue strap",
    "Visor",
    "Eye shade",
    "Cheek pieces",
    "Cross noseband",
    "Rear looker",
]

# Betfair form data is slow-moving (gear/last-run don't change intra-race), so a
# single monitor cycle covers a couple of timeRange buckets.
_TIME_RANGES = ["TODAY", "TOMORROW"]

# Focus: SA races. Set to None to ingest every region (more API calls).
_COUNTRY_FILTER = None

# Race times are always reported in South African Standard Time (UTC+2, no DST)
# regardless of the host container's TZ, so the HUD shows consistent times.
_SAST = timezone(timedelta(hours=2))


def _normalize_gear(raw: Any) -> Optional[str]:
    """Normalize a raw ``wearing`` string to canonical tokens joined by ' · '.

    Substring-matches each canonical token case-insensitively, preserves the
    canonical casing/order, and drops raw connective words ("and", ",", "/").
    Unknown gear passes through title-cased. ``None``/empty stays absent.
    """
    if not raw or not isinstance(raw, str):
        return None
    text = raw.lower().strip()
    if not text:
        return None
    found = [tok for tok in _CANONICAL_GEAR if tok.lower() in text]
    if found:
        return " · ".join(found)
    return raw.strip().title()


def _parse_days(raw: Any) -> Optional[int]:
    """Parse ``days_since_last_run`` to a non-negative int, or None if absent."""
    if raw is None:
        return None
    try:
        n = int(raw)
        return n if n >= 0 else None
    except (ValueError, TypeError):
        return None


def _clean_str(raw: Any) -> Optional[str]:
    if not raw or not isinstance(raw, str):
        return None
    s = raw.strip()
    return s if s else None


def _parse_int_field(raw: Any) -> Optional[int]:
    if raw is None:
        return None
    try:
        s = str(raw).strip()
        if not s:
            return None
        n = int(float(s))
        return n
    except (ValueError, TypeError, AttributeError):
        return None


def _normalise(name: str) -> str:
    return "".join(c for c in name.lower() if c.isalnum())


# Grace window: keep a market even if it started up to this many seconds ago.
# Set deliberately short — Betfair keeps settled markets in the feed for
# hours, so without a cutoff they re-inject as "live" ghost races each cycle.
_EXPIRED_MARKET_GRACE_SECS = 5 * 60  # 5 min post-off


def _betfair_off_utc(event: dict) -> Optional[datetime]:
    """Convert a Betfair market's off-time to a naive UTC datetime.

    Priority:
    1. ``offTimeEpochMs`` — raw epoch stored by _parse_market; exact, no
       date-anchor ambiguity. The epoch is UTC so just convert directly.
    2. ``offTime``/``t`` (HH:MM SAST wall-clock) + ``eventDate`` (YYYY-MM-DD)
       for date anchoring so TOMORROW cards aren't dropped prematurely.
    3. ``offTime``/``t`` alone with an 18h rollover heuristic (same as the
       monitor's _parse_race_off_time) — least precise, last resort.

    Returns None when no parseable off-time is present.
    """
    # 1. Exact epoch path — no ambiguity
    epoch_ms = event.get("offTimeEpochMs")
    if epoch_ms:
        try:
            return datetime.fromtimestamp(int(epoch_ms) / 1000, tz=timezone.utc).replace(tzinfo=None)
        except (ValueError, TypeError, OSError):
            pass

    # 2. HH:MM + eventDate anchor
    off_str = event.get("offTime") or event.get("t") or ""
    if not off_str or ":" not in str(off_str):
        return None
    try:
        parts = str(off_str).strip().split(":")
        h, m = int(parts[0]), int(parts[1])
        event_date_str = event.get("eventDate") or ""
        if event_date_str:
            try:
                anchor = datetime.strptime(event_date_str[:10], "%Y-%m-%d")
                sast = anchor.replace(hour=h, minute=m, second=0, microsecond=0)
                return sast - timedelta(hours=2)  # SAST → UTC
            except (ValueError, TypeError):
                pass
        # 3. Today's date with midnight-rollover guard
        base = datetime.now()
        sast = base.replace(hour=h, minute=m, second=0, microsecond=0)
        if (sast - base).total_seconds() > 18 * 3600:
            sast -= timedelta(days=1)
        return sast - timedelta(hours=2)  # SAST → UTC
    except (ValueError, IndexError, TypeError):
        return None


_HARNESS_RE = re.compile(
    r"\b(pace|pacer|pacing|trot|trots|trotting|harness)\b", re.IGNORECASE
)

# Grace after a race's off-time before its market is considered finished.
CARD_GRACE_SECS = 120


def build_card_events(
    snapshot: Dict[str, Any],
    now_utc: Optional[datetime] = None,
    grace_secs: int = CARD_GRACE_SECS,
    include_harness: bool = False,
) -> Dict[str, Any]:
    """Turn parsed Betfair markets into card events — the race spine.

    Betfair's public JSON answers from IPs Betway refuses (2026-11-23: 147
    live markets parsed while every Betway GetEvent 403'd). The card was still
    Betway-first, so that data was discarded and the HUD showed 14 carry-over
    ghosts. This builds real races from the exchange instead: venue, off-time
    (UTC), race number and runners, with ``expires_at`` from the market start
    so a finished race closes itself.

    Keys are namespaced ``bf:<marketId>`` so they can never collide with a
    Betway event id. Prices are left as ``SP`` — Betway's prices are attached
    separately when a matching race exists.
    """
    events = (snapshot or {}).get("events") if isinstance(snapshot, dict) else None
    if not isinstance(events, dict) or not events:
        return {}

    if isinstance(now_utc, datetime):
        now = now_utc.replace(tzinfo=None)
    else:
        now = datetime.now(timezone.utc).replace(tzinfo=None)
    # Betfair's parser also loads TOMORROW. A market that starts after SAST
    # midnight belongs to the next day's card, not today's — showing it now is
    # what put Zia Park R8–R10 ("22:14 UTC") on Monday's HUD.
    sast_today = (now + timedelta(hours=2)).date()

    card: Dict[str, Any] = {}
    skipped_harness = 0
    skipped_no_time = 0
    for mid, ev in events.items():
        if not isinstance(ev, dict):
            continue
        race_name = str(ev.get("raceName") or "")
        if not include_harness and _HARNESS_RE.search(race_name):
            skipped_harness += 1
            continue
        off = _betfair_off_utc(ev)
        if off is None:
            skipped_no_time += 1
            continue
        if off <= now:
            continue  # already off — finished races never enter the spine
        if (off + timedelta(hours=2)).date() != sast_today:
            continue  # tomorrow's market (Betfair loads TODAY + TOMORROW)
        race_number = ev.get("raceNumber")
        try:
            race_number = int(race_number)
        except (TypeError, ValueError):
            continue
        course = " ".join(str(ev.get("course") or "").split())
        if not course:
            continue
        runners: List[Dict[str, Any]] = []
        for idx, r in enumerate(ev.get("runners") or []):
            if not isinstance(r, dict) or not r.get("name"):
                continue
            if r.get("non_runner"):
                continue  # scratched: never bettable, never priced
            runner: Dict[str, Any] = {
                "name": r["name"],
                "number": idx + 1,
                "odds": "SP",
            }
            for key in (
                "gear",
                "daysSinceRun",
                "form",
                "official_rating",
                "trainer",
                "jockey_claim",
                "weight",
                "age",
            ):
                if r.get(key) not in (None, ""):
                    runner[key] = r[key]
            runners.append(runner)
        if not runners:
            continue
        region = " ".join(str(ev.get("region") or "").split())
        card[f"bf:{mid}"] = {
            "en": f"{region}: {course}" if region else course,
            "course": course,
            "raceNumber": race_number,
            "t": off.strftime("%H:%M"),
            "expires_at": off.replace(tzinfo=timezone.utc).timestamp() + grace_secs,
            "runners": runners,
            "isFinished": False,
            "source": "betfair",
            "bf_market_id": str(mid),
            "raceName": race_name or f"R{race_number}",
        }

    if skipped_harness or skipped_no_time:
        logger.info(
            "Betfair spine: %d race(s) kept, %d harness skipped, %d without an off-time",
            len(card),
            skipped_harness,
            skipped_no_time,
        )
    return card


class BetfairSA:
    """Betfair form-data source: enriched runner fields (gear, days, comments, rating...)."""

    def __init__(
        self,
        country_filter: Optional[set] = None,
        time_ranges: Optional[List[str]] = None,
        cache_dir: Optional[Path] = None,
    ):
        self.country_filter = country_filter if country_filter is not None else _COUNTRY_FILTER
        self.time_ranges = time_ranges if time_ranges is not None else _TIME_RANGES
        self.cache_dir = cache_dir or (DATA_DIR / "betfair_form")
        os.makedirs(self.cache_dir, exist_ok=True)
        # Plain httpx is challenged by Cloudflare on Modal datacenter egress.
        # After the first challenge we switch to browser impersonation for the
        # rest of this run (same host/endpoint, same answer either way).
        self._prefer_impersonation = False

    async def _impersonated_json(self, url: str, headers: dict) -> Optional[Any]:
        """Browser-impersonated GET — the only tier that clears the CF challenge.

        Datacenter httpx gets HTTP 403 + "Just a moment…" from
        ``exchange.betfairsa.co.za``. Both tiers below send a real Chrome
        fingerprint instead. Order matters: curl_cffi is proven from this
        project's own egress (12 Dec 2026: 309 markets parsed) and is far
        lighter than spinning up scrapling.

        Every failure is logged at WARNING with the tier's own reason — the
        silent ``return None`` this replaced left prod with
        ``no markets found for country_filter=None`` and no way to tell which
        tier had failed.
        """
        errors: List[str] = []

        try:
            from curl_cffi import requests as curl_requests

            resp = await asyncio.to_thread(
                curl_requests.get,
                url,
                impersonate="chrome131",
                headers=headers,
                timeout=30,
            )
            if resp.status_code == 200:
                try:
                    return resp.json()
                except Exception:
                    errors.append(f"curl_cffi 200 non-JSON {(resp.text or '')[:120]!r}")
            else:
                errors.append(f"curl_cffi HTTP {resp.status_code}")
        except Exception as e:  # noqa: BLE001 - any tier failure is just data
            errors.append(f"curl_cffi {type(e).__name__}: {e}")

        try:
            from scrapling.fetchers import Fetcher

            page = await asyncio.to_thread(
                Fetcher.get, url, impersonate="chrome131", timeout=30
            )
            body = getattr(page, "body", b"") or b""
            status = getattr(page, "status", 0) or 0
            if status == 200 and body:
                try:
                    return json.loads(body)
                except Exception:
                    errors.append(f"scrapling 200 non-JSON {bytes(body)[:120]!r}")
            else:
                errors.append(f"scrapling HTTP {status} ({len(body)} bytes)")
        except Exception as e:  # noqa: BLE001
            errors.append(f"scrapling {type(e).__name__}: {e}")

        logger.warning(
            "Betfair SA impersonated fetch failed for %s: %s", url, "; ".join(errors)
        )
        return None

    async def _get_json(self, client, url: str, headers: dict) -> Optional[Any]:
        """Fetch JSON, falling back to browser impersonation on CF challenge."""
        if not self._prefer_impersonation:
            try:
                resp = await client.get(url, headers=headers)
                if resp.status_code == 200:
                    ct = (resp.headers.get("content-type") or "").lower()
                    body = resp.text or ""
                    if "json" in ct or body.lstrip().startswith(("[", "{")):
                        return resp.json()
                # 403/challenge/520 -> impersonate.
                if resp.status_code in (403, 429, 503, 520):
                    self._prefer_impersonation = True
                    logger.info(
                        "Betfair SA: Cloudflare challenge (HTTP %s) on %s — switching to impersonated fetch",
                        resp.status_code, url,
                    )
                else:
                    logger.info(
                        "Betfair SA plain fetch %s -> HTTP %s, impersonating",
                        url, resp.status_code,
                    )
                    self._prefer_impersonation = True
            except Exception as e:
                logger.debug("Betfair SA plain fetch failed for %s: %s", url, e)
                self._prefer_impersonation = True
        return await self._impersonated_json(url, headers)

    async def _edge_kv_events(self) -> Dict[str, Any]:
        """Parsed events from the Worker's raw Betfair bridge, or ``{}``.

        The bridge is deliberately dumb — it stores the untouched
        ``/api/market/{id}`` payloads plus their fetch time. Everything the
        merge cares about (gear tokens, days since run, owner, claim,
        comments, rating, off-time epoch) is derived here.
        """
        try:
            from core_agent.core import cf_kv
        except Exception:  # pragma: no cover - partial installs
            return {}
        if not cf_kv.configured():
            return {}
        try:
            blob = await cf_kv.kv_get_json(BETFAIR_FORM_KV_KEY)
        except Exception as e:  # noqa: BLE001 - bridge is optional
            logger.debug("Betfair SA edge KV read failed: %s", e)
            return {}
        if not isinstance(blob, dict):
            return {}
        markets = blob.get("markets")
        if not isinstance(markets, dict) or not markets:
            return {}
        events: Dict[str, Any] = {}
        for mid, raw in markets.items():
            if not isinstance(raw, dict):
                continue
            try:
                parsed = self._parse_market(str(mid), raw)
            except Exception as e:  # noqa: BLE001 - one bad market must not kill the rest
                logger.debug("Betfair SA bridge market %s unparsable: %s", mid, e)
                continue
            if parsed and parsed.get("runners"):
                events[str(mid)] = parsed
        return events

    async def get_form_format(self) -> Dict[str, Any]:
        """Return form data in the flat snapshot shape used by the merge.

        Shape::
            {
              "events": {
                marketId: {
                  "course": "Scottsville",
                  "t": "12:07",
                  "raceName": "R1 1200m Mdn",
                  "runners": [
                    {"name": "Task Force", "gear": "Blinkers · Tongue strap", "daysSinceRun": 16}
                  ]
                }
              },
              "count": N
            }
        """
        # 0. Edge bridge first. `exchange.betfairsa.co.za` answers Modal's
        #    datacenter egress with a Cloudflare challenge, so the Worker parks
        #    the *raw* market payloads in KV (see cloudflare_mcp_edge/
        #    src/betfair-form.ts). Parsing stays here so there is one
        #    implementation of gear/day normalisation.
        bridge = await self._edge_kv_events()
        if bridge:
            logger.info("Betfair SA: %d market(s) from edge KV bridge", len(bridge))
            return {"events": bridge, "count": len(bridge), "source": "edge-kv"}

        client = get_async_client(timeout=30.0, resolve_hosts={"exchange.betfairsa.co.za"})
        headers = {
            "accept": "application/json, text/plain, */*",
            "referer": f"{BASE_URL}/sport/7",
        }

        # 1. Collect marketIds across timeRange buckets + regional groups.
        market_ids: List[str] = []
        market_info: Dict[str, Dict[str, str]] = {}
        seen: set = set()
        groups_seen = 0
        for tr in self.time_ranges:
            try:
                url = f"{BASE_URL}/api/horse-racing/7/all?timeRange={tr}"
                raw = await self._get_json(client, url, headers)
                if not isinstance(raw, list):
                    logger.info(
                        "Betfair SA timeRange=%s: no usable header list (%s)",
                        tr, type(raw).__name__,
                    )
                    continue
                groups = raw
                groups_seen += len(groups)
            except Exception as e:
                logger.info("Betfair SA header fetch failed, trying next range (timeRange=%s): %s", tr, e)
                continue

            for grp in groups:
                if not isinstance(grp, dict):
                    continue
                if self.country_filter and grp.get("countryCode") not in self.country_filter:
                    continue
                for event in grp.get("events", []) or []:
                    for race_idx, market in enumerate(event.get("markets", []) or []):
                        mid = str(market.get("marketId") or market.get("id") or "")
                        if mid and mid not in seen:
                            seen.add(mid)
                            market_ids.append(mid)
                            # Store course/time for later (avoids relying on market payload)
                            market_info[mid] = {
                                "course": (event.get("name") or grp.get("name") or "Unknown").strip(),
                                "region": (grp.get("name") or "").strip(),
                                "t": (market.get("timeLabel") or market.get("time") or "").strip(),
                                "raceName": (market.get("name") or "").strip(),
                                # The market's position in the meeting's list is
                                # its race number when the name does not say
                                # so. Betfair names SA/UK/US races "R1 1200m
                                # Mdn" but the Gulf meetings arrive as
                                # "1m2f Grp 1" with no R-prefix — without
                                # this the race had no number at all and
                                # could not be keyed, shown or settled.
                                "raceIndex": race_idx,
                            }

        if not market_ids:
            logger.warning(
                "Betfair SA: no markets found (groups=%d, country_filter=%s)",
                groups_seen, self.country_filter,
            )
            return {"events": {}, "count": 0}

        # Cap per run: impersonated fetches are heavier than plain httpx and
        # a 300+ market fan-out can stall the monitor cycle. The rolling cache
        # fills the rest over subsequent cycles.
        MAX_MARKETS_PER_RUN = 60
        if len(market_ids) > MAX_MARKETS_PER_RUN:
            logger.info("Betfair SA: capping market detail fetch to %d/%d (rolling cache fills rest)", MAX_MARKETS_PER_RUN, len(market_ids))
            market_ids = market_ids[:MAX_MARKETS_PER_RUN]
        logger.debug("Betfair SA: fetching runner details for %d markets", len(market_ids))

        # 2. Fetch runner details per market (concurrent, bounded).
        sem = asyncio.Semaphore(6)
        tasks = [self._fetch_market(client, mid, headers, sem) for mid in market_ids]
        market_results = await asyncio.gather(*tasks)

        # 3. Assemble the flat events dict + cache raw payload.
        events: Dict[str, Any] = {}
        cache_payload: Dict[str, Any] = {"cached_at": datetime.now().isoformat(), "markets": {}}
        for mid, data in market_results:
            if not data:
                continue
            cache_payload["markets"][mid] = data
            event = self._parse_market(mid, data)
            if event:
                # Override with stored info from /all (more reliable course
                # names than payload inference). Time is handled carefully:
                # market payload startTime (epoch->SAST) is authoritative;
                # the /all timeLabel is UTC and must ONLY fill in when the
                # payload has no exact time — using it blindly shifts every
                # off-time 2h early (Sep-2026 post-mortem: phantom-early
                # race closures and merge misses).
                info = market_info.get(mid, {})
                if info.get("course") and info["course"] != "Unknown":
                    event["course"] = info["course"]
                if info.get("region"):
                    event["region"] = info["region"]
                if info.get("raceName"):
                    event["raceName"] = info["raceName"]
                    # The market payload's own name is often just the bet type
                    # ("Win"/"Place"), so raceNumber/distanceM parsed from it
                    # come back None. Re-derive from the authoritative /all
                    # race name ("R5 1800m Mdn") when still missing.
                    if event.get("raceNumber") is None:
                        rn = self._race_number_from_market(
                            {"markets": [{"name": info["raceName"]}]}
                        )
                        if rn is not None:
                            event["raceNumber"] = rn
                    if event.get("raceNumber") is None and info.get("raceIndex") is not None:
                        # No R-prefix in the name (the Gulf meetings): the
                        # market's position in the meeting IS its race number.
                        # Names that do carry an R-number keep it — a meeting
                        # can be listed from R4 onwards, where the index would
                        # be wrong.
                        event["raceNumber"] = int(info["raceIndex"]) + 1
                    if not event.get("distanceM"):
                        dm = self._distance_from_market(
                            {"markets": [{"name": info["raceName"]}]}
                        )
                        if dm:
                            event["distanceM"] = dm
                if not event.get("offTime") and info.get("t"):
                    event["t"] = info["t"]
                events[mid] = event

        # 4. Drop markets whose off-time has already passed (+ grace window).
        # Betfair keeps settled markets in the feed for hours after the race
        # finishes — without this filter they re-inject as "live" ghost races
        # on every merge cycle.
        now_utc = datetime.now(tz=timezone.utc).replace(tzinfo=None)
        live_events: Dict[str, Any] = {}
        dropped = 0
        for mid, ev in events.items():
            off_utc = _betfair_off_utc(ev)
            if off_utc is None:
                # No off-time at all — keep it (merge will handle via first_seen TTL).
                live_events[mid] = ev
                continue
            elapsed = (now_utc - off_utc).total_seconds()
            if elapsed > _EXPIRED_MARKET_GRACE_SECS:
                dropped += 1
                logger.debug(
                    "Betfair SA: dropping expired market %s %s %s (off %s, elapsed %.0fs)",
                    ev.get("course", "?"), ev.get("raceName", "?"), mid,
                    ev.get("offTime") or ev.get("t", "?"), elapsed,
                )
                continue
            live_events[mid] = ev
        if dropped:
            logger.info(
                "Betfair SA: dropped %d expired market(s) before merge (grace %ds)",
                dropped, _EXPIRED_MARKET_GRACE_SECS,
            )
        events = live_events

        # 5. Cache raw responses for debugging / last-good reuse.
        try:
            cache_file = self.cache_dir / f"betfair_form_{datetime.now().strftime('%Y%m%d')}.json"
            cache_file.write_text(json.dumps(cache_payload, indent=2))
        except Exception as e:
            logger.debug("Betfair SA cache write failed: %s", e)

        logger.info(
            "Betfair SA: parsed %d live market(s) with runner details (%d expired dropped)",
            len(events), dropped,
        )
        return {"events": events, "count": len(events)}

    async def _fetch_market(
        self, client, market_id: str, headers: dict, sem: asyncio.Semaphore
    ) -> tuple:
        """Fetch one market's runner details. Returns (market_id, data_dict)."""
        url = f"{BASE_URL}/api/market/{market_id}"
        backoff = [2, 5]
        for attempt in range(3):
            try:
                async with sem:
                    data = await self._get_json(client, url, headers)
                if isinstance(data, dict):
                    return market_id, data
                logger.debug("Betfair SA market %s -> no usable response", market_id)
            except Exception as e:
                logger.debug("Betfair SA market %s attempt %d failed: %s", market_id, attempt + 1, e)
            if attempt < len(backoff):
                await asyncio.sleep(backoff[attempt])
        logger.info("Betfair SA market %s: all attempts failed -- skipping", market_id)
        return market_id, None

    def _parse_market(self, market_id: str, data: Optional[Dict]) -> Optional[Dict]:
        """Convert a market response into the flat event shape (enriched)."""
        if not data:
            return None
        runners_raw = data.get("runners", []) or []
        runners: List[Dict] = []
        for r in runners_raw:
            meta = r.get("metadata", {}) or {}
            # Normalize keys to lower for case-insensitive lookup (Betfair uses UPPER)
            meta_low = {str(k).lower(): v for k, v in meta.items()} if isinstance(meta, dict) else {}
            r_low = {str(k).lower(): v for k, v in r.items()} if isinstance(r, dict) else {}

            def _get(*keys):
                for k in keys:
                    lk = k.lower()
                    if lk in meta_low and meta_low[lk] not in (None, ""):
                        return meta_low[lk]
                    if lk in r_low and r_low[lk] not in (None, ""):
                        return r_low[lk]
                return None

            name = _get("runnerName", "runnername", "name") or r.get("runnerName") or r.get("runnername")
            if not name:
                continue
            gear = _normalize_gear(_get("wearing"))
            days = _parse_days(_get("days_since_last_run"))
            comments = _clean_str(_get("runner_comments", "comments", "runnercomments"))
            claim = _clean_str(_get("jockey_claim", "jockeyclaim"))
            rating = _parse_int_field(_get("official_rating", "officialrating"))
            # Pedigree: construct from sire/dam if not explicit
            pedigree = _clean_str(_get("pedigree"))
            if not pedigree:
                sire = _clean_str(_get("sire_name", "sirename"))
                dam = _clean_str(_get("dam_name", "damname"))
                damsire = _clean_str(_get("damsire_name", "damsirename"))
                if sire or dam:
                    parts = []
                    if sire:
                        parts.append(sire)
                    if dam:
                        parts.append(f"x {dam}")
                    if damsire:
                        parts.append(f"({damsire})")
                    pedigree = " ".join(parts) if parts else None
            owner = _clean_str(_get("owner_name", "owner"))
            verdict = _clean_str(_get("verdict"))
            trainer = _clean_str(_get("trainer_name", "trainer"))
            age = _parse_int_field(_get("age"))
            weight_val = _get("weight_value", "weight")
            weight_units = _get("weight_units")
            weight = None
            if weight_val is not None and str(weight_val).strip() not in ("", "null", "None"):
                w = str(weight_val).strip()
                # Betfair weight in pounds, keep as is; HUD expects string
                weight = f"{w} {weight_units}" if weight_units else w
                weight = weight.strip()
            form = _clean_str(_get("form"))
            # Non-runner signal: Betfair marks scratched runners REMOVED
            # (market stays OPEN). Without this the NR vanishes downstream
            # and settlement later scores a scratched horse WON/LOST.
            status = str(_get("status") or "").upper()
            non_runner = status in ("REMOVED", "REMOVED_VACANT", "NON_RUNNER", "WITHDRAWN")

            runner: Dict[str, Any] = {"name": name}
            if gear:
                runner["gear"] = gear
            if days is not None:
                runner["daysSinceRun"] = days
            if comments:
                runner["runner_comments"] = comments
            if claim:
                runner["jockey_claim"] = claim
            if rating is not None:
                runner["official_rating"] = rating
            if pedigree:
                runner["pedigree"] = pedigree
            if owner:
                runner["owner"] = owner
            if verdict:
                runner["verdict"] = verdict
            if trainer:
                runner["trainer"] = trainer
            if age is not None:
                runner["age"] = age
            if weight:
                runner["weight"] = weight
            if form:
                runner["form"] = form
            if non_runner:
                runner["non_runner"] = True
            runners.append(runner)

        if not runners:
            return None

        off_time = self._off_time_from_market(data)
        off_epoch_ms = self._off_epoch_ms_from_market(data)  # raw epoch for exact filter
        event: Dict[str, Any] = {
            "course": self._course_from_market(data),
            "t": off_time or "00:00",
            "raceName": self._race_name_from_market(data),
            "runners": runners,
        }
        # Exact off-time + race number travel with the event so downstream
        # consumers (snapshot merge, settlement off-time gate) never have to
        # trust placeholder display times. Absent when the payload lacks them.
        if off_time:
            event["offTime"] = off_time
        if off_epoch_ms:
            event["offTimeEpochMs"] = off_epoch_ms  # UTC ms epoch; used by expired-market filter
        race_num = self._race_number_from_market(data)
        if race_num is not None:
            event["raceNumber"] = race_num
        event_date = self._event_date_from_market(data)
        if event_date:
            event["eventDate"] = event_date
        distance_m = self._distance_from_market(data)
        if distance_m:
            event["distanceM"] = distance_m
        return event

    @staticmethod
    def _race_name_from_market(data: Dict) -> Optional[str]:
        markets = data.get("markets", []) or []
        if markets and isinstance(markets[0], dict):
            return markets[0].get("name")
        return None

    @staticmethod
    def _course_from_market(data: Dict) -> str:
        """Best-effort course/track name from a market payload."""
        for path in (("event", "venue"), ("event", "name"), ("eventName",), ("race", "course"), ("course",)):
            obj: Any = data
            for key in path:
                if isinstance(obj, dict):
                    obj = obj.get(key)
                else:
                    obj = None
                    break
            if isinstance(obj, str) and obj.strip():
                return BetfairSA._clean_course(obj.strip())
        return "Unknown"

    @staticmethod
    def _clean_course(raw: str) -> str:
        """Strip Betfair decorations: "Fairview (RSA) 11 Sep" -> "Fairview".

        Without this, course matching fails whenever the market_info override
        is absent, silently dropping the whole merge for the race.
        """
        import re as _re

        s = _re.sub(r"\s*\(.*?\)\s*", " ", raw).strip()
        s = _re.sub(r"\s+\d{1,2}\s+[A-Za-z]{3}\s*$", "", s).strip()
        return s or raw

    _MONTHS = {
        "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
        "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
    }

    @staticmethod
    def _event_date_from_market(data: Dict) -> Optional[str]:
        """ISO meeting date from payloads like event "Fairview (RSA) 11 Sep".

        Tells identically-numbered races apart across days: the settlement
        gate must not apply today's off-time to yesterday's bet (or vice
        versa). Year resolves forward; >60 days in the past rolls +1y.
        """
        import re as _re
        from datetime import date as _date

        candidates = []
        event = data.get("event")
        if isinstance(event, dict):
            candidates.append(event.get("name"))
        candidates.append(data.get("eventName"))
        for text in candidates:
            if not isinstance(text, str):
                continue
            m = _re.search(r"\b(\d{1,2})\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\b", text, _re.IGNORECASE)
            if not m:
                continue
            try:
                day = int(m.group(1))
                month = BetfairSA._MONTHS[m.group(2).lower()[:3]]
                today = _date.today()
                parsed = _date(today.year, month, day)
                if (today - parsed).days > 60:
                    parsed = _date(today.year + 1, month, day)
                return parsed.isoformat()
            except (ValueError, KeyError):
                continue
        return None

    @staticmethod
    def _race_number_from_market(data: Dict) -> Optional[int]:
        """Best-effort race number from the market/race name ("R1 1200m Mdn")."""
        import re as _re

        candidates = []
        markets = data.get("markets", []) or []
        if markets and isinstance(markets[0], dict):
            candidates.append(markets[0].get("name"))
        candidates.append(data.get("raceName"))
        candidates.append(data.get("name"))
        for text in candidates:
            if not isinstance(text, str):
                continue
            m = _re.search(r"\bR(\d{1,2})\b", text)
            if m:
                try:
                    return int(m.group(1))
                except (ValueError, TypeError):
                    continue
        return None

    @staticmethod
    def _distance_from_market(data: Dict) -> Optional[int]:
        """Race distance in metres parsed from market names.

        Handles "R1 1200m Mdn" (1200), "R6 6f Mdn" (6 furlongs), "R8 1m1f
        Stks" (1 mile + 1 furlong). The leading R-number has no unit suffix
        so it never collides. Returns None when unparseable.
        """
        import re as _re

        candidates = []
        markets = data.get("markets", []) or []
        if markets and isinstance(markets[0], dict):
            candidates.append(markets[0].get("name"))
        candidates.append(data.get("raceName"))
        for text in candidates:
            if not isinstance(text, str):
                continue
            # Alternation (not adjacent optionals): an empty match must never
            # succeed, or "R1 1200m" resolves at pos 0 with no groups.
            m = _re.search(r"(\d+)\s*m\s*(\d+)\s*f\b|(\d+)\s*m\b|(\d+)\s*f\b", text)
            if not m:
                continue
            if m.group(1) and m.group(2):
                # "1m4f": miles + furlongs.
                return round(int(m.group(1)) * 1609.34 + int(m.group(2)) * 201.168)
            if m.group(4):
                # "6f": furlongs.
                return round(int(m.group(4)) * 201.168)
            if m.group(3):
                # Lone "m" is ambiguous ("1200m" metres vs "1m" mile):
                # cards never run sub-100m, so >= 100 means metres.
                v = int(m.group(3))
                return v if v >= 100 else round(v * 1609.34)
        return None

    @staticmethod
    def _off_time_from_market(data: Dict) -> Optional[str]:
        """Exact race time (HH:MM SAST) from a market payload, or None.

        `marketStartTime` (top-level epoch ms) is authoritative — the nested
        event/startTime paths are absent on real payloads. Never fabricates:
        unknown stays absent so downstream gates can't mistake a placeholder
        for a real off-time.
        """
        for path in (("marketStartTime",), ("event", "startTime"), ("startTime",), ("race", "time")):
            obj: Any = data
            for key in path:
                if isinstance(obj, dict):
                    obj = obj.get(key)
                else:
                    obj = None
                    break
            if isinstance(obj, (int, float)) and obj > 0:
                try:
                    return datetime.fromtimestamp(obj / 1000, tz=_SAST).strftime("%H:%M")
                except Exception:
                    pass
        return None

    @staticmethod
    def _time_from_market(data: Dict) -> str:
        """Best-effort race time (HH:MM) from a market payload."""
        return BetfairSA._off_time_from_market(data) or "00:00"

    @staticmethod
    def _off_epoch_ms_from_market(data: Dict) -> Optional[int]:
        """Return the raw epoch-ms for the market start time, or None.

        Used by the expired-market filter in get_form_format so it can compare
        the absolute UTC timestamp rather than a wall-clock HH:MM string (which
        is ambiguous without a date anchor — HH:MM from a TOMORROW card looks
        identical to today's).
        """
        for path in (("marketStartTime",), ("event", "startTime"), ("startTime",)):
            obj: Any = data
            for key in path:
                if isinstance(obj, dict):
                    obj = obj.get(key)
                else:
                    obj = None
                    break
            if isinstance(obj, (int, float)) and obj > 0:
                try:
                    return int(obj)
                except Exception:
                    pass
        return None
