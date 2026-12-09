"""at-the-races.com Scraper -- Results, Market Movers, Predictor, and Winner Lookup
Uses Scrapling adaptive/self-healing selectors via desktop site (www).

Architecture (tiered fallback):
  1. StealthyFetcher  — headless Chromium + Cloudflare solver, persistent browser profile
  2. Fetcher           — fast HTTP-level impersonation (curl_cffi)
  3. if data: guard    — preserves last good snapshot if both fetchers fail

Integration:
    api = AtTheRacesAPI()
    results = await api.get_results(date="yesterday")
    movers = await api.get_market_movers()
    predictions = await api.get_predictor()
    # Winner lookup for bet settlement:
    winner = await api.get_winner_for_bet("Greyville", 4, "yesterday")
"""

import asyncio
import hashlib
import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple

_SCRAPLING_AVAILABLE = False
_STEALTH_AVAILABLE = False

try:
    from scrapling.fetchers import Fetcher, StealthyFetcher
    _SCRAPLING_AVAILABLE = True
    _STEALTH_AVAILABLE = True
except ImportError:
    _STEALTH_AVAILABLE = False
    try:
        from scrapling.fetchers import Fetcher
        _SCRAPLING_AVAILABLE = True
    except ImportError:
        _SCRAPLING_AVAILABLE = False

        class Fetcher:
            @staticmethod
            def get(url, **kwargs):
                return type("Page", (), {"status": 200, "body": b"", "headers": {}})()

# Selector imported independently — a fetcher-only failure (e.g. missing
# `patchright` on Modal) must never kill HTML parsing (lxml/bs4 path).
try:
    from scrapling.parser import Selector
    _SELECTOR_AVAILABLE = True
except ImportError:
    _SELECTOR_AVAILABLE = False

    class Selector:
        def __init__(self, *args, **kwargs):
            pass

        def css(self, *args, **kwargs):
            return []

# Where the headless browser keeps its profile.
#
# On Modal this MUST NOT live on the data volume (Nov-2026): Modal refuses to
# reload a volume while any file in it is open, and Chromium holds the
# profile open for the whole fetch — so a browser run blocked the data
# volume's reload and prod served a stale snapshot (with a wall of log spam:
# the failure message carries Chromium's whole command line). The profile
# still has to PERSIST between the 5-min cron cycles, because the solved
# Fastly challenge cookie lives in it — hence its own volume.
#
# Docker keeps the host bind-mount at the old path (docker-compose.yml), and
# the default below preserves that.
BROWSER_PROFILE = os.environ.get("ATR_BROWSER_PROFILE") or "/app/data/browser_profile"

logger = logging.getLogger("at-the-races")

# ─── Circuit breaker (Oct-2026) ─────────────────────────────────────────────
# ATR moved behind Fastly bot protection: httpx gets 403, curl_cffi and a real
# headless Chromium both get a challenge shell with no content. Verified from
# both the Modal workers and a plain developer machine, so it is not our egress
# IP. Every 5-min odds cycle used to burn 10-15s per dead URL and log a warning
# per attempt; the staleness monitor then alarmed every cycle. Trip after N
# consecutive failures and stay silent for the cooldown instead. The flag sits
# on the data volume so it is shared by all containers and survives cold starts,
# and any successful fetch clears it (self-heals if ATR ever opens back up).
_BREAKER_FAILURE_THRESHOLD = 6
_BREAKER_COOLDOWN_SECS = 6 * 3600
# Half-open probe: while the cooldown runs, ONE fetch is allowed every
# interval. Without it the breaker could only ever be cleared by a success
# that was never attempted — ATR opening back up went unnoticed for the
# whole 6h cooldown and the results tab stayed frozen (Nov-2026: the UK
# card stopped landing and the league's UK picks sat pending all evening).
_BREAKER_PROBE_INTERVAL_SECS = 20 * 60
_breaker_failures = 0


def _breaker_flag_path():
    try:
        from core_agent.config.paths import DATA_DIR

        return DATA_DIR / ".atr_blocked_until"
    except Exception:
        return None


def _breaker_probe_path():
    try:
        from core_agent.config.paths import DATA_DIR

        return DATA_DIR / ".atr_probe_at"
    except Exception:
        return None


def atr_circuit_open() -> bool:
    """True while the breaker is holding ATR fetches off."""
    try:
        import time as _time

        flag = _breaker_flag_path()
        if flag is None or not flag.exists():
            return False
        return float(flag.read_text().strip() or 0) > _time.time()
    except Exception:
        return False


def atr_circuit_probe_due() -> bool:
    """True when a half-open probe is due during the breaker's cooldown.

    The breaker could only ever be cleared by a successful fetch, but while
    it was open NO fetch was attempted — so ATR opening back up went unnoticed
    for the whole 6h cooldown (Nov-2026: the results tab froze and the
    league's UK picks sat pending all evening). One probe per interval keeps
    the host from being hammered and lets the breaker self-heal as soon as
    ATR lets us through.
    """
    try:
        import time as _time

        probe = _breaker_probe_path()
        if probe is None:
            return False
        try:
            last = float(probe.read_text().strip() or 0) if probe.exists() else 0.0
        except Exception:
            last = 0.0
        if (_time.time() - last) < _BREAKER_PROBE_INTERVAL_SECS:
            return False
        try:
            probe.write_text(str(_time.time()))
        except Exception:
            return False
        return True
    except Exception:
        return False


def _record_failure(path: str) -> None:
    global _breaker_failures
    _breaker_failures += 1
    if _breaker_failures < _BREAKER_FAILURE_THRESHOLD:
        return
    try:
        import time as _time

        flag = _breaker_flag_path()
        active = False
        if flag is not None:
            # A half-open probe must NOT extend the cooldown — the running
            # one already covers it.
            try:
                active = flag.exists() and float(
                    flag.read_text().strip() or 0) > _time.time()
            except Exception:
                active = False
            if not active:
                flag.write_text(str(_time.time() + _BREAKER_COOLDOWN_SECS))
        if active:
            # Already open: WARNING only on the not-open→open transition.
            # Every failed half-open probe used to emit a fresh "TRIPPED"
            # line, so five probes read as five separate incidents when the
            # breaker had simply stayed shut (Nov-2026: 5 WARNINGs, 1 trip).
            logger.info(
                "ATR circuit breaker still open after %d consecutive "
                "failures (last: %s) — cooldown holds",
                _breaker_failures,
                path,
            )
        else:
            logger.warning(
                "ATR circuit breaker TRIPPED after %d consecutive failures "
                "(last: %s) — pausing ATR fetches for %dh; host is blocking "
                "every tier",
                _breaker_failures,
                path,
                _BREAKER_COOLDOWN_SECS // 3600,
            )
    except Exception:
        pass


def _record_success() -> None:
    global _breaker_failures
    if _breaker_failures:
        logger.info("ATR fetch recovered — circuit breaker reset")
    _breaker_failures = 0
    try:
        flag = _breaker_flag_path()
        if flag is not None and flag.exists():
            flag.unlink()
    except Exception:
        pass
logging.getLogger("scrapling").setLevel(logging.ERROR)

TRACK_NAME_ALIASES = {
    "greyville": "Greyville",
    "durbanville": "Durbanville",
    "turffontein": "Turffontein",
    "vaal": "Vaal",
    "kenilworth": "Kenilworth",
    "fairview": "Fairview",
    "scottsville": "Scottsville",
}


def _parse_odds(odds_text: Optional[str]) -> Optional[float]:
    if not odds_text or odds_text in ("SP", "N/A", "-"):
        return None
    try:
        parts = odds_text.strip().split("/")
        if len(parts) == 2:
            return round((float(parts[0]) / float(parts[1])) + 1, 2)
    except (ValueError, IndexError, ZeroDivisionError):
        pass
    return None


def _text(el) -> str:
    return el.get_all_text(strip=True) if el else ""


# Fractional ("7/4"), whole ("5"), or "Evens" — the only shapes ATR puts in a
# price column. Anything else ("", ">", "—") is a layout cell, not a price.
_PRICE_RE = re.compile(r"^(?:\d{1,4}(?:/\d{1,3})?|[Ee]vs?|Even[s]?)$")
_PERCENT_RE = re.compile(r"^\d+(?:\.\d+)?%$")
# "/racecard/Ffos-Las/08-November-2026/1240" (also -predictor variants).
_RACECARD_RE = re.compile(
    r"/racecard/([^/\"'?#]+)/(\d{2}-[A-Za-z]+-\d{4})/(\d{2})(\d{2})", re.I
)


def _is_price(text: str) -> bool:
    return bool(_PRICE_RE.match((text or "").strip()))


def _clean_horse(name: str) -> str:
    """Strip ATR's "(cloth) " prefix and any trailing "(forecast odds)".

    Cells arrive as "(1) Tap Tap Shamie" / "(5) Tune In A Box (3/1)". The
    HUD cross-references movers against live runners by name, so the cloth
    number had to go or the join never matched (Nov-2026).
    """
    s = re.sub(r"^\(\d+\)\s*", "", (name or "").strip())
    s = re.sub(r"\s*\((?:\d+(?:/\d+)?|[Ee]vs?)\)\s*$", "", s)
    return s.strip()


def _split_runner_cell(text: str) -> List[str]:
    """Clean horse names from a cell that holds one — or a pair — of runners.

    Predicted-exacta tables pack both legs into the single horse cell: cloth,
    name, forecast, then again. Read as one name that surfaced in the HUD as
    "Impatient (4/1) (4) Galway Reel" (Nov-2026). Parenthesised pieces are
    cloth numbers or prices, never names, so they drop out with _clean_horse.
    """
    raw = text or ""
    # Some cells arrive as one text node, so break before each "(n) Name".
    raw = re.sub(r"(?<=.)(?=\(\d+\)\s*[A-Za-z])", "\n", raw)
    names: List[str] = []
    for chunk in re.split(r"[\r\n]+", raw):
        chunk = chunk.strip()
        if not chunk:
            continue
        cloth = re.match(r"^\(\d+\)\s*(.+)$", chunk)
        name = _clean_horse(cloth.group(1) if cloth else chunk)
        if name:
            names.append(name)
    return names


def _racecard_parts(href: str) -> Tuple[str, str, str]:
    """``/racecard/Ffos-Las/08-November-2026/1240`` → ("Ffos Las", "2026-11-08", "12:40")."""
    m = _RACECARD_RE.search(href or "")
    if not m:
        return "", "", ""
    course = m.group(1).replace("-", " ").strip()
    day = ""
    try:
        from datetime import datetime as _dt
        day = _dt.strptime(m.group(2), "%d-%B-%Y").date().isoformat()
    except Exception:
        day = ""
    return course, day, f"{m.group(3)}:{m.group(4)}"


def _caption_venue(text: str) -> str:
    """"Top 10 Steamers for Ffos Las" → "Ffos Las"; every other caption → ""."""
    m = re.search(r"\bfor\s+(.+)$", (text or "").strip(), re.I)
    return m.group(1).strip() if m else ""


def _header_labels(table) -> List[str]:
    """Lower-cased header texts of a table (thead th, else first row's th)."""
    heads = []
    try:
        heads = table.css("thead th", adaptive=True) or []
    except Exception:
        heads = []
    if not heads:
        try:
            rows = table.css("tr", adaptive=True) or []
            heads = rows[0].css("th", adaptive=True) if rows else []
        except Exception:
            heads = []
    return [re.sub(r"\s+", " ", _text(h)).strip().lower() for h in heads]


# ATR course shorthand → canonical track + region. ATR groups its pages by
# meeting but the course lives in group headers, not row cells — parsers that
# read cells alone produce "Unknown Venue" (Oct-2026: 439/574 movers). SA
# codes follow Computaform (G/N Greyville turf/poly, E/F Fairview poly/turf…);
# UK/IRL use ATR 3-letter codes. FP maps to defunct (Kimberley closed Jul-2020).
ATR_COURSE_MAP: Dict[str, Dict[str, str]] = {
    # SA — KwaZulu-Natal
    "G": {"track": "Greyville", "region": "SA"},
    "GREYVILLE": {"track": "Greyville", "region": "SA"},
    "N": {"track": "Greyville Poly", "region": "SA"},
    "S": {"track": "Scottsville", "region": "SA"},
    "SCOTTSVILLE": {"track": "Scottsville", "region": "SA"},
    "P": {"track": "Scottsville Inside", "region": "SA"},
    # SA — Gauteng
    "T": {"track": "Turffontein", "region": "SA"},
    "TURFFONTEIN": {"track": "Turffontein", "region": "SA"},
    "J": {"track": "Turffontein Inside", "region": "SA"},
    "B": {"track": "Vaal Classic", "region": "SA"},
    "V": {"track": "Vaal Turf", "region": "SA"},
    "VAAL": {"track": "Vaal", "region": "SA"},
    # SA — Western Cape
    "K": {"track": "Kenilworth", "region": "SA"},
    "KENILWORTH": {"track": "Kenilworth", "region": "SA"},
    "W": {"track": "Kenilworth Winter", "region": "SA"},
    "D": {"track": "Durbanville", "region": "SA"},
    "DURBANVILLE": {"track": "Durbanville", "region": "SA"},
    # SA — Eastern Cape
    "E": {"track": "Fairview Poly", "region": "SA"},
    "F": {"track": "Fairview Turf", "region": "SA"},
    "FAIRVIEW": {"track": "Fairview", "region": "SA"},
    # Defunct — never resolve to a live track
    "Y": {"track": "Flamingo Park (closed 2020)", "region": "defunct"},
    "FLAMINGO": {"track": "Flamingo Park (closed 2020)", "region": "defunct"},
    "KIMBERLEY": {"track": "Flamingo Park (closed 2020)", "region": "defunct"},
    # UK — ATR feed regulars
    "NCS": {"track": "Newcastle", "region": "UK"},
    "NEWCASTLE": {"track": "Newcastle", "region": "UK"},
    "SAL": {"track": "Salisbury", "region": "UK"},
    "SALISBURY": {"track": "Salisbury", "region": "UK"},
    "STH": {"track": "Southwell", "region": "UK"},
    "SOUTHWELL": {"track": "Southwell", "region": "UK"},
    "NTT": {"track": "Nottingham", "region": "UK"},
    "NOTTINGHAM": {"track": "Nottingham", "region": "UK"},
    "CLO": {"track": "Clonmel", "region": "Ireland"},
    "CLONMEL": {"track": "Clonmel", "region": "Ireland"},
    "BEL": {"track": "Bellewstown", "region": "Ireland"},
    "BELLEWSTOWN": {"track": "Bellewstown", "region": "Ireland"},
    "ASC": {"track": "Ascot", "region": "UK"},
    "CHL": {"track": "Cheltenham", "region": "UK"},
    "NMK": {"track": "Newmarket", "region": "UK"},
    # ATR 3-letter meeting codes as seen live (Oct-2026 movers feed)
    "KMP": {"track": "Kempton", "region": "UK"},
    "KEMPTON": {"track": "Kempton", "region": "UK"},
    "STR": {"track": "Stratford", "region": "UK"},
    "STRATFORD": {"track": "Stratford", "region": "UK"},
    "PFR": {"track": "Pontefract", "region": "UK"},
    "PONTEFRACT": {"track": "Pontefract", "region": "UK"},
    "WOL": {"track": "Wolverhampton", "region": "UK"},
    "WOLVERHAMPTON": {"track": "Wolverhampton", "region": "UK"},
    "YAR": {"track": "Yarmouth", "region": "UK"},
    "YARMOUTH": {"track": "Yarmouth", "region": "UK"},
    "FAI": {"track": "Fairyhouse", "region": "Ireland"},
    "FAIRYHOUSE": {"track": "Fairyhouse", "region": "Ireland"},
    "KIL": {"track": "Killarney", "region": "Ireland"},
    "KILLARNEY": {"track": "Killarney", "region": "Ireland"},
    "GAL": {"track": "Galway", "region": "Ireland"},
    "GALWAY": {"track": "Galway", "region": "Ireland"},
    "LEI": {"track": "Leicester", "region": "UK"},
    "LEICESTER": {"track": "Leicester", "region": "UK"},
    "HUN": {"track": "Huntingdon", "region": "UK"},
    "HUNTINGDON": {"track": "Huntingdon", "region": "UK"},
    "BHA": {"track": "Brighton", "region": "UK"},
    "BRIGHTON": {"track": "Brighton", "region": "UK"},
    # ATR short codes seen on the movers feed (Nov-2026). Unmapped, they fell
    # through the passthrough branch and the HUD displayed "Ain"/"Hex"/"Fon".
    "AIN": {"track": "Aintree", "region": "UK"},
    "AINTREE": {"track": "Aintree", "region": "UK"},
    "HEX": {"track": "Hexham", "region": "UK"},
    "HEXHAM": {"track": "Hexham", "region": "UK"},
    "FON": {"track": "Fontwell", "region": "UK"},
    "FONTWELL": {"track": "Fontwell", "region": "UK"},
    "DUN": {"track": "Dundalk", "region": "Ireland"},
    "DUNDALK": {"track": "Dundalk", "region": "Ireland"},
    # ATR meeting names as they appear in table captions ("Ffos Las") and in
    # /racecard/<Course>/ hrefs. Most 3-letter codes ATR prints in row cells
    # ("Naa 13:00") are derived from these by _code_prefix_index(); the ones
    # that are legacy rather than prefix abbreviations ("Ffl" for Ffos Las)
    # must be listed explicitly.
    "FFL": {"track": "Ffos Las", "region": "UK"},
    "FFOS LAS": {"track": "Ffos Las", "region": "UK"},
    "NAAS": {"track": "Naas", "region": "Ireland"},
    "SANDOWN": {"track": "Sandown", "region": "UK"},
    "DONCASTER": {"track": "Doncaster", "region": "UK"},
    "KELSO": {"track": "Kelso", "region": "UK"},
    "UTTOXETER": {"track": "Uttoxeter", "region": "UK"},
    "GOWRAN PARK": {"track": "Gowran Park", "region": "Ireland"},
    "NEWMARKET": {"track": "Newmarket", "region": "UK"},
    "NEWBURY": {"track": "Newbury", "region": "UK"},
    "AYR": {"track": "Ayr", "region": "UK"},
    "WARWICK": {"track": "Warwick", "region": "UK"},
    "WETHERBY": {"track": "Wetherby", "region": "UK"},
    "HAYDOCK": {"track": "Haydock", "region": "UK"},
    "LINGFIELD": {"track": "Lingfield", "region": "UK"},
    "CHEPSTOW": {"track": "Chepstow", "region": "UK"},
    "EXETER": {"track": "Exeter", "region": "UK"},
    "TAUNTON": {"track": "Taunton", "region": "UK"},
    "WINCANTON": {"track": "Wincanton", "region": "UK"},
    "MARKET RASEN": {"track": "Market Rasen", "region": "UK"},
    "PLUMPTON": {"track": "Plumpton", "region": "UK"},
    "CARTMEL": {"track": "Cartmel", "region": "UK"},
    "WORCESTER": {"track": "Worcester", "region": "UK"},
    "HEREFORD": {"track": "Hereford", "region": "UK"},
    "LUDLOW": {"track": "Ludlow", "region": "UK"},
    "EPSOM": {"track": "Epsom", "region": "UK"},
    "WINDSOR": {"track": "Windsor", "region": "UK"},
    "BEVERLEY": {"track": "Beverley", "region": "UK"},
    "REDCAR": {"track": "Redcar", "region": "UK"},
    "THIRSK": {"track": "Thirsk", "region": "UK"},
    "RIPON": {"track": "Ripon", "region": "UK"},
    "CHESTER": {"track": "Chester", "region": "UK"},
    "MUSSELBURGH": {"track": "Musselburgh", "region": "UK"},
    "PERTH": {"track": "Perth", "region": "UK"},
    "SLIGO": {"track": "Sligo", "region": "Ireland"},
    "BALLINROBE": {"track": "Ballinrobe", "region": "Ireland"},
    "KILBEGGAN": {"track": "Kilbeggan", "region": "Ireland"},
    "DOWNPATRICK": {"track": "Downpatrick", "region": "Ireland"},
    "DOWN ROYAL": {"track": "Down Royal", "region": "Ireland"},
    "NAVAN": {"track": "Navan", "region": "Ireland"},
    # Nov-2026 gap: the movers feed printed "Pun 13:30" and the HUD showed the
    # raw code because Punchestown was absent. Same class of miss for the other
    # regular UK/IRE meetings below; their 3-letter codes then resolve through
    # _code_prefix_index(). Ambiguous prefixes (New, Che, Car) still blank.
    "CARLISLE": {"track": "Carlisle", "region": "UK"},
    "YORK": {"track": "York", "region": "UK"},
    "BATH": {"track": "Bath", "region": "UK"},
    "GOODWOOD": {"track": "Goodwood", "region": "UK"},
    "HAMILTON": {"track": "Hamilton", "region": "UK"},
    "CATTERICK": {"track": "Catterick", "region": "UK"},
    "CHELMSFORD CITY": {"track": "Chelmsford City", "region": "UK"},
    "FAKENHAM": {"track": "Fakenham", "region": "UK"},
    "NEWTON ABBOT": {"track": "Newton Abbot", "region": "UK"},
    "SEDGEFIELD": {"track": "Sedgefield", "region": "UK"},
    "BANGOR-ON-DEE": {"track": "Bangor-on-Dee", "region": "UK"},
    "PUNCHESTOWN": {"track": "Punchestown", "region": "Ireland"},
    "CORK": {"track": "Cork", "region": "Ireland"},
    "CURRAGH": {"track": "Curragh", "region": "Ireland"},
    "LEOPARDSTOWN": {"track": "Leopardstown", "region": "Ireland"},
    "LIMERICK": {"track": "Limerick", "region": "Ireland"},
    "LISTOWEL": {"track": "Listowel", "region": "Ireland"},
    "TIPPERARY": {"track": "Tipperary", "region": "Ireland"},
    "TRAMORE": {"track": "Tramore", "region": "Ireland"},
    "WEXFORD": {"track": "Wexford", "region": "Ireland"},
}

# Built lazily from ATR_COURSE_MAP by _code_prefix_index().
_CODE_PREFIX_INDEX: Optional[Dict[str, Dict[str, str]]] = None


def _code_prefix_index() -> Dict[str, Dict[str, str]]:
    """ATR meeting code → venue, derived from the full names in the map.

    ATR abbreviates a meeting to the first three letters of its name, spaces
    removed and title-cased: "Ffos Las" → "Ffl", "Gowran Park" → "Gow", and
    the code arrives in row cells as "Ffl 12:50". An ambiguous prefix ("New"
    is Newcastle, Newmarket and Newbury) maps to a blank venue rather than
    guessing: the HUD says "Course unverified", which is honest, while a wrong
    venue is not. Defunct tracks are excluded so a closed course never
    reappears as live.
    """
    global _CODE_PREFIX_INDEX
    if _CODE_PREFIX_INDEX is not None:
        return _CODE_PREFIX_INDEX

    buckets: Dict[str, set] = {}
    regions: Dict[str, str] = {}
    for key, val in ATR_COURSE_MAP.items():
        if not isinstance(val, dict):
            continue
        track, region = val.get("track"), val.get("region", "")
        if not track or region == "defunct":
            continue
        regions.setdefault(track, region)
        compact = key.replace(" ", "")
        if len(compact) > 3:
            buckets.setdefault(compact[:3], set()).add(track)

    index: Dict[str, Dict[str, str]] = {}
    for prefix, tracks in buckets.items():
        if len(tracks) == 1:
            track = next(iter(tracks))
            index[prefix] = {"track": track, "region": regions.get(track, "")}
        else:
            index[prefix] = {"track": "", "region": ""}
    _CODE_PREFIX_INDEX = index
    return index


def normalize_course(raw: str) -> Dict[str, str]:
    """ATR header/cell text → {track, region}.

    Priority: map hit (codes + known names) → short-token passthrough (keeps
    the old display behaviour: unmapped codes like "Ntt" still show instead
    of blanking) → blank. Poison shapes (page titles, horse strings with
    cloth numbers, menu words) ALWAYS blank — a wrong venue is infinitely
    worse than a missing one (Oct-2026: "SHARK TWO ONE" as a venue).
    """
    _POISON_WORDS = ("summary", "results", "predictor", "movers", "login",
                     "join", "menu", "account", "watch", "tips", "news",
                     "replay", "calendar",
                     # ATR's predictor/movers section headings. "Recent
                     # Winners" is a results digest, not a venue, yet it was
                     # accepted as one for 26 of 49 predictions (Nov-2026).
                     "winner", "steamer", "drifter", "britain", "ireland",
                     "horses", "exacta")
    _TOKEN_RE = re.compile(r"^[A-Za-z][A-Za-z '\-]{0,23}$")
    # Meeting headers arrive as "Aintree 13:50"; the off-time is not part of
    # the venue and the digit guard below would blank the whole course. On
    # 2026-11-06 that cost 325 of 458 movers their course (the HUD then fell
    # back to "Course unverified" for every one of them).
    _OFF_TIME_RE = re.compile(r"\s+\d{1,2}[:.]\d{2}\s*$")
    raw = _OFF_TIME_RE.sub("", (raw or "").strip()).strip()
    key = (raw or "").strip().upper()
    if not key:
        return {"track": "", "region": ""}
    # Headers look like "Newcastle Results" / "Greyville" / "Ntt 13:23".
    for token in (key, key.split()[0] if key.split() else ""):
        if token in ATR_COURSE_MAP:
            return dict(ATR_COURSE_MAP[token])
    # ATR prints 3-letter meeting codes in row cells ("Ffl 12:50", "San
    # 13:10"). They are prefixes of the venue name, so resolve them against
    # the map instead of passing "Ffl" through to the HUD. An ambiguous code
    # resolves to a blank venue — never a guess.
    if len(key) == 3 and key.isalpha():
        hit = _code_prefix_index().get(key)
        if hit is not None:
            return dict(hit)
    text = (raw or "").strip()
    lowered = text.lower()
    if (not any(w in lowered for w in _POISON_WORDS)
            and not any(ch.isdigit() for ch in text)
            and _TOKEN_RE.match(text)):
        return {"track": text, "region": ""}
    return {"track": "", "region": ""}


def _segment_by_headings(html: bytes) -> List[Tuple[str, str]]:
    """Split raw HTML into (heading_text, table_html) pairs.

    Every <table> inherits the nearest preceding <h1>–<h4>/caption text.
    Titles are returned RAW — callers must pass them through
    normalize_course (validate-or-blank), never display them directly.
    """
    try:
        text = html.decode("utf-8", errors="ignore") if isinstance(html, bytes) else str(html)
    except Exception:
        return []
    heads = [(m.start(), re.sub(r"<[^>]+>", " ", m.group(1)).strip())
             for m in re.finditer(r"<h[1-4][^>]*>(.*?)</h[1-4]>", text,
                                  re.IGNORECASE | re.DOTALL)]
    tables = [(m.start(), m.group(0))
              for m in re.finditer(r"<table.*?</table>", text,
                                   re.IGNORECASE | re.DOTALL)]
    out: List[Tuple[str, str]] = []
    for tpos, thtml in tables:
        title = ""
        for hpos, htext in heads:
            if hpos < tpos:
                title = htext
            else:
                break
        out.append((re.sub(r"\s+", " ", title).strip(), thtml))
    return out


class AtTheRacesAPI:
    BASE_URL = "https://www.attheraces.com"

    # Set when the last tiered fetch failed only because our own browser
    # throttle (≤1/hour) skipped the one tier that can clear Fastly. Such a
    # miss is self-inflicted, not evidence the host is blocking us, so it must
    # not count toward the circuit breaker (Nov-2026: the throttle plus cheap
    # 403s tripped a 6h breaker every afternoon).
    _self_throttled = False

    # Per-race enrichment (the optional full-card pages) has its OWN failure
    # budget. It is best-effort: the feed is what matters, and hundreds of
    # blocked /racecard pages must never trip the FEED's breaker and blind
    # the results card for hours (Nov-2026: 15 enrichment misses tripped the
    # breaker right after a successful 113-race feed fetch).
    _ENRICHMENT_FAILURE_THRESHOLD = 6
    _enrichment_failures = 0
    # While paused, per-race pages are skipped entirely (the feed still runs).
    _enrichment_blocked_until = 0.0
    _ENRICHMENT_BLOCK_SECS = 15 * 60

    @staticmethod
    def _is_challenge_page(body: bytes) -> bool:
        """Detect bot-challenge shells with no real content.

        NOTE (2026-09-04 post-mortem): the Fastly beacon ``/_fs-ch-`` script tag
        is embedded in the <head> of EVERY ATR page — good ones included — so it
        must NEVER be used as a challenge marker (doing so rejected all good
        pages and caused the 18h Sep-03/04 staleness outage). Discriminate on
        size + absence of real content instead: genuine ATR pages are 1-2MB;
        challenge shells are ~3KB noscript stubs.
        """
        if not body:
            return True
        if len(body) < 8000:
            return True
        body_low = body.lower()
        has_content = (b"push--x-small" in body_low) or (b"<table" in body_low)
        if b"javascript is disabled" in body_low[:8000] and not has_content:
            return True
        return False

    @staticmethod
    def _page_date(html: bytes) -> Optional[str]:
        """The ISO day the results page is actually showing, or None.

        ATR embeds the selected day in a readonly datepicker input. Trusting it
        beats guessing from the request label: ``/results`` in the morning can
        still be rendered against the previous day's card, and a snapshot that
        stamps the wrong day mis-settles picks (``settlement._atr_date``).
        """
        if not html:
            return None
        for field in (b"race-nav-datepicker", b"sidebar-racecards-datepicker"):
            m = re.search(
                rb'id="' + field + rb'"[^>]*value="(\d{4}-\d{2}-\d{2})"',
                html,
            )
            if m:
                try:
                    return m.group(1).decode()
                except Exception:
                    continue
        return None

    @staticmethod
    def _label_iso(day: Any) -> Optional[str]:
        """Best-effort ISO day for a relative request label ("today"/"yesterday")."""
        from datetime import date as _date, timedelta as _timedelta

        s = str(day or "").strip().lower()
        if re.match(r"^\d{4}-\d{2}-\d{2}$", s):
            return s
        today = _date.today()
        if s in ("today", ""):
            return today.isoformat()
        if s in ("yesterday", "yday"):
            return (today - _timedelta(days=1)).isoformat()
        return None

    # Minimum gap between headless-Chromium escalations. The browser solve is
    # expensive (~60s cold) and looks bot-like at 5-min cron cadence — it likely
    # got our egress IP rate-limited on 2026-09-03 (18h of challenge shells
    # right after Tier 1 was enabled). Throttle file lives on the data volume
    # so it is shared across cold containers.
    _STEALTH_MIN_GAP_SECS = 3600

    # Fastly's proof-of-work needs wall-clock time to run before the body is
    # captured. Without it StealthyFetcher snapshots the ~3KB noscript stub
    # (Nov-2026: /results came back 3.1KB "solved" in 1.4s on every URL).
    # 15s returns the real 800KB page; network_idle usually gets there in ~5s.
    _STEALTH_WAIT_MS = 15000

    # Per-process cache for the parsed results page. A populated page is good
    # for five minutes; an empty one only for one, so a genuine retry is not
    # blocked but a settlement loop cannot hammer the host.
    _RESULTS_CACHE_TTL = 300
    _RESULTS_CACHE_TTL_EMPTY = 60

    def _stealth_allowed(self) -> bool:
        try:
            import time as _time
            from core_agent.config.paths import DATA_DIR
            flag = DATA_DIR / ".atr_stealth_last"

            # The monitor opens a burst once per refresh cycle: several stale
            # pages ride the one allowance instead of fighting over it. Without
            # this the first stale feed (results) consumed the hour and movers
            # and the predictor starved indefinitely.
            if getattr(self, "_burst_left", 0) > 0:
                self._burst_left -= 1
                if not getattr(self, "_burst_flag_written", False):
                    self._burst_flag_written = True
                    flag.write_text(str(_time.time()))
                return True

            if flag.exists():
                last = float(flag.read_text().strip() or 0)
                if _time.time() - last < self._STEALTH_MIN_GAP_SECS:
                    return False
            flag.write_text(str(_time.time()))
            return True
        except Exception:
            return True

    def open_stealth_burst(self, pages: int) -> None:
        """Fund up to ``pages`` browser fetches from a single hourly allowance.

        Called by the monitor with the number of stale ATR feeds in this cycle.
        Counts as one allowance (the flag is stamped once), so sibling cycles
        still throttle normally.
        """
        self._burst_left = max(0, int(pages))
        self._burst_flag_written = False

    # Per-race /racecard pages are Fastly-challenged like /results, but there
    # can be hundreds of them — never on the feed's hourly allowance and never
    # more than a handful per run. A separate, slower gate keeps us polite.
    _ENRICH_STEALTH_MIN_GAP_SECS = 4 * 3600
    _ENRICH_STEALTH_MAX_PER_RUN = 3

    def _enrich_stealth_allowed(self) -> bool:
        """A tiny, separate browser allowance for racecard enrichment only."""
        try:
            import time as _time
            from core_agent.config.paths import DATA_DIR

            flag = DATA_DIR / ".atr_enrich_stealth_last"
            if flag.exists():
                last = float(flag.read_text().strip() or 0)
                if _time.time() - last < self._ENRICH_STEALTH_MIN_GAP_SECS:
                    return False
            flag.write_text(str(_time.time()))
            return True
        except Exception:
            return False  # fail closed — no budget means no browser hammering


    def _fetch(self, path: str, allow_stealth: bool = True, *, feed_breaker: bool = True) -> Optional[bytes]:
        """Fetch with the circuit breaker wrapped around the tiered fallback.

        ``allow_stealth=False`` keeps enrichment off the throttled headless
        tier. ``feed_breaker=False`` allows a bounded stealth fetch (enrichment)
        without letting its misses trip the feed circuit breaker.
        """
        if atr_circuit_open():
            # Half-open: during the cooldown ONE feed fetch per interval is
            # still attempted, so ATR is picked up the moment it opens
            # instead of after the full 6h. Non-feed (enrichment) stays fully
            # blocked — it must never slip through on a probe.
            if allow_stealth and feed_breaker and atr_circuit_probe_due():
                logger.info("ATR circuit breaker half-open — probing %s", path)
            else:
                logger.debug("ATR circuit breaker open — skipping %s", path)
                return None
        body = self._fetch_tiered(path, allow_stealth=allow_stealth)
        if feed_breaker and allow_stealth:
            if body:
                _record_success()
            elif getattr(self, "_self_throttled", False):
                logger.debug(
                    "ATR %s missed while the browser tier was throttled — "
                    "not counting toward the circuit breaker", path,
                )
            else:
                _record_failure(path)
        elif not feed_breaker:
            # Per-race enrichment has its own failure budget: misses must never
            # trip the FEED's breaker (Nov-2026: 15 racecard misses tripped it
            # minutes after a successful feed fetch and blinded /results).
            import time as _time

            if body:
                self._enrichment_failures = 0
            else:
                self._enrichment_failures = getattr(self, "_enrichment_failures", 0) + 1
                if self._enrichment_failures >= self._ENRICHMENT_FAILURE_THRESHOLD:
                    self._enrichment_blocked_until = (
                        _time.time() + self._ENRICHMENT_BLOCK_SECS
                    )
                    self._enrichment_failures = 0
                    logger.info(
                        "ATR enrichment paused for %d min — %d consecutive "
                        "/racecard misses (feed pages unaffected)",
                        self._ENRICHMENT_BLOCK_SECS // 60,
                        self._ENRICHMENT_FAILURE_THRESHOLD,
                    )
        return body

    def _fetch_tiered(self, path: str, allow_stealth: bool = True, *, stealth_gate: str = "feed") -> Optional[bytes]:
        """Fetch page with cheap-first tiered fallback: httpx → Fetcher → StealthyFetcher.

        Order matters: the 5-min cron hammers these URLs, so the lightweight
        HTTP tiers run first and the headless browser is a throttled last
        resort (max 1/hour, shared flag on the data volume). Each tier must
        return HTTP 200 with a non-challenge body, otherwise the next tier is
        tried. A 200 challenge shell (e.g. Fastly 3KB page) is NOT accepted.

        ``stealth_gate='feed'`` uses the shared hourly feed allowance.
        ``stealth_gate='caller'`` skips the feed gate (caller enforces its own
        smaller budget, e.g. enrichment).
        """
        url = f"{self.BASE_URL}{path}"
        self._self_throttled = False

        # DNS pre-check — skip entirely if domain can't resolve (avoids noisy retries)
        import socket as _socket
        try:
            _socket.setdefaulttimeout(3)
            _socket.gethostbyname("www.attheraces.com")
        except Exception:
            logger.debug("ATR DNS resolution failed — skipping %s", path)
            return None

        # Tier 1: httpx — cheapest, no Chromium, no curl impersonation
        try:
            import httpx

            headers = {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.9",
            }
            with httpx.Client(timeout=30, follow_redirects=True) as client:
                resp = client.get(url, headers=headers)
                if resp.status_code == 200 and resp.content and len(resp.content) > 1000:
                    if self._is_challenge_page(resp.content):
                        logger.debug("httpx returned challenge shell for %s — trying next tier", path)
                    else:
                        return resp.content
        except Exception as e:
            logger.debug("httpx fetch failed for %s: %s", path, e)

        # Tier 2: Basic Fetcher — fast HTTP impersonation (curl_cffi)
        if _SCRAPLING_AVAILABLE:
            try:
                page = Fetcher.get(url, impersonate="chrome131", timeout=30)
                if page and page.status == 200 and not self._is_challenge_page(page.body):
                    return page.body
                if page and page.status == 200:
                    logger.debug("Basic fetch returned challenge shell for %s — trying next tier", path)
            except Exception as e:
                logger.debug("Basic fetch failed for %s: %s", path, e)

        # Tier 3: StealthyFetcher — real headless Chromium, throttled last resort.
        # solve_cloudflare=False: ATR uses Fastly (not Cloudflare) — the CF solver
        # just errors with "No Cloudflare challenge found". With plain JS enabled
        # the Fastly proof-of-work runs, sets its cookie in the persistent
        # profile, and the second load (same cookies) returns the real page.
        # Bulk enrichment (per-race full pages) passes allow_stealth=False so
        # it never eats the hourly allowance.
        if _STEALTH_AVAILABLE and allow_stealth:
            gate_ok = True
            if stealth_gate == "feed":
                gate_ok = self._stealth_allowed()
            if not gate_ok:
                # Only this tier can pass Fastly. Skipping it is our throttle,
                # not the host's block: record it so the breaker stays shut.
                self._self_throttled = True
                logger.debug("Stealth fetch throttled for %s (browser used <1h ago)", path)
            else:
                import time as _time
                for _attempt in range(2):
                    # Attempt 1 waits for network idle (usually ~5s). Attempt 2
                    # gives the Fastly proof-of-work a fixed 15s of wall clock —
                    # the reload-with-cookies path that actually clears it.
                    _extra = {"network_idle": True} if _attempt == 0 else {"wait": self._STEALTH_WAIT_MS}
                    try:
                        page = StealthyFetcher.fetch(
                            url,
                            headless=True,
                            solve_cloudflare=False,
                            user_data_dir=BROWSER_PROFILE,
                            timeout=90000,
                            disable_resources=False,
                            retries=1,
                            retry_delay=3,
                            **_extra,
                        )
                        if page and page.status == 200 and not self._is_challenge_page(page.body):
                            return page.body
                        if page and page.status == 200:
                            logger.debug(
                                "Stealth fetch attempt %d returned challenge shell for %s — retrying with a longer wait",
                                _attempt + 1, path,
                            )
                    except TypeError:
                        # Older Scrapling without network_idle/wait kwargs.
                        try:
                            page = StealthyFetcher.fetch(
                                url,
                                headless=True,
                                solve_cloudflare=False,
                                user_data_dir=BROWSER_PROFILE,
                                timeout=90000,
                                disable_resources=False,
                                retries=1,
                                retry_delay=3,
                            )
                            if page and page.status == 200 and not self._is_challenge_page(page.body):
                                return page.body
                        except Exception as e:
                            logger.debug("Stealth fetch fallback failed for %s: %s", path, e)
                    except Exception as e:
                        logger.debug("Stealth fetch attempt %d failed for %s: %s", _attempt + 1, path, e)
                    _time.sleep(4)

        # Breaker owns the operator-facing noise: it logs the trip once and then
        # goes quiet for the cooldown, so per-attempt warnings stay at debug.
        logger.debug("ATR all fetch tiers failed for %s — keeping last-good snapshot", url)
        return None

    def _parse_one_runner(self, runner_el) -> Optional[Dict]:
        """Parse a single runner row from the results page.

        HTML structure:
            <a class="h7 a--plain tooltip" href="/form/horse/...">
                <span class="text-color--neutral">
                    1st
                    <span class="silk silk--inline"><img ...></span>
                    (10)
                </span>
                <span>HorseName</span>
                <span class="text-color--neutral">15/8</span>
                <span>F</span>
            </a>
        """
        link = runner_el.css("a.h7.a--plain.tooltip, a[class*=tooltip]", adaptive=True)
        if not link:
            return None
        link = link[0]

        # Use direct children only to avoid picking up nested spans (e.g. silk inside neutral)
        name = None
        odds_text = None
        position = None
        form = ""

        seen_neutral = 0
        for child in link.children:
            if child.tag != "span":
                continue
            cls = child.attrib.get("class", "") or ""
            txt = _text(child)

            if "silk" in cls or "icon" in cls:
                continue

            if "neutral" in cls:
                seen_neutral += 1
                if seen_neutral == 1:
                    pos_match = re.search(r"(1st|2nd|3rd|\d+th)", txt)
                    if pos_match:
                        position = pos_match.group(1)
                elif seen_neutral >= 2:
                    odds_match = re.search(r"\d+/\d+", txt)
                    if odds_match:
                        odds_text = odds_match.group(0)
                    elif "Evens" in txt or "Evens" in txt:
                        odds_text = "1/1"
                continue

            if not name and txt and len(txt) > 1:
                name = txt
            elif name and txt and len(txt) <= 3:
                form = txt

        if not odds_text:
            m = re.search(r"(\d+/\d+)", _text(link))
            if m:
                odds_text = m.group(1)
            elif "Evens" in _text(link) or "Evens" in _text(link):
                odds_text = "1/1"

        if not name:
            for part in _text(link).split():
                if len(part) > 2 and not re.match(r"^[\d./()]+$", part):
                    name = part
                    break

        if not name:
            return None

        return {
            "name": name,
            "position": position or "",
            "odds": odds_text or "",
            "odds_decimal": _parse_odds(odds_text),
            "form": form,
        }

    # ── Full-result pages (/racecard/<course>/<date>/<hhmm>) ────────────────
    # The /results list truncates every race after the top 1–3 (verified live
    # Nov-2026: 172 articles, 96 with three runners, 66 with two). Settlement
    # scores 1st–4th, so a 4th-place pick was settled as a loss and punters
    # lost earned points. The per-race page carries the whole card (every
    # finisher, faller, non-runner, distance beaten, SP, saddle number).

    _FULL_CACHE_FILE = "atr_full_results_cache.json"
    _FULL_OK_TTL_SECS = 26 * 3600   # a complete card is immutable; revalidate daily
    _FULL_RETRY_TTL_SECS = 20 * 60  # failed/incomplete: retry soon (late posts)
    _FULL_CACHE_KEEP_DAYS = 7       # prune entries older than this
    _ENRICH_DEADLINE_SECS = 75      # never let enrichment eat the cron budget
    _ENRICH_WORKERS = 10
    _FULL_DEPTH = 7                 # user: show at least first 7, full if possible

    @staticmethod
    def _full_cache_path() -> str:
        try:
            from core_agent.config.paths import DATA_DIR

            return str(DATA_DIR / AtTheRacesAPI._FULL_CACHE_FILE)
        except Exception:
            import tempfile

            return str(Path(tempfile.gettempdir()) / AtTheRacesAPI._FULL_CACHE_FILE)

    def _full_cache_load(self) -> Dict[str, Dict[str, Any]]:
        try:
            path = self._full_cache_path()
            if Path(path).exists():
                data = json.loads(Path(path).read_text())
                if isinstance(data, dict):
                    return data
        except Exception:
            pass
        return {}

    def _full_cache_store(self, cache: Dict[str, Dict[str, Any]]) -> None:
        try:
            now = time.time()
            cache = {
                k: v for k, v in cache.items()
                if not isinstance(v, dict) or now - float(v.get("fetched_at") or 0)
                < self._FULL_CACHE_KEEP_DAYS * 86400
            }
            path = self._full_cache_path()
            tmp = path + ".tmp"
            with open(tmp, "w") as f:
                json.dump(cache, f, default=str)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        except Exception as exc:
            logger.debug("ATR full-result cache store skipped: %s", exc)

    @staticmethod
    def _summary_sig(runners: List[Dict]) -> str:
        """Identity of what /results currently claims for a race.

        Any change here (winner posted, 2nd/3rd added) invalidates the cached
        full card, so late results and corrections self-heal on the next pass.
        """
        placed = [(r.get("name") or "", r.get("position") or "") for r in runners or []]
        return hashlib.sha1(repr(placed).encode()).hexdigest()[:12]

    def _full_cache_valid(
        self, entry: Optional[Dict[str, Any]], sig: str, now_ts: float
    ) -> bool:
        if not isinstance(entry, dict) or entry.get("sig") != sig:
            return False
        try:
            age = now_ts - float(entry.get("fetched_at"))
        except (TypeError, ValueError):
            return False
        if age < 0:
            return True
        ttl = self._FULL_OK_TTL_SECS if entry.get("ok") else self._FULL_RETRY_TTL_SECS
        return age < ttl

    @staticmethod
    def _parse_full_race(html: bytes) -> List[Dict[str, Any]]:
        """Parse a /racecard full-result page into the whole finishing order.

        Each ``.card-entry`` carries: position (``.card-cell--no-draw``:
        1..N, "F", or empty for a non-runner), distance beaten
        (``.card-cell--form``: "7", "2½", "nk"…), horse
        (``.card-cell--horse``: "6. Lady Jetfire (IRE)"), SP
        (``.card-cell--odds``: "5/6 Fav"), age/weight (first
        ``.card-cell--stats``) and official rating (second).
        """
        if not html:
            return []
        sel = Selector(html, auto_save=True, adaptive=True)
        out: List[Dict[str, Any]] = []
        for entry in sel.css(".card-entry", adaptive=True) or []:
            horse_cell = entry.css(".card-cell--horse", adaptive=True)
            if not horse_cell:
                continue
            raw = " ".join(_text(horse_cell[0]).split())
            if not raw:
                continue
            # "6. Lady Jetfire (IRE)" -> saddle number + clean name.
            number = 0
            m = re.match(r"^(\d+)\.\s*(.*)$", raw)
            if m:
                try:
                    number = int(m.group(1))
                except ValueError:
                    number = 0
                raw = m.group(2)
            name = re.sub(r"\s*\([A-Za-z]{2,4}\)\s*$", "", raw).strip()
            if not name:
                continue

            pos_cell = entry.css(".card-cell--no-draw", adaptive=True)
            pos_raw = " ".join(_text(pos_cell[0]).split()) if pos_cell else ""
            dist_cell = entry.css(".card-cell--form", adaptive=True)
            distance = " ".join(_text(dist_cell[0]).split()) if dist_cell else ""
            odds_cell = entry.css(".card-cell--odds", adaptive=True)
            odds_text = " ".join(_text(odds_cell[0]).split()) if odds_cell else ""

            body = " ".join(_text(entry).split())
            non_runner = pos_raw == "" and (
                "Non Runner" in body or "NonRunner" in body
            )
            position = ""
            if pos_raw == "F":
                position = "F"
            elif pos_raw.isdigit():
                n = int(pos_raw)
                position = {1: "1st", 2: "2nd", 3: "3rd"}.get(n, f"{n}th")
                if n >= 4:
                    position = f"{n}th"

            # SP: fractional ("5/6 Fav") or decimal ("2.50").
            odds_dec: Optional[float] = None
            fm = re.search(r"(\d+)\s*/\s*(\d+)", odds_text)
            if fm:
                try:
                    odds_dec = round(int(fm.group(1)) / int(fm.group(2)) + 1, 2)
                except (ValueError, ZeroDivisionError):
                    odds_dec = None
            if odds_dec is None:
                dm = re.search(r"^(\d+\.\d+)", odds_text)
                if dm:
                    try:
                        odds_dec = float(dm.group(1))
                    except ValueError:
                        odds_dec = None

            stats = entry.css(".card-cell--stats", adaptive=True) or []
            age = None
            if stats:
                first = " ".join(_text(stats[0]).split())
                am = re.match(r"^(\d+)\b", first)
                if am:
                    age = int(am.group(1))

            out.append({
                "name": name,
                "number": number,
                "position": position,
                "odds": odds_text,
                "odds_decimal": odds_dec,
                "distance_beaten": distance,
                "age": age,
                "non_runner": bool(non_runner),
            })
        # Only a card that actually ran counts. A racecard for an upcoming
        # race lists entries with no positions — never store those.
        if not any(r.get("position") == "1st" for r in out):
            return []
        return out

    def get_full_result(self, full_url: str, *, allow_stealth: bool = False) -> List[Dict[str, Any]]:
        """Fetch one /racecard page and return its whole finishing order.

        Cheap tiers first; optional bounded stealth (caller-gated) as a last
        resort because Fastly blocks plain HTTP on /racecard pages. Stealth
        enrichment never touches the feed circuit breaker. Returns [] on any
        miss — callers keep the /results summary.
        """
        if not full_url:
            return []
        import time as _time

        if _time.time() < getattr(self, "_enrichment_blocked_until", 0):
            return []  # paused after repeated misses; feed pages unaffected
        try:
            if allow_stealth:
                # Cheap tiers first, then browser (caller already budgeted it).
                html = self._fetch_tiered(full_url, allow_stealth=True, stealth_gate="caller")
            else:
                html = self._fetch(full_url, allow_stealth=False, feed_breaker=False)
            if not html or len(html) < 10_000:
                return []
            return self._parse_full_race(html)
        except Exception as exc:
            logger.debug("ATR full result miss for %s: %s", full_url, exc)
            return []

    def _enrich_full_results(
        self, races: List[Dict[str, Any]], cache: Optional[Dict[str, Any]] = None,
         deadline: float = _ENRICH_DEADLINE_SECS,
    ) -> int:
        """Replace truncated summaries with full cards where ATR has them.

        Cache-aware: a race whose /results signature is unchanged since its
        full card was fetched (and still within TTL) is served from disk
        without another page fetch, so refreshing the day costs one fetch per
        race, not one per cycle.
        """
        import time as _time
        from concurrent.futures import ThreadPoolExecutor

        now_ts = _time.time()
        cache = self._full_cache_load() if cache is None else cache

        def _placed(r: Dict[str, Any]) -> int:
            return sum(
                1 for x in (r.get("runners") or [])
                if str(x.get("position") or "").strip()
            )

        wanted = [
            r for r in races
            if r.get("full_url") and _placed(r) < self._FULL_DEPTH
        ]
        if not wanted:
            return 0

        def _resolve(r: Dict[str, Any]) -> Optional[List[Dict]]:
            sig = self._summary_sig(r.get("runners") or [])
            entry = cache.get(r["full_url"])
            if self._full_cache_valid(entry, sig, now_ts):
                cached = (entry or {}).get("runners")
                return list(cached) if isinstance(cached, list) and cached else None
            return None  # needs a fetch

        enriched = 0
        pending: List[Dict[str, Any]] = []
        for r in wanted:
            cached_runners = _resolve(r)
            if cached_runners:
                r["runners"] = cached_runners
                r["full"] = True
                enriched += 1
            else:
                pending.append(r)

        if pending:
            end = now_ts + deadline

            def _fetch_one(r: Dict[str, Any]) -> tuple:
                if _time.time() > end:
                    return r, []
                return r, self.get_full_result(r["full_url"], allow_stealth=False)

            missed: List[Dict[str, Any]] = []
            with ThreadPoolExecutor(max_workers=self._ENRICH_WORKERS) as pool:
                for r, full in pool.map(_fetch_one, pending):
                    sig = self._summary_sig(r.get("runners") or [])
                    ok = bool(full)
                    if ok:
                        cache[r["full_url"]] = {
                            "runners": full,
                            "sig": sig,
                            "ok": True,
                            "fetched_at": _time.time(),
                        }
                        if len(full) >= len(r.get("runners") or []):
                            r["runners"] = full
                        elif _placed({"runners": full}) > _placed(r):
                            r["runners"] = full
                        r["full"] = True
                        enriched += 1
                    else:
                        missed.append(r)

            # /racecard pages are Fastly-challenged like /results; cheap tiers
            # often miss. Use a TINY, separate browser budget (not the feed's
            # hourly allowance) so a few races get full placings without
            # hammering the host. Never on the feed circuit breaker.
            if missed and _time.time() < end:
                stealth_n = 0
                budget_open = self._enrich_stealth_allowed()
                for r in missed:
                    if _time.time() > end:
                        break
                    full: List[Dict] = []
                    if budget_open and stealth_n < self._ENRICH_STEALTH_MAX_PER_RUN:
                        stealth_n += 1
                        full = self.get_full_result(r["full_url"], allow_stealth=True)
                    sig = self._summary_sig(r.get("runners") or [])
                    ok = bool(full)
                    cache[r["full_url"]] = {
                        "runners": full if ok else [],
                        "sig": sig,
                        "ok": ok,
                        "fetched_at": _time.time(),
                    }
                    if ok:
                        if len(full) >= len(r.get("runners") or []):
                            r["runners"] = full
                        elif _placed({"runners": full}) > _placed(r):
                            r["runners"] = full
                        r["full"] = True
                        enriched += 1
                if stealth_n:
                    logger.info(
                        "ATR enrichment: used %d bounded stealth racecard fetch(es)",
                        stealth_n,
                    )
            self._full_cache_store(cache)
        logger.debug(
            "ATR full-result enrichment: %d/%d races enriched (%d cache hits)",
            enriched, len(wanted), enriched - len(pending),
        )
        return enriched

    async def get_results(self, date: str = "yesterday") -> List[Dict]:
        """Scrape race results via Scrapling with self-healing selectors + retry.

        Timeout is 150s (not 60s): on a cold Modal container Tier 1 StealthyFetcher
        launches Chromium + solves the Fastly challenge (~40-60s) before Tier 2/3
        get a turn. Worst case 2×150s (yesterday+today) still fits the 600s cron.
        """
        results_path = "/results" if str(date or "").lower() in ("today", "") else f"/results/{date}"
        # Did we actually SEE a page? [] means either "no races have run yet"
        # or "the host blocked us", and callers must be able to tell those
        # apart: a blocked poll must never be recorded as a completed check of
        # the day (Nov-2026: a day frozen at 12:20 looked like a finished day).
        self._last_results_page_ok = False
        for attempt in range(3):
            try:
                html = await asyncio.wait_for(asyncio.to_thread(self._fetch, results_path), timeout=150)
            except asyncio.TimeoutError:
                logger.warning("ATR results fetch timed out after 150s: %s", date)
                return []

            if html and len(html) < 10_000:
                logger.debug("ATR response too small (%d bytes) — possible bot block, retrying %d/3", len(html), attempt + 1)
                await asyncio.sleep(5 * (attempt + 1))
                continue
            break

        if not html:
            return []

        page_day = self._page_date(html) or self._label_iso(date)
        self._last_results_page_ok = True
        sel = Selector(html, auto_save=True, adaptive=True)

        meeting_divs = sel.css(".push--x-small")
        if not meeting_divs:
            logger.warning("No meeting containers (.push--x-small) found on ATR page (%d bytes)", len(html))
            self._last_results_page_ok = False
            return []

        # Walk every article and attribute it to the NEAREST `.push--x-small`
        # ancestor, which is the meeting the race actually belongs to.
        #
        # The results page nests `.push--x-small` inside itself, so a
        # container's `.css("article…")` also returns articles owned by LATER
        # meetings. Reading containers directly both duplicated every race
        # (Nov-2026: 612 races for ~26 meetings, Doncaster alone 416) and
        # mis-attributed foreign races to the outer header (Doncaster claimed
        # five evening cards at 21:14/22:55/23:25).
        #
        # Do NOT rely on a combined `h2, article` selector for ordering:
        # scrapling groups multi-selector matches (all headings, then all
        # articles) when the Selector is adaptive, which attributed every race
        # to the last meeting (13 races, all "Las Piedras (Uruguay)").
        by_race: Dict[Tuple[str, str], Dict[str, Any]] = {}
        courses_seen = set()
        articles_seen = 0
        unplaced = 0

        for article in sel.css("article.panel-content--medium", adaptive=True) or []:
            course = ""
            for ancestor in article.iterancestors():
                if "push--x-small" in (ancestor.attrib.get("class") or "").split():
                    header = ancestor.css("a.panel-header h2", adaptive=True)
                    if header:
                        course = _text(header[0]).replace("Results", "").strip()
                    break
            if not course:
                continue
            courses_seen.add(course.lower())

            header_h3 = article.css("header h3", adaptive=True)
            if not header_h3:
                continue
            articles_seen += 1

            h3_text = _text(header_h3[0])
            time_match = re.match(r"\d+\s+(\d{2}:\d{2})", h3_text)
            race_time = time_match.group(1) if time_match else ""
            num_match = re.match(r"\s*(\d+)", h3_text)
            race_no = num_match.group(1) if num_match else race_time

            runner_list = article.css(".list.list--divided.list--padded", adaptive=True)
            runners = []
            if runner_list:
                for row in runner_list[0].children:
                    if row.tag == "div" and row.css("a.h7", adaptive=True):
                        runner = self._parse_one_runner(row)
                        if runner:
                            runners.append(runner)

            if not runners:
                continue
            # Only store races that actually ran. Before the off the same
            # page lists the card with zero placings (Nov-2026: 135 cards,
            # 0 positions at 05:18 UTC); writing those would fill the
            # snapshot with unrun races and hide the real evening results.
            if not any(str(r.get("position") or "").strip() for r in runners):
                unplaced += 1
                continue

            key = (course.lower(), str(race_no))
            prev = by_race.get(key)
            if prev is None or len(runners) > len(prev["runners"]):
                # Every article links to its full-result page
                # (/racecard/<course>/<date>/<hhmm>) — that page carries the
                # whole finishing order while /results truncates at 1st–3rd.
                full_url = ""
                try:
                    link = article.css("header h3 a.post-text__t", adaptive=True)
                    if not link:
                        link = article.css(
                            'header h3 a[href*="/racecard/"]', adaptive=True
                        )
                    if link:
                        full_url = str(link[0].attrib.get("href") or "").strip()
                        if full_url and not full_url.startswith("/"):
                            full_url = "/" + full_url.lstrip("/")
                except Exception:
                    full_url = ""
                by_race[key] = {
                    "course": course,
                    "date": page_day or date,
                    "time": race_time,
                    "title": h3_text,
                    "runners": runners,
                    "full_url": full_url,
                }

        races = list(by_race.values())
        # Enrich truncated summaries with the full finishing order. Never
        # raises: a failed enrichment keeps the summary (degrades to the old
        # 1st–3rd behaviour for that race only).
        try:
            enriched = await asyncio.wait_for(
                asyncio.to_thread(self._enrich_full_results, races),
                timeout=self._ENRICH_DEADLINE_SECS + 30,
            )
        except Exception as exc:
            logger.debug("ATR full-result enrichment skipped: %s", exc)
            enriched = 0
        logger.info(
            "ATR results: %d races from %d meetings (%d articles, %d unplaced, "
            "%d bytes, day=%s, %d enriched)",
            len(races),
            len(courses_seen),
            articles_seen,
            unplaced,
            len(html),
            page_day or date,
            enriched,
        )
        return races

    async def get_results_for_track(self, track_name: str, date: str = "yesterday") -> List[Dict]:
        """Get results filtered to a specific track.

        Handles name matching: 'greyville' matches 'Greyville (RSA)' on ATR.
        Returns race list with runners, each runner having 'position' and 'name'.

        Cached per-process for a few minutes: callers settle bet-by-bet, and an
        uncached implementation re-fetched the whole results page once per open
        pick (Nov-2026: 32 page fetches inside two seconds, each burning the
        shared hourly browser allowance).
        """
        import time as _time

        cache = getattr(self, "_results_cache", None)
        if cache is None:
            cache = self._results_cache = {}
        hit = cache.get(date)
        ttl = self._RESULTS_CACHE_TTL if (hit and hit[1]) else self._RESULTS_CACHE_TTL_EMPTY
        if hit and (_time.time() - hit[0]) < ttl:
            all_results = hit[1]
        else:
            all_results = await self.get_results(date=date)
            cache[date] = (_time.time(), all_results)
        if not all_results:
            return []

        canonical = TRACK_NAME_ALIASES.get(track_name.lower(), track_name.title())
        filtered = []
        for race in all_results:
            course = race.get("course", "")
            if canonical.lower() in course.lower():
                filtered.append(race)

        if not filtered and all_results:
            looser = [r for r in all_results if track_name.lower() in r.get("course", "").lower()]
            filtered = looser

        return filtered

    async def get_winner_for_bet(
        self, track_name: str, race_number: int, date: str = "yesterday"
    ) -> Optional[Dict]:
        """Get the winner for a bet at a specific track and race number.

        Returns dict with 'horse', 'position', 'odds' or None if not found.
        Example:
            winner = await api.get_winner_for_bet("Greyville", 4, "yesterday")
            # {"horse": "Sommerstern", "position": "1st", "odds": "15/8"}
        """
        track_results = await self.get_results_for_track(track_name, date=date)
        if not track_results:
            return None

        for race in track_results:
            race_num_match = re.search(r"(\d+)\s+\d{2}:\d{2}", race.get("title", ""))
            if race_num_match:
                num = int(race_num_match.group(1))
                if num != race_number:
                    continue
            else:
                continue

            for runner in race.get("runners", []):
                if runner.get("position") == "1st":
                    return {
                        "horse": runner["name"],
                        "position": "1st",
                        "odds": runner.get("odds", ""),
                        "odds_decimal": runner.get("odds_decimal"),
                        "race_time": race.get("time", ""),
                        "course": race.get("course", ""),
                    }

        return None

    async def get_placing_for_bet(
        self, track_name: str, race_number: int, horse: str, date: str = "yesterday"
    ) -> Optional[str]:
        """Get our horse's official finishing position (ATR results).

        Returns "1st"/"2nd"/"3rd"/"4th"... or None when the track/race/
        horse can't be matched. Fuzzy name match mirrors the winner path —
        ATR names carry suffixes like " (IRE)".
        """
        track_results = await self.get_results_for_track(track_name, date=date)
        if not track_results:
            return None
        want = re.sub(r"[^a-z]", "", horse.lower())
        for race in track_results:
            race_num_match = re.search(r"(\d+)\s+\d{2}:\d{2}", race.get("title", ""))
            if not race_num_match or int(race_num_match.group(1)) != race_number:
                continue
            for runner in race.get("runners", []):
                name = str(runner.get("name", ""))
                norm = re.sub(r"[^a-z]", "", name.lower())
                if want and (want in norm or norm in want):
                    return runner.get("position") or None
        return None

    @staticmethod
    def _caption(table) -> Tuple[str, str]:
        """(caption text, first anchor href) for a table."""
        try:
            caps = table.css("caption", adaptive=True) or []
        except Exception:
            caps = []
        if not caps:
            return "", ""
        cap = caps[0]
        text = re.sub(r"\s+", " ", _text(cap)).strip()
        href = ""
        try:
            links = cap.css("a", adaptive=True) or []
            if links:
                href = links[0].attrib.get("href", "") or ""
        except Exception:
            href = ""
        return text, href

    @staticmethod
    def _mover_columns(table) -> Dict[str, Optional[int]]:
        """Header label → cell index, or {} when this is not a movers table.

        ATR ships two layouts on the same page:
            summary  Horse Name | Race | First Price | ▸ | Last Price | Mov | Index
            per-race Horse Name | First Price | ▸ | Last Price | Mov | Index | Swing
        Reading fixed indexes made every per-race row emit current_odds ">"
        with no course (Nov-2026: 196 of 266 movers). Locate by label instead.
        """
        labels = _header_labels(table)
        if not labels:
            return {}

        def find(needle: str) -> Optional[int]:
            for i, label in enumerate(labels):
                if needle in label:
                    return i
            return None

        horse, last = find("horse"), find("last price")
        if horse is None or last is None:
            return {}
        return {
            "horse": horse,
            "first": find("first price"),
            "last": last,
            "mov": find("mov"),
            "race": find("race"),
        }

    @staticmethod
    def _cell(cells, idx: Optional[int]) -> str:
        if idx is None or idx >= len(cells):
            return ""
        return _text(cells[idx])

    async def get_market_movers(self) -> List[Dict]:
        """Scrape /market-movers into one normalised row per mover.

        Columns are located by header label (ATR alternates two layouts), the
        venue comes from the table caption's /racecard/ href, the caption's
        "for <Course>" suffix, or the "Race" cell's 3-letter code — in that
        order. Rows without a real price are dropped: they are layout cells
        from unrelated tables, and storing them produced 196 of 266 movers
        with current_odds ">" and an empty course (Nov-2026), which the HUD
        rendered as "Course unverified — confirm on ATR".
        """
        try:
            html = await asyncio.wait_for(asyncio.to_thread(self._fetch, "/market-movers"), timeout=150)
        except asyncio.TimeoutError:
            logger.warning("ATR market movers fetch timed out after 150s")
            return []
        if not html:
            return []

        sel = Selector(html, auto_save=True, adaptive=True)
        movers: List[Dict] = []
        seen: set = set()
        dropped = 0
        dupes = 0
        tables_used = 0
        courses: set = set()

        for _title, table in self._iter_meeting_tables(sel, html=html):
            cols = self._mover_columns(table)
            if not cols:
                continue
            tables_used += 1

            cap_text, cap_href = self._caption(table)
            href_course, _href_day, href_time = _racecard_parts(cap_href)
            head = normalize_course(href_course or _caption_venue(cap_text))

            try:
                rows = table.css("tbody tr", adaptive=True) or table.css("tr", adaptive=True)
            except Exception:
                rows = []
            for row in rows:
                try:
                    if row.css("th", adaptive=True):
                        continue  # header row
                    cells = row.css("td", adaptive=True)
                except Exception:
                    continue
                if len(cells) <= (cols["last"] or 0):
                    continue

                current_odds = self._cell(cells, cols["last"])
                if not _is_price(current_odds):
                    dropped += 1
                    continue
                horse = _clean_horse(self._cell(cells, cols["horse"]))
                if not horse:
                    continue

                first_show = self._cell(cells, cols["first"])
                movement = self._cell(cells, cols["mov"])
                race_str = self._cell(cells, cols["race"])

                course, region, time = head["track"], head["region"], href_time
                if race_str:
                    parts = race_str.split()
                    if len(parts) >= 2:
                        if not course:
                            venue = normalize_course(parts[0])
                            course, region = venue["track"], venue["region"]
                        time = time or parts[1]

                key = (horse.lower(), course.lower(), time)
                if key in seen:
                    dupes += 1
                    continue
                seen.add(key)
                if course:
                    courses.add(course)
                movers.append({
                    "horse": horse,
                    "course": course,
                    "region": region,
                    "time": time,
                    "current_odds": current_odds,
                    "first_show": first_show if _is_price(first_show) else "",
                    "movement": movement if _PERCENT_RE.match(movement.strip()) else "",
                })

        logger.info(
            "ATR movers: %d rows from %d tables (%d duplicates, %d rows without a price dropped), courses=%s",
            len(movers),
            tables_used,
            dupes,
            dropped,
            sorted(courses)[:8] or ["<none>"],
        )
        return movers

    def _iter_meeting_tables(self, sel, html: bytes | None = None) -> List[Tuple[str, Any]]:
        """Yield (meeting_title, table) in document order.

        Meeting titles come ONLY from `a.panel-header h2` (the proven
        results-page pattern) or a `caption` inside the table itself.
        Page-level h2/h3 are deliberately ignored (Oct-2026: they caught
        "MARKET MOVERS SUMMARY…" and poisoned every row's course).
        When raw html is supplied, title-less tables inherit the nearest
        preceding heading via _segment_by_headings (titles still pass
        through normalize_course downstream — never displayed raw).
        Falls back to bare tables with an empty title so legacy layouts
        keep working. Logs distinct titles seen (DOM diagnostic).
        """
        out: List[Tuple[str, Any]] = []
        seen: set = set()

        def _sig(table) -> str:
            # Adaptive selectors return fresh objects per query, so id()
            # dedupe fails and grouped tables double-count. Signature on
            # row count + first rows' text instead.
            try:
                rows = table.css("tr", adaptive=True) or []
                head = "|".join(_text(r)[:60] for r in rows[:3])
                return f"{len(rows)}:{head}"
            except Exception:
                return f"id:{id(table)}"

        try:
            meetings = sel.css(".push--x-small") or []
        except Exception:
            meetings = []
        if not meetings:
            # Movers/predictor pages group differently — try generic
            # meeting sections before falling back to bare tables.
            for container_sel in ("section.meeting", "div.meeting",
                                  "section.panel", "div.panel",
                                  "main section", "main div"):
                try:
                    meetings = sel.css(container_sel) or []
                except Exception:
                    meetings = []
                if meetings:
                    break
        for meeting in meetings:
            try:
                headers = (meeting.css("a.panel-header h2", adaptive=True)
                           or meeting.css("table caption", adaptive=True)
                           or [])
            except Exception:
                headers = []
            title = _text(headers[0]).replace("Results", "").strip() if headers else ""
            try:
                tables = meeting.css("table", adaptive=True) or []
            except Exception:
                tables = []
            for table in tables:
                sig = _sig(table)
                if sig in seen:
                    continue
                seen.add(sig)
                out.append((title, table))
        try:
            bare = sel.css("table", adaptive=True) or []
        except Exception:
            bare = []
        for table in bare:
            sig = _sig(table)
            if sig not in seen:
                seen.add(sig)
                out.append(("", table))
        # Regex backfill: when the DOM walk found no titles at all, pair
        # tables positionally with nearest-preceding headings from raw html.
        # DOM titles always win when present; segment titles only fill blanks.
        if html and not any(t for t, _ in out):
            try:
                seg = _segment_by_headings(html)
            except Exception:
                seg = []
            if seg and len(seg) == len(out):
                out = [(st, tbl) for (st, _), (_, tbl) in zip(seg, out)]
        try:
            titles = sorted({t for t, _ in out if t})
            logger.info("ATR meeting titles seen: %s",
                        titles if titles else ["<none — bare tables only>"])
        except Exception:
            pass
        return out

    @staticmethod
    def _is_predictor_table(table) -> bool:
        """True for ATR's predictor tables (shares the header with the digest).

        Both the shortlists and "Recent Winners" use
        ``Race Details (Runners) | (Cloth) Horse Name (Forecast) | Predictor / Result``,
        so shape alone does not separate today's card from yesterday's digest.
        """
        labels = _header_labels(table)
        return (any("horse name" in l for l in labels)
                and any("predictor" in l for l in labels))

    async def get_predictor(self) -> List[Dict]:
        """Scrape /predictor into one row per runner, with venue, day and time.

        Everything needed lives in the first cell: ``1 12:40 Sandown (6)`` plus
        a ``/racecard/Sandown/08-November-2026/1240`` href. The old parser read
        the nearest ``<h3>`` instead, so 26 of 49 predictions were filed under
        "Recent Winners", one had no course at all, and none had a time
        (Nov-2026). Rows are also filtered to the page's own day, which drops
        the Yesterday digest that shares the table shape.
        """
        try:
            html = await asyncio.wait_for(asyncio.to_thread(self._fetch, "/predictor"), timeout=150)
        except asyncio.TimeoutError:
            logger.warning("ATR predictor fetch timed out after 150s")
            return []
        if not html:
            if getattr(self, "_self_throttled", False):
                logger.debug("ATR predictor: browser tier throttled — no fetch attempted")
            else:
                logger.warning("ATR predictor: fetch returned no HTML (host blocked or empty)")
            return []

        page_day = self._page_date(html)
        sel = Selector(html, auto_save=True, adaptive=True)
        predictions: List[Dict] = []
        seen: set = set()
        off_day = 0
        tables_used = 0

        for _title, table in self._iter_meeting_tables(sel, html=html):
            if not self._is_predictor_table(table):
                continue
            tables_used += 1
            try:
                rows = table.css("tbody tr", adaptive=True) or table.css("tr", adaptive=True)
            except Exception:
                rows = []
            for row in rows:
                try:
                    if row.css("th", adaptive=True):
                        continue  # header row
                    cells = row.css("td", adaptive=True)
                except Exception:
                    continue
                if len(cells) < 2:
                    continue

                href = ""
                try:
                    links = cells[0].css("a[href*='/racecard/']", adaptive=True) or []
                    if links:
                        href = links[0].attrib.get("href", "") or ""
                except Exception:
                    href = ""
                course_raw, day, time = _racecard_parts(href)
                if not course_raw:
                    continue  # section heading row, not a prediction
                if page_day and day and day != page_day:
                    off_day += 1
                    continue

                venue = normalize_course(course_raw)
                horse_raw = _text(cells[1])
                names = _split_runner_cell(horse_raw)
                if not names:
                    continue
                # An exacta legs-in-one-cell row stays ONE row: the pair is the
                # prediction, so splitting it into two picks would invent picks
                # ATR never made.
                horse = " / ".join(names)

                key = (horse.lower(), venue["track"].lower(), day, time)
                if key in seen:
                    continue
                seen.add(key)
                predictions.append({
                    "horse": horse,
                    "raw": horse_raw,
                    "type": "exacta" if len(names) > 1 else "single",
                    "prediction": _text(cells[2]) if len(cells) > 2 else "",
                    "course": venue["track"],
                    "region": venue["region"],
                    "time": time,
                    "date": day,
                })

        if not predictions:
            logger.warning(
                "ATR predictor: page fetched (%d bytes) but 0 predictions parsed",
                len(html or ""),
            )
        else:
            logger.info(
                "ATR predictor: %d rows from %d tables (%d rows outside %s skipped), courses=%s",
                len(predictions),
                tables_used,
                off_day,
                page_day or "the page day",
                sorted({p["course"] for p in predictions if p["course"]})[:8],
            )
        return predictions
