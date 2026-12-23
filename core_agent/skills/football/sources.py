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
from core_agent.skills.football.poisson import evaluate_fixture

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

# Betway market names for EMOP (verified).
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
    if isinstance(t, (int, float)) and period in {"minutes", "minute", "min", "mins"}:
        m = int(t)
        if 0 <= m <= 130:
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
            return min(max(elapsed, 46), 120)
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
                "MarketCNames": ["win-draw-win", "total-goals", "both-teams-to-score", "double-chance"],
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

def _parse_global_prices(markets: List[Dict[str, Any]]) -> Dict[str, float]:
    prices: Dict[str, float] = {}
    for m in markets:
        cname = str(m.get("MarketCName") or "")
        title = str(m.get("Title") or m.get("MarketName") or "").lower()
        handicap = m.get("Handicap")
        outcomes = m.get("Outcomes") or []
        # flatten nested outcome id arrays? we replaced with objects in fetcher
        flat = []
        for o in outcomes:
            if isinstance(o, list):
                flat.extend(o)
            else:
                flat.append(o)
        outcomes = [o for o in flat if isinstance(o, dict)]

        is_wdw = cname == "win-draw-win" or title == "win/draw/win" or title.startswith("win/draw/win -")
        is_btts = cname == "both-teams-to-score" or "both teams to score" in title
        is_total = cname == "total-goals" or title.startswith("total goals") or title.startswith("over/under")

        if is_wdw and "1up" not in title.replace(" ", "") and "2up" not in title.replace(" ", ""):
            # prefer standard market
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
        elif is_btts and "1st half" not in title and "2nd half" not in title:
            for o in outcomes:
                name = str(o.get("BetName") or "").lower()
                dec = _safe_float(o.get("OddsDecimal"), 0)
                if dec <= 1.01 or not o.get("IsActive", True):
                    continue
                if "yes" in name: prices.setdefault("btts_yes", dec)
                elif "no" in name: prices.setdefault("btts_no", dec)
        elif is_total:
            try:
                hcp = float(handicap) if handicap is not None else None
            except Exception:
                hcp = None
            # also try parse from title like "Total Goals (2.5)"
            if hcp is None:
                import re as _re
                m2 = _re.search(r'(\d+\.\d+)', title)
                if m2: hcp = float(m2.group(1))
            if hcp is not None and abs(hcp - 2.5) < 0.01:
                for o in outcomes:
                    name = str(o.get("BetName") or "").lower()
                    dec = _safe_float(o.get("OddsDecimal"), 0)
                    if dec <= 1.01 or not o.get("IsActive", True):
                        continue
                    if "over" in name: prices.setdefault("over25", dec)
                    elif "under" in name: prices.setdefault("under25", dec)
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
        prices = _parse_global_prices(item.get("markets") or [])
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
        try:
            pr = await client.get(
                proxy_url,
                params={"u": _encode_feed_proxy_url(str(req.url))},
                headers={"Accept": "application/json"},
            )
            pr.raise_for_status()
            return pr.json()
        except Exception:
            # Fall back to direct (works from local/non-blocked egress).
            pass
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


def _extract_market_prices(emop_item: Dict[str, Any], home_name: str = "", away_name: str = "") -> Dict[str, float]:
    """Extract 1X2 / BTTS / O2.5 / U2.5 decimal prices from one EMOP item."""
    markets = emop_item.get("markets") or []
    outcomes = emop_item.get("outcomes") or []
    prices = emop_item.get("prices") or []
    home_n = _norm_name(home_name)
    away_n = _norm_name(away_name)

    market_by_id = {str(m.get("marketId")): m for m in markets if isinstance(m, dict)}
    price_by_outcome = {
        str(p.get("outcomeId")): _decimal_price(p)
        for p in prices
        if isinstance(p, dict) and p.get("outcomeId") is not None
    }

    result: Dict[str, float] = {}
    for o in outcomes:
        if not isinstance(o, dict):
            continue
        mid = str(o.get("marketId") or "")
        m = market_by_id.get(mid, {})
        mtype = str(m.get("marketTypeCName") or m.get("name") or "")
        name = str(o.get("name") or o.get("displayName") or "").strip().lower()
        # Prefer outcome handicap (EMOP total-goal lines put handicap on outcome).
        hcp = o.get("handicap", m.get("handicap"))
        try:
            hcp_f = float(hcp) if hcp is not None else None
        except Exception:
            hcp_f = None
        price = price_by_outcome.get(str(o.get("outcomeId")))
        if price is None:
            continue

        if mtype == "win-draw-win":
            if name in {"home", "1"}:
                result["home"] = price
            elif name in {"draw", "x"}:
                result["draw"] = price
            elif name in {"away", "2"}:
                result["away"] = price
            else:
                if home_n and (name == home_n or name in home_n or home_n in name):
                    result["home"] = price
                elif away_n and (name == away_n or name in away_n or away_n in name):
                    result["away"] = price
                else:
                    result.setdefault(f"wdw::{name}", price)
        elif mtype == "both-teams-to-score":
            if name == "yes":
                result["btts_yes"] = price
            elif name == "no":
                result["btts_no"] = price
        elif mtype == "Total" and hcp_f is not None and abs(hcp_f - 2.5) < 0.01:
            if name == "over":
                result["over25"] = price
            elif name == "under":
                result["under25"] = price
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
        params: List[Tuple[str, str]] = [("eventIds", str(eid)) for eid in batch]
        for name in EMOP_MARKET_NAMES:
            params.append(("marketNames", name))
        params.extend([("countryCode", "ZA"), ("cultureCode", "en-ZA")])
        url = f"{ZA_BASE}/v3/Feeds/EMOP"
        try:
            data = await _get_json(client, url, params=params)
        except Exception as exc:
            logger.warning("EMOP batch failed (%s ids): %r", len(batch), exc)
            continue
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
        "over25": FootballMarket.OVER_25,
        "under25": FootballMarket.UNDER_25,
        "btts_yes": FootballMarket.BTTS_YES,
        "btts_no": FootballMarket.BTTS_NO,
    }
    for key, market in mapping.items():
        val = prices.get(key)
        if val and val > 1.01:
            out[market] = float(val)
    return out


def _compute_strengths_from_standings(
    standings: Dict[str, Dict[str, Any]], home: str, away: str
) -> Tuple[TeamStrength, TeamStrength]:
    """Derive attack/defense strengths from ESPN standings; neutral fallback."""
    home_row = standings.get(_norm_name(home))
    away_row = standings.get(_norm_name(away))

    def strength(row: Optional[Dict[str, Any]]) -> TeamStrength:
        if not row:
            return TeamStrength(attack=1.0, defense=1.0)
        played = max(1, _safe_int(row.get("gamesPlayed"), 1))
        gf = _safe_float(row.get("pointsFor"), played * 1.3)
        ga = _safe_float(row.get("pointsAgainst"), played * 1.3)
        # League avg proxy from row's own context not available; use 1.35/team/game baseline.
        league_avg = 1.35
        attack = min(2.2, max(0.55, (gf / played) / league_avg))
        defense = min(2.2, max(0.55, (ga / played) / league_avg))
        return TeamStrength(attack=round(attack, 4), defense=round(defense, 4))

    return strength(home_row), strength(away_row)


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
    hs = _safe_int(home.get("score"), 0)
    as_ = _safe_int(away.get("score"), 0)
    return {
        "eventId": str(event.get("id") or ""),
        "homeTeam": home_name,
        "awayTeam": away_name,
        "expectedStartEpoch": epoch,
        "isFinished": bucket == "finished",
        "isLive": bucket == "live",
        "gameStateTimeScore": {
            "score": [str(hs), str(as_)],
            "state": "2nd half" if bucket == "live" else None,
            "comments": "Ended" if bucket == "finished" else (
                "Postponed" if bucket == "postponed" else "NotStarted"
            ),
        },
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
        "possession": [_safe_float(hstats.get("possessionPct"), 0), _safe_float(astats.get("possessionPct"), 0)],
        "shots": [_safe_int(hstats.get("totalShots"), 0), _safe_int(astats.get("totalShots"), 0)],
        "onTarget": [_safe_int(hstats.get("shotsOnTarget"), 0), _safe_int(astats.get("shotsOnTarget"), 0)],
        "yellowCards": [0, 0],
        "corners": [_safe_int(hstats.get("wonCorners"), 0), _safe_int(astats.get("wonCorners"), 0)],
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
        "OVER_25": "O2.5",
        "UNDER_25": "U2.5",
        "BTTS_YES": "BTTS Y",
        "BTTS_NO": "BTTS N",
    }.get(market, market)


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

    # Real strengths from standings (or neutral 1.0 when unavailable).
    home_strength, away_strength = _compute_strengths_from_standings(standings, home_name, away_name)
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
        league_avg_goals=2.65,
        home_advantage=1.18,
        dixon_coles_rho=-0.05,
        is_live=status == "live",
        minute=_minute_from_state(event) if status == "live" else (90 if status == "finished" else 0),
        home_score=hs or 0,
        away_score=as_ or 0,
    )
    market_odds = MarketOdds(prices=_market_prices_to_odds(prices), bookmaker=bookmaker)
    evaluations = evaluate_fixture(fixture_model, market_odds) if market_odds.prices else []
    edges: List[Dict[str, Any]] = []
    for ev in evaluations:
        edges.append(
            {
                "market": ev.market.value,
                "market_key": _format_market_key(ev.market.value),
                "bookmaker": ev.bookmaker,
                "book_odds": ev.book_odds,
                "fair_odds": ev.fair_odds,
                "fair_prob": ev.fair_prob,
                "implied_prob": ev.implied_prob,
                "edge": ev.edge,
                "edge_pct": round(ev.edge * 100, 2),
                "expected_value": ev.expected_value,
                "kelly_fraction": ev.kelly_fraction,
                "confidence": ev.confidence.value,
            }
        )

    best = _pick_best_edge(edges)

    def q(price: Optional[float]) -> Dict[str, Any]:
        p = float(price) if price and price > 1.01 else None
        return {"current": p, "previous": p, "direction": "flat", "changedAt": 0}

    # Team identity: try standings logos/colors, else deterministic neutral.
    home_row = standings.get(_norm_name(home_name), {})
    away_row = standings.get(_norm_name(away_name), {})

    def team_payload(name: str, row: Dict[str, Any]) -> Dict[str, Any]:
        logo = row.get("logo")
        return {
            "name": name,
            "code": str(row.get("abbreviation") or _team_code(name)),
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

    # H2H / recent meetings (best-effort; ESPN varies)
    recent: List[Dict[str, Any]] = []
    seasonseries = summary.get("seasonseries") or []
    for s in seasonseries:
        for e in (s.get("events") or []):
            comps2 = (e.get("competitions") or [{}])[0]
            competitors = comps2.get("competitors") or []
            h = a = hs = as_ = ""
            for c in competitors:
                nm = str((c.get("team") or {}).get("displayName") or "")
                sc = str(c.get("score") or "")
                if c.get("homeAway") == "home":
                    h, hs = nm, sc
                else:
                    a, as_ = nm, sc
            if h and a:
                recent.append({
                    "date": str(e.get("date") or "")[:10],
                    "competition": str((s.get("summary") or s.get("name") or league.value)),
                    "home": h,
                    "away": a,
                    "score": f"{hs}-{as_}" if hs != "" and as_ != "" else "-",
                })
    # fallback: lastFiveGames structure not normalized into pair meetings; keep empty/honest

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

    return {
        "ok": True,
        "source": "espn_summary",
        "espnEventId": str((((summary.get("header") or {}).get("id")) or "")),
        "stats": stats,
        "events": events,
        "lineups": lineups,
        "h2h": {
            "homeWins": 0,
            "draws": 0,
            "awayWins": 0,
            "avgGoals": 0,
            "bttsPct": 0,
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
        return _normalize_match_center(summary, league, home, away)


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
