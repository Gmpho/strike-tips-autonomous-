"""Real football data sources for Strike Tips (no mock data).

Primary: Betway ZA public feeds (fixtures + odds) via CF edge proxy.
Fallback 1: Betway Global content API (fixtures + odds).
Fallback 2: ESPN public site API (fixtures, standings, scoreboard results —
no odds) so blocked cloud egress never blanks the HUD.
ESPN is also the standings/results enrichment source.

Design notes:
- UCL is seasonal (Jan window in this dataset) so we always fetch per-league
  schedules, never rely on a generic "upcoming" feed.
- Betway EMOP requires exact bracketed market names and repeated eventIds params.
- All network calls use a browser User-Agent; no API keys/cookies.
- Short in-memory TTL cache prevents hammering upstreams (and 403s).
"""

from __future__ import annotations

import asyncio
import base64
import logging
import math
import os
import re
import time
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from typing import Any, Dict, List, Optional, Tuple

import httpx

from core_agent.skills.football.models import (
    Fixture,
    FootballLeague,
    FootballMarket,
    MarketOdds,
    TeamStrength,
)
from core_agent.skills.football.poisson import (
    derived_markets,
    evaluate_fixture,
    expected_goals,
    remaining_time_score_matrix,
    score_matrix,
)

logger = logging.getLogger("football-sources")

UA = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
}

ZA_BASE = "https://feeds-za2.betwayafrica.com/br/_apis/sport"
ESPN_BASE = "https://site.api.espn.com/apis"
CF_PROXY_BASE = os.getenv("CF_MCP_BASE_URL", "https://striketips-mcp.gmphorg379.workers.dev").rstrip("/")

# League config: ZA region/league IDs (verified) + ESPN slug.
# Betway Global (betway.com) identifiers - fallback when ZA feeds blocked.
GLOBAL_LEAGUE_CONFIG: Dict[FootballLeague, Dict[str, str]] = {
    FootballLeague.PSL: {"sub": "south-africa", "group": "betway-premiership"},
    FootballLeague.EPL: {"sub": "england", "group": "premier-league"},
    FootballLeague.LA_LIGA: {"sub": "spain", "group": "la-liga"},
    FootballLeague.SERIE_A: {"sub": "italy", "group": "serie-a"},
    FootballLeague.BUNDESLIGA: {"sub": "germany", "group": "bundesliga"},
    FootballLeague.UCL: {"sub": "uefa-club-competitions", "group": "champions-league"},
}

GLOBAL_API = "https://betway.com/gb/api/sports/content"

LEAGUE_CONFIG: Dict[FootballLeague, Dict[str, str]] = {
    FootballLeague.PSL: {
        "za_region": "south-africa",
        "za_league": "premiership",
        "espn": "rsa.1",
        "label": "Premiership",
        "short": "PSL",
        "country": "South Africa",
    },
    FootballLeague.EPL: {
        "za_region": "england",
        "za_league": "premier-league",
        "espn": "eng.1",
        "label": "Premier League",
        "short": "EPL",
        "country": "England",
    },
    FootballLeague.LA_LIGA: {
        "za_region": "spain",
        "za_league": "laliga",
        "espn": "esp.1",
        "label": "La Liga",
        "short": "La Liga",
        "country": "Spain",
    },
    FootballLeague.SERIE_A: {
        "za_region": "italy",
        "za_league": "serie-a",
        "espn": "ita.1",
        "label": "Serie A",
        "short": "Serie A",
        "country": "Italy",
    },
    FootballLeague.BUNDESLIGA: {
        "za_region": "germany",
        "za_league": "bundesliga",
        "espn": "ger.1",
        "label": "Bundesliga",
        "short": "Bundesliga",
        "country": "Germany",
    },
    FootballLeague.UCL: {
        "za_region": "international-clubs",
        "za_league": "uefa-champions-league",
        "espn": "uefa.champions",
        "label": "UEFA Champions League",
        "short": "UCL",
        "country": "Europe",
    },
}

# Default leagues surfaced by the HUD.
DEFAULT_LEAGUES: List[FootballLeague] = [
    FootballLeague.PSL,
    FootballLeague.EPL,
    FootballLeague.UCL,
    FootballLeague.LA_LIGA,
    FootballLeague.SERIE_A,
    FootballLeague.BUNDESLIGA,
]

# Betway market names for EMOP price fetch (verified minimal set).
# Keep this small/stable: oversized or template marketNames can cause Betway
# to reject the request (seen as empty odds on Modal egress). The full market
# catalog is fetched separately via fetch_event_full_markets() without this
# filter.
EMOP_MARKET_NAMES = [
    "[Win/Draw/Win]",
    "[Both Teams To Score]",
    "[Double Chance]",
    "Total Goals",  # returns Over/Under lines including 2.5
]

_CACHE: Dict[str, Tuple[float, Any]] = {}
_CACHE_TTL_SECONDS = 90.0
_STANDINGS_TTL_SECONDS = 300.0


def _cache_get(key: str, ttl: float = _CACHE_TTL_SECONDS) -> Optional[Any]:
    item = _CACHE.get(key)
    if not item:
        return None
    ts, value = item
    if time.time() - ts > ttl:
        _CACHE.pop(key, None)
        return None
    return value


def _cache_set(key: str, value: Any) -> None:
    _CACHE[key] = (time.time(), value)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _epoch_to_iso(epoch: Any) -> str:
    try:
        return datetime.fromtimestamp(int(epoch), tz=timezone.utc).isoformat()
    except Exception:
        return _now_iso()


def _safe_float(v: Any, default: float = 0.0) -> float:
    try:
        if v is None or v == "":
            return default
        return float(v)
    except Exception:
        return default


def _safe_int(v: Any, default: int = 0) -> int:
    try:
        if v is None or v == "":
            return default
        return int(float(v))
    except Exception:
        return default


def _norm_name(name: str) -> str:
    return " ".join((name or "").lower().replace(".", " ").replace("-", " ").split())


# Team-name normalisation for matching Global fixtures (short/alias names)
# against ESPN fixtures (long official names) inside one league.
_TEAM_STOP_TOKENS = {
    "fc", "afc", "cf", "sc", "sv", "sk", "fk", "bk", "kv", "club",
    "football", "calcio", "ac", "as", "cd", "ud", "rcd", "ca", "de",
    "the", "1",
}
_TEAM_TOKEN_ALIASES = {
    "utd": "united",
    "man": "manchester",
    "nottm": "nottingham",
    "wolves": "wolverhampton wanderers",
    "koln": "cologne",
}
_TEAM_NAME_ALIASES = {
    "athletic bilbao": "athletic club",
    "inter milan": "internazionale",
    "sporting lisbon": "sporting cp",
}


def _team_match_norm(name: str) -> str:
    ascii_name = (
        unicodedata.normalize("NFKD", name or "")
        .encode("ascii", "ignore")
        .decode()
        .lower()
        .replace("&", " and ")
    )
    ascii_name = re.sub(r"[^a-z0-9]+", " ", ascii_name)
    tokens = [
        _TEAM_TOKEN_ALIASES.get(tok, tok)
        for tok in ascii_name.split()
        if tok not in _TEAM_STOP_TOKENS
    ]
    normalized = " ".join(tokens)
    return _TEAM_NAME_ALIASES.get(normalized, normalized)


def _team_similarity(a: str, b: str) -> float:
    na = _team_match_norm(a)
    nb = _team_match_norm(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    if f" {na} " in f" {nb} " or f" {nb} " in f" {na} ":
        return 0.92
    return SequenceMatcher(None, na, nb).ratio()


def _fixture_pair_similarity(
    a: Dict[str, Any], b: Dict[str, Any]
) -> float:
    """Score whether two rows from different sources are the same fixture."""
    try:
        a_ko = datetime.fromisoformat(str(a.get("kickoff") or "").replace("Z", "+00:00"))
        b_ko = datetime.fromisoformat(str(b.get("kickoff") or "").replace("Z", "+00:00"))
        if abs((a_ko - b_ko).total_seconds()) > 6 * 3600:
            return 0.0
    except Exception:
        return 0.0
    home_sim = _team_similarity(
        str((a.get("home") or {}).get("name") or ""),
        str((b.get("home") or {}).get("name") or ""),
    )
    away_sim = _team_similarity(
        str((a.get("away") or {}).get("name") or ""),
        str((b.get("away") or {}).get("name") or ""),
    )
    if home_sim < 0.86 or away_sim < 0.86:
        return 0.0
    return (home_sim + away_sim) / 2.0


def _merge_global_and_espn_snapshots(
    global_snap: Dict[str, Any], espn_snap: Dict[str, Any]
) -> Dict[str, Any]:
    """Union Global odds coverage with the fuller ESPN fixture schedule.

    Betway Global's per-league getGroup feed only carries the next featured
    matchdays (e.g. 24 EPL fixtures vs 40 from ESPN), so returning it alone
    shrinks the HUD count. Keep every ESPN fixture and overlay Global's real
    prices/edges on the fixtures that both sources carry; keep any Global-only
    fixture as well.
    """
    global_fixtures = list(global_snap.get("fixtures") or [])
    espn_fixtures = list(espn_snap.get("fixtures") or [])
    if not global_fixtures:
        return espn_snap
    if not espn_fixtures:
        out = dict(global_snap)
        out["source"] = "betway_global+espn_standings"
        return out

    scored: List[Tuple[float, int, int]] = []
    for ei, espn_fx in enumerate(espn_fixtures):
        for gi, global_fx in enumerate(global_fixtures):
            score = _fixture_pair_similarity(espn_fx, global_fx)
            if score > 0:
                scored.append((score, ei, gi))
    scored.sort(key=lambda row: row[0], reverse=True)
    espn_to_global: Dict[int, int] = {}
    used_global: set[int] = set()
    for _, ei, gi in scored:
        if ei in espn_to_global or gi in used_global:
            continue
        espn_to_global[ei] = gi
        used_global.add(gi)

    merged: List[Dict[str, Any]] = []
    for ei, espn_fx in enumerate(espn_fixtures):
        gi = espn_to_global.get(ei)
        if gi is None:
            merged.append(dict(espn_fx))
            continue
        global_fx = global_fixtures[gi]
        row = dict(espn_fx)
        # ESPN gives the broader fixture schedule/standings enrichment;
        # Global contributes the real market prices and derived edges.
        row["markets"] = global_fx.get("markets", row.get("markets"))
        row["edges"] = global_fx.get("edges", [])
        row["bestEdge"] = global_fx.get("bestEdge")
        row["bookmaker"] = global_fx.get("bookmaker", row.get("bookmaker"))
        row["source"] = "betway_global+espn"
        merged.append(row)
    for gi, global_fx in enumerate(global_fixtures):
        if gi not in used_global:
            row = dict(global_fx)
            row["source"] = "betway_global"
            merged.append(row)

    def sort_key(f: Dict[str, Any]) -> Tuple[int, str]:
        st = f.get("status")
        ko = str(f.get("kickoff") or "")
        if st == "live":
            return (0, ko)
        if st == "scheduled":
            return (1, ko)
        return (2, "~" + ko)

    merged.sort(key=sort_key)
    out = dict(espn_snap)
    out["fixtures"] = merged
    out["count"] = len(merged)
    out["source"] = "betway_global+espn_fixtures"
    return out


def _team_code(name: str) -> str:
    parts = [p for p in "".join(ch if ch.isalnum() or ch.isspace() else " " for ch in (name or "")).split() if p]
    if not parts:
        return "TBD"
    if len(parts) == 1:
        return parts[0][:3].upper()
    return ("".join(p[0] for p in parts[:3])).upper()[:3]


def _fixture_status(event: Dict[str, Any]) -> str:
    gs = event.get("gameStateTimeScore") or {}
    comments = str(gs.get("comments") or "").lower()
    state = str(gs.get("state") or "").lower()
    if event.get("isFinished") or comments == "ended" or "match ended" in state:
        return "finished"
    if event.get("isLive") or state in {"1st half", "2nd half", "halftime", "half time", "extra time"}:
        # Guard against Betway's isLive+isFinished quirks.
        if event.get("isFinished") or comments == "ended":
            return "finished"
        return "live"
    if comments in {"postponed", "cancelled", "canceled"}:
        return "postponed"
    return "scheduled"


def _score_pair(event: Dict[str, Any]) -> Tuple[Optional[int], Optional[int]]:
    gs = event.get("gameStateTimeScore") or {}
    score = gs.get("score")
    if isinstance(score, list) and len(score) >= 2:
        return _safe_int(score[0], 0), _safe_int(score[1], 0)
    return None, None


def _minute_from_state(event: Dict[str, Any]) -> int:
    gs = event.get("gameStateTimeScore") or {}
    state = str(gs.get("state") or "").lower()
    # Prefer an explicit minute value when the feed provides one.
    t = gs.get("time")
    period = str(gs.get("timePeriod") or "").lower()
    if isinstance(t, (int, float)) and not isinstance(t, bool):
        tf = float(t)
        if period in {"minutes", "minute", "min", "mins"}:
            if 0 <= tf <= 130:
                return int(tf)
        elif period in {"seconds", "second", "secs", "sec"}:
            # Betway ZA labels its match clock "seconds" even though the
            # value counts match minutes (e.g. time=51 at ESPN 51'). Accept
            # it for the second half/extra time where elapsed wall-clock
            # since kickoff is inflated by the 15-minute halftime break.
            m = int(tf)
            if m == tf:
                if "2nd half" in state and 45 <= m <= 130:
                    return m
                if "extra" in state and 90 <= m <= 130:
                    return m
    # Fallback: estimate from kickoff (avoids hardcoded fake 35/75).
    now = int(time.time())
    kickoff_ms = event.get("StartTimeMilliseconds") or event.get("expectedStartEpoch")
    kickoff_s = None
    if isinstance(kickoff_ms, (int, float)):
        ms = float(kickoff_ms)
        if ms > 10_000_000_000:
            kickoff_s = int(ms / 1000)
        elif ms > 10_000_000:
            kickoff_s = int(ms)
    if kickoff_s:
        elapsed = max(0, int((now - kickoff_s) / 60))
        if "extra" in state:
            return min(max(elapsed, 91), 130)
        if "2nd half" in state:
            # Standard 15-minute interval removes wall-clock halftime drift.
            return min(max(elapsed - 15, 46), 120)
        if "half" in state and "1st" not in state:
            return 45
        if "1st half" in state:
            return min(max(elapsed, 1), 60)
        return min(elapsed, 130)
    # Last resort: unknown minute (better than a fake value).
    return 0


def _global_envelope() -> Dict[str, Any]:
    return {
        "BrandID": 3, "LanguageID": 1, "TerritoryID": 227, "TerritoryCode": "GB",
        "ClientTypeID": 2, "JurisdictionID": 1, "ClientIntegratorID": 1,
    }

async def _post_json(client: httpx.AsyncClient, url: str, payload: Dict[str, Any]) -> Any:
    headers = {
        **UA,
        "Content-Type": "application/json",
        "Origin": "https://betway.com",
        "Referer": "https://betway.com/",
    }
    r = await client.post(url, json=payload, headers=headers)
    r.raise_for_status()
    try:
        return r.json()
    except Exception as exc:
        raise RuntimeError(
            f"non-JSON response from {url} (status={r.status_code}, "
            f"content-type={r.headers.get('content-type')!r}, body={r.text[:160]!r})"
        ) from exc

async def fetch_global_group_events(client: httpx.AsyncClient, league: FootballLeague) -> List[Dict[str, Any]]:
    cfg = GLOBAL_LEAGUE_CONFIG.get(league)
    if not cfg:
        return []
    payload = {**_global_envelope(), "CategoryCName": "soccer", "SubCategoryCName": cfg["sub"], "GroupCName": cfg["group"]}
    data = await _post_json(client, f"{GLOBAL_API}/getGroup", payload)
    summaries = list(data.get("EventSummaries") or [])
    # Outright/futures markets (e.g. "Bundesliga Top 4 Finish") have no
    # HomeTeamName/AwayTeamName and are not fixtures. Never let them reach
    # the HUD as placeholder "Home vs Away" cards.
    return [s for s in summaries if isinstance(s, dict) and not s.get("IsOutright")]

async def fetch_global_event_details(client: httpx.AsyncClient, event_ids: List[int]) -> List[Dict[str, Any]]:
    if not event_ids:
        return []
    out = []
    # Batch by 25 ids
    for i in range(0, len(event_ids), 25):
        batch = event_ids[i:i+25]
        payload = {
            **_global_envelope(),
            "EventMarketSets": [{
                "EventIds": batch,
                "IncludeAllMarkets": True,
                "MarketCNames": [
                    "win-draw-win",
                    "total-goals",
                    "both-teams-to-score",
                    "double-chance",
                    "draw-no-bet",
                    "clean-sheet",
                    "1x2-and-both-teams-to-score",
                    "both-teams-to-score-and-match-result",
                    "win-draw-win-and-both-teams-to-score",
                    "result-and-total-goals",
                ],
            }],
            "ScoreboardRequest": {"IncidentRequest": {}, "ScoreboardType": 3},
        }
        try:
            data = await _post_json(client, f"{GLOBAL_API}/getEventsWithMultipleMarkets", payload)
        except Exception as exc:
            logger.warning("Global markets batch failed: %r", exc)
            continue
        events = list(data.get("Events") or [])
        markets = list(data.get("Markets") or [])
        outcomes = list(data.get("Outcomes") or [])
        scoreboards = list(data.get("Scoreboards") or [])
        # index
        markets_by_event: Dict[int, List[Dict[str, Any]]] = {}
        for m in markets:
            if isinstance(m, dict):
                markets_by_event.setdefault(int(m.get("EventId") or 0), []).append(m)
        outcomes_by_market: Dict[int, List[Dict[str, Any]]] = {}
        for o in outcomes:
            if isinstance(o, dict):
                outcomes_by_market.setdefault(int(o.get("MarketId") or 0), []).append(o)
        sb_by_event = {int(s.get("EventId") or 0): s for s in scoreboards if isinstance(s, dict)}
        for ev in events:
            if not isinstance(ev, dict):
                continue
            eid = int(ev.get("EventId") or ev.get("Id") or 0)
            ev_markets = markets_by_event.get(eid, [])
            norm_markets = []
            for m in ev_markets:
                mid = int(m.get("Id") or m.get("MarketId") or 0)
                norm_markets.append({**m, "Outcomes": outcomes_by_market.get(mid, [])})
            out.append({"event": ev, "markets": norm_markets, "scoreboard": sb_by_event.get(eid)})
    return out

def _global_status(ev: Dict[str, Any], sb: Optional[Dict[str, Any]]) -> str:
    state = ((sb or {}).get("State") or {}).get("Comment") or ((sb or {}).get("State") or {}).get("PeriodComment") or ""
    state_l = str(state).lower()
    if "full time" in state_l or "finished" in state_l or "match ended" in state_l:
        return "finished"
    if "half" in state_l or "live" in state_l or "in play" in state_l:
        return "live"
    # fallback by kickoff
    return "scheduled"

def _global_score(sb: Optional[Dict[str, Any]]) -> Tuple[Optional[int], Optional[int]]:
    if not sb:
        return None, None
    stats = sb.get("Statistics") or []
    goals = None
    for s in stats:
        if isinstance(s, dict) and s.get("Name") == "Goals":
            goals = s.get("Values") or s.get("Value")
            break
    if isinstance(goals, list) and len(goals) >= 2:
        return _safe_int(goals[0], 0), _safe_int(goals[1], 0)
    # try Score
    score = sb.get("Score")
    if isinstance(score, list) and len(score) >= 2:
        return _safe_int(score[0], 0), _safe_int(score[1], 0)
    return None, None

def _match_side_token(label: str, home_n: str, away_n: str) -> Optional[str]:
    """Identify whether an outcome label refers to 'home', 'draw', or 'away'."""
    t = _norm_name(label)
    if not t:
        return None
    if t in {"1", "home"}:
        return "home"
    if t in {"x", "draw"}:
        return "draw"
    if t in {"2", "away"}:
        return "away"
    if home_n and (t == home_n or home_n in t or t in home_n):
        return "home"
    if away_n and (t == away_n or away_n in t or t in away_n):
        return "away"
    return None


def _parse_global_prices(
    markets: List[Dict[str, Any]],
    home_name: str = "",
    away_name: str = "",
) -> Dict[str, float]:
    prices: Dict[str, float] = {}
    home_n = _norm_name(home_name)
    away_n = _norm_name(away_name)

    for m in markets:
        cname = str(m.get("MarketCName") or "").lower()
        title = str(m.get("Title") or m.get("MarketName") or "").lower()
        handicap = m.get("Handicap")
        outcomes = m.get("Outcomes") or []
        flat = []
        for o in outcomes:
            if isinstance(o, list):
                flat.extend(o)
            else:
                flat.append(o)
        outcomes = [o for o in flat if isinstance(o, dict)]

        is_half = "1st half" in title or "2nd half" in title or "first half" in title or "second half" in title
        is_booking = "booking" in title or "card" in title
        is_corner = "corner" in title

        is_wdw = cname == "win-draw-win" or title == "win/draw/win" or title.startswith("win/draw/win -")
        is_dc = cname == "double-chance" or title == "double chance" or title.startswith("double chance ")
        is_dnb = cname == "draw-no-bet" or title == "draw no bet"
        is_btts = cname == "both-teams-to-score" or title == "both teams to score" or title.startswith("both teams to score (")
        is_total = (
            (cname == "total-goals" or title.startswith("total goals") or title.startswith("over/under"))
            and not is_half
            and not is_booking
            and not is_corner
            and "team" not in title
        )
        is_clean_sheet = ("clean sheet" in title) and not is_half and "both" not in title
        is_combo_btts = (
            ("1x2" in title or "result" in title or "win/draw/win" in title)
            and ("both teams to score" in title or "btts" in title)
            and not is_half
        )
        is_combo_ou25 = (
            ("1x2" in title or "result" in title or "win/draw/win" in title)
            and ("total" in title or "over/under" in title)
            and not is_half
            and not is_booking
            and not is_corner
        )

        if is_wdw and not is_half and "1up" not in title.replace(" ", "") and "2up" not in title.replace(" ", ""):
            for o in outcomes:
                name = str(o.get("BetName") or o.get("OutcomeName") or "").strip().lower()
                dec = _safe_float(o.get("OddsDecimal"), 0)
                if dec <= 1.01 or not o.get("IsActive", True) or not o.get("IsDisplay", True):
                    continue
                if name in {"1", "home"}:
                    prices.setdefault("home", dec)
                elif name in {"x", "draw"}:
                    prices.setdefault("draw", dec)
                elif name in {"2", "away"}:
                    prices.setdefault("away", dec)
                else:
                    prices.setdefault(f"wdw::{name}", dec)
        elif is_dc and not is_half:
            for o in outcomes:
                name = _norm_name(str(o.get("BetName") or o.get("OutcomeName") or ""))
                dec = _safe_float(o.get("OddsDecimal"), 0)
                if dec <= 1.01 or not o.get("IsActive", True) or not o.get("IsDisplay", True):
                    continue
                compact = name.replace(" ", "")
                if compact in {"1x", "home/draw", "1/x", "1orx", "homeordraw"} or (("draw" in name) and (("home" in name) or (home_n and home_n in name))):
                    prices.setdefault("dc_1x", dec)
                elif compact in {"x2", "draw/away", "x/2", "xor2", "draworaway"} or (("draw" in name) and (("away" in name) or (away_n and away_n in name))):
                    prices.setdefault("dc_x2", dec)
                elif compact in {"12", "home/away", "1/2", "1or2", "homeoraway"} or (
                    (("home" in name) or (home_n and home_n in name))
                    and (("away" in name) or (away_n and away_n in name))
                ):
                    prices.setdefault("dc_12", dec)
        elif is_dnb and not is_half:
            for o in outcomes:
                name = str(o.get("BetName") or o.get("OutcomeName") or "")
                dec = _safe_float(o.get("OddsDecimal"), 0)
                if dec <= 1.01 or not o.get("IsActive", True) or not o.get("IsDisplay", True):
                    continue
                side = _match_side_token(name, home_n, away_n)
                if side == "home":
                    prices.setdefault("dnb_home", dec)
                elif side == "away":
                    prices.setdefault("dnb_away", dec)
        elif is_btts and not is_half and not is_combo_btts:
            for o in outcomes:
                name = str(o.get("BetName") or "").lower()
                dec = _safe_float(o.get("OddsDecimal"), 0)
                if dec <= 1.01 or not o.get("IsActive", True):
                    continue
                if "yes" in name:
                    prices.setdefault("btts_yes", dec)
                elif "no" in name:
                    prices.setdefault("btts_no", dec)
        elif is_total:
            try:
                hcp = float(handicap) if handicap is not None else None
            except Exception:
                hcp = None
            if hcp is None:
                m2 = re.search(r"(\d+\.\d+)", title)
                if m2:
                    hcp = float(m2.group(1))
            for o in outcomes:
                name = str(o.get("BetName") or "").lower()
                dec = _safe_float(o.get("OddsDecimal"), 0)
                if dec <= 1.01 or not o.get("IsActive", True):
                    continue
                line = hcp
                if line is None:
                    m_out = re.search(r"(\d+\.\d+)", name)
                    if m_out:
                        line = float(m_out.group(1))
                if line is None:
                    continue
                for target, suffix in ((1.5, "15"), (2.5, "25"), (3.5, "35")):
                    if abs(line - target) < 0.01:
                        if "over" in name:
                            prices.setdefault(f"over{suffix}", dec)
                        elif "under" in name:
                            prices.setdefault(f"under{suffix}", dec)
        elif is_clean_sheet:
            t_norm = _norm_name(title)
            side = None
            if (home_n and home_n in t_norm) or "home" in t_norm:
                side = "cs_home"
            elif (away_n and away_n in t_norm) or "away" in t_norm:
                side = "cs_away"
            if side:
                for o in outcomes:
                    name = str(o.get("BetName") or "").strip().lower()
                    dec = _safe_float(o.get("OddsDecimal"), 0)
                    if dec > 1.01 and o.get("IsActive", True) and name == "yes":
                        prices.setdefault(side, dec)
        elif is_combo_btts:
            for o in outcomes:
                name = _norm_name(str(o.get("BetName") or o.get("OutcomeName") or ""))
                dec = _safe_float(o.get("OddsDecimal"), 0)
                if dec <= 1.01 or not o.get("IsActive", True) or not o.get("IsDisplay", True):
                    continue
                toks = name.replace("/", " ").replace("&", " ").split()
                yn = "y" if ("yes" in toks) else ("n" if ("no" in toks) else None)
                if not yn:
                    continue
                side = None
                if (toks and toks[0] == "1") or "home" in toks or (home_n and home_n in name):
                    side = "1"
                elif (toks and toks[0] in {"x", "draw"}) or "draw" in toks:
                    side = "x"
                elif (toks and toks[0] == "2") or "away" in toks or (away_n and away_n in name):
                    side = "2"
                if side:
                    prices.setdefault(f"btts_{side}_{yn}", dec)
        elif is_combo_ou25:
            for o in outcomes:
                name = _norm_name(str(o.get("BetName") or o.get("OutcomeName") or ""))
                dec = _safe_float(o.get("OddsDecimal"), 0)
                if dec <= 1.01 or not o.get("IsActive", True) or not o.get("IsDisplay", True):
                    continue
                if "2 5" not in name and "2.5" not in str(o.get("BetName") or "") and str(handicap or "") != "2.5":
                    continue
                ou = "o" if "over" in name else ("u" if "under" in name else None)
                if not ou:
                    continue
                toks = name.replace("/", " ").replace("&", " ").split()
                side = None
                if (toks and toks[0] == "1") or "home" in toks or (home_n and home_n in name):
                    side = "1"
                elif (toks and toks[0] in {"x", "draw"}) or "draw" in toks:
                    side = "x"
                elif (toks and toks[0] == "2") or "away" in toks or (away_n and away_n in name):
                    side = "2"
                if side:
                    prices.setdefault(f"ou25_{side}_{ou}", dec)
    return prices

async def fetch_global_league_snapshot(client: httpx.AsyncClient, league: FootballLeague, standings: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    cfg = LEAGUE_CONFIG[league]
    summaries = await fetch_global_group_events(client, league)
    # filter future/recent? keep all, but limit
    event_ids = []
    for s in summaries:
        try:
            event_ids.append(int(s.get("EventId")))
        except Exception:
            pass
    event_ids = event_ids[:60]
    details = await fetch_global_event_details(client, event_ids)
    fixtures = []
    for item in details:
        ev = item.get("event") or {}
        sb = item.get("scoreboard")
        eid = str(ev.get("EventId") or ev.get("Id") or "")
        home_name = str(ev.get("HomeTeamName") or ev.get("HomeTeam") or "")
        away_name = str(ev.get("AwayTeamName") or ev.get("AwayTeam") or "")
        if not home_name or not away_name or ev.get("IsOutright"):
            continue
        kickoff_ms = ev.get("StartTimeMilliseconds") or ev.get("Milliseconds")
        if kickoff_ms:
            kickoff_iso = _epoch_to_iso(int(kickoff_ms)/1000)
        else:
            st = str(ev.get("StartTime") or "")
            kickoff_iso = st.replace(" ", "T") + "+00:00" if st and "+" not in st and "Z" not in st else (st or _now_iso())
        status = _global_status(ev, sb)
        hs, as_ = _global_score(sb)
        prices = _parse_global_prices(item.get("markets") or [], home_name=home_name, away_name=away_name)
        # map wdw by team names
        if ("home" not in prices or "away" not in prices):
            hn = _norm_name(home_name); an = _norm_name(away_name)
            for k,v in list(prices.items()):
                if not k.startswith("wdw::"): continue
                nm = k[5:]
                if hn and (nm==hn or nm in hn or hn in nm): prices["home"]=v
                elif an and (nm==an or nm in an or an in nm): prices["away"]=v
        # synthesize ZA-like event shape for reuse
        try:
            kickoff_epoch = int(datetime.fromisoformat(kickoff_iso.replace("Z","+00:00")).timestamp())
        except Exception:
            continue
        synth = {
            "eventId": eid,
            "homeTeam": home_name,
            "awayTeam": away_name,
            "expectedStartEpoch": kickoff_epoch,
            "isLive": status == "live",
            "isFinished": status == "finished",
            "gameStateTimeScore": {"score": [str(hs or 0), str(as_ or 0)], "state": "live" if status=="live" else None, "comments": "Ended" if status=="finished" else "NotStarted"},
        }
        fixtures.append(_event_to_fixture_payload(synth, league, prices, standings, source="betway_global", bookmaker="Market"))
    # sort same as ZA
    def sort_key(f: Dict[str, Any]) -> Tuple[int, str]:
        st = f.get("status"); ko = str(f.get("kickoff") or "")
        if st == "live": return (0, ko)
        if st == "scheduled": return (1, ko)
        return (2, "~"+ko)
    fixtures.sort(key=sort_key)
    return {"league": league.value, "label": cfg["label"], "short": cfg["short"], "country": cfg["country"], "fixtures": fixtures, "count": len(fixtures), "source": "betway_global+espn_standings", "fetched_at": _now_iso()}

def _encode_feed_proxy_url(url: str) -> str:
    """URL-safe base64 (unpadded) for the CF Worker football-feed proxy.

    The Worker accepts the target as opaque ``u=`` instead of a raw URL query:
    Cloudflare's WAF 403s Modal requests whose query contains an encoded URL
    before the Worker code runs.
    """
    return base64.urlsafe_b64encode(url.encode("utf-8")).decode("ascii").rstrip("=")


async def _get_json(client: httpx.AsyncClient, url: str, *, params: Any = None) -> Any:
    is_betway_feed = ("feeds-za2.betwayafrica.com" in url) or ("feeds-roa2.betwayafrica.com" in url)
    # Prefer CF edge proxy for Betway ZA feeds (Modal/cloud egress gets 403).
    if is_betway_feed:
        req = httpx.Request("GET", url, params=params)
        proxy_url = f"{CF_PROXY_BASE}/api/fetch-football-feed"
        proxy_error: Exception | None = None
        for attempt in range(2):
            try:
                pr = await client.get(
                    proxy_url,
                    params={"u": _encode_feed_proxy_url(str(req.url))},
                    # Cloudflare's edge WAF returns error 1010 (browser-integrity
                    # block) for Python's default httpx UA on the Worker host,
                    # which then looked like a Betway 403 after the direct
                    # fallback. Always present as a browser to the Worker.
                    headers=UA,
                )
                pr.raise_for_status()
                return pr.json()
            except Exception as exc:
                proxy_error = exc
                if isinstance(exc, httpx.HTTPStatusError):
                    resp = exc.response
                    logger.warning(
                        "CF feed proxy attempt %d failed for %s: status=%s "
                        "x-cache=%s body=%r",
                        attempt + 1,
                        req.url,
                        resp.status_code,
                        resp.headers.get("x-cache"),
                        resp.text[:180],
                    )
                else:
                    logger.warning(
                        "CF feed proxy attempt %d failed for %s: %r",
                        attempt + 1,
                        req.url,
                        exc,
                    )
                if attempt == 0:
                    await asyncio.sleep(0.2)
        _ = proxy_error
        # Fall through to direct (works from local/non-blocked egress).
    r = await client.get(url, params=params, headers=UA)
    r.raise_for_status()
    return r.json()


async def fetch_za_league_events(
    client: httpx.AsyncClient, league: FootballLeague
) -> List[Dict[str, Any]]:
    cfg = LEAGUE_CONFIG[league]
    url = f"{ZA_BASE}/v1/FeedsEvent/Events"
    params = {
        "countryCode": "ZA",
        "sportId": "soccer",
        "regionId": cfg["za_region"],
        "leagueId": cfg["za_league"],
        "skip": "0",
        "take": "100",
    }
    data = await _get_json(client, url, params=params)
    events = data if isinstance(data, list) else (data.get("events") or [])
    out: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for ev in events:
        if not isinstance(ev, dict):
            continue
        eid = str(ev.get("eventId") or "")
        if not eid or eid in seen:
            continue
        seen.add(eid)
        out.append(ev)
    return out


def _decimal_price(price: Dict[str, Any]) -> Optional[float]:
    # EMOP returns priceDecimal / numerator+denominator.
    dec = price.get("priceDecimal")
    if dec is None:
        num = price.get("numerator")
        den = price.get("denominator")
        if num is not None and den:
            try:
                dec = float(num) / float(den)
            except Exception:
                dec = None
    try:
        val = float(dec)
    except Exception:
        return None
    return val if val > 1.01 else None


# ---------------------------------------------------------------------------
# Canonical market keys + bookmaker margin (shared by fixture snapshot/catalog)
# ---------------------------------------------------------------------------

_MODEL_QUOTE_KEY_MAP: List[Tuple[Tuple[str, ...], str]] = [
    (("doubleChance", "1X"), "dc:1x"),
    (("doubleChance", "12"), "dc:12"),
    (("doubleChance", "X2"), "dc:x2"),
    (("drawNoBet", "home"), "dnb:home"),
    (("drawNoBet", "away"), "dnb:away"),
    (("goalLines", "over15"), "ou:1.5:over"),
    (("goalLines", "under15"), "ou:1.5:under"),
    (("goalLines", "over35"), "ou:3.5:over"),
    (("goalLines", "under35"), "ou:3.5:under"),
    (("goalRanges", "0-1"), "range:0-1"),
    (("goalRanges", "2-3"), "range:2-3"),
    (("goalRanges", "4-5"), "range:4-5"),
    (("goalRanges", "6+"), "range:6+"),
    (("exactGoals", "0"), "exact:0"),
    (("exactGoals", "1"), "exact:1"),
    (("exactGoals", "2"), "exact:2"),
    (("exactGoals", "3"), "exact:3"),
    (("exactGoals", "4"), "exact:4"),
    (("exactGoals", "5"), "exact:5"),
    (("exactGoals", "6+"), "exact:6+"),
    (("whichTeamToScore", "none"), "wts:none"),
    (("whichTeamToScore", "homeOnly"), "wts:home"),
    (("whichTeamToScore", "awayOnly"), "wts:away"),
    (("whichTeamToScore", "both"), "wts:both"),
    (("euroHandicaps", "home0_1", "home"), "eh:home0_1:home"),
    (("euroHandicaps", "home0_1", "draw"), "eh:home0_1:draw"),
    (("euroHandicaps", "home0_1", "away"), "eh:home0_1:away"),
    (("euroHandicaps", "home1_0", "home"), "eh:home1_0:home"),
    (("euroHandicaps", "home1_0", "draw"), "eh:home1_0:draw"),
    (("euroHandicaps", "home1_0", "away"), "eh:home1_0:away"),
    (("firstGoal", "home"), "fg:home"),
    (("firstGoal", "away"), "fg:away"),
    (("firstGoal", "noGoal"), "fg:none"),
    (("lastGoal", "home"), "lg:home"),
    (("lastGoal", "away"), "lg:away"),
    (("lastGoal", "noGoal"), "lg:none"),
    (("cleanSheet", "home"), "cs:home:yes"),
    (("cleanSheet", "away"), "cs:away:yes"),
    (("cleanSheet", "homeWinToNil"), "wtn:home:yes"),
    (("cleanSheet", "awayWinToNil"), "wtn:away:yes"),
    (("bttsAndResult", "homeYes"), "combo_btts:home:yes"),
    (("bttsAndResult", "homeNo"), "combo_btts:home:no"),
    (("bttsAndResult", "drawYes"), "combo_btts:draw:yes"),
    (("bttsAndResult", "drawNo"), "combo_btts:draw:no"),
    (("bttsAndResult", "awayYes"), "combo_btts:away:yes"),
    (("bttsAndResult", "awayNo"), "combo_btts:away:no"),
    (("resultAndTotal25", "homeOver"), "combo_ou:2.5:home:over"),
    (("resultAndTotal25", "homeUnder"), "combo_ou:2.5:home:under"),
    (("resultAndTotal25", "drawOver"), "combo_ou:2.5:draw:over"),
    (("resultAndTotal25", "drawUnder"), "combo_ou:2.5:draw:under"),
    (("resultAndTotal25", "awayOver"), "combo_ou:2.5:away:over"),
    (("resultAndTotal25", "awayUnder"), "combo_ou:2.5:away:under"),
]

_EDGE_MARGIN_GROUP: Dict[str, str] = {
    "HOME_WIN": "1x2",
    "DRAW": "1x2",
    "AWAY_WIN": "1x2",
    "DC_1X": "dc",
    "DC_12": "dc",
    "DC_X2": "dc",
    "DNB_HOME": "dnb",
    "DNB_AWAY": "dnb",
    "OVER_15": "ou:1.5",
    "UNDER_15": "ou:1.5",
    "OVER_25": "ou:2.5",
    "UNDER_25": "ou:2.5",
    "OVER_35": "ou:3.5",
    "UNDER_35": "ou:3.5",
    "BTTS_YES": "btts",
    "BTTS_NO": "btts",
    "HOME_CS": "cs:home",
    "AWAY_CS": "cs:away",
    "HOME_WTN": "wtn:home",
    "AWAY_WTN": "wtn:away",
    "HOME_BTTS_Y": "combo_btts",
    "HOME_BTTS_N": "combo_btts",
    "DRAW_BTTS_Y": "combo_btts",
    "DRAW_BTTS_N": "combo_btts",
    "AWAY_BTTS_Y": "combo_btts",
    "AWAY_BTTS_N": "combo_btts",
    "HOME_O25": "combo_ou:2.5",
    "HOME_U25": "combo_ou:2.5",
    "DRAW_O25": "combo_ou:2.5",
    "DRAW_U25": "combo_ou:2.5",
    "AWAY_O25": "combo_ou:2.5",
    "AWAY_U25": "combo_ou:2.5",
}


def _norm_market_token(value: Any) -> str:
    s = str(value or "").strip().lower()
    s = s.replace("_", " ").replace("-", " ")
    s = s.replace("&", " and ")
    return re.sub(r"\s+", " ", s).strip()


def _line_str(value: Any) -> Optional[str]:
    try:
        f = float(value)
    except Exception:
        return None
    if not math.isfinite(f):
        return None
    return f"{round(f, 2):g}"


def _side_from_label(label: str, home_n: str, away_n: str) -> Optional[str]:
    t = _norm_name(str(label or ""))
    if not t:
        return None
    cleaned = re.sub(r"^(only|both)\s+", "", t)

    def _matches(team_n: str) -> bool:
        if not team_n:
            return False
        if cleaned == team_n or cleaned in team_n or team_n in cleaned:
            return True
        try:
            return _team_match_norm(cleaned) == _team_match_norm(team_n)
        except Exception:
            return False

    if cleaned in {"1", "home"} or t in {"1", "home"}:
        return "home"
    if cleaned in {"x", "draw"} or t in {"x", "draw"}:
        return "draw"
    if cleaned in {"2", "away"} or t in {"2", "away"}:
        return "away"
    if _matches(home_n):
        return "home"
    if _matches(away_n):
        return "away"
    if cleaned.startswith("home"):
        return "home"
    if cleaned.startswith("draw"):
        return "draw"
    if cleaned.startswith("away"):
        return "away"
    if cleaned.startswith("1"):
        return "home"
    if cleaned.startswith("2"):
        return "away"
    return None


def _market_descriptor(m: Dict[str, Any], home_n: str = "", away_n: str = "") -> Tuple[str, Optional[str]]:
    """Classify a market dict into a canonical full-time family + line token."""
    title = _norm_market_token(
        m.get("displayName") or m.get("Title") or m.get("MarketName") or m.get("name") or ""
    )
    name = _norm_market_token(m.get("name") or "",)
    cname = _norm_market_token(m.get("marketTypeCName") or m.get("MarketCName") or "")
    text = f"{title} {name} {cname}".strip()
    if not text:
        return ("", None)

    if any(
        k in text
        for k in (
            "1st half",
            "2nd half",
            "first half",
            "second half",
            "halftime",
            "half time",
            "both halves",
            "1st/2nd half",
            "10 minutes",
            "minutes 1x2",
            "player ",
            "goalscorer",
        )
    ):
        return ("", None)

    hcp_val: Optional[float]
    try:
        hcp_raw = m.get("handicap")
        hcp_val = float(hcp_raw) if hcp_raw is not None else None
    except Exception:
        hcp_val = None

    has_result = any(k in text for k in ("win draw win", "win/draw/win", "1x2", "match result"))
    has_btts = ("both teams to score" in text) or ("btts" in text)
    has_total = any(k in text for k in ("total", "over/under", "goals over"))
    has_dc = "double chance" in text

    if has_result and has_btts and not has_dc:
        line = _line_str(hcp_val) if hcp_val and hcp_val > 0 else None
        if line is None:
            m_title = re.search(r"\((\d+(?:\.\d+)?)\)", title)
            line = _line_str(m_title.group(1)) if m_title else None
        return ("combo_btts", line)
    if has_result and has_total and not has_btts and not has_dc:
        line = _line_str(hcp_val) if hcp_val and hcp_val > 0 else None
        if line is None:
            m_title = re.search(r"\((\d+(?:\.\d+)?)\)", title)
            line = _line_str(m_title.group(1)) if m_title else None
        return ("combo_ou", line)

    if "clean sheet" in text and "both teams" not in text:
        if "[home team]" in text:
            side = "home"
        elif "[away team]" in text:
            side = "away"
        else:
            side = _side_from_label(text, home_n, away_n)
        if side in {"home", "away"}:
            return (f"cs_{side}", None)
        return ("", None)
    if "win to nil" in text:
        if "[home team]" in text:
            side = "home"
        elif "[away team]" in text:
            side = "away"
        else:
            side = _side_from_label(text, home_n, away_n)
        if side in {"home", "away"}:
            return (f"wtn_{side}", None)
        return ("", None)

    is_plain_total = (
        cname == "total"
        or title == "total goals"
        or title.startswith("total (")
        or title.startswith("over/under")
    ) and "team" not in text and "booking" not in text and "corner" not in text
    if is_plain_total and not (home_n and home_n in text) and not (away_n and away_n in text):
        line = _line_str(hcp_val) if hcp_val and hcp_val > 0 else None
        if line is None:
            m_title = re.search(r"(\d+(?:\.\d+)?)", title)
            line = _line_str(m_title.group(1)) if m_title else None
        return ("total", line)

    if (
        cname in {"win draw win", "1x2", "match result"}
        or title in {"win/draw/win", "1x2", "match result"}
        or title.startswith("win/draw/win ")
    ):
        return ("wdw", None)
    if (cname == "double chance" or title == "double chance") and not has_total and not has_btts:
        return ("dc", None)
    if cname == "draw no bet" or title == "draw no bet":
        return ("dnb", None)
    if (
        (cname == "both teams to score" or title == "both teams to score" or title.startswith("both teams to score ("))
        and not has_result
    ):
        return ("btts", None)
    if title in {"1st goal", "first goal"} or cname in {"1st goal", "first goal"}:
        return ("fg", None)
    if title == "last goal" or cname == "last goal":
        return ("lg", None)
    if "which team to score" in text:
        return ("wts", None)
    if title == "exact goals" or cname == "exact goals":
        return ("exact", None)
    if title == "correct score" or cname == "correct score":
        return ("score", None)
    if title == "goal range" or cname == "goal range":
        return ("range", None)
    if cname == "handicap wdw" or "handicap 3 way" in text:
        eh_line: Optional[str] = None
        if hcp_val is not None and abs(hcp_val + 1.0) < 0.01:
            eh_line = "home0_1"
        elif hcp_val is not None and abs(hcp_val - 1.0) < 0.01:
            eh_line = "home1_0"
        elif hcp_val is not None:
            eh_line = f"h{_line_str(hcp_val)}".replace(".", "_").replace("-", "m")
        return ("eh", eh_line)
    return ("", None)


def _canonical_outcome_key(
    kind: str,
    line: Optional[str],
    label: str,
    outcome_handicap: Any = None,
    home_n: str = "",
    away_n: str = "",
) -> Optional[str]:
    if not kind:
        return None
    lab = str(label or "").strip()
    low = re.sub(r"\s+", " ", lab.lower()).strip()
    norm = _norm_name(lab)

    if kind == "wdw":
        side = _side_from_label(lab, home_n, away_n)
        return f"1x2:{side}" if side in {"home", "draw", "away"} else None
    if kind == "dc":
        compact = norm.replace(" ", "")
        if compact in {"1x", "home/draw", "1/x", "1orx", "homeordraw"} or (
            "draw" in norm
            and (("home" in norm) or (home_n and home_n in norm) or norm.startswith("1"))
        ):
            return "dc:1x"
        if compact in {"x2", "draw/away", "x/2", "xor2", "draworaway"} or (
            "draw" in norm
            and (("away" in norm) or (away_n and away_n in norm) or norm.startswith("2"))
        ):
            return "dc:x2"
        if compact in {"12", "home/away", "1/2", "1or2", "homeoraway"} or (
            (("home" in norm) or (home_n and home_n in norm) or norm.startswith("1"))
            and (("away" in norm) or (away_n and away_n in norm) or norm.startswith("2"))
        ):
            return "dc:12"
        return None
    if kind == "dnb":
        side = _side_from_label(lab, home_n, away_n)
        return f"dnb:{side}" if side in {"home", "away"} else None
    if kind == "btts":
        if "yes" in norm:
            return "btts:yes"
        if "no" in norm:
            return "btts:no"
        return None
    if kind == "total":
        line_s = line or _line_str(outcome_handicap)
        if not line_s:
            return None
        if "over" in norm:
            return f"ou:{line_s}:over"
        if "under" in norm:
            return f"ou:{line_s}:under"
        return None
    if kind in {"cs_home", "cs_away", "wtn_home", "wtn_away"}:
        prefix = "cs" if kind.startswith("cs") else "wtn"
        side = "home" if kind.endswith("home") else "away"
        yn = "yes" if "yes" in norm else ("no" if "no" in norm else None)
        if not yn:
            return None
        return f"{prefix}:{side}:{yn}"
    if kind == "combo_btts":
        parts = re.split(r"\s*(?:&|\band\b)\s*", lab, maxsplit=1, flags=re.I)
        if len(parts) != 2:
            return None
        side = _side_from_label(parts[0], home_n, away_n)
        rhs = _norm_name(parts[1])
        yn = "yes" if "yes" in rhs else ("no" if "no" in rhs else None)
        if side in {"home", "draw", "away"} and yn:
            return f"combo_btts:{side}:{yn}"
        return None
    if kind == "combo_ou":
        parts = re.split(r"\s*(?:&|\band\b)\s*", lab, maxsplit=1, flags=re.I)
        if len(parts) != 2:
            return None
        line_s = line or _line_str(outcome_handicap)
        if not line_s:
            return None
        side = _side_from_label(parts[0], home_n, away_n)
        rhs = _norm_name(parts[1])
        ou = "over" if "over" in rhs else ("under" if "under" in rhs else None)
        if side in {"home", "draw", "away"} and ou:
            return f"combo_ou:{line_s}:{side}:{ou}"
        return None
    if kind in {"fg", "lg"}:
        if norm in {"none", "no goal", "no goals"}:
            return f"{kind}:none"
        side = _side_from_label(lab, home_n, away_n)
        return f"{kind}:{side}" if side in {"home", "away"} else None
    if kind == "wts":
        if "both" in norm:
            return "wts:both"
        if norm in {"none", "no goal", "no goals"}:
            return "wts:none"
        side = _side_from_label(re.sub(r"^only\s+", "", low), home_n, away_n)
        return f"wts:{side}" if side in {"home", "away"} else None
    if kind == "exact":
        if low in {"6+", "6 +", "7+"}:
            return "exact:6+"
        m_goal = re.search(r"(\d+)", low)
        if not m_goal:
            return None
        n = int(m_goal.group(1))
        return "exact:6+" if n >= 6 else f"exact:{n}"
    if kind == "score":
        m_score = re.search(r"(\d+)\s*[:\-]\s*(\d+)", low)
        if not m_score:
            return None
        return f"score:{int(m_score.group(1))}-{int(m_score.group(2))}"
    if kind == "range":
        m_range = re.search(r"(\d+)\s*-\s*(\d+)", low)
        if m_range:
            return f"range:{int(m_range.group(1))}-{int(m_range.group(2))}"
        if low.startswith("6"):
            return "range:6+"
        return None
    if kind == "eh":
        side = _side_from_label(lab, home_n, away_n)
        if side not in {"home", "draw", "away"} or not line:
            return None
        return f"eh:{line}:{side}"
    return None


def _canonical_to_legacy_keys(key: str) -> List[str]:
    parts = key.split(":")
    head = parts[0]
    if head == "1x2" and len(parts) == 2:
        return [parts[1]] if parts[1] in {"home", "draw", "away"} else []
    if head == "dc" and len(parts) == 2:
        val = {"1x": "dc_1x", "12": "dc_12", "x2": "dc_x2"}.get(parts[1])
        return [val] if val else []
    if head == "dnb" and len(parts) == 2:
        return [f"dnb_{parts[1]}"] if parts[1] in {"home", "away"} else []
    if head == "ou" and len(parts) == 3:
        line = parts[1].replace(".", "")
        if parts[2] in {"over", "under"}:
            return [f"{parts[2]}{line}"]
        return []
    if head == "btts" and len(parts) == 2:
        return [f"btts_{parts[1]}"] if parts[1] in {"yes", "no"} else []
    if head in {"cs", "wtn"} and len(parts) == 3:
        side, yn = parts[1], parts[2]
        if yn == "yes":
            return [f"{head}_{side}"]
        if yn == "no":
            return [f"{head}_{side}_no"]
        return []
    if head == "combo_btts" and len(parts) == 3:
        side_code = {"home": "1", "draw": "x", "away": "2"}.get(parts[1])
        yn_code = {"yes": "y", "no": "n"}.get(parts[2])
        return [f"btts_{side_code}_{yn_code}"] if side_code and yn_code else []
    if head == "combo_ou" and len(parts) == 4:
        if parts[1] != "2.5":
            return []
        side_code = {"home": "1", "draw": "x", "away": "2"}.get(parts[2])
        ou_code = {"over": "o", "under": "u"}.get(parts[3])
        return [f"ou25_{side_code}_{ou_code}"] if side_code and ou_code else []
    if head in {"fg", "lg", "wts"} and len(parts) == 2:
        return [f"{head}_{parts[1]}"]
    if head == "exact" and len(parts) == 2:
        return [f"exact_{parts[1].replace('+', 'p')}"]
    if head == "score" and len(parts) == 2:
        return [f"score_{parts[1].replace('-', '_')}"]
    if head == "range" and len(parts) == 2:
        return [f"range_{parts[1].replace('-', '_').replace('+', 'p')}"]
    if head == "eh" and len(parts) == 3:
        return [f"eh_{parts[1]}_{parts[2]}"]
    return []


def _canonical_group(key: str) -> str:
    parts = key.split(":")
    head = parts[0]
    if head in {"score", "exact", "range", "dc", "dnb", "btts", "combo_btts", "fg", "lg", "wts", "1x2"}:
        return head
    if head in {"ou", "combo_ou", "cs", "wtn", "eh", "ah"} and len(parts) >= 2:
        return f"{head}:{parts[1]}"
    return head


def _canonical_price_map(prices: Dict[str, Any]) -> Dict[str, float]:
    canonical: Dict[str, float] = {}
    for k, v in (prices or {}).items():
        if not isinstance(k, str):
            continue
        try:
            f = float(v)
        except Exception:
            continue
        if math.isfinite(f) and f > 1.01 and ":" in k:
            canonical[k] = f

    legacy_map = {
        "home": "1x2:home",
        "draw": "1x2:draw",
        "away": "1x2:away",
        "dc_1x": "dc:1x",
        "dc_12": "dc:12",
        "dc_x2": "dc:x2",
        "dnb_home": "dnb:home",
        "dnb_away": "dnb:away",
        "over15": "ou:1.5:over",
        "under15": "ou:1.5:under",
        "over25": "ou:2.5:over",
        "under25": "ou:2.5:under",
        "over35": "ou:3.5:over",
        "under35": "ou:3.5:under",
        "btts_yes": "btts:yes",
        "btts_no": "btts:no",
        "cs_home": "cs:home:yes",
        "cs_home_no": "cs:home:no",
        "cs_away": "cs:away:yes",
        "cs_away_no": "cs:away:no",
        "wtn_home": "wtn:home:yes",
        "wtn_home_no": "wtn:home:no",
        "wtn_away": "wtn:away:yes",
        "wtn_away_no": "wtn:away:no",
        "btts_1_y": "combo_btts:home:yes",
        "btts_1_n": "combo_btts:home:no",
        "btts_x_y": "combo_btts:draw:yes",
        "btts_x_n": "combo_btts:draw:no",
        "btts_2_y": "combo_btts:away:yes",
        "btts_2_n": "combo_btts:away:no",
        "ou25_1_o": "combo_ou:2.5:home:over",
        "ou25_1_u": "combo_ou:2.5:home:under",
        "ou25_x_o": "combo_ou:2.5:draw:over",
        "ou25_x_u": "combo_ou:2.5:draw:under",
        "ou25_2_o": "combo_ou:2.5:away:over",
        "ou25_2_u": "combo_ou:2.5:away:under",
        "fg_home": "fg:home",
        "fg_away": "fg:away",
        "fg_none": "fg:none",
        "lg_home": "lg:home",
        "lg_away": "lg:away",
        "lg_none": "lg:none",
        "wts_none": "wts:none",
        "wts_home": "wts:home",
        "wts_away": "wts:away",
        "wts_both": "wts:both",
        "range_6p": "range:6+",
        "exact_6p": "exact:6+",
    }
    for legacy, canon in legacy_map.items():
        if canon in canonical or legacy not in prices:
            continue
        try:
            f = float(prices.get(legacy))
        except Exception:
            continue
        if math.isfinite(f) and f > 1.01:
            canonical[canon] = f
    for i in range(6):
        legacy = f"exact_{i}"
        if legacy in prices and f"exact:{i}" not in canonical:
            try:
                f = float(prices.get(legacy))
            except Exception:
                continue
            if math.isfinite(f) and f > 1.01:
                canonical[f"exact:{i}"] = f
        legacy_r = f"range_{i}_{i + 1}"
        if legacy_r in prices and f"range:{i}-{i + 1}" not in canonical:
            try:
                f = float(prices.get(legacy_r))
            except Exception:
                continue
            if math.isfinite(f) and f > 1.01:
                canonical[f"range:{i}-{i + 1}"] = f
    return canonical


def _compute_book_margins(canonical: Dict[str, float]) -> Dict[str, Optional[float]]:
    groups: Dict[str, List[float]] = {}
    for key, odds in canonical.items():
        if not isinstance(odds, (int, float)) or odds <= 1.01:
            continue
        groups.setdefault(_canonical_group(key), []).append(float(odds))
    margins: Dict[str, Optional[float]] = {}
    for group, odds_list in groups.items():
        if len(odds_list) >= 2:
            implied = sum(1.0 / o for o in odds_list)
            # Double Chance outcomes overlap (each base result appears in two
            # of the three pairs), so the book sum is ~2x; normalise the margin.
            if group == "dc":
                implied /= 2.0
            margin = round((implied - 1.0) * 100.0, 2)
            # A negative overround means an outcome is missing/suspended, not
            # a real bookmaker margin.
            margins[group] = margin if margin >= 0 else None
        else:
            margins[group] = None
    return margins


def _attach_book_quotes_to_model_markets(
    model_markets: Dict[str, Any],
    prices: Dict[str, Any],
) -> Dict[str, Any]:
    canonical = _canonical_price_map(prices)
    margins = _compute_book_margins(canonical)
    if not canonical:
        return model_markets

    def _attach(quote: Any, key: str) -> None:
        if not isinstance(quote, dict):
            return
        odds = canonical.get(key)
        if not odds or odds <= 1.01:
            return
        quote["bookOdds"] = round(float(odds), 2)
        quote["bookMarginPct"] = margins.get(_canonical_group(key))
        prob = quote.get("prob")
        try:
            prob_f = float(prob)
        except Exception:
            return
        quote["edgePct"] = round((prob_f - (1.0 / float(odds))) * 100.0, 2)

    for path, key in _MODEL_QUOTE_KEY_MAP:
        node: Any = model_markets
        for part in path[:-1]:
            if not isinstance(node, dict):
                node = None
                break
            node = node.get(part)
        if isinstance(node, dict):
            _attach(node.get(path[-1]), key)

    scores = model_markets.get("correctScores")
    if isinstance(scores, list):
        for item in scores:
            if not isinstance(item, dict):
                continue
            score = str(item.get("score") or "").strip()
            if score:
                _attach(item, f"score:{score}")
    return model_markets


def _extract_market_prices(emop_item: Dict[str, Any], home_name: str = "", away_name: str = "") -> Dict[str, float]:
    """Extract full-time EMOP prices into legacy + canonical market keys."""
    markets = emop_item.get("markets") or []
    outcomes = emop_item.get("outcomes") or []
    prices = emop_item.get("prices") or []
    home_n = _norm_name(home_name)
    away_n = _norm_name(away_name)

    market_by_id: Dict[str, Dict[str, Any]] = {}
    for m in markets:
        if not isinstance(m, dict):
            continue
        mid = str(m.get("marketId") or m.get("Id") or "")
        if mid:
            market_by_id[mid] = m
    price_by_outcome = {
        str(p.get("outcomeId")): _decimal_price(p)
        for p in prices
        if isinstance(p, dict) and p.get("outcomeId") is not None
    }

    result: Dict[str, float] = {}
    for o in outcomes:
        if not isinstance(o, dict):
            continue
        omid = str(o.get("originalMarketId") or o.get("marketId") or "")
        m = market_by_id.get(omid) or market_by_id.get(str(o.get("marketId") or ""), {})
        if not m:
            continue
        kind, line = _market_descriptor(m, home_n, away_n)
        if not kind:
            continue
        label = str(o.get("displayName") or o.get("name") or "").strip()
        price = price_by_outcome.get(str(o.get("outcomeId")))
        if price is None:
            continue
        key = _canonical_outcome_key(
            kind,
            line,
            label,
            o.get("handicap", m.get("handicap")),
            home_n,
            away_n,
        )
        if not key:
            continue
        result[key] = price
        for legacy_key in _canonical_to_legacy_keys(key):
            if legacy_key:
                result[legacy_key] = price
    return result


async def fetch_za_emop_prices(
    client: httpx.AsyncClient, event_ids: List[int]
) -> Dict[str, Dict[str, float]]:
    """Fetch odds for event IDs (batched). Returns {event_id: prices}."""
    if not event_ids:
        return {}
    out: Dict[str, Dict[str, float]] = {}
    # Keep batches small to avoid 414/403.
    batch_size = 20
    for i in range(0, len(event_ids), batch_size):
        batch = event_ids[i : i + batch_size]
        base_params: List[Tuple[str, str]] = [("eventIds", str(eid)) for eid in batch]
        named_params = list(base_params)
        for name in EMOP_MARKET_NAMES:
            named_params.append(("marketNames", name))
        named_params.extend([("countryCode", "ZA"), ("cultureCode", "en-ZA")])
        plain_params = list(base_params) + [("countryCode", "ZA"), ("cultureCode", "en-ZA")]
        url = f"{ZA_BASE}/v3/Feeds/EMOP"
        data: Any = None
        try:
            data = await _get_json(client, url, params=named_params)
        except Exception as exc:
            logger.warning("EMOP batch failed with marketNames (%s ids): %r", len(batch), exc)
            try:
                data = await _get_json(client, url, params=plain_params)
            except Exception as exc2:
                logger.warning("EMOP batch failed without marketNames (%s ids): %r", len(batch), exc2)
                continue
        items = data if isinstance(data, list) else []
        if not items:
            try:
                data = await _get_json(client, url, params=plain_params)
                items = data if isinstance(data, list) else []
            except Exception:
                items = []
        items = data if isinstance(data, list) else []
        for item in items:
            if not isinstance(item, dict):
                continue
            ev = item.get("event") or {}
            eid = str(ev.get("eventId") or "")
            if not eid:
                continue
            ev_name = str(ev.get("name") or ev.get("displayName") or "")
            home_guess, away_guess = "", ""
            if " vs. " in ev_name:
                home_guess, away_guess = [s.strip() for s in ev_name.split(" vs. ", 1)]
            elif " vs " in ev_name:
                home_guess, away_guess = [s.strip() for s in ev_name.split(" vs ", 1)]
            prices = _extract_market_prices(item, home_guess, away_guess)
            if not prices:
                continue
            # Resolve team-named WDW outcomes when present.
            if "home" not in prices or "away" not in prices:
                # Fallback not needed when EMOP uses Chelsea/Aston Villa names;
                # map them using event names.
                home_name = _norm_name(str(ev.get("homeTeamName") or ev.get("homeTeam") or ""))
                away_name = _norm_name(str(ev.get("awayTeamName") or ev.get("awayTeam") or ""))
                for k, v in list(prices.items()):
                    if not k.startswith("wdw::"):
                        continue
                    nm = k[5:]
                    if home_name and (nm == home_name or nm in home_name or home_name in nm):
                        prices["home"] = v
                    elif away_name and (nm == away_name or nm in away_name or away_name in nm):
                        prices["away"] = v
            merged = out.setdefault(eid, {})
            merged.update({k: v for k, v in prices.items() if not k.startswith("wdw::")})
    return out


def _market_prices_to_odds(prices: Dict[str, float]) -> Dict[FootballMarket, float]:
    out: Dict[FootballMarket, float] = {}
    mapping = {
        "home": FootballMarket.HOME_WIN,
        "draw": FootballMarket.DRAW,
        "away": FootballMarket.AWAY_WIN,
        "dc_1x": FootballMarket.DC_1X,
        "dc_12": FootballMarket.DC_12,
        "dc_x2": FootballMarket.DC_X2,
        "dnb_home": FootballMarket.DNB_HOME,
        "dnb_away": FootballMarket.DNB_AWAY,
        "over15": FootballMarket.OVER_15,
        "under15": FootballMarket.UNDER_15,
        "over25": FootballMarket.OVER_25,
        "under25": FootballMarket.UNDER_25,
        "over35": FootballMarket.OVER_35,
        "under35": FootballMarket.UNDER_35,
        "btts_yes": FootballMarket.BTTS_YES,
        "btts_no": FootballMarket.BTTS_NO,
        "cs_home": FootballMarket.HOME_CS,
        "cs_away": FootballMarket.AWAY_CS,
        "wtn_home": FootballMarket.HOME_WTN,
        "wtn_away": FootballMarket.AWAY_WTN,
        "btts_1_y": FootballMarket.HOME_BTTS_Y,
        "btts_1_n": FootballMarket.HOME_BTTS_N,
        "btts_x_y": FootballMarket.DRAW_BTTS_Y,
        "btts_x_n": FootballMarket.DRAW_BTTS_N,
        "btts_2_y": FootballMarket.AWAY_BTTS_Y,
        "btts_2_n": FootballMarket.AWAY_BTTS_N,
        "ou25_1_o": FootballMarket.HOME_O25,
        "ou25_1_u": FootballMarket.HOME_U25,
        "ou25_x_o": FootballMarket.DRAW_O25,
        "ou25_x_u": FootballMarket.DRAW_U25,
        "ou25_2_o": FootballMarket.AWAY_O25,
        "ou25_2_u": FootballMarket.AWAY_U25,
    }
    for key, market in mapping.items():
        val = prices.get(key)
        if val and val > 1.01:
            out[market] = float(val)
    return out


_CLUB_ALIASES: Dict[str, str] = {
    "psg": "paris saint germain",
    "paris sg": "paris saint germain",
    "inter": "internazionale",
    "inter milan": "internazionale",
    "ac milan": "ac milan",
    "man utd": "manchester united",
    "man united": "manchester united",
    "man city": "manchester city",
    "spurs": "tottenham hotspur",
    "wolves": "wolverhampton wanderers",
    "west ham": "west ham united",
    "nottm forest": "nottingham forest",
    "nott forest": "nottingham forest",
    "brighton": "brighton hove albion",
    "newcastle": "newcastle united",
    "leeds": "leeds united",
    "leicester": "leicester city",
    "bayern": "bayern munich",
    "dortmund": "borussia dortmund",
    "gladbach": "borussia monchengladbach",
    "leverkusen": "bayer leverkusen",
    "barca": "barcelona",
    "atletico": "atletico madrid",
    "ath madrid": "atletico madrid",
    "real sociedad": "real sociedad",
    "betis": "real betis",
    "sundowns": "mamelodi sundowns",
    "pirates": "orlando pirates",
    "chiefs": "kaizer chiefs",
    "supersport": "supersport united",
    "stellenbosch": "stellenbosch fc",
    # Betway ZA short names -> ESPN standings names
    "lamontville": "golden arrows",
    "lamontville golden arrows": "golden arrows",
    "golden arrows": "golden arrows",
    "richards bay": "richards bay fc",
    "sekhukhune": "sekhukhune united fc",
    "sekhukhune united": "sekhukhune united fc",
    "polokwane": "polokwane city fc",
    "polokwane city": "polokwane city fc",
    "chippa": "chippa united",
    "ts galaxy": "ts galaxy fc",
    "maritzburg": "durban city",
    "maritzburg united": "durban city",
    "cape town city": "cape town city",
}

_SHRINKAGE_PRIOR_DOMESTIC = 8.0
_SHRINKAGE_PRIOR_UCL = 10.0
_OUTLIER_EDGE_FLAG_PCT = 15.0
_OUTLIER_KELLY_CUTOFF_PCT = 18.0


def _compute_league_avg_per_team(standings: Dict[str, Dict[str, Any]]) -> float:
    """Compute real average goals scored per team per game from the table."""
    total_gf = 0.0
    total_played = 0
    for row in standings.values():
        played = _safe_int(row.get("gamesPlayed"), 0)
        if played <= 0:
            continue
        total_gf += max(0.0, _safe_float(row.get("pointsFor"), 0.0))
        total_played += played
    if total_played < 10:
        return 1.32
    return min(1.85, max(0.95, total_gf / total_played))


def _resolve_standings_row(
    standings: Dict[str, Dict[str, Any]], team_name: str
) -> Optional[Dict[str, Any]]:
    """Alias + fuzzy standings lookup so Betway names match ESPN reliably."""
    norm = _norm_name(team_name)
    if not norm or not standings:
        return None
    if norm in standings:
        return standings[norm]
    alias = _CLUB_ALIASES.get(norm)
    if alias:
        alias_norm = _norm_name(alias)
        if alias_norm in standings:
            return standings[alias_norm]
        norm = alias_norm
    best_row: Optional[Dict[str, Any]] = None
    best_score = 0.0
    for key, row in standings.items():
        if len(norm) >= 4 and len(key) >= 4 and (norm in key or key in norm):
            score = 0.88 + min(len(norm), len(key)) / max(len(norm), len(key), 1) * 0.1
        else:
            score = SequenceMatcher(None, norm, key).ratio()
        if score > best_score:
            best_score = score
            best_row = row
    return best_row if best_score >= 0.72 else None


def _compute_strengths_with_meta(
    standings: Dict[str, Dict[str, Any]],
    home: str,
    away: str,
    league: FootballLeague,
) -> Tuple[TeamStrength, TeamStrength, Dict[str, Any]]:
    """Derive empirical-Bayes-shrunk attack/defense strengths + match quality meta."""
    home_row = _resolve_standings_row(standings, home)
    away_row = _resolve_standings_row(standings, away)
    league_avg_per_team = _compute_league_avg_per_team(standings)
    prior = _SHRINKAGE_PRIOR_UCL if league == FootballLeague.UCL else _SHRINKAGE_PRIOR_DOMESTIC

    def shrunk_strength(row: Optional[Dict[str, Any]]) -> Tuple[TeamStrength, int]:
        if not row:
            return TeamStrength(attack=1.0, defense=1.0), 0
        played = max(0, _safe_int(row.get("gamesPlayed"), 0))
        if played <= 0:
            return TeamStrength(attack=1.0, defense=1.0), 0
        gf = max(0.0, _safe_float(row.get("pointsFor"), played * league_avg_per_team))
        ga = max(0.0, _safe_float(row.get("pointsAgainst"), played * league_avg_per_team))
        raw_atk = (gf / played) / league_avg_per_team
        raw_def = (ga / played) / league_avg_per_team
        # Empirical Bayes shrinkage toward neutral 1.0 prevents small-sample extremes.
        atk = ((played * raw_atk) + (prior * 1.0)) / (played + prior)
        dfn = ((played * raw_def) + (prior * 1.0)) / (played + prior)
        return (
            TeamStrength(
                attack=round(min(1.65, max(0.65, atk)), 4),
                defense=round(min(1.65, max(0.65, dfn)), 4),
            ),
            played,
        )

    h_str, h_played = shrunk_strength(home_row)
    a_str, a_played = shrunk_strength(away_row)

    matched_home = home_row is not None and h_played > 0
    matched_away = away_row is not None and a_played > 0
    if matched_home and matched_away:
        quality = "matched_both"
        note: Optional[str] = None
    elif matched_home or matched_away:
        quality = "partial"
        missing = away if matched_home else home
        note = f"No standings data for {missing} (neutral 1.0 used)."
    else:
        quality = "unmatched"
        note = "Neither club matched current league standings (neutral 1.0 used)."

    meta: Dict[str, Any] = {
        "strengthQuality": quality,
        "homePlayed": h_played,
        "awayPlayed": a_played,
        "leagueAvgGoals": round(league_avg_per_team * 2.0, 2),
        "qualityNote": note,
        "homeRow": home_row,
        "awayRow": away_row,
    }
    return h_str, a_str, meta


def _compute_strengths_from_standings(
    standings: Dict[str, Dict[str, Any]], home: str, away: str
) -> Tuple[TeamStrength, TeamStrength]:
    """Backwards-compatible wrapper returning calibrated TeamStrength pair."""
    h_str, a_str, _ = _compute_strengths_with_meta(
        standings, home, away, FootballLeague.EPL
    )
    return h_str, a_str


async def fetch_espn_standings(
    client: httpx.AsyncClient, league: FootballLeague
) -> Dict[str, Dict[str, Any]]:
    """Return standings rows keyed by normalized team name."""
    cfg = LEAGUE_CONFIG[league]
    slug = cfg["espn"]
    cache_key = f"standings:{slug}"
    cached = _cache_get(cache_key, ttl=_STANDINGS_TTL_SECONDS)
    if cached is not None:
        return cached
    url = f"{ESPN_BASE}/v2/sports/soccer/{slug}/standings"
    try:
        data = await _get_json(client, url)
    except Exception as exc:
        logger.warning("ESPN standings failed for %s: %r", slug, exc)
        _cache_set(cache_key, {})
        return {}
    rows: Dict[str, Dict[str, Any]] = {}
    for child in (data.get("children") or []):
        entries = ((child.get("standings") or {}).get("entries") or [])
        for entry in entries:
            team = entry.get("team") or {}
            name = str(team.get("displayName") or team.get("name") or "")
            if not name:
                continue
            stats = {s.get("name"): s.get("displayValue") or s.get("value") for s in (entry.get("stats") or []) if isinstance(s, dict)}
            row = {
                "teamId": str(team.get("id") or "") or None,
                "team": name,
                "team_short": str(team.get("shortDisplayName") or team.get("abbreviation") or name),
                "abbreviation": str(team.get("abbreviation") or _team_code(name)),
                "logo": ((team.get("logos") or [{}])[0] or {}).get("href"),
                "gamesPlayed": _safe_int(stats.get("gamesPlayed"), 0),
                "wins": _safe_int(stats.get("wins"), 0),
                "ties": _safe_int(stats.get("ties"), 0),
                "losses": _safe_int(stats.get("losses"), 0),
                "pointsFor": _safe_float(stats.get("pointsFor"), 0.0),
                "pointsAgainst": _safe_float(stats.get("pointsAgainst"), 0.0),
                "pointDifferential": _safe_float(stats.get("pointDifferential"), 0.0),
                "points": _safe_int(stats.get("points"), 0),
                "rank": _safe_int(stats.get("rank"), 0),
                "note": ((entry.get("note") or {}).get("description")) or None,
            }
            rows[_norm_name(name)] = row
    _cache_set(cache_key, rows)
    return rows


async def fetch_espn_scoreboard(
    client: httpx.AsyncClient, league: FootballLeague, date_yyyymmdd: str
) -> List[Dict[str, Any]]:
    """Fetch ESPN scoreboard for a single date (used as fallback/results)."""
    cfg = LEAGUE_CONFIG[league]
    slug = cfg["espn"]
    url = f"{ESPN_BASE}/site/v2/sports/soccer/{slug}/scoreboard"
    try:
        data = await _get_json(client, url, params={"dates": date_yyyymmdd})
    except Exception as exc:
        logger.warning("ESPN scoreboard failed for %s %s: %r", slug, date_yyyymmdd, exc)
        return []
    return list(data.get("events") or [])


_ESPN_FIXTURE_TTL_SECONDS = 300.0
# Domestic leagues return from winter break in early January; Italian and
# German fixtures are outside a 10-day window on 21 Dec.
_ESPN_FIXTURE_DAYS_AHEAD = 24
# UCL league phase and knockout play-offs span January-February (the HUD
# fetches UCL via its own schedule, not a generic upcoming feed).
_ESPN_UCL_DAYS_AHEAD = 60
_ESPN_MAX_FIXTURES_PER_LEAGUE = 40
_ESPN_SCOREBOARD_CONCURRENCY = 16


def _espn_status_bucket(comp: Dict[str, Any]) -> str:
    status = ((comp.get("status") or {}).get("type") or {})
    name = str(status.get("name") or "")
    state = str(status.get("state") or "")
    if name in {"STATUS_FULL_TIME", "STATUS_FINAL", "STATUS_FULL_PEN", "STATUS_FULL_AET"}:
        return "finished"
    if state == "in" or name in {"STATUS_IN_PROGRESS", "STATUS_HALFTIME", "STATUS_HALF_TIME", "STATUS_END_PERIOD"}:
        return "live"
    if name in {"STATUS_POSTPONED", "STATUS_CANCELED", "STATUS_CANCELLED", "STATUS_SUSPENDED"}:
        return "postponed"
    return "scheduled"


def _espn_event_to_synth(event: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Convert an ESPN scoreboard event into the Betway-like event dict."""
    comps = event.get("competitions") or []
    if not comps:
        return None
    comp = comps[0]
    competitors = comp.get("competitors") or []
    home = next((c for c in competitors if c.get("homeAway") == "home"), None)
    away = next((c for c in competitors if c.get("homeAway") == "away"), None)
    if not home or not away:
        return None
    home_team = home.get("team") or {}
    away_team = away.get("team") or {}
    home_name = str(home_team.get("displayName") or home_team.get("name") or "").strip()
    away_name = str(away_team.get("displayName") or away_team.get("name") or "").strip()
    if not home_name or not away_name:
        return None
    kickoff_iso = str(event.get("date") or "")
    try:
        epoch = int(datetime.fromisoformat(kickoff_iso.replace("Z", "+00:00")).timestamp())
    except Exception:
        return None
    bucket = _espn_status_bucket(comp)
    status_obj = comp.get("status") or {}
    status_type = status_obj.get("type") or {}
    status_name = str(status_type.get("name") or "")
    period = _safe_int(status_obj.get("period"), 0)
    live_state: Optional[str] = None
    if bucket == "live":
        if status_name in {"STATUS_HALFTIME", "STATUS_HALF_TIME", "STATUS_END_PERIOD"}:
            live_state = "halftime"
        elif period == 1:
            live_state = "1st half"
        elif period == 2:
            live_state = "2nd half"
        elif period > 2:
            live_state = "extra time"
    # Only attach a score pair for started/finished matches so scheduled
    # fixtures render "vs" instead of a fake 0-0 score.
    score_pair: Optional[List[str]] = None
    if bucket in {"live", "finished"} and home.get("score") is not None and away.get("score") is not None:
        score_pair = [str(_safe_int(home.get("score"), 0)), str(_safe_int(away.get("score"), 0))]
    # ESPN status carries the live match clock (displayClock e.g. "51'");
    # preserve it so minute isn't estimated from wall-clock kickoff after
    # the halftime break.
    clock_minute: Optional[int] = None
    if bucket == "live":
        clock_match = re.match(r"(\d+)", str(status_obj.get("displayClock") or ""))
        if clock_match:
            clock_minute = int(clock_match.group(1))
    state_payload: Dict[str, Any] = {
        "score": score_pair,
        "state": live_state,
        "comments": "Ended" if bucket == "finished" else (
            "Postponed" if bucket == "postponed" else "NotStarted"
        ),
    }
    if clock_minute is not None and 0 <= clock_minute <= 130:
        state_payload["time"] = clock_minute
        state_payload["timePeriod"] = "minutes"
    return {
        "eventId": str(event.get("id") or ""),
        "homeTeam": home_name,
        "awayTeam": away_name,
        "expectedStartEpoch": epoch,
        "isFinished": bucket == "finished",
        "isLive": bucket == "live",
        "gameStateTimeScore": state_payload,
    }


async def fetch_espn_league_snapshot(
    client: httpx.AsyncClient,
    league: FootballLeague,
    standings: Dict[str, Dict[str, Any]],
    *,
    days_ahead: Optional[int] = None,
) -> Dict[str, Any]:
    """Real fixture fallback from ESPN scoreboard (no odds).

    Used only when Betway ZA/Global are blocked from cloud egress so the HUD
    still shows real matchups/kickoffs/scores instead of an empty card.
    """
    cfg = LEAGUE_CONFIG[league]
    if days_ahead is None:
        days_ahead = (
            _ESPN_UCL_DAYS_AHEAD
            if league == FootballLeague.UCL
            else _ESPN_FIXTURE_DAYS_AHEAD
        )
    cache_key = f"espn_fixtures:{cfg['espn']}:{days_ahead}"
    cached = _cache_get(cache_key, ttl=_ESPN_FIXTURE_TTL_SECONDS)
    if cached is not None:
        return cached

    today = datetime.now(timezone.utc).date()
    dates = [(today + timedelta(days=i)).strftime("%Y%m%d") for i in range(0, days_ahead + 1)]
    sem = asyncio.Semaphore(_ESPN_SCOREBOARD_CONCURRENCY)

    async def _one(date_str: str) -> List[Dict[str, Any]]:
        async with sem:
            return await fetch_espn_scoreboard(client, league, date_str)

    chunks = await asyncio.gather(*[_one(d) for d in dates], return_exceptions=True)
    fixtures: List[Dict[str, Any]] = []
    seen_ids: set[str] = set()
    for chunk in chunks:
        if isinstance(chunk, Exception) or not chunk:
            continue
        for event in chunk:
            synth = _espn_event_to_synth(event)
            if not synth:
                continue
            eid = str(synth.get("eventId") or "")
            if eid and eid in seen_ids:
                continue
            if eid:
                seen_ids.add(eid)
            fixtures.append(
                _event_to_fixture_payload(
                    synth, league, {}, standings, source="espn", bookmaker="Market"
                )
            )

    def sort_key(f: Dict[str, Any]) -> Tuple[int, str]:
        st = f.get("status")
        ko = str(f.get("kickoff") or "")
        if st == "live":
            return (0, ko)
        if st == "scheduled":
            return (1, ko)
        return (2, "~" + ko)

    fixtures.sort(key=sort_key)
    fixtures = fixtures[:_ESPN_MAX_FIXTURES_PER_LEAGUE]
    snap = {
        "league": league.value,
        "label": cfg["label"],
        "short": cfg["short"],
        "country": cfg["country"],
        "fixtures": fixtures,
        "count": len(fixtures),
        "source": "espn_fixtures",
        "fetched_at": _now_iso(),
    }
    _cache_set(cache_key, snap)
    return snap


def _espn_event_to_result(event: Dict[str, Any], league: FootballLeague) -> Optional[Dict[str, Any]]:
    comps = event.get("competitions") or []
    if not comps:
        return None
    comp = comps[0]
    competitors = comp.get("competitors") or []
    home = next((c for c in competitors if c.get("homeAway") == "home"), None)
    away = next((c for c in competitors if c.get("homeAway") == "away"), None)
    if not home or not away:
        return None
    status = ((comp.get("status") or {}).get("type") or {}).get("name") or ""
    if status not in {"STATUS_FULL_TIME", "STATUS_FINAL", "STATUS_FULL_PEN", "STATUS_FULL_AET"}:
        # include live too? no, results endpoint is for finished.
        return None
    hs = _safe_int(home.get("score"), 0)
    as_ = _safe_int(away.get("score"), 0)
    home_team = home.get("team") or {}
    away_team = away.get("team") or {}
    # stats
    def stat_map(c: Dict[str, Any]) -> Dict[str, str]:
        return {s.get("name"): s.get("displayValue") for s in (c.get("statistics") or []) if isinstance(s, dict)}
    hstats = stat_map(home)
    astats = stat_map(away)
    details = comp.get("details") or []
    ht_home = ht_away = None
    # ESPN scoreboard can include linescores; summary has more detail.
    for c in competitors:
        ls = c.get("linescores") or []
        if c.get("homeAway") == "home" and ls:
            ht_home = _safe_int((ls[0] or {}).get("displayValue"), 0)
        if c.get("homeAway") == "away" and ls:
            ht_away = _safe_int((ls[0] or {}).get("displayValue"), 0)
    cfg = LEAGUE_CONFIG[league]
    def _stat_pair(key: str, as_float: bool = False) -> Optional[List[float]]:
        hv = hstats.get(key)
        av = astats.get(key)
        if hv is None and av is None:
            return None
        conv = _safe_float if as_float else _safe_int
        return [conv(hv, 0), conv(av, 0)]

    return {
        "id": str(event.get("id") or ""),
        "league": league.value,
        "leagueLabel": cfg["label"],
        "dateLabel": str(event.get("date") or "")[:10],
        "home": {
            "name": home_team.get("displayName") or home_team.get("name") or "Home",
            "code": home_team.get("abbreviation") or _team_code(home_team.get("displayName") or ""),
            "logoUrl": ((home_team.get("logos") or [{}])[0] or {}).get("href"),
            "primaryColor": "#" + (home_team.get("color") or "334155"),
            "accentColor": "#" + (home_team.get("alternateColor") or "94a3b8"),
        },
        "away": {
            "name": away_team.get("displayName") or away_team.get("name") or "Away",
            "code": away_team.get("abbreviation") or _team_code(away_team.get("displayName") or ""),
            "logoUrl": ((away_team.get("logos") or [{}])[0] or {}).get("href"),
            "primaryColor": "#" + (away_team.get("color") or "334155"),
            "accentColor": "#" + (away_team.get("alternateColor") or "94a3b8"),
        },
        "score": f"{hs}–{as_}",
        "htScore": f"{ht_home}–{ht_away}" if ht_home is not None and ht_away is not None else "-",
        "possession": _stat_pair("possessionPct", as_float=True),
        "shots": _stat_pair("totalShots"),
        "onTarget": _stat_pair("shotsOnTarget"),
        "yellowCards": _stat_pair("yellowCards"),
        "corners": _stat_pair("wonCorners"),
    }


def _pick_best_edge(edges: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    actionable = [e for e in edges if e.get("edge", 0) >= 0.02 and e.get("book_odds")]
    if not actionable:
        return None
    actionable.sort(key=lambda x: x.get("edge", 0), reverse=True)
    return actionable[0]


def _format_market_key(market: str) -> str:
    return {
        "HOME_WIN": "1",
        "DRAW": "X",
        "AWAY_WIN": "2",
        "DC_1X": "1X",
        "DC_12": "12",
        "DC_X2": "X2",
        "DNB_HOME": "DNB 1",
        "DNB_AWAY": "DNB 2",
        "OVER_15": "O1.5",
        "UNDER_15": "U1.5",
        "OVER_25": "O2.5",
        "UNDER_25": "U2.5",
        "OVER_35": "O3.5",
        "UNDER_35": "U3.5",
        "BTTS_YES": "BTTS Y",
        "BTTS_NO": "BTTS N",
        "HOME_CS": "1 CS",
        "AWAY_CS": "2 CS",
        "HOME_BTTS_Y": "1 & BTTS Y",
        "HOME_BTTS_N": "1 & BTTS N",
        "DRAW_BTTS_Y": "X & BTTS Y",
        "DRAW_BTTS_N": "X & BTTS N",
        "AWAY_BTTS_Y": "2 & BTTS Y",
        "AWAY_BTTS_N": "2 & BTTS N",
        "HOME_O25": "1 & O2.5",
        "HOME_U25": "1 & U2.5",
        "DRAW_O25": "X & O2.5",
        "DRAW_U25": "X & U2.5",
        "AWAY_O25": "2 & O2.5",
        "AWAY_U25": "2 & U2.5",
    }.get(market, market)


def _market_category(market: str) -> str:
    if market in {"HOME_WIN", "DRAW", "AWAY_WIN"}:
        return "1x2"
    if market in {"DC_1X", "DC_12", "DC_X2"}:
        return "double_chance"
    if market in {"OVER_15", "UNDER_15", "OVER_25", "UNDER_25", "OVER_35", "UNDER_35"}:
        return "goals"
    if market in {"BTTS_YES", "BTTS_NO"}:
        return "btts"
    if market in {"DNB_HOME", "DNB_AWAY", "HOME_CS", "AWAY_CS"}:
        return "dnb_teams"
    return "combos"


def _event_to_fixture_payload(
    event: Dict[str, Any],
    league: FootballLeague,
    prices: Dict[str, float],
    standings: Dict[str, Dict[str, Any]],
    *,
    source: str = "betway_za",
    bookmaker: str = "Market",
) -> Dict[str, Any]:
    cfg = LEAGUE_CONFIG[league]
    home_name = str(event.get("homeTeam") or "")
    away_name = str(event.get("awayTeam") or "")
    status = _fixture_status(event)
    hs, as_ = _score_pair(event)
    kickoff_iso = _epoch_to_iso(event.get("expectedStartEpoch"))

    # Calibrated empirical-Bayes strengths + dynamic per-league avg goals.
    home_strength, away_strength, strength_meta = _compute_strengths_with_meta(
        standings, home_name, away_name, league
    )
    strength_quality = str(strength_meta["strengthQuality"])
    league_avg_goals = float(strength_meta["leagueAvgGoals"])
    home_advantage = 1.12 if league == FootballLeague.UCL else 1.15
    gs = event.get("gameStateTimeScore") or {}
    phase = str(gs.get("state") or "")
    fixture_model = Fixture(
        fixture_id=str(event.get("eventId") or ""),
        league=league,
        home_team=home_name,
        away_team=away_name,
        kickoff_iso=kickoff_iso,
        home_strength=home_strength,
        away_strength=away_strength,
        league_avg_goals=league_avg_goals,
        home_advantage=home_advantage,
        dixon_coles_rho=-0.05,
        is_live=status == "live",
        minute=_minute_from_state(event) if status == "live" else (90 if status == "finished" else 0),
        home_score=hs or 0,
        away_score=as_ or 0,
    )
    lam_h, lam_a = expected_goals(
        home=fixture_model.home_strength,
        away=fixture_model.away_strength,
        league_avg_goals=fixture_model.league_avg_goals,
        home_advantage=fixture_model.home_advantage,
    )
    grid = remaining_time_score_matrix(
        lam_h,
        lam_a,
        minute=fixture_model.minute,
        home_score=fixture_model.home_score,
        away_score=fixture_model.away_score,
        is_live=fixture_model.is_live,
        rho=fixture_model.dixon_coles_rho,
    )
    model_markets = _attach_book_quotes_to_model_markets(
        derived_markets(grid, lam_h, lam_a), prices
    )

    book_margins = _compute_book_margins(_canonical_price_map(prices))
    market_odds = MarketOdds(prices=_market_prices_to_odds(prices), bookmaker=bookmaker)
    evaluations = evaluate_fixture(fixture_model, market_odds) if market_odds.prices else []
    edges: List[Dict[str, Any]] = []
    for ev in evaluations:
        edge_pct = round(ev.edge * 100, 2)
        is_unmatched = strength_quality != "matched_both"
        is_extreme = edge_pct >= _OUTLIER_KELLY_CUTOFF_PCT
        is_outlier = is_unmatched or edge_pct >= _OUTLIER_EDGE_FLAG_PCT
        # Zero Kelly on unmatched/partial clubs or extreme >=18% outliers so
        # noisy estimates never recommend max-stake positions.
        safe_kelly = 0.0 if (is_unmatched or is_extreme) else ev.kelly_fraction
        margin_group = _EDGE_MARGIN_GROUP.get(ev.market.value)
        edges.append(
            {
                "market": ev.market.value,
                "market_key": _format_market_key(ev.market.value),
                "category": _market_category(ev.market.value),
                "bookmaker": ev.bookmaker,
                "book_odds": ev.book_odds,
                "book_margin_pct": book_margins.get(margin_group) if margin_group else None,
                "fair_odds": ev.fair_odds,
                "fair_prob": ev.fair_prob,
                "implied_prob": ev.implied_prob,
                "edge": ev.edge,
                "edge_pct": edge_pct,
                "expected_value": ev.expected_value,
                "kelly_fraction": safe_kelly,
                "confidence": ev.confidence.value,
                "outlier_flag": is_outlier,
                "strength_quality": strength_quality,
            }
        )

    best = _pick_best_edge(edges)
    best_edge_pct = float(best.get("edge_pct") or 0.0) if best else 0.0
    outlier_flag = bool(
        strength_quality != "matched_both" or best_edge_pct >= _OUTLIER_EDGE_FLAG_PCT
    )
    quality_note = strength_meta.get("qualityNote")
    if not quality_note and best_edge_pct >= _OUTLIER_EDGE_FLAG_PCT:
        quality_note = "Large raw edge (≥15%) — verify team news & lineups before staking."

    def q(price: Optional[float]) -> Dict[str, Any]:
        p = float(price) if price and price > 1.01 else None
        return {"current": p, "previous": p, "direction": "flat", "changedAt": 0}

    # Team identity: reuse resolved standings rows so logos match aliased clubs too.
    home_row = strength_meta.get("homeRow") or _resolve_standings_row(standings, home_name) or {}
    away_row = strength_meta.get("awayRow") or _resolve_standings_row(standings, away_name) or {}

    def _logo_from_standings(name: str) -> Optional[str]:
        """Best-effort logo fallback when the primary row match has no logo."""
        row = _resolve_standings_row(standings, name) or {}
        logo = row.get("logo")
        if isinstance(logo, str) and logo.strip():
            return logo.strip()
        norm = _norm_name(name)
        alias = _CLUB_ALIASES.get(norm)
        candidates = {norm}
        if alias:
            candidates.add(_norm_name(alias))
        for cand in list(candidates):
            for token in cand.split():
                if len(token) >= 4:
                    candidates.add(token)
        best_logo: Optional[str] = None
        best_score = 0.0
        for row in standings.values():
            row_logo = row.get("logo")
            if not isinstance(row_logo, str) or not row_logo.strip():
                continue
            row_names = [
                str(row.get("team") or ""),
                str(row.get("team_short") or ""),
                str(row.get("displayName") or ""),
                str(row.get("name") or ""),
                str(row.get("abbreviation") or ""),
            ]
            for rn in row_names:
                rn_norm = _norm_name(rn)
                if not rn_norm:
                    continue
                score = 0.0
                if rn_norm in candidates or any(c and (c == rn_norm or c in rn_norm or rn_norm in c) for c in candidates):
                    score = 0.9
                else:
                    score = SequenceMatcher(None, norm, rn_norm).ratio()
                if score > best_score:
                    best_score = score
                    best_logo = row_logo.strip()
        return best_logo if best_score >= 0.72 else None

    def team_payload(name: str, row: Dict[str, Any]) -> Dict[str, Any]:
        logo = row.get("logo")
        if not isinstance(logo, str) or not logo.strip():
            logo = _logo_from_standings(name)
        code = str(row.get("abbreviation") or _team_code(name))
        return {
            "name": name,
            "code": code,
            "primaryColor": "#334155",
            "accentColor": "#94a3b8",
            "logoUrl": logo,
        }

    return {
        "id": str(event.get("eventId") or ""),
        "league": league.value,
        "leagueLabel": cfg["label"],
        "leagueShort": cfg["short"],
        "country": cfg["country"],
        "home": team_payload(home_name, home_row),
        "away": team_payload(away_name, away_row),
        "kickoff": kickoff_iso,
        "kickoffDisplay": datetime.fromisoformat(kickoff_iso.replace("Z", "+00:00")).strftime("%a %d %b %Y · %H:%M UTC"),
        "bookmaker": bookmaker,
        "status": status,
        "phase": phase,
        "isLive": status == "live",
        "isFinished": status == "finished",
        "minute": fixture_model.minute,
        "score": {"home": hs, "away": as_},
        "markets": {
            "home": q(prices.get("home")),
            "draw": q(prices.get("draw")),
            "away": q(prices.get("away")),
            "over25": q(prices.get("over25")),
            "under25": q(prices.get("under25")),
            "bttsYes": q(prices.get("btts_yes")),
            "bttsNo": q(prices.get("btts_no")),
        },
        "bestEdge": best,
        "edges": edges,
        "modelMeta": {
            "lambdaHome": round(lam_h, 2),
            "lambdaAway": round(lam_a, 2),
            "leagueAvgGoals": league_avg_goals,
            "homeAdvantage": home_advantage,
            "strengthQuality": strength_quality,
            "homePlayed": strength_meta["homePlayed"],
            "awayPlayed": strength_meta["awayPlayed"],
            "outlierFlag": outlier_flag,
            "qualityNote": quality_note,
            "isLiveConditioned": status == "live",
        },
        "modelMarkets": model_markets,
        "source": source,
    }


async def fetch_league_snapshot(
    client: httpx.AsyncClient,
    league: FootballLeague,
    *,
    include_prices: bool = True,
    standings: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    cfg = LEAGUE_CONFIG[league]
    events: List[Dict[str, Any]] = []
    za_error = None
    try:
        events = await fetch_za_league_events(client, league)
    except Exception as exc:
        za_error = exc
        logger.warning("ZA feed failed for %s: %r", league.value, exc)
    if standings is None:
        standings = await fetch_espn_standings(client, league)

    # Fallback 1+2: ZA blocked from cloud egress. Fetch Global (real odds,
    # but only its featured schedule subset) and ESPN (fuller real fixture
    # schedule, no odds), then merge them so the HUD keeps the full 150+
    # fixture list AND real odds on every fixture Global prices.
    if not events:
        global_snap: Optional[Dict[str, Any]] = None
        espn_snap: Optional[Dict[str, Any]] = None
        try:
            global_snap = await fetch_global_league_snapshot(client, league, standings)
        except Exception as exc:
            logger.warning("Global fallback failed for %s: %r", league.value, exc)
        try:
            espn_snap = await fetch_espn_league_snapshot(client, league, standings)
        except Exception as exc:
            logger.warning("ESPN fixtures fallback failed for %s: %r", league.value, exc)
        merged_snap: Optional[Dict[str, Any]] = None
        if global_snap and espn_snap:
            merged_snap = _merge_global_and_espn_snapshots(global_snap, espn_snap)
        elif global_snap and global_snap.get("fixtures"):
            merged_snap = dict(global_snap)
            merged_snap["source"] = "betway_global+espn_standings"
        elif espn_snap and espn_snap.get("fixtures"):
            merged_snap = espn_snap
        if merged_snap and merged_snap.get("fixtures"):
            if za_error:
                merged_snap = dict(merged_snap)
                merged_snap["za_error"] = str(za_error)
            return merged_snap
        if za_error:
            raise za_error

    # Price only scheduled/live events (finished have empty EMOP markets).
    price_ids: List[int] = []
    for ev in events:
        status = _fixture_status(ev)
        if status in {"scheduled", "live"}:
            try:
                price_ids.append(int(ev.get("eventId")))
            except Exception:
                pass
    # Limit to nearest 40 to control request volume.
    price_ids = price_ids[:40]
    prices_map: Dict[str, Dict[str, float]] = {}
    if include_prices and price_ids:
        prices_map = await fetch_za_emop_prices(client, price_ids)

    fixtures: List[Dict[str, Any]] = []
    for ev in events:
        eid = str(ev.get("eventId") or "")
        if not ev.get("homeTeam") or not ev.get("awayTeam") or ev.get("isOutright"):
            continue
        fixtures.append(_event_to_fixture_payload(ev, league, prices_map.get(eid, {}), standings))

    # Sort: live first, then scheduled by kickoff asc, then finished by kickoff desc.
    def sort_key(f: Dict[str, Any]) -> Tuple[int, str]:
        st = f.get("status")
        ko = str(f.get("kickoff") or "")
        if st == "live":
            return (0, ko)
        if st == "scheduled":
            return (1, ko)
        return (2, "~" + ko)  # finished later in list

    fixtures.sort(key=sort_key)
    return {
        "league": league.value,
        "label": cfg["label"],
        "short": cfg["short"],
        "country": cfg["country"],
        "fixtures": fixtures,
        "count": len(fixtures),
        "source": "betway_za+espn_standings",
        "fetched_at": _now_iso(),
    }


async def fetch_all_fixtures(
    leagues: Optional[List[FootballLeague]] = None,
    *,
    include_prices: bool = True,
) -> Dict[str, Any]:
    leagues = leagues or DEFAULT_LEAGUES
    cache_key = "fixtures:" + ",".join(l.value for l in leagues) + f":p={int(include_prices)}"
    cached = _cache_get(cache_key, ttl=_CACHE_TTL_SECONDS)
    if cached is not None:
        return cached

    timeout = httpx.Timeout(20.0, connect=10.0)
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        # Fetch standings in parallel (small number of leagues).
        standings_results = await asyncio.gather(
            *[fetch_espn_standings(client, lg) for lg in leagues],
            return_exceptions=True,
        )
        standings_by_league: Dict[FootballLeague, Dict[str, Dict[str, Any]]] = {}
        for lg, res in zip(leagues, standings_results):
            standings_by_league[lg] = res if isinstance(res, dict) else {}

        # Fetch league events sequentially to be gentle (avoid 403 bursts).
        snapshots: List[Dict[str, Any]] = []
        for lg in leagues:
            try:
                snap = await fetch_league_snapshot(
                    client, lg, include_prices=include_prices, standings=standings_by_league.get(lg, {})
                )
                snapshots.append(snap)
            except Exception as exc:
                logger.warning("League snapshot failed for %s: %r", lg.value, exc)
                cfg = LEAGUE_CONFIG[lg]
                snapshots.append({
                    "league": lg.value,
                    "label": cfg["label"],
                    "short": cfg["short"],
                    "country": cfg["country"],
                    "fixtures": [],
                    "count": 0,
                    "error": str(exc),
                    "source": "betway_za+espn_standings",
                    "fetched_at": _now_iso(),
                })

    # Flatten fixtures for HUD convenience.
    all_fixtures: List[Dict[str, Any]] = []
    for snap in snapshots:
        for f in snap.get("fixtures", []):
            all_fixtures.append(f)

    # Global sort: live first, then scheduled by kickoff asc (soonest/upcoming),
    # then finished by kickoff desc. Keeps "current month then next" ordering.
    def _global_fixture_sort_key(f: Dict[str, Any]) -> Tuple[int, str]:
        st = f.get("status")
        ko = str(f.get("kickoff") or "")
        if st == "live":
            return (0, ko)
        if st == "scheduled":
            return (1, ko)
        return (2, "~" + ko)

    all_fixtures.sort(key=_global_fixture_sort_key)

    payload = {
        "ok": True,
        "leagues": snapshots,
        "fixtures": all_fixtures,
        "count": len(all_fixtures),
        "sources": sorted({str(s.get("source") or "") for s in snapshots if s.get("source")}),
        "fetched_at": _now_iso(),
    }
    _cache_set(cache_key, payload)
    return payload


# ── Match Center (ESPN summary: stats / timeline / lineups / recent H2H) ────

_ESPN_SUMMARY_TTL_SECONDS = 60.0
_ESPN_MATCH_ID_TTL_SECONDS = 300.0


def _espn_event_team_names(ev: Dict[str, Any]) -> Tuple[str, str]:
    comps = ev.get("competitions") or []
    comp = comps[0] if comps else {}
    home = away = ""
    for c in (comp.get("competitors") or []):
        team = c.get("team") or {}
        name = str(team.get("displayName") or team.get("shortDisplayName") or team.get("name") or "")
        if c.get("homeAway") == "home":
            home = name
        elif c.get("homeAway") == "away":
            away = name
    if (not home or not away) and " at " in str(ev.get("name") or ""):
        a, h = str(ev.get("name")).split(" at ", 1)
        away = away or a.strip()
        home = home or h.strip()
    return home, away


def _espn_competitor(ev: Dict[str, Any], side: str) -> Dict[str, Any]:
    comps = ev.get("competitions") or []
    comp = comps[0] if comps else {}
    for c in (comp.get("competitors") or []):
        if c.get("homeAway") == side:
            return c
    return {}


async def resolve_espn_event_id(
    client: httpx.AsyncClient,
    league: FootballLeague,
    home: str,
    away: str,
    kickoff_iso: str = "",
) -> Optional[str]:
    """Resolve a Betway fixture to an ESPN event id (name+date match)."""
    cfg = LEAGUE_CONFIG[league]
    slug = cfg["espn"]
    norm_h, norm_a = _team_match_norm(home), _team_match_norm(away)
    cache_key = f"espn-id:{slug}:{norm_h}:{norm_a}:{(kickoff_iso or '')[:10]}"
    cached = _cache_get(cache_key, ttl=_ESPN_MATCH_ID_TTL_SECONDS)
    if cached is not None:
        return cached or None

    # Search the kickoff date (UTC) and +/- 1 day for timezone edge cases.
    dates: List[str] = []
    try:
        base = datetime.fromisoformat(str(kickoff_iso).replace("Z", "+00:00")).date()
        from datetime import timedelta
        for delta in (0, -1, 1):
            dates.append((base + timedelta(days=delta)).strftime("%Y%m%d"))
    except Exception:
        dates.append(datetime.now(timezone.utc).strftime("%Y%m%d"))

    best_id: Optional[str] = None
    best_score = 0.0
    for d in dates:
        for ev in await fetch_espn_scoreboard(client, league, d):
            eh, ea = _espn_event_team_names(ev)
            sh = _team_similarity(home, eh)
            sa = _team_similarity(away, ea)
            score = (sh + sa) / 2.0
            # also accept swapped in rare data quirks? no - keep strict
            if score > best_score:
                best_score = score
                best_id = str(ev.get("id") or "") or None
    # Require a reasonable match.
    if best_score < 0.45:
        best_id = None
    _cache_set(cache_key, best_id or "")
    return best_id


async def fetch_espn_summary(
    client: httpx.AsyncClient,
    league: FootballLeague,
    espn_event_id: str,
) -> Dict[str, Any]:
    cfg = LEAGUE_CONFIG[league]
    slug = cfg["espn"]
    cache_key = f"espn-summary:{slug}:{espn_event_id}"
    cached = _cache_get(cache_key, ttl=_ESPN_SUMMARY_TTL_SECONDS)
    if cached is not None:
        return cached
    url = f"{ESPN_BASE}/site/v2/sports/soccer/{slug}/summary"
    data = await _get_json(client, url, params={"event": str(espn_event_id)})
    if not isinstance(data, dict):
        data = {}
    _cache_set(cache_key, data)
    return data


def _parse_clock_minute(ev: Dict[str, Any]) -> int:
    clock = ev.get("clock") or {}
    dv = str(clock.get("displayValue") or "")
    # "45'+2'" / "90'+7'" / "12'"
    m = re.search(r"(\d+)", dv)
    if not m:
        try:
            v = float(clock.get("value") or 0)
            return int(v / 60) if v > 120 else int(v)
        except Exception:
            return 0
    minute = int(m.group(1))
    plus = re.search(r"\+\s*(\d+)", dv)
    if plus:
        minute = minute + int(plus.group(1))
    return minute


def _map_espn_key_event(ev: Dict[str, Any], home_name: str, away_name: str, home_espn_id: str, away_espn_id: str) -> Optional[Dict[str, Any]]:
    type_obj = ev.get("type") or {}
    type_text = str(type_obj.get("text") or type_obj.get("type") or "")
    lower = type_text.lower()
    side = None
    team_id = str((ev.get("team") or {}).get("id") or "")
    if team_id and team_id == home_espn_id:
        side = "home"
    elif team_id and team_id == away_espn_id:
        side = "away"
    else:
        # fallback by displayName
        tname = _norm_name(str((ev.get("team") or {}).get("displayName") or ""))
        if tname and tname == _norm_name(home_name):
            side = "home"
        elif tname and tname == _norm_name(away_name):
            side = "away"
    if side is None:
        side = "home"

    participants = ev.get("participants") or []
    player = ""
    assist = ""
    if participants:
        p0 = participants[0] or {}
        player = str(((p0.get("athlete") or {}).get("displayName")) or p0.get("displayName") or "")
        if len(participants) > 1:
            p1 = participants[1] or {}
            assist = str(((p1.get("athlete") or {}).get("displayName")) or p1.get("displayName") or "")

    minute = _parse_clock_minute(ev)
    eid = str(ev.get("id") or f"{minute}-{side}-{lower}-{player}")

    if "goal" in lower and "own goal" in lower:
        return {"id": eid, "minute": minute, "side": side, "type": "goal", "player": player or "Own goal", "detail": type_text, "goalType": "own_goal", "assist": assist or None}
    if "penalty" in lower and ("scored" in lower or "goal" in lower):
        return {"id": eid, "minute": minute, "side": side, "type": "goal", "player": player or "Penalty", "detail": type_text, "goalType": "penalty", "assist": assist or None}
    if lower.startswith("goal") or ("goal" in lower and "disallowed" not in lower and "cancelled" not in lower):
        return {"id": eid, "minute": minute, "side": side, "type": "goal", "player": player or "Goal", "detail": type_text, "goalType": "open_play", "assist": assist or None}
    if "yellow" in lower:
        return {"id": eid, "minute": minute, "side": side, "type": "yellow", "player": player or "Yellow card", "detail": type_text}
    if "red" in lower:
        return {"id": eid, "minute": minute, "side": side, "type": "red", "player": player or "Red card", "detail": type_text}
    if "substitution" in lower:
        detail = type_text
        if player and assist:
            detail = f"Out: {assist} · In: {player}" if "in" in lower or True else detail
        return {"id": eid, "minute": minute, "side": side, "type": "sub", "player": player or "Substitution", "detail": detail, "assist": assist or None}
    # ignore kickoff/period markers in timeline list shown as cards? keep major ones out
    return None


def _stat_value(stats: List[Dict[str, Any]], *names: str) -> Optional[float]:
    wanted = {n.lower() for n in names}
    for s in stats:
        name = str(s.get("name") or "").lower()
        if name in wanted:
            val = s.get("value")
            if val is None:
                dv = str(s.get("displayValue") or "").replace("%", "").strip()
                try:
                    val = float(dv)
                except Exception:
                    val = None
            try:
                return float(val) if val is not None else None
            except Exception:
                return None
    return None


def _normalize_match_stats(summary: Dict[str, Any]) -> Dict[str, Any]:
    box = summary.get("boxscore") or {}
    teams = box.get("teams") or []
    home_stats: List[Dict[str, Any]] = []
    away_stats: List[Dict[str, Any]] = []
    # order in summary isn't guaranteed; caller maps by team ids, but easier: use rosters/header order
    header = (((summary.get("header") or {}).get("competitions") or [{}])[0])
    comps = header.get("competitors") or []
    home_id = away_id = ""
    for c in comps:
        if c.get("homeAway") == "home":
            home_id = str((c.get("team") or {}).get("id") or c.get("id") or "")
        elif c.get("homeAway") == "away":
            away_id = str((c.get("team") or {}).get("id") or c.get("id") or "")
    for t in teams:
        tid = str((t.get("team") or {}).get("id") or "")
        stats = t.get("statistics") or []
        if tid and tid == home_id:
            home_stats = stats
        elif tid and tid == away_id:
            away_stats = stats
    # fallback to positional order
    if not home_stats and not away_stats and len(teams) >= 2:
        home_stats = teams[0].get("statistics") or []
        away_stats = teams[1].get("statistics") or []

    def row(label: str, *names: str) -> Dict[str, Any]:
        hv = _stat_value(home_stats, *names)
        av = _stat_value(away_stats, *names)
        return {"label": label, "home": hv, "away": av}

    rows = [
        row("Possession (%)", "possessionPct", "possession"),
        row("Shots", "totalShots", "shots"),
        row("Shots on target", "shotsOnTarget"),
        row("Fouls", "foulsCommitted", "fouls"),
        row("Corners", "wonCorners", "corners"),
        row("Saves", "saves"),
        row("Yellow cards", "yellowCards"),
        row("Red cards", "redCards"),
        row("Offsides", "offsides"),
    ]
    # keep only rows with any real value
    rows = [r for r in rows if r["home"] is not None or r["away"] is not None]
    return {
        "rows": rows,
        "possession": [
            int(_stat_value(home_stats, "possessionPct", "possession") or 0),
            int(_stat_value(away_stats, "possessionPct", "possession") or 0),
        ],
    }


def _normalize_lineups(summary: Dict[str, Any], home_name: str, away_name: str) -> Dict[str, Any]:
    rosters = summary.get("rosters") or []
    header = (((summary.get("header") or {}).get("competitions") or [{}])[0])
    comps = header.get("competitors") or []
    home_id = away_id = ""
    for c in comps:
        if c.get("homeAway") == "home":
            home_id = str((c.get("team") or {}).get("id") or c.get("id") or "")
        elif c.get("homeAway") == "away":
            away_id = str((c.get("team") or {}).get("id") or c.get("id") or "")

    def map_roster(roster: Dict[str, Any]) -> Dict[str, Any]:
        formation = str(roster.get("formation") or "-")
        players = roster.get("roster") or []
        starters = []
        bench = []
        for p in players:
            athlete = p.get("athlete") or {}
            name = str(athlete.get("displayName") or athlete.get("shortName") or "")
            jersey = str(p.get("jersey") or athlete.get("jersey") or "").strip()
            try:
                number = int(jersey) if jersey else 0
            except Exception:
                number = 0
            pos = (p.get("position") or {}).get("abbreviation") or (p.get("position") or {}).get("displayName") or ""
            pos_u = str(pos).upper()
            if pos_u in {"G", "GK"}:
                pos_key = "GK"
            elif pos_u in {"D", "DF", "DEF", "LB", "RB", "CB", "WB"}:
                pos_key = "DEF"
            elif pos_u in {"M", "MF", "MID", "CM", "AM", "DM", "LM", "RM"}:
                pos_key = "MID"
            elif pos_u in {"F", "FW", "FWD", "ST", "CF"}:
                pos_key = "FWD"
            else:
                pos_key = "MID"
            starter = bool(p.get("starter"))
            subbed = bool(p.get("subbedOut") or p.get("subbedIn"))
            entry = {
                "number": number,
                "name": name,
                "position": pos_key,
                "isCaptain": bool(p.get("captain")),
                "subbedOffMinute": None,
            }
            if starter:
                starters.append(entry)
            else:
                bench.append({"number": number, "name": name, "position": pos_key})
        return {"formation": formation, "coach": "-", "starters": starters, "bench": bench, "substitutions": []}

    out = {
        "home": {"formation": "-", "coach": "-", "starters": [], "bench": [], "substitutions": []},
        "away": {"formation": "-", "coach": "-", "starters": [], "bench": [], "substitutions": []},
    }
    for r in rosters:
        tid = str((r.get("team") or {}).get("id") or "")
        tname = str((r.get("team") or {}).get("displayName") or "")
        mapped = map_roster(r)
        if tid and tid == home_id:
            out["home"] = mapped
        elif tid and tid == away_id:
            out["away"] = mapped
        elif _norm_name(tname) == _norm_name(home_name):
            out["home"] = mapped
        elif _norm_name(tname) == _norm_name(away_name):
            out["away"] = mapped
    # positional fallback
    if out["home"]["formation"] == "-" and out["away"]["formation"] == "-" and len(rosters) >= 2:
        out["home"] = map_roster(rosters[0])
        out["away"] = map_roster(rosters[1])
    return out


def _normalize_match_center(summary: Dict[str, Any], league: FootballLeague, home_name: str, away_name: str) -> Dict[str, Any]:
    header = (((summary.get("header") or {}).get("competitions") or [{}])[0])
    comps = header.get("competitors") or []
    home_id = away_id = ""
    for c in comps:
        tid = str((c.get("team") or {}).get("id") or c.get("id") or "")
        if c.get("homeAway") == "home":
            home_id = tid
        elif c.get("homeAway") == "away":
            away_id = tid

    events_raw = summary.get("keyEvents") or []
    events: List[Dict[str, Any]] = []
    for ev in events_raw:
        mapped = _map_espn_key_event(ev, home_name, away_name, home_id, away_id)
        if mapped:
            events.append(mapped)
    events.sort(key=lambda e: (int(e.get("minute") or 0), str(e.get("id") or "")))

    # H2H / recent meetings (best-effort; ESPN varies between seasonseries and headToHead)
    recent: List[Dict[str, Any]] = []
    seen_h2h: set[tuple[str, str, str]] = set()

    def _append_h2h_event(ev_obj: Dict[str, Any], default_comp: str) -> None:
        if not isinstance(ev_obj, dict):
            return
        comps2 = (ev_obj.get("competitions") or [{}])[0]
        competitors = comps2.get("competitors") or []
        h = a = ""
        hs_val: Optional[int] = None
        as_val: Optional[int] = None
        for c in competitors:
            nm = str((c.get("team") or {}).get("displayName") or (c.get("team") or {}).get("name") or "")
            sc_int = _extract_espn_score(c.get("score"))
            if c.get("homeAway") == "home":
                h, hs_val = nm, sc_int
            else:
                a, as_val = nm, sc_int
        if not (h and a):
            return
        dt = str(ev_obj.get("date") or "")[:10]
        key = (dt, _norm_name(h), _norm_name(a))
        if key in seen_h2h:
            return
        seen_h2h.add(key)
        league_obj = ev_obj.get("league") or {}
        comp_name = str(league_obj.get("abbreviation") or league_obj.get("name") or default_comp)
        recent.append({
            "date": dt,
            "competition": comp_name,
            "home": h,
            "away": a,
            "score": f"{hs_val}-{as_val}" if hs_val is not None and as_val is not None else "-",
        })

    for s in (summary.get("seasonseries") or []):
        if not isinstance(s, dict):
            continue
        comp_label = str(s.get("summary") or s.get("name") or league.value)
        for e in (s.get("events") or []):
            _append_h2h_event(e, comp_label)

    raw_h2h = summary.get("headToHead")
    if isinstance(raw_h2h, dict):
        h2h_items = raw_h2h.get("events") or raw_h2h.get("games") or []
        for e in h2h_items:
            _append_h2h_event(e, league.value)
    elif isinstance(raw_h2h, list):
        for item in raw_h2h:
            if isinstance(item, dict) and ("events" in item or "games" in item):
                comp_label = str(item.get("summary") or item.get("name") or league.value)
                for e in (item.get("events") or item.get("games") or []):
                    _append_h2h_event(e, comp_label)
            else:
                _append_h2h_event(item, league.value)

    recent.sort(key=lambda r: r.get("date") or "", reverse=True)

    game_info = summary.get("gameInfo") or {}
    venue = (game_info.get("venue") or {}).get("fullName") or ""
    attendance = game_info.get("attendance")
    officials = game_info.get("officials") or []
    referee = ""
    for o in officials:
        if "referee" in str(o.get("position") or {}).get("name", "").lower() or not referee:
            referee = str((o.get("displayName") or ""))
            if "referee" in str(o.get("position") or {}).get("name", "").lower():
                break

    stats = _normalize_match_stats(summary)
    lineups = _normalize_lineups(summary, home_name, away_name)

    h2h_home_wins = h2h_draws = h2h_away_wins = 0
    h2h_goals = 0
    h2h_btts = 0
    h2h_scored = 0
    norm_home = _norm_name(home_name)
    for m in recent:
        sc = str(m.get("score") or "")
        parts = re.match(r"^\s*(\d+)\s*[-–]\s*(\d+)\s*$", sc)
        if not parts:
            continue
        sh, sa = int(parts.group(1)), int(parts.group(2))
        h2h_scored += 1
        h2h_goals += sh + sa
        if sh > 0 and sa > 0:
            h2h_btts += 1
        is_same_order = _norm_name(str(m.get("home") or "")) == norm_home
        if sh == sa:
            h2h_draws += 1
        elif (sh > sa and is_same_order) or (sa > sh and not is_same_order):
            h2h_home_wins += 1
        else:
            h2h_away_wins += 1

    return {
        "ok": True,
        "source": "espn_summary",
        "espnEventId": str((((summary.get("header") or {}).get("id")) or "")),
        "stats": stats,
        "events": events,
        "lineups": lineups,
        "h2h": {
            "homeWins": h2h_home_wins,
            "draws": h2h_draws,
            "awayWins": h2h_away_wins,
            "avgGoals": round(h2h_goals / h2h_scored, 2) if h2h_scored else None,
            "bttsPct": round((h2h_btts / h2h_scored) * 100) if h2h_scored else None,
            "recent": recent[:10],
        },
        "matchInfo": {
            "venue": venue or None,
            "referee": referee or None,
            "attendance": attendance,
        },
    }


async def fetch_match_center(
    league: FootballLeague,
    home: str,
    away: str,
    kickoff_iso: str = "",
) -> Dict[str, Any]:
    """Resolve ESPN summary for a fixture and return normalized match-center data."""
    timeout = httpx.Timeout(20.0, connect=10.0)
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        espn_event_id = await resolve_espn_event_id(client, league, home, away, kickoff_iso)
        if not espn_event_id:
            return {"ok": False, "source": "espn_summary", "error": "Match not found in ESPN feed for this fixture."}
        summary = await fetch_espn_summary(client, league, espn_event_id)
        mc = _normalize_match_center(summary, league, home, away)

        if not (mc.get("h2h") or {}).get("recent"):
            header_comp = (((summary.get("header") or {}).get("competitions") or [{}])[0])
            home_id = away_id = ""
            for c in (header_comp.get("competitors") or []):
                tid = str((c.get("team") or {}).get("id") or c.get("id") or "").strip()
                if c.get("homeAway") == "home":
                    home_id = tid
                elif c.get("homeAway") == "away":
                    away_id = tid
            if home_id and away_id:
                h_res, a_res = await asyncio.gather(
                    fetch_espn_team_schedule(client, league, home_id, home),
                    fetch_espn_team_schedule(client, league, away_id, away),
                    return_exceptions=True,
                )
                h_matches = h_res if isinstance(h_res, list) else []
                a_matches = a_res if isinstance(a_res, list) else []
                h2h = _extract_h2h_from_schedules(h_matches, a_matches, home, away)
                if not h2h.get("recent"):
                    year_match = re.match(r"^(\d{4})", str(kickoff_iso or ""))
                    base_year = int(year_match.group(1)) if year_match else datetime.now(timezone.utc).year
                    prior_season = base_year - 1
                    hp_res, ap_res = await asyncio.gather(
                        fetch_espn_team_schedule(client, league, home_id, home, season=prior_season),
                        fetch_espn_team_schedule(client, league, away_id, away, season=prior_season),
                        return_exceptions=True,
                    )
                    h_prev = hp_res if isinstance(hp_res, list) else []
                    a_prev = ap_res if isinstance(ap_res, list) else []
                    h2h = _extract_h2h_from_schedules(
                        [*h_matches, *h_prev], [*a_matches, *a_prev], home, away
                    )
                if h2h.get("recent"):
                    mc["h2h"] = h2h

        return mc


async def fetch_recent_results(
    leagues: Optional[List[FootballLeague]] = None,
    *,
    days_back: int = 5,
) -> Dict[str, Any]:
    leagues = leagues or DEFAULT_LEAGUES
    days_back = max(1, min(days_back, 10))
    cache_key = f"results:{','.join(l.value for l in leagues)}:{days_back}"
    cached = _cache_get(cache_key, ttl=_CACHE_TTL_SECONDS)
    if cached is not None:
        return cached

    # Build list of dates (UTC) to query ESPN scoreboard (single-day endpoint works).
    from datetime import timedelta

    today = datetime.now(timezone.utc).date()
    dates = [(today - timedelta(days=i)).strftime("%Y%m%d") for i in range(0, days_back)]

    timeout = httpx.Timeout(20.0, connect=10.0)
    results: List[Dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        # Limit concurrency to avoid 403.
        sem = asyncio.Semaphore(4)

        async def one(league: FootballLeague, date_str: str) -> List[Dict[str, Any]]:
            async with sem:
                events = await fetch_espn_scoreboard(client, league, date_str)
            out = []
            for ev in events:
                row = _espn_event_to_result(ev, league)
                if row:
                    out.append(row)
            return out

        tasks = [one(lg, d) for lg in leagues for d in dates]
        chunks = await asyncio.gather(*tasks, return_exceptions=True)
        for chunk in chunks:
            if isinstance(chunk, list):
                results.extend(chunk)

    # Dedupe by id, sort newest first.
    seen: set[str] = set()
    deduped: List[Dict[str, Any]] = []
    for r in results:
        rid = str(r.get("id") or "")
        key = rid or f"{r.get('league')}|{r.get('home',{}).get('name')}|{r.get('away',{}).get('name')}|{r.get('dateLabel')}"
        if key in seen:
            continue
        seen.add(key)
        deduped.append(r)
    deduped.sort(key=lambda x: str(x.get("dateLabel") or ""), reverse=True)

    payload = {
        "ok": True,
        "results": deduped[:120],
        "count": len(deduped[:120]),
        "sources": ["espn_scoreboard"],
        "fetched_at": _now_iso(),
    }
    _cache_set(cache_key, payload)
    return payload


async def fetch_standings_payload(leagues: Optional[List[FootballLeague]] = None) -> Dict[str, Any]:
    leagues = leagues or DEFAULT_LEAGUES
    cache_key = "standings_payload:" + ",".join(l.value for l in leagues)
    cached = _cache_get(cache_key, ttl=_STANDINGS_TTL_SECONDS)
    if cached is not None:
        return cached

    timeout = httpx.Timeout(20.0, connect=10.0)
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        rows = await asyncio.gather(*[fetch_espn_standings(client, lg) for lg in leagues], return_exceptions=True)

    out = []
    for lg, res in zip(leagues, rows):
        cfg = LEAGUE_CONFIG[lg]
        table_rows = []
        if isinstance(res, dict):
            for r in res.values():
                played = _safe_int(r.get("gamesPlayed"), 0)
                gf = _safe_int(r.get("pointsFor"), 0)
                ga = _safe_int(r.get("pointsAgainst"), 0)
                table_rows.append({
                    "pos": _safe_int(r.get("rank"), 0),
                    "team": {
                        "name": r.get("team"),
                        "code": r.get("abbreviation") or _team_code(str(r.get("team") or "")),
                        "espnTeamId": r.get("teamId"),
                        "logoUrl": r.get("logo"),
                        "primaryColor": "#334155",
                        "accentColor": "#94a3b8",
                    },
                    "played": played,
                    "won": _safe_int(r.get("wins"), 0),
                    "drawn": _safe_int(r.get("ties"), 0),
                    "lost": _safe_int(r.get("losses"), 0),
                    "gf": gf,
                    "ga": ga,
                    "gd": _safe_int(r.get("pointDifferential"), gf - ga),
                    "pts": _safe_int(r.get("points"), 0),
                    "note": r.get("note"),
                })
            table_rows.sort(key=lambda x: (x["pos"] if x["pos"] else 999))
        out.append({
            "league": lg.value,
            "label": cfg["label"],
            "short": cfg["short"],
            "table": table_rows,
        })

    payload = {"ok": True, "standings": out, "sources": ["espn_standings"], "fetched_at": _now_iso()}
    _cache_set(cache_key, payload)
    return payload


# ── Team Form, Streaks & Schedule-Based H2H (ESPN team schedules) ───────────

_TEAM_SCHEDULE_TTL_SECONDS = 1200.0
_TEAM_FORM_MAX_PAIRS = 16


def _extract_espn_score(raw: Any) -> Optional[int]:
    """Parse ESPN score values that may be scalar strings, numbers, or dicts."""
    if raw is None or raw == "":
        return None
    val = raw.get("value") if isinstance(raw, dict) else raw
    if val is None or val == "":
        return None
    try:
        return int(round(float(val)))
    except (TypeError, ValueError):
        return None


def _match_standing_row_by_name(
    standings: Dict[str, Dict[str, Any]], team_name: str
) -> Optional[Dict[str, Any]]:
    norm = _norm_name(team_name)
    if not norm:
        return None
    if norm in standings:
        return standings[norm]
    best_row: Optional[Dict[str, Any]] = None
    best_score = 0.0
    for key, row in standings.items():
        if norm in key or key in norm:
            score = 0.88 + min(len(norm), len(key)) / max(len(norm), len(key), 1) * 0.1
        else:
            score = SequenceMatcher(None, norm, key).ratio()
        if score > best_score:
            best_score = score
            best_row = row
    return best_row if best_score >= 0.72 else None


def _names_match_club(a: str, b: str) -> bool:
    na, nb = _norm_name(a), _norm_name(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    if len(na) >= 4 and len(nb) >= 4 and (na in nb or nb in na):
        return True
    return SequenceMatcher(None, na, nb).ratio() >= 0.82


def _compute_streak(chronological_results: List[str]) -> Dict[str, Any]:
    """Compute active streak and unbeaten run from oldest->newest W/D/L list."""
    valid = [r for r in chronological_results if r in {"W", "D", "L"}]
    if not valid:
        return {"type": None, "count": 0, "unbeatenCount": 0, "label": None}
    latest = valid[-1]
    count = 0
    for r in reversed(valid):
        if r == latest:
            count += 1
        else:
            break
    unbeaten = 0
    for r in reversed(valid):
        if r in {"W", "D"}:
            unbeaten += 1
        else:
            break
    return {
        "type": latest,
        "count": count,
        "unbeatenCount": unbeaten,
        "label": f"{latest}{count}",
    }


def _parse_team_schedule_events(
    events: List[Dict[str, Any]],
    team_id: str,
    team_name: str,
    default_competition: str,
) -> List[Dict[str, Any]]:
    """Parse ESPN team schedule events into completed chronological match rows."""
    matches: List[Dict[str, Any]] = []
    target_id = str(team_id or "").strip()
    for ev in events:
        if not isinstance(ev, dict):
            continue
        comps = ev.get("competitions") or []
        if not comps:
            continue
        comp = comps[0]
        status_obj = ((comp.get("status") or {}).get("type") or {})
        state = str(status_obj.get("state") or "").lower()
        status_name = str(status_obj.get("name") or "")
        is_completed = state == "post" or status_name in {
            "STATUS_FULL_TIME",
            "STATUS_FINAL",
            "STATUS_FULL_PEN",
            "STATUS_FULL_AET",
        }
        if not is_completed:
            continue
        competitors = comp.get("competitors") or []
        home_c = next((c for c in competitors if c.get("homeAway") == "home"), None)
        away_c = next((c for c in competitors if c.get("homeAway") == "away"), None)
        if not home_c or not away_c:
            continue
        hs = _extract_espn_score(home_c.get("score"))
        as_ = _extract_espn_score(away_c.get("score"))
        if hs is None or as_ is None:
            continue
        h_team = home_c.get("team") or {}
        a_team = away_c.get("team") or {}
        h_name = str(h_team.get("displayName") or h_team.get("name") or "").strip()
        a_name = str(a_team.get("displayName") or a_team.get("name") or "").strip()
        if not h_name or not a_name:
            continue
        h_id = str(h_team.get("id") or home_c.get("id") or "").strip()
        a_id = str(a_team.get("id") or away_c.get("id") or "").strip()

        if target_id and h_id == target_id:
            is_home = True
        elif target_id and a_id == target_id:
            is_home = False
        elif _names_match_club(h_name, team_name):
            is_home = True
        elif _names_match_club(a_name, team_name):
            is_home = False
        else:
            continue

        team_score = hs if is_home else as_
        opp_score = as_ if is_home else hs
        if team_score > opp_score:
            result = "W"
        elif team_score < opp_score:
            result = "L"
        else:
            result = "D"

        iso_date = str(ev.get("date") or "")
        league_info = ev.get("league") or {}
        comp_name = str(
            league_info.get("abbreviation")
            or league_info.get("name")
            or (ev.get("season") or {}).get("displayName")
            or default_competition
        )
        matches.append({
            "id": str(ev.get("id") or ""),
            "date": iso_date[:10],
            "isoDate": iso_date,
            "competition": comp_name,
            "home": h_name,
            "away": a_name,
            "homeAway": "H" if is_home else "A",
            "opponent": a_name if is_home else h_name,
            "teamScore": team_score,
            "oppScore": opp_score,
            "score": f"{hs}-{as_}",
            "result": result,
        })

    # Deduplicate by date + teams and sort chronologically oldest -> newest.
    seen: set[tuple[str, str, str]] = set()
    unique: List[Dict[str, Any]] = []
    for m in matches:
        key = (m["date"], _norm_name(m["home"]), _norm_name(m["away"]))
        if key in seen:
            continue
        seen.add(key)
        unique.append(m)
    unique.sort(key=lambda m: m.get("isoDate") or m.get("date") or "")
    return unique


async def fetch_espn_team_schedule(
    client: httpx.AsyncClient,
    league: FootballLeague,
    team_id: str,
    team_name: str,
    season: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """Fetch and cache completed chronological results for a single ESPN club."""
    cfg = LEAGUE_CONFIG[league]
    slug = cfg["espn"]
    clean_id = str(team_id or "").strip()
    if not clean_id:
        return []
    cache_key = (
        f"team_schedule:{slug}:{clean_id}:{season}"
        if season is not None
        else f"team_schedule:{slug}:{clean_id}"
    )
    cached = _cache_get(cache_key, ttl=_TEAM_SCHEDULE_TTL_SECONDS)
    if cached is not None:
        return cached
    url = f"{ESPN_BASE}/site/v2/sports/soccer/{slug}/teams/{clean_id}/schedule"
    try:
        data = (
            await _get_json(client, url, params={"season": season})
            if season is not None
            else await _get_json(client, url)
        )
    except Exception as exc:
        logger.warning("ESPN team schedule failed for %s/%s: %r", slug, clean_id, exc)
        _cache_set(cache_key, [])
        return []
    events = list(data.get("events") or [])
    parsed = _parse_team_schedule_events(events, clean_id, team_name, cfg["label"])
    _cache_set(cache_key, parsed)
    return parsed


def _build_team_form_summary(
    matches: List[Dict[str, Any]], team_name: str, team_id: Optional[str]
) -> Dict[str, Any]:
    last5 = matches[-5:]
    streak = _compute_streak([str(m.get("result") or "") for m in matches])
    return {
        "espnTeamId": team_id,
        "team": team_name,
        "played": len(matches),
        "last5": [
            {
                "date": m["date"],
                "opponent": m["opponent"],
                "homeAway": m["homeAway"],
                "score": f"{m['teamScore']}-{m['oppScore']}",
                "result": m["result"],
                "competition": m["competition"],
            }
            for m in last5
        ],
        "streak": streak,
    }


def _extract_h2h_from_schedules(
    home_matches: List[Dict[str, Any]],
    away_matches: List[Dict[str, Any]],
    home_name: str,
    away_name: str,
) -> Dict[str, Any]:
    """Extract deduped completed H2H meetings from two teams' schedules."""
    combined: List[Dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for m in [*home_matches, *away_matches]:
        mh = str(m.get("home") or "")
        ma = str(m.get("away") or "")
        is_pair = (
            (_names_match_club(mh, home_name) and _names_match_club(ma, away_name))
            or (_names_match_club(mh, away_name) and _names_match_club(ma, home_name))
        )
        if not is_pair:
            continue
        key = (str(m.get("date") or ""), _norm_name(mh), _norm_name(ma))
        if key in seen:
            continue
        seen.add(key)
        combined.append({
            "date": str(m.get("date") or ""),
            "competition": str(m.get("competition") or ""),
            "home": mh,
            "away": ma,
            "score": str(m.get("score") or ""),
        })

    combined.sort(key=lambda r: r.get("date") or "", reverse=True)
    home_wins = draws = away_wins = 0
    total_goals = 0
    btts_hits = 0
    scored_count = 0
    for r in combined:
        parts = re.match(r"^\s*(\d+)\s*[-–]\s*(\d+)\s*$", r["score"])
        if not parts:
            continue
        sh, sa = int(parts.group(1)), int(parts.group(2))
        scored_count += 1
        total_goals += sh + sa
        if sh > 0 and sa > 0:
            btts_hits += 1
        same_order = _names_match_club(r["home"], home_name)
        if sh == sa:
            draws += 1
        elif (sh > sa and same_order) or (sa > sh and not same_order):
            home_wins += 1
        else:
            away_wins += 1

    return {
        "homeWins": home_wins,
        "draws": draws,
        "awayWins": away_wins,
        "avgGoals": round(total_goals / scored_count, 2) if scored_count else None,
        "bttsPct": round((btts_hits / scored_count) * 100) if scored_count else None,
        "recent": combined[:10],
    }


async def fetch_team_form_batch(
    pairs: List[Tuple[FootballLeague, str, str]],
) -> Dict[str, Any]:
    """Return real last-5 form, active streak, and H2H for up to 16 fixture pairs."""
    limited = pairs[:_TEAM_FORM_MAX_PAIRS]
    if not limited:
        return {
            "ok": True,
            "source": "espn_team_schedule",
            "pairs": [],
            "count": 0,
            "fetched_at": _now_iso(),
        }

    distinct_leagues = list({lg for lg, _, _ in limited})
    timeout = httpx.Timeout(20.0, connect=10.0)
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        standings_list = await asyncio.gather(
            *[fetch_espn_standings(client, lg) for lg in distinct_leagues],
            return_exceptions=True,
        )
        standings_by_league: Dict[FootballLeague, Dict[str, Dict[str, Any]]] = {}
        for lg, res in zip(distinct_leagues, standings_list):
            standings_by_league[lg] = res if isinstance(res, dict) else {}

        # Resolve team IDs and deduplicate schedule fetches.
        schedule_targets: Dict[Tuple[FootballLeague, str], str] = {}
        resolved_pairs: List[Tuple[FootballLeague, str, str, Optional[str], Optional[str]]] = []
        for lg, home_name, away_name in limited:
            table = standings_by_league.get(lg, {})
            h_row = _match_standing_row_by_name(table, home_name)
            a_row = _match_standing_row_by_name(table, away_name)
            h_id = str(h_row.get("teamId") or "") if h_row else ""
            a_id = str(a_row.get("teamId") or "") if a_row else ""
            if h_id:
                schedule_targets[(lg, h_id)] = str(h_row.get("team") or home_name) if h_row else home_name
            if a_id:
                schedule_targets[(lg, a_id)] = str(a_row.get("team") or away_name) if a_row else away_name
            resolved_pairs.append((lg, home_name, away_name, h_id or None, a_id or None))

        sem = asyncio.Semaphore(4)
        schedules: Dict[Tuple[FootballLeague, str], List[Dict[str, Any]]] = {}

        async def _load_one(lg: FootballLeague, tid: str, tname: str) -> None:
            async with sem:
                schedules[(lg, tid)] = await fetch_espn_team_schedule(client, lg, tid, tname)

        await asyncio.gather(
            *[_load_one(lg, tid, tname) for (lg, tid), tname in schedule_targets.items()],
            return_exceptions=True,
        )

    pair_results: List[Dict[str, Any]] = []
    for lg, home_name, away_name, h_id, a_id in resolved_pairs:
        h_matches = schedules.get((lg, h_id), []) if h_id else []
        a_matches = schedules.get((lg, a_id), []) if a_id else []
        pair_results.append({
            "league": lg.value,
            "homeName": home_name,
            "awayName": away_name,
            "home": _build_team_form_summary(h_matches, home_name, h_id),
            "away": _build_team_form_summary(a_matches, away_name, a_id),
            "h2h": _extract_h2h_from_schedules(h_matches, a_matches, home_name, away_name),
        })

    return {
        "ok": True,
        "source": "espn_team_schedule",
        "pairs": pair_results,
        "count": len(pair_results),
        "fetched_at": _now_iso(),
    }


# ---------------------------------------------------------------------------
# Full per-event 10-category market board (lazy-loaded on demand)
# ---------------------------------------------------------------------------

MARKET_CATEGORIES: List[Dict[str, str]] = [
    {"id": "winner", "label": "Winner"},
    {"id": "goals", "label": "Goals"},
    {"id": "teams", "label": "Teams"},
    {"id": "halves", "label": "Halves"},
    {"id": "handicaps", "label": "Handicaps"},
    {"id": "combos", "label": "Combos"},
    {"id": "scores", "label": "Scores"},
    {"id": "bookings", "label": "Bookings"},
    {"id": "corners", "label": "Corners"},
    {"id": "player_specials", "label": "Player Specials"},
]

_EVENT_MARKETS_TTL_SECONDS = 90.0


def _classify_market_category(title: str, cname: str = "") -> Tuple[str, List[str], str]:
    """Map a live market title/cname into the 10-category board + model support.

    Returns:
        (primary_category, tags, model_support) where model_support is
        'dixon_coles' for full-time score-matrix markets or 'market_only' for
        markets requiring feeds we do not model independently yet (bookings,
        corners, player specials, halves, intervals).
    """
    t = f"{title} {cname}".lower().replace("_", " ").replace("-", " ")
    tags: List[str] = []

    is_half = any(k in t for k in ("1st half", "2nd half", "first half", "second half", "both halves"))
    is_booking = any(k in t for k in ("booking", "bookings", "yellow card", "red card", "card "))
    is_corner = "corner" in t
    is_player = any(
        k in t
        for k in (
            "player ",
            "goalscorer",
            "to score with",
            "to score a header",
            "outside of the box",
            "assists",
            "1+ shots",
            "2+ shots",
            "3+ shots",
            "4+ shots",
            "anytime",
            "first goalscorer",
            "last goalscorer",
        )
    )
    is_correct_score = any(k in t for k in ("correct score", "scoreline", "halftime/fulltime correct"))
    is_handicap = "handicap" in t or "asian" in t or "0 : 1" in t or "1 : 0" in t
    is_combo = any(
        k in t
        for k in (
            " & ",
            " and both",
            " and total",
            " and over",
            " and under",
            "win & ",
            "draw & ",
            "1x2 &",
            "btts &",
            "double chance &",
        )
    )
    is_team = any(
        k in t
        for k in (
            "clean sheet",
            "win to nil",
            "no bet",
            "multigoal",
            "to score in",
            "to win both halves",
            "team total",
            "exact bookings",
        )
    ) and not ("draw no bet" in t)
    is_goals = any(
        k in t
        for k in (
            "total goals",
            "over/under",
            "exact goals",
            "both teams to score",
            "btts",
            "gg/ng",
            "first team to score",
            "last goal",
            "which team to score",
            "total (",
            "1st half - total",
            "2nd half - total",
        )
    )
    is_htft = "half time / full time" in t or "halftime/fulltime" in t or "ht/ft" in t

    if is_player:
        primary = "player_specials"
        support = "market_only"
    elif is_booking:
        primary = "bookings"
        support = "market_only"
    elif is_corner:
        primary = "corners"
        support = "market_only"
    elif is_correct_score:
        primary = "scores"
        support = "market_only" if (is_half or is_htft) else "dixon_coles"
    elif is_combo:
        primary = "combos"
        support = "market_only" if is_half else "dixon_coles"
    elif is_handicap:
        primary = "handicaps"
        support = "market_only" if is_half else "dixon_coles"
    elif is_htft or is_half:
        primary = "halves"
        support = "market_only"
    elif is_team:
        primary = "teams"
        support = "dixon_coles" if ("clean sheet" in t or "win to nil" in t) else "market_only"
    elif is_goals:
        primary = "goals"
        support = "dixon_coles"
    else:
        primary = "winner"
        support = (
            "dixon_coles"
            if any(k in t for k in ("win/draw/win", "1x2", "match result", "double chance", "draw no bet"))
            and "10 minute" not in t
            and "interval" not in t
            else "market_only"
        )

    tags.append(primary)
    if is_half and primary != "halves":
        tags.append("halves")
    if is_combo and primary != "combos":
        tags.append("combos")
    if is_goals and primary not in {"goals", "player_specials", "bookings", "corners"}:
        tags.append("goals")
    if is_team and primary not in {"teams", "bookings", "corners", "player_specials"}:
        tags.append("teams")
    if is_handicap and primary != "handicaps":
        tags.append("handicaps")
    return primary, tags, support


def _title_line(title: str) -> Optional[str]:
    m = re.search(r"\((-?\d+(?:\.\d+)?)\)", str(title or ""))
    return _line_str(m.group(1)) if m else None


def _market_line_label(kind: str, line: Optional[str], title: str = "") -> Optional[str]:
    if not line:
        return None
    if line == "home0_1":
        return "Handicap 0:1"
    if line == "home1_0":
        return "Handicap 1:0"
    if kind in {"total", "combo_ou"}:
        return f"Total {line}"
    if kind == "eh":
        if line.startswith("h"):
            raw = line[1:].replace("m", "-").replace("_", ".")
            return f"Handicap {raw}"
        return f"Handicap {line}"
    low_title = str(title or "").lower()
    if "handicap" in low_title:
        return f"Handicap {line}"
    if "total" in low_title:
        return f"Total {line}"
    return f"Line {line}"


def _group_market_margin(
    outcomes: List[Dict[str, Any]],
    kind: str = "",
    category: str = "",
    title: str = "",
) -> Optional[float]:
    # Player props quote each runner without the complementary "No" side, so
    # summing implied probabilities is not a bookmaker overround.
    if category == "player_specials":
        return None
    odds = [float(o["odds"]) for o in outcomes if isinstance(o.get("odds"), (int, float)) and o["odds"] > 1.01]
    if len(odds) < 2:
        return None
    implied = sum(1.0 / o for o in odds)
    low_title = str(title or "").lower()
    if "multigoal" in low_title:
        # Multigoal intervals overlap (e.g. 1-3 and 2-3), so their implied
        # probabilities do not form a single overround book.
        return None
    if kind == "dc" or "double chance" in low_title:
        # Double Chance outcomes overlap: each base result appears twice in
        # the quoted pairs, including when paired with another market.
        implied /= 2.0
    margin = round((implied - 1.0) * 100.0, 2)
    # Missing/suspended side leaves an incomplete book; negative overround is
    # not a real bookmaker margin.
    if margin < 0:
        return None
    return margin


def _normalize_global_market_catalog(
    raw_markets: List[Dict[str, Any]],
    home_name: str = "",
    away_name: str = "",
) -> List[Dict[str, Any]]:
    """Convert raw Global API markets into the 10-category HUD catalog."""
    home_n = _norm_name(home_name)
    away_n = _norm_name(away_name)
    catalog: List[Dict[str, Any]] = []
    for m in raw_markets:
        if not isinstance(m, dict):
            continue
        title = str(m.get("Title") or m.get("MarketName") or "").strip()
        cname = str(m.get("MarketCName") or "").strip()
        if not title:
            continue
        kind, desc_line = _market_descriptor(m, home_n, away_n)
        raw_outcomes = m.get("Outcomes") or []
        flat: List[Dict[str, Any]] = []
        for o in raw_outcomes:
            if isinstance(o, list):
                flat.extend(x for x in o if isinstance(x, dict))
            elif isinstance(o, dict):
                flat.append(o)
        outcomes: List[Dict[str, Any]] = []
        seen_canonical: set[str] = set()
        for o in flat:
            if not o.get("IsActive", True) or not o.get("IsDisplay", True):
                continue
            dec = _safe_float(o.get("OddsDecimal"), 0.0)
            if dec <= 1.01:
                continue
            label = str(o.get("BetName") or o.get("OutcomeName") or o.get("Title") or "").strip()
            if not label:
                continue
            canonical = (
                _canonical_outcome_key(
                    kind,
                    desc_line,
                    label,
                    o.get("Handicap", m.get("Handicap")),
                    home_n,
                    away_n,
                )
                if kind
                else None
            )
            if canonical:
                if canonical in seen_canonical:
                    continue
                seen_canonical.add(canonical)
            outcomes.append({
                "label": label,
                "odds": round(dec, 2),
                "impliedProb": round(1.0 / dec, 4),
                "canonicalKey": canonical,
            })
        if not outcomes:
            continue
        primary, tags, support = _classify_market_category(title, cname)
        hcp = m.get("Handicap")
        try:
            hcp_val: Optional[float] = float(hcp) if hcp is not None else None
        except Exception:
            hcp_val = None
        catalog.append({
            "id": str(m.get("Id") or m.get("MarketId") or f"{cname}:{title}:{hcp_val}"),
            "title": title,
            "lineLabel": _market_line_label(kind, desc_line, title) if kind else None,
            "category": primary,
            "tags": tags,
            "handicap": hcp_val,
            "modelSupport": support,
            "marginPct": _group_market_margin(outcomes, kind, primary, title),
            "outcomes": outcomes,
        })
    return catalog


def _normalize_emop_market_catalog(
    emop_item: Dict[str, Any],
    home_name: str = "",
    away_name: str = "",
) -> List[Dict[str, Any]]:
    """Convert one ZA EMOP event item into the 10-category HUD catalog.

    Includes every priced live market on the fixture: full-time model families
    plus market-only tabs (Bookings/cards, Corners, Halves, Player Specials).
    Markets that carry several handicap lines under one marketId (or via
    line-specific ``originalMarketId`` records) become one entry per line,
    canonical outcome keys are attached for exact Model Fair matching, and a
    per-line bookmaker margin is computed whenever the quoted outcomes form a
    complete, mutually exclusive market.
    """
    markets = emop_item.get("markets") or []
    outcomes = emop_item.get("outcomes") or []
    prices = emop_item.get("prices") or []
    ev = emop_item.get("event") or {}
    if not home_name:
        home_name = str(ev.get("homeTeam") or ev.get("homeTeamName") or "")
    if not away_name:
        away_name = str(ev.get("awayTeam") or ev.get("awayTeamName") or "")
    if (not home_name or not away_name) and ev.get("name"):
        ev_name = str(ev.get("name") or "")
        if " vs. " in ev_name:
            parts = [p.strip() for p in ev_name.split(" vs. ", 1)]
            home_name = home_name or parts[0]
            away_name = away_name or parts[1]
        elif " vs " in ev_name:
            parts = [p.strip() for p in ev_name.split(" vs ", 1)]
            home_name = home_name or parts[0]
            away_name = away_name or parts[1]
    home_n = _norm_name(home_name)
    away_n = _norm_name(away_name)
    price_by_outcome = {
        str(p.get("outcomeId")): _decimal_price(p)
        for p in prices
        if isinstance(p, dict) and p.get("outcomeId") is not None
    }
    market_by_id: Dict[str, Dict[str, Any]] = {}
    for m in markets:
        if not isinstance(m, dict):
            continue
        mid = str(m.get("marketId") or m.get("Id") or "")
        if mid:
            market_by_id[mid] = m

    model_kinds = {
        "wdw",
        "dc",
        "dnb",
        "btts",
        "total",
        "fg",
        "lg",
        "wts",
        "exact",
        "score",
        "range",
        "eh",
        "cs_home",
        "cs_away",
        "wtn_home",
        "wtn_away",
        "combo_btts",
        "combo_ou",
    }
    groups: Dict[Tuple[str, Optional[str]], List[Dict[str, Any]]] = {}
    kinds: Dict[Tuple[str, Optional[str]], str] = {}
    expected_keys: Dict[Tuple[str, Optional[str]], set] = {}
    lines_by_market: Dict[str, set] = {}
    so_far: Dict[Tuple[str, Optional[str]], set] = {}

    for o in outcomes:
        if not isinstance(o, dict):
            continue
        # Line-specific records are referenced through originalMarketId on the
        # outcome while marketId points at the squashed parent market.
        raw_mid = str(o.get("originalMarketId") or o.get("marketId") or "")
        mid = raw_mid if raw_mid in market_by_id else str(o.get("marketId") or "")
        m = market_by_id.get(mid)
        if not m:
            continue
        title = str(m.get("displayName") or m.get("name") or "").strip()
        if not title:
            continue
        kind, desc_line = _market_descriptor(m, home_n, away_n)
        o_hcp = o.get("handicap", m.get("handicap"))
        o_line = _line_str(o_hcp)
        m_line = _line_str(m.get("handicap"))
        if kind in {"total", "combo_ou"}:
            line = o_line or desc_line or (m_line if m_line not in {None, "0"} else None) or _title_line(title)
        elif kind == "eh":
            line = desc_line
            if line is None and o_line not in {None, "0"}:
                line = o_line
        elif kind:
            line = desc_line
        else:
            # Market-only families (bookings, corners, halves, player props).
            line = _title_line(title)
            if line is None and m_line not in {None, "0"}:
                line = m_line
            if line is None and o_line not in {None, "0"}:
                line = o_line
        label = str(o.get("displayName") or o.get("name") or "").strip()
        if not label:
            continue
        canonical = (
            _canonical_outcome_key(kind, line, label, o_hcp, home_n, away_n)
            if kind
            else None
        )
        gkey = (mid, line)
        dedupe_key = canonical or label
        expected_keys.setdefault(gkey, set()).add(dedupe_key)
        dec = price_by_outcome.get(str(o.get("outcomeId")))
        if dec is None:
            continue
        seen = so_far.setdefault(gkey, set())
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        groups.setdefault(gkey, []).append({
            "label": label,
            "odds": round(dec, 2),
            "impliedProb": round(1.0 / dec, 4),
            "canonicalKey": canonical,
        })
        kinds[gkey] = kind
        lines_by_market.setdefault(mid, set()).add(line)

    catalog: List[Dict[str, Any]] = []
    for (mid, line), group_outcomes in groups.items():
        m = market_by_id.get(mid)
        if not m or not group_outcomes:
            continue
        title = str(m.get("displayName") or m.get("name") or "").strip()
        if not title:
            continue
        kind = kinds.get((mid, line), "")
        cname = str(m.get("marketTypeCName") or "").strip()
        primary, tags, support = _classify_market_category(title, cname)
        if kind in model_kinds:
            support = "dixon_coles"
        multi_line = len(lines_by_market.get(mid, set())) > 1
        entry_id = f"{mid}:{line}" if (multi_line and line) else (mid or f"{cname}:{title}:{line}")
        hcp_val: Optional[float] = None
        if line is not None:
            try:
                hcp_val = float(line)
            except Exception:
                hcp_val = None
        if hcp_val is None:
            try:
                raw_hcp = m.get("handicap")
                hcp_val = float(raw_hcp) if raw_hcp is not None else None
            except Exception:
                hcp_val = None
        complete_book = len(group_outcomes) >= len(expected_keys.get((mid, line), set()))
        catalog.append({
            "id": entry_id,
            "marketId": mid,
            "title": title,
            "lineLabel": _market_line_label(kind, line, title),
            "category": primary,
            "tags": tags,
            "handicap": hcp_val,
            "modelSupport": support,
            "marginPct": (
                _group_market_margin(group_outcomes, kind, primary, title)
                if complete_book
                else None
            ),
            "outcomes": group_outcomes,
        })
    return catalog


def _summarize_market_counts(catalog: List[Dict[str, Any]]) -> Dict[str, int]:
    counts: Dict[str, int] = {cat["id"]: 0 for cat in MARKET_CATEGORIES}
    for item in catalog:
        seen: set[str] = set()
        for tag in item.get("tags") or [item.get("category")]:
            if tag in counts and tag not in seen:
                counts[tag] += 1
                seen.add(tag)
    return counts


async def fetch_event_full_markets(
    league: FootballLeague,
    fixture_id: str,
    *,
    home: str = "",
    away: str = "",
) -> Dict[str, Any]:
    """Lazily fetch all live markets for one fixture, grouped by 10 categories.

    Returns real market prices only (no fabricated odds). Tries Global API with
    ``IncludeAllMarkets=True`` and no MarketCNames restriction first, then ZA
    EMOP. If both are blocked or the fixture is ESPN-only, returns an honest
    empty list with a short note.
    """
    cache_key = f"event_markets:{league.value}:{fixture_id}"
    cached = _cache_get(cache_key, ttl=_EVENT_MARKETS_TTL_SECONDS)
    if cached is not None:
        return cached

    empty_resp: Dict[str, Any] = {
        "ok": True,
        "fixtureId": fixture_id,
        "league": league.value,
        "home": home,
        "away": away,
        "bookmaker": "Market",
        "source": "unavailable",
        "categories": MARKET_CATEGORIES,
        "markets": [],
        "counts": {cat["id"]: 0 for cat in MARKET_CATEGORIES},
        "note": "No extended live market prices returned for this fixture yet.",
        "fetched_at": _now_iso(),
    }

    numeric_id: Optional[int] = None
    try:
        numeric_id = int(str(fixture_id).strip())
    except Exception:
        numeric_id = None

    timeout = httpx.Timeout(20.0, connect=10.0)
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        # 1) Global API (all markets, unfiltered).
        if numeric_id is not None:
            payload = {
                **_global_envelope(),
                "EventMarketSets": [{
                    "EventIds": [numeric_id],
                    "IncludeAllMarkets": True,
                }],
                "ScoreboardRequest": {"IncidentRequest": {}, "ScoreboardType": 3},
            }
            try:
                data = await _post_json(client, f"{GLOBAL_API}/getEventsWithMultipleMarkets", payload)
                raw_markets = list(data.get("Markets") or [])
                raw_outcomes = list(data.get("Outcomes") or [])
                outcomes_by_market: Dict[int, List[Dict[str, Any]]] = {}
                for o in raw_outcomes:
                    if isinstance(o, dict):
                        outcomes_by_market.setdefault(int(o.get("MarketId") or 0), []).append(o)
                hydrated: List[Dict[str, Any]] = []
                for m in raw_markets:
                    if not isinstance(m, dict):
                        continue
                    mid = int(m.get("Id") or m.get("MarketId") or 0)
                    hydrated.append({**m, "Outcomes": outcomes_by_market.get(mid, [])})
                catalog = _normalize_global_market_catalog(hydrated, home_name=home, away_name=away)
                if catalog:
                    resp = {
                        "ok": True,
                        "fixtureId": fixture_id,
                        "league": league.value,
                        "home": home,
                        "away": away,
                        "bookmaker": "Market",
                        "source": "live_global_markets",
                        "categories": MARKET_CATEGORIES,
                        "markets": catalog,
                        "counts": _summarize_market_counts(catalog),
                        "note": None,
                        "fetched_at": _now_iso(),
                    }
                    _cache_set(cache_key, resp)
                    return resp
            except Exception as exc:
                logger.warning("Global full markets failed for %s: %r", fixture_id, exc)

        # 2) ZA EMOP fallback (full unfiltered market list — filtering by
        # marketNames truncates the feed to the 4 headline markets and drops
        # Bookings / Corners / Halves / Player Specials).
        if numeric_id is not None:
            try:
                url = f"{ZA_BASE}/v3/Feeds/EMOP"
                params: List[Tuple[str, str]] = [
                    ("eventIds", str(numeric_id)),
                    ("countryCode", "ZA"),
                    ("cultureCode", "en-ZA"),
                ]
                data = await _get_json(client, url, params=params)
                items = data if isinstance(data, list) else []
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    catalog = _normalize_emop_market_catalog(item, home_name=home, away_name=away)
                    if catalog:
                        resp = {
                            "ok": True,
                            "fixtureId": fixture_id,
                            "league": league.value,
                            "home": home,
                            "away": away,
                            "bookmaker": "Market",
                            "source": "live_za_markets",
                            "categories": MARKET_CATEGORIES,
                            "markets": catalog,
                            "counts": _summarize_market_counts(catalog),
                            "note": None,
                            "fetched_at": _now_iso(),
                        }
                        _cache_set(cache_key, resp)
                        return resp
            except Exception as exc:
                logger.warning("ZA full markets failed for %s: %r", fixture_id, exc)

    # Do not cache empty/unavailable responses: Betway can transiently fail or
    # rate-limit, and caching "no markets" would hide real markets for the TTL.
    return empty_resp

