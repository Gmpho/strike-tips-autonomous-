import datetime
import sys
import time
import types

# Stub curl_cffi (Docker-only binary dep) so parser modules import locally.
# Only stub when the real package is genuinely absent -- if it's installed
# (e.g. inside Docker), the real module must win or chromadb/httpx break.
try:
    import curl_cffi  # noqa: F401
except ImportError:
    if "curl_cffi" not in sys.modules:
        _curl = types.ModuleType("curl_cffi")
        _curl_opt = types.ModuleType("curl_cffi.curl")
        _curl_opt.CurlOpt = types.SimpleNamespace(RESOLVE="resolve")
        _requests = types.ModuleType("curl_cffi.requests")
        _requests.AsyncSession = lambda **k: None
        _requests.Session = lambda **k: None
        sys.modules["curl_cffi"] = _curl
        sys.modules["curl_cffi.curl"] = _curl_opt
        sys.modules["curl_cffi.requests"] = _requests
        _curl.curl = _curl_opt
        _curl.requests = _requests

# Stub httpx (Docker-only dep) so monitor imports locally.
# Only stub when httpx is genuinely not installed -- never shadow a real
# install, because chromadb requires the full httpx API (Limits, etc.).
try:
    import httpx  # noqa: F401
except ImportError:
    if "httpx" not in sys.modules:
        class _StubResp:
            status_code = 200
            def raise_for_status(self): return None
            def json(self): return {}
            @property
            def text(self): return ""
        class _StubAsyncClient:
            def __init__(self, *a, **k): pass
            async def __aenter__(self): return self
            async def __aexit__(self, *a): return None
            async def post(self, *a, **k): return _StubResp()
            async def get(self, *a, **k): return _StubResp()
        class _StubClient:
            def __init__(self, *a, **k): pass
            def post(self, *a, **k): return _StubResp()
            def get(self, *a, **k): return _StubResp()
        _httpx = types.ModuleType("httpx")
        _httpx.AsyncClient = _StubAsyncClient
        _httpx.Client = _StubClient
        _httpx.Response = _StubResp
        _httpx.TimeoutException = Exception
        _httpx.ConnectError = Exception
        sys.modules["httpx"] = _httpx


import os  # noqa: E402

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _no_live_cloudflare_credentials(monkeypatch):
    """Tests must never inherit a real KV token from the developer's .env.

    Once CF_API_TOKEN exists locally, `cf_kv.configured()` becomes true and
    tests that mock the Betway path start making real REST calls — which is
    both slow and order-dependent. Tests that exercise the KV bridge set the
    variables themselves with monkeypatch, which runs after this fixture.
    """
    for key in (
        "EDGE_KV_API_TOKEN",
        "EDGE_KV_ACCOUNT_ID",
        "CF_API_TOKEN",
        "CLOUDFLARE_API_TOKEN",
        "CF_ACCOUNT_ID",
        "CF_KV_NAMESPACE_ID",
    ):
        monkeypatch.delenv(key, raising=False)


# ── Card clock ───────────────────────────────────────────────────────────────
# Betway's ``t``/``st`` are *UTC wall clocks with no date*. Any test that
# builds a race "90 minutes from now" from the host's local clock therefore
# lies to the reader whenever the host is SAST (UTC+2): a 21:30 SAST "future"
# off-time is read as 21:30 UTC = 23:30 SAST, and ``_close_overdue_races``
# correctly defers a race whose off+2h lands on the next SAST day. The result
# was a suite that passed all morning and failed every evening (11 Dec 2026:
# 6 failures, all reproduced at HEAD with no local changes).
#
# ``card_clock`` pins every clock that parses those wall times to a fixed
# instant, so the midnight-rollover contract stays testable at any hour.
CARD_CLOCK_UTC = datetime.datetime(2026, 9, 20, 10, 0, 0)
CARD_CLOCK_EPOCH = CARD_CLOCK_UTC.replace(tzinfo=datetime.timezone.utc).timestamp()


class _FrozenDatetime(datetime.datetime):
    """datetime stub returning the pinned card clock (UTC, tz-aware aware)."""

    @classmethod
    def now(cls, tz=None):
        if tz is None:
            return CARD_CLOCK_UTC
        return CARD_CLOCK_UTC.replace(tzinfo=tz)

    @classmethod
    def utcnow(cls):
        return CARD_CLOCK_UTC


class _FrozenTime:
    """``time`` module proxy: real everywhere except ``time()``."""

    def __getattr__(self, name):
        return getattr(time, name)

    def time(self):
        return CARD_CLOCK_EPOCH


@pytest.fixture
def card_clock(monkeypatch):
    """Pin wall-clock maths for the duration of one test.

    Returns the pinned UTC ``datetime`` so a test can derive its own "future"
    off-time (``card_clock + 90 minutes``) in the card's own clock.
    """
    from core_agent.core import adaptive_odds_monitor, snapshot_writer
    from core_agent.skills.parsers import betway_api

    for mod in (adaptive_odds_monitor, snapshot_writer, betway_api):
        monkeypatch.setattr(mod, "datetime", _FrozenDatetime, raising=False)
        if hasattr(mod, "time"):
            monkeypatch.setattr(mod, "time", _FrozenTime(), raising=False)
    # Also pin the process clock: fixtures in the tests themselves build epoch
    # offsets with ``time.time()``, and a half-frozen clock is worse than none.
    monkeypatch.setattr(time, "time", lambda: CARD_CLOCK_EPOCH)
    return CARD_CLOCK_UTC


@pytest.fixture(autouse=True, scope="session")
def _isolate_search_cache(tmp_path_factory):
    """Keep the durable search cache out of the repo's data dir.

    ``search_service`` memoises query answers on disk (6h, 20 min for empty
    results) so repeated monitor queries cost nothing across cron containers.
    That is correct in production and poisonous in tests: mocked answers used
    to land in ``data/search_cache.json``, so the *next* suite run served
    "https://a.com/1" from disk instead of calling Tavily, and the provider
    tests failed on nothing but run order.
    """
    scratch = tmp_path_factory.mktemp("search-cache") / "search_cache.json"
    os.environ["SEARCH_CACHE_PATH"] = str(scratch)
    import core_agent.skills.search_service as _ss

    _ss._cache.clear()
    yield
    os.environ.pop("SEARCH_CACHE_PATH", None)
    _ss._cache.clear()
