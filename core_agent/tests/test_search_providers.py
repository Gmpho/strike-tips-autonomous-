"""Free-tier search cascade: Tavily -> Exa -> DDGS (all network mocked)."""
import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from core_agent.skills import search_service as ss


@pytest.fixture(autouse=True)
def _no_shared_daily_quota():
    """Provider-order tests must not depend on today's real quota file."""
    with patch.object(ss, "_daily_used", return_value=0):
        yield


def _resp(status, payload):
    m = MagicMock()
    m.status_code = status
    m.json.return_value = payload
    return m


def _client_for(resp):
    c = MagicMock()
    c.post = AsyncMock(return_value=resp)
    c.get = AsyncMock(return_value=MagicMock(status_code=404, text=""))
    return c


def _run(coro):
    return asyncio.run(coro)


def test_tavily_first_on_hit(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "tv-test")
    monkeypatch.setenv("EXA_API_KEY", "")
    resp = _resp(200, {"results": [
        {"title": "T", "url": "https://a.com/1", "content": "x" * 10},
    ]})
    with patch.object(ss, "get_async_client", return_value=_client_for(resp)):
        with patch.object(ss, "_budget_used", return_value={}):
            with patch.object(ss, "_budget_spend") as spend:
                out = _run(ss.search_racing("kenilworth results", limit=3))
    assert out["provider"] == "tavily"
    assert out["results"][0]["url"] == "https://a.com/1"
    spend.assert_called_once_with("tavily")


def test_exa_fallback_when_tavily_empty(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "")
    monkeypatch.setenv("EXA_API_KEY", "exa-test")
    resp = _resp(200, {"results": [
        {"title": "E", "url": "https://b.com/2", "text": "y" * 10},
    ]})
    with patch.object(ss, "get_async_client", return_value=_client_for(resp)):
        with patch.object(ss, "_budget_used", return_value={}):
            out = _run(ss.search_racing("greyville form", limit=3))
    assert out["provider"] == "exa"
    assert out["results"][0]["url"] == "https://b.com/2"


def test_budget_exhaustion_skips_provider(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "tv-test")
    monkeypatch.setenv("EXA_API_KEY", "")
    with patch.object(ss, "_budget_used", return_value={"tavily": 1000}):
        with patch.object(ss, "get_async_client") as client:
            out = _run(ss.search_racing("vaal odds", limit=3))
    client.post.assert_not_called()
    assert out["provider"] in ("none", "ddgs")


def test_identical_query_served_from_cache(monkeypatch):
    import core_agent.skills.search_service as s2

    calls = []

    async def fake_tavily(query, limit):
        calls.append(query)
        return [{"title": "T", "snippet": "s", "url": "https://a.com/1"}]

    monkeypatch.setenv("TAVILY_API_KEY", "tv-test")
    monkeypatch.setattr(s2, "_tavily_search", fake_tavily)
    s2._cache.clear()
    r1 = asyncio.run(s2.search_racing("kenilworth", limit=2))
    r2 = asyncio.run(s2.search_racing("kenilworth", limit=2))
    assert r1["provider"] == "tavily" and r2["provider"] == "tavily"
    assert calls == ["kenilworth"]  # second call cost zero


def test_daily_cap_blocks_paid_providers(monkeypatch, tmp_path):
    import core_agent.skills.search_service as s2

    monkeypatch.setenv("TAVILY_API_KEY", "tv-test")
    monkeypatch.setenv("EXA_API_KEY", "exa-test")
    monkeypatch.setattr(s2, "_budget_path", lambda: str(tmp_path / "b.json"))
    import datetime

    with open(tmp_path / "b.json", "w") as f:
        import json
        json.dump({
            "month": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m"),
            "used": {},
            "day": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d"),
            "daily": 40,
        }, f)
    s2._cache.clear()
    out = asyncio.run(s2.search_racing("vaal odds unique-query-xyz", limit=2))
    # Daily cap must block paid providers; zero-key RSS/DDGS fallback is allowed.
    assert out["provider"] in ("none", "ddgs", "bing_rss", "google_news_rss")
    assert out["provider"] not in ("tavily", "exa")
