"""
Fast search — Tavily/Exa API keys first (free tiers), DDGS + httpx fetch
as the free fallback. No duplicate of Betway/Schedule (already in context).
"""

import asyncio
import json
import logging
import os
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple
from urllib.parse import quote_plus

from core_agent.core.http_client import get_async_client

logger = logging.getLogger("search-service")
# Suppress noisy ddgs engine-level timeouts (shown at INFO by library)
logging.getLogger("ddgs.ddgs").setLevel(logging.WARNING)

_BLOCKED = (
    "youtube.com", "facebook.com", "instagram.com", "tiktok.com",
    "twitter.com", "x.com", "pinterest.com", "linkedin.com",
    "doubleclick.net", "googleadservices.com", "googlesyndication.com",
    "consent.yahoo.com", "consent.google.com", "cookiebot.com",
    "onetrust.com", "cookielaw.org", "trustarc.com",
)


def _blocked(url: str) -> bool:
    return any(d in url.lower() for d in _BLOCKED)


def _clean(text: str, max_chars: int = 1500) -> str:
    text = re.sub(r'<style[^>]*>.*?</style>', '', text, flags=re.DOTALL)
    text = re.sub(r'<script[^>]*>.*?</script>', '', text, flags=re.DOTALL)
    text = re.sub(r'<[^>]+>', ' ', text)
    text = re.sub(r'&[a-z]+;', ' ', text)
    text = re.sub(r'\s+', ' ', text).strip()
    lines = [l.strip() for l in text.split('\n') if len(l.strip()) > 30]
    cleaned = '\n'.join(lines)
    if not cleaned:
        return ""
    return (cleaned[:max_chars] + "...") if len(cleaned) > max_chars else cleaned


async def _fetch(url: str, timeout: int = 5) -> str:
    try:
        client = get_async_client(timeout=timeout)
        r = await client.get(url, headers={"Accept": "text/html,application/xhtml+xml"})
        if r.status_code == 200 and len(r.text) > 100:
            return _clean(r.text)
    except Exception:
        pass
    return ""


_STOP_WORDS = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "what", "when", "where",
    "which", "who", "how", "will", "can", "are", "was", "were", "have", "has",
    "had", "been", "about", "into", "over", "under", "today", "tomorrow", "yesterday",
    "latest", "recent", "please", "give", "show", "find", "check", "tell", "me",
    "january", "february", "march", "april", "may", "june", "july", "august",
    "september", "october", "november", "december",
    "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec",
})

_DOMAIN_PRIORITY = frozenset({
    "racing", "results", "odds", "form", "runner", "runners", "jockey", "trainer",
    "kenilworth", "greyville", "turffontein", "fairview", "scottsville", "vaal",
    "durbanville", "ascot", "haydock", "newcastle", "cheltenham", "aintree",
    "tab4racing", "betway", "betfair", "racecard", "going", "winner", "tips",
    "tipster", "football", "btts", "psl", "epl", "ucl", "laliga",
})


def simplify_search_query(query: str, max_tokens: int = 7) -> str:
    """Distill a noisy natural-language query into concise search keywords."""
    cleaned = re.sub(r"https?://\S+", " ", query or "")
    cleaned = re.sub(r"\([^)]*\)", " ", cleaned)
    cleaned = re.sub(r"\b\d{4}-\d{2}-\d{2}\b", " ", cleaned)
    cleaned = re.sub(r"['’]s\b", "", cleaned)
    cleaned = re.sub(r"[^a-zA-Z0-9\s-]", " ", cleaned)

    tokens: List[str] = []
    seen_tok: set = set()
    for raw in cleaned.split():
        tok = raw.strip("-").lower()
        if len(tok) < 2 or tok in _STOP_WORDS or tok in seen_tok:
            continue
        seen_tok.add(tok)
        tokens.append(tok)

    if (len_tokens := len(tokens)) <= max_tokens:
        return " ".join(tokens)
    prioritized = [t for t in tokens if t in _DOMAIN_PRIORITY]
    other = [t for t in tokens if t not in _DOMAIN_PRIORITY]
    _ = len_tokens
    return " ".join((prioritized + other)[:max_tokens])


def _strip_markup(raw: str) -> str:
    text = re.sub(r"<[^>]+>", " ", raw or "")
    text = re.sub(r"&[a-zA-Z0-9#]+;", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def parse_rss_items(xml_text: str, limit: int = 5) -> List[Dict]:
    """Safely parse RSS 2.0 XML items via stdlib ElementTree."""
    if not xml_text or "<item" not in xml_text:
        return []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []

    out: List[Dict] = []
    for item in root.findall(".//item"):
        title = _strip_markup(item.findtext("title") or "")
        link = (item.findtext("link") or "").strip()
        desc = _strip_markup(item.findtext("description") or "")
        if not link or _blocked(link):
            continue
        out.append({
            "title": title,
            "snippet": desc[:500],
            "url": link,
        })
        if len(out) >= limit:
            break
    return out


async def _rss_search(query: str, limit: int = 5) -> Tuple[List[Dict], str]:
    """Zero-key RSS fallback: Bing Web RSS -> Google News UK RSS."""
    simplified = simplify_search_query(query) or query.strip()
    if not simplified:
        return [], ""

    encoded = quote_plus(simplified)
    feeds = (
        ("bing_rss", f"https://www.bing.com/search?format=rss&q={encoded}"),
        ("google_news_rss", f"https://news.google.com/rss/search?hl=en-GB&gl=GB&ceid=GB:en&q={encoded}"),
    )
    for source_name, url in feeds:
        try:
            client = get_async_client(timeout=6)
            r = await client.get(url, headers={"Accept": "application/rss+xml,application/xml,text/xml"})
            if getattr(r, "status_code", 0) != 200:
                continue
            xml_text = getattr(r, "text", "") or ""
            items = parse_rss_items(xml_text, limit=limit)
            if items:
                return items, source_name
        except Exception as e:
            logger.debug(f"[SEARCH] RSS fallback ({source_name}) failed: {e}")
    return [], ""


# Free-tier monthly budgets (Tavily 1000, Exa ~1400). Tracked in a JSON
# sidecar so every process shares the count; exhausted providers are
# skipped, never billed. Sep-2026: Brave needed money, so these two
# free tiers carry agent search.
_SEARCH_BUDGETS = {"tavily": 1000, "exa": 1400}
# Daily safety net on top of monthly caps (a sweep/chat loop must never
# eat the month in a day). Chat agents need credits available all month.
_DAILY_CAP = 40
# Query-result cache: identical questions (monitor re-asks, chat repeats)
# cost zero for 6h.
_CACHE_TTL_SECS = 6 * 3600
# Empty answers are cached too, but briefly: the monitor re-asks the same
# "Race N result winner" query every 5 minutes for hours, and each fresh
# cron container used to lose the in-process cache and re-hammer Brave /
# Google / DDG / Yandex / Mojeek until they answered 429 (2026-11-04: 38
# identical queries in 24h across 7 engines).
_EMPTY_CACHE_TTL_SECS = 20 * 60
_cache: Dict[str, tuple] = {}


def _cache_path() -> str:
    """Where the durable cache lives: ``SEARCH_CACHE_PATH``, else the data dir.

    The override exists so tests can point it at a scratch file. Without it the
    suite wrote mocked answers ("https://a.com/1") into the repo's data dir and
    a second run served them back from disk instead of calling the provider,
    which is both order-dependent and a lie about provider behaviour.
    """
    override = os.environ.get("SEARCH_CACHE_PATH")
    if override:
        return override
    try:
        from core_agent.config.paths import DATA_DIR
        return str(DATA_DIR / "search_cache.json")
    except Exception:
        return "/tmp/opencode-search-cache.json"


def _disk_cache_load() -> Dict[str, list]:
    """{key: [ts, results, provider]} from the volume (survives cron churn)."""
    try:
        with open(_cache_path()) as f:
            data = json.load(f)
        if isinstance(data, dict):
            return {k: v for k, v in data.items() if isinstance(v, list) and len(v) == 3}
    except Exception:
        pass
    return {}


def _disk_cache_store(key: str, entry: tuple) -> None:
    try:
        data = _disk_cache_load()
        now = datetime.now(timezone.utc).timestamp()
        # Drop anything older than the 6h ceiling so the file cannot grow.
        data = {k: v for k, v in data.items() if now - float(v[0] or 0) < _CACHE_TTL_SECS}
        data[key] = [entry[0], entry[1], entry[2]]
        with open(_cache_path(), "w") as f:
            json.dump(data, f)
    except Exception:
        pass


def _cache_lookup(key: str, now: float) -> Optional[tuple]:
    hit = _cache.get(key)
    if not hit:
        disk = _disk_cache_load().get(key)
        if disk:
            hit = (float(disk[0]), disk[1], disk[2])
            _cache[key] = hit
    if not hit:
        return None
    ttl = _EMPTY_CACHE_TTL_SECS if not hit[1] else _CACHE_TTL_SECS
    if now - float(hit[0]) < ttl:
        return hit
    return None


def _cache_put(key: str, now: float, results: List[Dict], provider: str) -> None:
    entry = (now, results, provider)
    _cache[key] = entry
    _disk_cache_store(key, entry)


def _budget_path() -> str:
    try:
        from core_agent.config.paths import DATA_DIR
        return str(DATA_DIR / "search_budget.json")
    except Exception:
        return "/tmp/opencode-search-budget.json"


def _budget_used() -> Dict[str, int]:
    try:
        with open(_budget_path()) as f:
            data = json.load(f)
        if isinstance(data, dict) and data.get("month") == datetime.now(timezone.utc).strftime("%Y-%m"):
            return {k: int(v) for k, v in (data.get("used") or {}).items()}
    except Exception:
        pass
    return {}


def _daily_used() -> int:
    try:
        with open(_budget_path()) as f:
            data = json.load(f)
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if isinstance(data, dict) and data.get("day") == today:
            return int(data.get("daily", 0))
    except Exception:
        pass
    return 0


def _budget_spend(provider: str) -> None:
    try:
        used = _budget_used()
        used[provider] = used.get(provider, 0) + 1
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        try:
            with open(_budget_path()) as f:
                prev = json.load(f)
            daily = int(prev.get("daily", 0)) if prev.get("day") == today else 0
        except Exception:
            daily = 0
        with open(_budget_path(), "w") as f:
            json.dump({
                "month": datetime.now(timezone.utc).strftime("%Y-%m"),
                "used": used,
                "day": today,
                "daily": daily + 1,
            }, f)
    except Exception:
        pass  # budget tracking is best-effort; never block search


async def _tavily_search(query: str, limit: int) -> List[Dict]:
    """Direct answers + clean text. Returns [] on any failure/no-budget."""
    key = os.environ.get("TAVILY_API_KEY", "")
    if not key or _budget_used().get("tavily", 0) >= _SEARCH_BUDGETS["tavily"]:
        return []
    if _daily_used() >= _DAILY_CAP:
        logger.debug("[SEARCH] daily cap reached, skipping Tavily")
        return []
    try:
        client = get_async_client(timeout=15)
        r = await client.post(
            "https://api.tavily.com/search",
            json={"api_key": key, "query": query, "max_results": limit, "include_answer": False},
        )
        if r.status_code != 200:
            return []
        out = [
            {"title": h.get("title", ""), "snippet": (h.get("content", "") or "")[:500], "url": h.get("url", "")}
            for h in (r.json().get("results") or [])[:limit]
            if h.get("url") and not _blocked(h.get("url", ""))
        ]
        if out:
            _budget_spend("tavily")
        return out
    except Exception as e:
        logger.debug(f"[SEARCH] Tavily failed: {e}")
        return []


async def _exa_search(query: str, limit: int) -> List[Dict]:
    """Semantic search (patterns, profiles, PDF sheets). [] on failure."""
    key = os.environ.get("EXA_API_KEY", "")
    if not key or _budget_used().get("exa", 0) >= _SEARCH_BUDGETS["exa"]:
        return []
    if _daily_used() >= _DAILY_CAP:
        logger.debug("[SEARCH] daily cap reached, skipping Exa")
        return []
    try:
        client = get_async_client(timeout=15)
        r = await client.post(
            "https://api.exa.ai/search",
            headers={"Content-Type": "application/json", "x-api-key": key},
            json={"query": query, "numResults": limit},
        )
        if r.status_code != 200:
            return []
        out = [
            {"title": h.get("title", ""), "snippet": (h.get("text", "") or "")[:500], "url": h.get("url", "")}
            for h in (r.json().get("results") or [])[:limit]
            if h.get("url") and not _blocked(h.get("url", ""))
        ]
        if out:
            _budget_spend("exa")
        return out
    except Exception as e:
        logger.debug(f"[SEARCH] Exa failed: {e}")
        return []


async def search_racing(query: str, limit: int = 5) -> Dict:
    """
    Fast web search for racing info. Betway+Schedule already in system prompt.
    Cascade: Tavily (direct answers) -> Exa (semantic) -> DDGS + page fetch.
    Identical queries reuse a 6h in-process cache (monitor re-asks, chat
    repeats) so loops cost zero while credits stay reserved for chat agents.
    """
    import time as _now

    cache_key = f"{query.strip().lower()}|{limit}"
    hit = _cache_lookup(cache_key, _now.time())
    if hit:
        logger.debug(f"[SEARCH] cache hit: '{query[:40]}'")
        return {"results": hit[1], "provider": hit[2]}
    results: List[Dict] = []
    seen: set = set()
    provider = "none"

    def _emit(provider_name: str, count: int) -> None:
        # Live Ops visibility (Oct-2026): provider + hit count ONLY.
        # Query text is NEVER emitted — chats stay private, telemetry
        # shows activity, not content.
        try:
            from core_agent.core.telemetry import emit
            emit("search", f"🌐 {provider_name}: {count} results",
                 badge="WEB SEARCH")
        except Exception:
            pass

    # 1. Tavily — best quality, no scraping needed.
    tavily_items = await _tavily_search(query, limit)
    for item in tavily_items:
        if item["url"] not in seen:
            seen.add(item["url"])
            results.append(item)
    if results:
        provider = "tavily"
        logger.info(f"[SEARCH] Tavily: {len(results)} results")
        _cache_put(cache_key, _now.time(), results, provider)
        _emit("Tavily", len(results))
        return {"results": results, "provider": provider}

    # 2. Exa — semantic fallback.
    exa_items = await _exa_search(query, limit)
    for item in exa_items:
        if item["url"] not in seen:
            seen.add(item["url"])
            results.append(item)
    if results:
        provider = "exa"
        logger.info(f"[SEARCH] Exa: {len(results)} results")
        _cache_put(cache_key, _now.time(), results, provider)
        _emit("Exa", len(results))
        return {"results": results, "provider": provider}
    ddgs_items = []
    
    def _run_ddgs(q: str, lim: int) -> List[Dict]:
        try:
            from ddgs import DDGS
            with DDGS() as d:
                return list(d.text(q, max_results=lim))
        except Exception as err:
            logger.debug(f"[SEARCH] DDGS worker error: {err}")
            return []

    try:
        loop = asyncio.get_event_loop()
        raw_results = await asyncio.wait_for(
            loop.run_in_executor(None, _run_ddgs, query, limit * 2),
            timeout=20.0,
        )
        for r in raw_results:
            url = r.get("href", "") or r.get("url", "")
            if url and not _blocked(url) and url not in seen:
                seen.add(url)
                ddgs_items.append({
                    "url": url,
                    "title": r.get("title", ""),
                    "snippet": r.get("body", ""),
                })
        logger.info(f"[SEARCH] DDGS: {len(ddgs_items)} URLs")
        provider = "ddgs"
    except Exception as e:
        logger.debug(f"[SEARCH] DDGS wrapper: {e}")

    # 2. Fetch top 2 URLs for real content (concurrent)
    to_fetch = ddgs_items[:2]
    if to_fetch:
        texts = await asyncio.gather(*[_fetch(item["url"], timeout=3) for item in to_fetch])
        for item, text in zip(to_fetch, texts):
            if text:
                results.append({
                    "title": item["title"] or "",
                    "snippet": text[:1500],
                    "url": item["url"],
                })
                logger.info(f"[SEARCH] Fetched: {item['url'][:55]}")
            elif item.get("snippet"):
                results.append({
                    "title": item["title"] or "",
                    "snippet": item["snippet"][:500],
                    "url": item["url"],
                })

    # 3. Snippet fallback for remaining
    for item in ddgs_items:
        if len(results) >= limit:
            break
        url = item["url"]
        if any(r["url"] == url for r in results):
            continue
        results.append({
            "title": item["title"] or "",
            "snippet": item.get("snippet", "")[:500],
            "url": url,
        })

    # 3b. Zero-key RSS fallback (Bing Web RSS -> Google News UK RSS) with query simplification
    if not results:
        rss_items, rss_provider = await _rss_search(query, limit=limit)
        for item in rss_items:
            if item["url"] not in seen:
                seen.add(item["url"])
                results.append(item)
        if rss_items and rss_provider:
            provider = rss_provider
            logger.info(f"[SEARCH] RSS ({rss_provider}): {len(rss_items)} results")

    # 4. SA-specific fallback — direct fetch to known SA racing sites
    _is_sa_query = any(kw in query.lower() for kw in ("south africa", "sa ", "sa racing", "tomorrow", "scottsville", "kenilworth", "fairview", "turffontein", "vaal", "greyville", "durbanville"))
    _has_sa_result = any("tab4racing" in r.get("url","") or "sahorseracing" in r.get("url","") or "topbets" in r.get("url","") or "raceform" in r.get("url","") or "goldcircle" in r.get("url","") or "bethq" in r.get("url","") for r in results)
    if not results and _is_sa_query:
        sa_urls = [
            "https://www.tab4racing.com/racecards",
            "https://www.tab4racing.com/results",
            "https://www.topbets.co.za/racing",
            "https://www.raceform.co.za/",
            "https://www.sahorseracing.com/race-meetings",
        ]
        texts = await asyncio.gather(*[_fetch(u, timeout=3) for u in sa_urls])
        for url, text in zip(sa_urls, texts):
            if text and url not in seen:
                seen.add(url)
                label = url.split("//")[1].split(".")[0]
                results.append({
                    "title": f"{label.title()} — SA Racing",
                    "snippet": text[:1500],
                    "url": url,
                })
                logger.info(f"[SEARCH] SA-fallback: {url} ({len(text)} chars)")

    if not results:
        logger.info(f"[SEARCH] Empty for '{query[:60]}' (no results published yet)")

    # Cache the outcome either way. An empty answer is cached briefly so the
    # monitor's 5-min repeat of the same query costs nothing across containers
    # (2026-11-04: 38 identical "Race 8 result winner" queries, 429 from
    # Brave/Google/DDG/Yandex/Mojeek).
    _cache_put(cache_key, _now.time(), results[:limit], provider)

    _emit(provider if provider != "none" else "DDGS/SA-fallback", len(results))

    return {
        "query": query,
        "results": results[:limit],
        "count": len(results),
        "status": "success" if results else "no_data_found",
        "provider": provider,
    }
