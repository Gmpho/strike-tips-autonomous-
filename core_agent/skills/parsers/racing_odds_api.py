"""Racing-Odds.com Scraper -- Alternative Odds Comparison Source

Fully scrapable HTML (no Cloudflare, no SPA). Provides live decimal odds
from multiple bookmakers per horse.

Dec-2026: rewritten to match the current site markup. The old parser only
accepted fractional odds (``N/N``) and the legacy
``.ro-racecard__odds a[href*="/go/"]`` selector; the site now serves decimal
odds on ``a.ro-racecard__best`` / ``a.ro-odds-cell[data-bookie]`` with
``data-odds-dec`` and ``↓/↑ BEST`` move tags, so the old code returned zero
horses and the "live US price feed" was dead while still burning one detail
request per race per cycle.

Integration:
    api = RacingOddsAPI()
    snapshot = await api.get_snapshot_format()
    # snapshot["events"] returns the same structure as BetwayAPI for drop-in merge.
"""

import asyncio
import json
import logging
import os
import re
import time as _time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple

# Worker-KV slot holding raw HTML fetched from the Cloudflare edge. The site
# answers Modal datacenter egress with 403, so the Worker mirrors the pages
# under the same paths this module asks for (see cloudflare_mcp_edge/
# src/racing-odds.ts). Parsing stays here.
RACING_ODDS_BRIDGE_KEY = "racingodds:pages:v1"

try:  # pragma: no cover - import shape varies in tests
    from core_agent.config.paths import DATA_DIR as _DATA_DIR
except Exception:  # noqa: BLE001 - fall back to the repo's data dir
    _DATA_DIR = Path(__file__).resolve().parents[3] / "data"

# Persisted 403 back-off. The monitor is a fresh object every cycle, so an
# in-memory timestamp made us retry a site that had already refused us ~288
# times a day (5-minute cycles × 12 h).
RACING_ODDS_BLOCK_PATH = Path(_DATA_DIR) / "racing_odds_block.json"

try:
    from scrapling.fetchers import Fetcher

    _SCRAPLING_AVAILABLE = True
except ImportError:
    _SCRAPLING_AVAILABLE = False

    class Fetcher:
        @staticmethod
        def get(url, **kwargs):
            return type("Page", (), {"status": 200, "body": b""})()

try:
    from bs4 import BeautifulSoup

    _BS4_AVAILABLE = True
except ImportError:
    _BS4_AVAILABLE = False
    BeautifulSoup = None  # type: ignore


logger = logging.getLogger("racing-odds")
logging.getLogger("scrapling").setLevel(logging.ERROR)


def _fractional_to_decimal(fractional: str) -> float:
    try:
        parts = fractional.strip().split("/")
        num, den = float(parts[0]), float(parts[1])
        if den == 0:
            return 0.0
        return round((num / den) + 1, 2)
    except (ValueError, IndexError, ZeroDivisionError):
        return 0.0


def _parse_odds_value(text: str = "", *, dec_attr: str = "", frac_attr: str = "") -> float:
    """Best decimal price from a racing-odds cell.

    Prefers the machine-readable ``data-odds-dec`` attribute, then an explicit
    fractional attribute, then text. ``SP``, ``-`` and empty cells return 0.0.
    """
    for raw in (dec_attr, text):
        t = str(raw or "").strip()
        if not t or t.upper() in {"SP", "N/A", "-", "—"}:
            continue
        m = re.search(r"(?<![A-Za-z/])(\d+(?:\.\d+)?)(?![A-Za-z/])", t)
        if m:
            try:
                val = float(m.group(1))
            except ValueError:
                val = 0.0
            # A bare "1" is not a price; decimals/prices >= 1.01 are.
            if val > 1.0:
                return round(val, 3)
    for raw in (frac_attr, text):
        t = str(raw or "").strip().upper()
        if not t or t in {"SP", "N/A", "-", "—"}:
            continue
        if t in {"EVS", "EVENS"}:
            return 2.0
        m = re.search(r"(\d+)\s*/\s*(\d+)", t)
        if m:
            dec = _fractional_to_decimal(f"{m.group(1)}/{m.group(2)}")
            if dec > 1.0:
                return dec
    return 0.0


def _normalise(name: str) -> str:
    return re.sub(r"[^a-zA-Z0-9]", "", name).lower()


def _slugify_track(name: str) -> str:
    """Track name -> racing-odds course slug (best effort)."""
    n = str(name or "").lower().strip()
    n = n.replace("&", " and ")
    n = re.sub(r"[^a-z0-9]+", "-", n).strip("-")
    # Common suffixes the site does NOT use in slugs.
    n = re.sub(r"-(racecourse|racetrack)$", "", n)
    return n


# Known US/CA meetings on racing-odds (the /us-racecards index omits some,
# e.g. Woodbine, but /racecourse/<slug> still lists them). This is a hint
# list, not a gate: unknown meetings are slugified on the fly.
US_CA_SLUGS: Tuple[str, ...] = (
    "gulfstream",
    "belmont-park",
    "laurel-park",
    "fair-grounds",
    "woodbine",
    "mountaineer",
    "charles-town",
    "turfway-park",
    "turf-paradise",
    "oaklawn-park",
    "remington-park",
    "delta-downs",
    "evangeline-downs",
    "zia-park",
    "penn-national",
    "tampa-bay-downs",
    "will-rogers-downs",
    "monmouth-park",
    "santa-anita-park",
)

# Display/course-name aliases -> slug.
_SLUG_ALIASES = {
    "gulfstream park": "gulfstream",
    "belmont at the big a": "belmont-park",
    "belmont at big a": "belmont-park",
    "belmont": "belmont-park",
    "laurel": "laurel-park",
    "fair grounds": "fair-grounds",
    "mountaineer park": "mountaineer",
    "charles town races": "charles-town",
    "charles town": "charles-town",
    "turfway park": "turfway-park",
    "turf paradise": "turf-paradise",
    "oaklawn": "oaklawn-park",
    "oaklawn park": "oaklawn-park",
    "remington": "remington-park",
    "remington park": "remington-park",
    "delta downs": "delta-downs",
    "evangeline downs": "evangeline-downs",
    "zia park": "zia-park",
    "penn national": "penn-national",
    "tampa bay downs": "tampa-bay-downs",
    "will rogers downs": "will-rogers-downs",
    "monmouth": "monmouth-park",
    "monmouth park": "monmouth-park",
    "santa anita": "santa-anita-park",
    "santa anita park": "santa-anita-park",
}


def _slug_for_meeting(name: str) -> str:
    key = re.sub(r"\s+", " ", str(name or "").replace("_", " ")).strip().lower()
    if key in _SLUG_ALIASES:
        return _SLUG_ALIASES[key]
    slug = _slugify_track(key)
    return _SLUG_ALIASES.get(slug.replace("-", " "), slug)


def _parse_off_utc(date_str: str, time_str: str) -> Optional[datetime]:
    """Parse a /daily URL's date+time (UTC, as the site publishes) -> aware dt."""
    for dfmt in ("%Y-%m-%d", "%d-%B-%Y"):
        try:
            d = datetime.strptime(str(date_str).strip(), dfmt).date()
            break
        except ValueError:
            d = None
    if d is None:
        return None
    t = str(time_str or "").strip().replace(".", ":").replace("-", ":")
    m = re.match(r"^(\d{1,2}):(\d{2})$", t)
    if not m:
        return None
    try:
        return datetime(d.year, d.month, d.day, int(m.group(1)), int(m.group(2)), tzinfo=timezone.utc)
    except ValueError:
        return None


class RacingOddsAPI:
    BASE_URL = "https://www.racing-odds.com"
    _BLOCK_BACKOFF_SECS = 6 * 3600
    # Detail pages only inside the live-price window. Racing-odds shows SP the
    # day before; prices appear on race day from ~2h before the off (11 Dec
    # 2026, verified). Fetching earlier just burns requests for empty cells.
    PRICE_WINDOW_BEFORE_MIN = 150
    PRICE_WINDOW_AFTER_MIN = 10
    MAX_DETAILS_PER_PASS = 6
    REQUEST_SPACING_SECS = 2.0
    DETAIL_CACHE_SECS = 10 * 60

    def __init__(self) -> None:
        self._blocked_until = self._load_blocked_until()
        self._bridge: Dict[str, bytes] = {}
        self._bridge_hits = 0
        self._detail_cache: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
        self._meeting_cache: Dict[Tuple[str, str], Dict[str, Any]] = {}

    # ------------------------------------------------------------------
    # Persisted block state (survives the per-cycle monitor rebuild)
    # ------------------------------------------------------------------
    @staticmethod
    def _load_blocked_until() -> float:
        try:
            raw = RACING_ODDS_BLOCK_PATH.read_text(encoding="utf-8")
            until = float(json.loads(raw).get("blocked_until") or 0)
        except Exception:  # noqa: BLE001 - missing/corrupt file means "not blocked"
            return 0.0
        return until if until > _time.time() else 0.0

    @staticmethod
    def _persist_block(until: float) -> None:
        try:
            RACING_ODDS_BLOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
            tmp = RACING_ODDS_BLOCK_PATH.with_suffix(".tmp")
            tmp.write_text(
                json.dumps(
                    {
                        "blocked_until": until,
                        "blocked_at": datetime.now(timezone.utc).isoformat(),
                    }
                ),
                encoding="utf-8",
            )
            os.replace(tmp, RACING_ODDS_BLOCK_PATH)
        except Exception as e:  # noqa: BLE001 - best effort, never fatal
            logger.debug("Racing-odds block state not persisted: %s", e)
            return
        # Modal volumes are last-write-wins per container: without a commit the
        # next cycle's container never sees the file and would retry the block.
        try:
            from core_agent.core.volume_sync import commit_volume

            commit_volume()
        except Exception:  # noqa: BLE001 - host runs have no volume
            pass

    async def _load_bridge(self) -> None:
        """Pull edge-fetched HTML into memory (``path`` → ``html``)."""
        self._bridge = {}
        self._bridge_hits = 0
        try:
            from core_agent.core import cf_kv
        except Exception:  # pragma: no cover - partial installs
            return
        if not cf_kv.configured():
            return
        try:
            blob = await cf_kv.kv_get_json(RACING_ODDS_BRIDGE_KEY)
        except Exception as e:  # noqa: BLE001 - bridge is optional
            logger.debug("Racing-odds edge bridge read failed: %s", e)
            return
        pages = (blob or {}).get("pages") if isinstance(blob, dict) else None
        if not isinstance(pages, dict):
            return
        for path, html in pages.items():
            if isinstance(path, str) and isinstance(html, str) and html:
                self._bridge[path] = html.encode("utf-8", "ignore")
        if self._bridge:
            logger.info("Racing-odds: %d page(s) from edge KV bridge", len(self._bridge))

    @staticmethod
    def _is_block_page(body: bytes, status: int = 200) -> bool:
        if status in (403, 429, 503):
            return True
        if not body:
            return False
        head = body[:4000].lower()
        return (
            b"attention required! | cloudflare" in head
            or b"cf-challenge" in head
            or b"/cdn-cgi/challenge-platform" in head
            or b"access denied" in head
        )

    def _fetch(self, path: str) -> Optional[bytes]:
        url = f"{self.BASE_URL}{path}"

        # Edge bridge first — the Worker colo can read what this egress cannot.
        cached = self._bridge.get(path)
        if cached:
            self._bridge_hits += 1
            return cached

        if not _SCRAPLING_AVAILABLE:
            logger.warning("Racing-odds scrapling not installed — skipping %s", path)
            return None

        if _time.time() < self._blocked_until:
            logger.debug("Racing-odds blocked by recent 403/challenge — skipping %s", path)
            return None

        # DNS pre-check — skip Scrapling retries if domain can't resolve.
        import socket as _socket

        try:
            _socket.setdefaulttimeout(3)
            _socket.gethostbyname("www.racing-odds.com")
        except Exception:
            logger.debug("Racing-odds DNS resolution failed — skipping %s", path)
            return None

        try:
            page = Fetcher.get(url, impersonate="chrome131", timeout=15)
            status = getattr(page, "status", 0) or 0
            body = page.body if page and page.body else b""
            if self._is_block_page(body, status):
                self._blocked_until = _time.time() + self._BLOCK_BACKOFF_SECS
                self._persist_block(self._blocked_until)
                logger.warning(
                    "Racing-odds blocked (HTTP %s, %d bytes) — backing off %dh (persisted)",
                    status,
                    len(body),
                    self._BLOCK_BACKOFF_SECS // 3600,
                )
                return None
            if status != 200:
                logger.debug("Racing-odds %s -> %s", path, status)
                return None
            if len(body) < 500:
                logger.debug("Racing-odds %s suspiciously small body (%d bytes)", path, len(body))
            return body
        except Exception as e:
            logger.debug("Racing-odds fetch failed for %s: %s", path, e)
            return None

    # ------------------------------------------------------------------
    # Meeting page -- list today's race detail URLs for one course
    # ------------------------------------------------------------------
    def _parse_meeting_page(self, html: bytes, *, slug: str, target_date: str) -> List[Dict]:
        """Extract today's race detail links from ``/racecourse/<slug>``.

        ``target_date`` is ISO (YYYY-MM-DD). The page lists both today and
        tomorrow; only the requested day is returned.
        """
        if not _BS4_AVAILABLE:
            return []
        soup = BeautifulSoup(html, "html.parser")
        races: List[Dict] = []
        seen: set = set()
        want_iso = str(target_date or "").strip()
        try:
            want_display = datetime.strptime(want_iso, "%Y-%m-%d").strftime("%d-%B-%Y").lower()
        except ValueError:
            want_display = want_iso.lower()

        for a in soup.select('a[href*="/daily/"]'):
            href = a.get("href", "")
            parts = href.strip("/").split("/")
            if len(parts) != 4 or parts[0] != "daily":
                continue
            _pfx, course_slug, date_s, time_s = parts
            if course_slug != slug:
                continue
            if date_s != want_iso and date_s.lower() != want_display:
                continue
            if href in seen:
                continue
            seen.add(href)
            races.append(
                {
                    "course": course_slug.replace("-", " ").title(),
                    "course_slug": course_slug,
                    "date": date_s,
                    "time": time_s,
                    "detail_url": href,
                    "race_time_display": a.get_text(" ", strip=True),
                }
            )
        return races

    async def fetch_meeting_races(self, slug: str, target_date: str) -> List[Dict]:
        try:
            html = await asyncio.wait_for(
                asyncio.to_thread(self._fetch, f"/racecourse/{slug}"), timeout=60
            )
        except asyncio.TimeoutError:
            logger.warning("Racing-odds meeting page timed out: %s", slug)
            return []
        if not html:
            return []
        return self._parse_meeting_page(html, slug=slug, target_date=target_date)

    # ------------------------------------------------------------------
    # Daily page (kept for compatibility / non-US use)
    # ------------------------------------------------------------------
    def _parse_daily(self, html: bytes) -> List[Dict]:
        if not _BS4_AVAILABLE:
            return []
        soup = BeautifulSoup(html, "html.parser")
        races: List[Dict] = []
        seen: set = set()
        for a in soup.select('a[href*="/daily/"]'):
            href = a.get("href", "")
            parts = href.strip("/").split("/")
            if len(parts) != 4:
                continue
            if href in seen:
                continue
            seen.add(href)
            course, date, time_s = parts[1], parts[2], parts[3]
            races.append(
                {
                    "course": course.replace("-", " ").title(),
                    "course_slug": course,
                    "date": date,
                    "time": time_s,
                    "detail_url": href,
                    "race_time_display": a.get_text(" ", strip=True),
                }
            )
        return races

    async def fetch_daily_meetings(self) -> List[Dict]:
        try:
            html = await asyncio.wait_for(asyncio.to_thread(self._fetch, "/daily"), timeout=60)
        except asyncio.TimeoutError:
            logger.warning("Racing-odds daily fetch timed out after 60s")
            return []
        if not html:
            return []
        return self._parse_daily(html)

    # ------------------------------------------------------------------
    # Race detail page -- per-horse, per-bookmaker odds
    # ------------------------------------------------------------------
    def _parse_race_detail(self, html: bytes) -> List[Dict]:
        if not _BS4_AVAILABLE:
            return []
        soup = BeautifulSoup(html, "html.parser")
        horses: List[Dict] = []

        for card in soup.select(".ro-runners .ro-racecard"):
            name_el = card.select_one(".ro-racecard__name")
            if not name_el:
                continue
            raw_name = name_el.get_text(" ", strip=True)
            horse_name = re.sub(r"^\d+\.\s*", "", raw_name).strip()
            if not horse_name:
                continue

            bookmakers: Dict[str, float] = {}
            # Current markup (Dec-2026): data-bookie + data-odds-dec on each
            # cell; the "best" anchor repeats the same book, so dedupe by name.
            for cell in card.select("a[data-bookie]"):
                bm = str(cell.get("data-bookie") or "").strip()
                if not bm:
                    continue
                # Prefer the nested odds span's attributes (cleanest signal).
                dec_attr = ""
                frac_attr = ""
                odds_span = cell.select_one(".ro-odds")
                if odds_span:
                    dec_attr = str(odds_span.get("data-odds-dec") or "")
                    frac_attr = str(odds_span.get("data-odds-fr") or "")
                    text = odds_span.get_text(" ", strip=True)
                else:
                    text = cell.get_text(" ", strip=True)
                dec = _parse_odds_value(text, dec_attr=dec_attr, frac_attr=frac_attr)
                if dec > 1.0:
                    # Keep the first (best/most prominent) value per book.
                    bookmakers.setdefault(bm, dec)

            # Legacy fallback: old ".ro-racecard__odds a[href*='/go/']" with
            # fractional text only.
            if not bookmakers:
                detail = card.select_one(".ro-racecard__detail")
                odds_container = detail.select_one(".ro-racecard__odds") if detail else None
                if odds_container:
                    for odds_btn in odds_container.select('a[href*="/go/"]'):
                        href = odds_btn.get("href", "")
                        text = odds_btn.get_text(" ", strip=True)
                        dec = _parse_odds_value(text)
                        bm_id = href.split("/go/")[-1].rstrip("/") if "/go/" in href else ""
                        if dec > 1.0 and bm_id:
                            bookmakers[bm_id] = dec

            if not bookmakers:
                continue

            horses.append(
                {
                    "name": horse_name,
                    "odds_decimal": min(bookmakers.values()),
                    "bookmakers": bookmakers,
                }
            )
        return horses

    async def fetch_race_detail(self, detail_url: str) -> List[Dict]:
        try:
            html = await asyncio.wait_for(asyncio.to_thread(self._fetch, detail_url), timeout=60)
        except asyncio.TimeoutError:
            logger.info("Racing-odds race detail timed out after 60s: %s", detail_url)
            return []
        if not html:
            return []
        return self._parse_race_detail(html)

    # ------------------------------------------------------------------
    # Full scan -- windowed, bounded, per-meeting
    # ------------------------------------------------------------------
    def _detail_cache_get(self, key: Tuple[str, str, str]) -> Optional[List[Dict]]:
        row = self._detail_cache.get(key)
        if not row:
            return None
        if _time.time() - float(row.get("ts") or 0) > self.DETAIL_CACHE_SECS:
            return None
        horses = row.get("horses")
        return horses if isinstance(horses, list) else None

    def _detail_cache_put(self, key: Tuple[str, str, str], horses: List[Dict]) -> None:
        self._detail_cache[key] = {"ts": _time.time(), "horses": horses}
        # Bound the cache so a long-lived container doesn't grow it forever.
        if len(self._detail_cache) > 400:
            cutoff = _time.time() - self.DETAIL_CACHE_SECS * 2
            stale = [k for k, v in self._detail_cache.items() if float(v.get("ts") or 0) < cutoff]
            for k in stale:
                self._detail_cache.pop(k, None)
        if len(self._meeting_cache) > 120:
            cutoff = _time.time() - self.DETAIL_CACHE_SECS * 2
            stale = [k for k, v in self._meeting_cache.items() if float(v.get("ts") or 0) < cutoff]
            for k in stale:
                self._meeting_cache.pop(k, None)

    def _in_price_window(self, off_utc: Optional[datetime], now: datetime) -> bool:
        if off_utc is None:
            return False
        delta_min = (off_utc - now).total_seconds() / 60.0
        # Before the window: no prices yet (day-ahead / too early). After off:
        # the result is settling elsewhere; do not keep polling.
        return (-self.PRICE_WINDOW_AFTER_MIN) <= delta_min <= self.PRICE_WINDOW_BEFORE_MIN

    async def scan_all(
        self,
        target_date: Optional[str] = None,
        meetings: Optional[List[str]] = None,
        max_details: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Scan meeting pages for live prices.

        ``meetings`` is an optional list of track/meeting names to resolve to
        slugs. When omitted, the built-in US/CA slug set is used (covers the
        meetings Betway/TAB expose for the USA window). The global ``/daily``
        sweep is intentionally NOT used: it listed every race worldwide and
        triggered one detail request per race per cycle, which earned 403s.
        """
        want_iso = str(target_date or datetime.now(timezone.utc).date().isoformat())[:10]
        now = datetime.now(timezone.utc)
        limit = self.MAX_DETAILS_PER_PASS if max_details is None else max(0, int(max_details))

        await self._load_bridge()
        # A persisted 403 back-off only blocks the *direct* Scrapling path.
        # When the Worker edge bridge has already parked pages, they must still
        # be parsed — standing down here discarded every bridged page (17 Dec
        # 2026: 20 bridged pages ignored, board empty).
        if _time.time() < self._blocked_until and not self._bridge:
            logger.info(
                "Racing-odds standing down until %s UTC (persisted 403 backoff)",
                datetime.fromtimestamp(self._blocked_until, timezone.utc).strftime("%H:%M"),
            )
            return {"races": [], "count": 0}

        # Resolve slugs.
        slugs: List[str] = []
        seen_slugs: set = set()
        for name in meetings or []:
            slug = _slug_for_meeting(name)
            if slug and slug not in seen_slugs:
                seen_slugs.add(slug)
                slugs.append(slug)
        if not slugs:
            for slug in US_CA_SLUGS:
                if slug not in seen_slugs:
                    seen_slugs.add(slug)
                    slugs.append(slug)

        # Discover today's races per meeting (one cheap page per meeting).
        # Meeting pages are cached: the card only changes when meetings flip.
        candidates: List[Dict] = []
        for i, slug in enumerate(slugs):
            mkey = (slug, want_iso)
            mrow = self._meeting_cache.get(mkey)
            if mrow and (_time.time() - float(mrow.get("ts") or 0)) < self.DETAIL_CACHE_SECS:
                races = list(mrow.get("races") or [])
            else:
                races = await self.fetch_meeting_races(slug, want_iso)
                self._meeting_cache[mkey] = {"ts": _time.time(), "races": races}
                if i < len(slugs) - 1:
                    await asyncio.sleep(0.3)
            for race in races:
                off = _parse_off_utc(race.get("date", want_iso), race.get("time", ""))
                race["_off_utc"] = off
                candidates.append(race)

        # Only races inside the price window, nearest-off first.
        windowed = [r for r in candidates if self._in_price_window(r.get("_off_utc"), now)]
        windowed.sort(key=lambda r: r.get("_off_utc") or now)

        races_out: List[Dict] = []
        fetched = 0
        for race in windowed:
            if fetched >= limit:
                break
            slug = str(race.get("course_slug") or _slug_for_meeting(race.get("course", "")))
            time_s = str(race.get("time") or "")
            cache_key = (slug, want_iso, time_s)
            horses = self._detail_cache_get(cache_key)
            if horses is None:
                horses = await self.fetch_race_detail(race["detail_url"])
                # Cache even an empty result briefly so a genuinely unpriced
                # race doesn't get hammered every pass inside the window.
                self._detail_cache_put(cache_key, horses or [])
                fetched += 1
                if fetched < limit:
                    await asyncio.sleep(self.REQUEST_SPACING_SECS)
            if not horses:
                continue
            races_out.append(
                {
                    "course": race["course"],
                    "date": race["date"],
                    "time": time_s,
                    "horses": horses,
                }
            )

        logger.info(
            "Racing-odds: %d meeting page(s), %d race(s) in window, %d fetched "
            "(%d page(s) from edge bridge), %d with prices",
            len(slugs),
            len(windowed),
            fetched,
            self._bridge_hits,
            len(races_out),
        )
        return {"races": races_out, "count": len(races_out)}

    # ------------------------------------------------------------------
    # Snapshot format (drop-in compatible with BetwayAPI)
    # ------------------------------------------------------------------
    async def get_snapshot_format(
        self, target_date: Optional[str] = None, meetings: Optional[List[str]] = None
    ) -> Dict[str, Any]:
        scan = await self.scan_all(target_date=target_date, meetings=meetings)
        events: Dict[str, Dict] = {}
        for idx, race in enumerate(scan.get("races", [])):
            eid = f"ro_{race['course']}_{race['time']}"
            runners = []
            for h in race.get("horses", []):
                odds = float(h.get("odds_decimal") or 0)
                if odds <= 1.0:
                    continue
                runners.append(
                    {
                        "outcomeId": f"ro_{_normalise(h['name'])}",
                        "name": h["name"],
                        "outcomeName": h["name"],
                        "odds": odds,
                        "jockeyName": "TBA",
                        "trainerName": "TBA",
                        "age": "U",
                        "weight": "0",
                        "form": "",
                        "number": "0",
                        "draw": 0,
                        "timeForm": "",
                        "imageLocation": "",
                        "starRating": 0,
                        "price_source": "racing-odds",
                        "ro_bookmakers": h.get("bookmakers", {}),
                    }
                )
            if not runners:
                continue
            events[eid] = {
                "id": eid,
                "en": f"Racing-Odds: {race['course']}",
                "course": race["course"],
                "name": f"{race['course']} {race['time']}",
                "t": race["time"],
                "st": race["time"],
                "date": race["date"],
                "raceNumber": idx + 1,
                "isFinished": False,
                "runners": runners,
                "_source": "racing-odds",
            }
        return {"events": events, "count": len(events)}
