"""racing-odds.com parser/merge: real decimal prices, bounded, additive.

Dec-2026: the live US price feed was dead because the parser only accepted
fractional odds in the old ``.ro-racecard__odds a[href*='/go/']`` markup. The
site now serves decimal odds on ``a.ro-racecard__best`` / ``a.ro-odds-cell``
with ``data-odds-dec`` and move arrows. These tests pin the new parser and the
"fill gaps, never overwrite" merge rule.
"""

from datetime import datetime, timezone

import pytest

from core_agent.skills.parsers.racing_odds_api import (
    RacingOddsAPI,
    _parse_odds_value,
    _slug_for_meeting,
)


# ── Real-shaped detail page (Dec-2026, Gulfstream 20:49 UTC) ───────────────

DETAIL_HTML = b"""
<html><body>
<h1 class="ro-intro__h1"><span class="ro-intro__h1-lead">8.49 Gulfstream</span></h1>
<section class="ro-runners">
<div class="ro-section-head"><h2>8.49 Gulfstream Runners &amp; Odds</h2></div>
<article class="ro-racecard" data-horse-id="1">
  <div class="ro-racecard__row">
    <div class="ro-racecard__body"><h3 class="ro-racecard__name"><span class="ro-racecard__num">6.</span>Ruleroftheuniverse</h3></div>
    <a class="ro-racecard__best" href="/go/1143/" data-bookie="Megapari" target="_blank">
      <span class="ro-racecard__best-odds ro-odds" data-odds-fr="4/5" data-odds-dec="1.80" data-odds-am="-125">1.80</span>
    </a>
  </div>
  <div class="ro-racecard__detail">
    <div class="ro-racecard__odds">
      <a class="ro-odds-cell ro-odds-cell--best" href="/go/1143/" data-bookie="Megapari" target="_blank">
        <span class="ro-odds-cell__odds ro-odds" data-odds-fr="4/5" data-odds-dec="1.80" data-odds-am="-125">1.80<span class="ro-cell-move ro-cell-move--steam">\xe2\x86\x93</span></span>
        <span class="ro-odds-cell__tag"><span class="ro-odds-cell__best-tag">BEST</span></span>
      </a>
      <a class="ro-odds-cell" href="/go/1061/" data-bookie="888sport" target="_blank">
        <span class="ro-odds-cell__odds ro-odds" data-odds-fr="4/5" data-odds-dec="1.80" data-odds-am="-125">1.80</span>
      </a>
    </div>
  </div>
</article>
<article class="ro-racecard" data-horse-id="2">
  <div class="ro-racecard__row">
    <div class="ro-racecard__body"><h3 class="ro-racecard__name"><span class="ro-racecard__num">2.</span>Amur</h3></div>
    <a class="ro-racecard__best" href="/go/1143/" data-bookie="Megapari" target="_blank">
      <span class="ro-racecard__best-odds ro-odds" data-odds-fr="5/1" data-odds-dec="6.00">6.00</span>
    </a>
  </div>
  <div class="ro-racecard__detail">
    <div class="ro-racecard__odds">
      <a class="ro-odds-cell ro-odds-cell--best" href="/go/1143/" data-bookie="Megapari" target="_blank">
        <span class="ro-odds-cell__odds ro-odds" data-odds-fr="5/1" data-odds-dec="6.00">6.00</span>
      </a>
      <a class="ro-odds-cell" href="/go/1061/" data-bookie="888sport" target="_blank">
        <span class="ro-odds-cell__odds ro-odds" data-odds-fr="9/2" data-odds-dec="5.50">5.50</span>
      </a>
    </div>
  </div>
</article>
<article class="ro-racecard" data-horse-id="3">
  <div class="ro-racecard__row">
    <div class="ro-racecard__body"><h3 class="ro-racecard__name"><span class="ro-racecard__num">3.</span>No Price Yet</h3></div>
    <a class="ro-racecard__best" href="/go/1143/" data-bookie="Megapari" target="_blank">
      <span class="ro-racecard__best-odds ro-odds" data-odds-fr="" data-odds-dec="">SP</span>
    </a>
  </div>
  <div class="ro-racecard__detail">
    <div class="ro-racecard__odds">
      <a class="ro-odds-cell" href="/go/1143/" data-bookie="Megapari" target="_blank">
        <span class="ro-odds-cell__odds ro-odds" data-odds-fr="" data-odds-dec="">SP</span>
      </a>
    </div>
  </div>
</article>
</section></body></html>
"""

MEETING_HTML = b"""
<html><body>
<a href="/daily/gulfstream/2026-12-11/19-47">7.47</a>
<a href="/daily/gulfstream/2026-12-11/20-49">8.49</a>
<a href="/daily/gulfstream/2026-12-12/17-20">5.20</a>
<a href="/daily/gulfstream/2026-12-11/19-47">7.47</a>
</body></html>
"""


def test_parse_decimal_best_odds_and_ignores_sp():
    api = RacingOddsAPI()
    horses = api._parse_race_detail(DETAIL_HTML)
    names = {h["name"] for h in horses}
    assert names == {"Ruleroftheuniverse", "Amur"}
    ruler = next(h for h in horses if h["name"] == "Ruleroftheuniverse")
    amur = next(h for h in horses if h["name"] == "Amur")
    assert ruler["odds_decimal"] == 1.8
    assert amur["odds_decimal"] == 5.5  # best across the two books
    assert "Megapari" in amur["bookmakers"]


def test_parse_meeting_page_filters_to_target_day():
    api = RacingOddsAPI()
    races = api._parse_meeting_page(MEETING_HTML, slug="gulfstream", target_date="2026-12-11")
    assert [r["time"] for r in races] == ["19-47", "20-49"]
    assert all(r["date"] == "2026-12-11" for r in races)


def test_parse_odds_value_handles_formats():
    assert _parse_odds_value(dec_attr="1.80") == 1.8
    assert _parse_odds_value(frac_attr="4/5") == 1.8
    assert _parse_odds_value("5/2") == 3.5
    assert _parse_odds_value("EVS") == 2.0
    assert _parse_odds_value("SP") == 0.0
    assert _parse_odds_value("", dec_attr="", frac_attr="") == 0.0


def test_slug_aliases_cover_us_meetings():
    assert _slug_for_meeting("Gulfstream Park") == "gulfstream"
    assert _slug_for_meeting("Belmont at the Big A") == "belmont-park"
    assert _slug_for_meeting("Woodbine") == "woodbine"
    assert _slug_for_meeting("Charles Town Races") == "charles-town"


@pytest.mark.asyncio
async def test_scan_all_is_windowed_and_capped(monkeypatch):
    """Only races inside the price window are fetched, and the cap holds."""
    api = RacingOddsAPI()
    now = datetime(2026, 12, 11, 19, 19, tzinfo=timezone.utc)  # 19:19 UTC
    # freeze time used inside scan_all
    import core_agent.skills.parsers.racing_odds_api as ro_mod

    class _Fixed(datetime):
        @classmethod
        def now(cls, tz=None):
            return now if tz else now.replace(tzinfo=None)

    monkeypatch.setattr(ro_mod, "datetime", _Fixed)

    async def fake_meeting(slug, target_date):
        return [
            {"course": "Gulfstream", "course_slug": "gulfstream", "date": "2026-12-11", "time": "17-20", "detail_url": "/daily/gulfstream/2026-12-11/17-20"},  # past
            {"course": "Gulfstream", "course_slug": "gulfstream", "date": "2026-12-11", "time": "19-47", "detail_url": "/daily/gulfstream/2026-12-11/19-47"},  # in window (28 min)
            {"course": "Gulfstream", "course_slug": "gulfstream", "date": "2026-12-11", "time": "20-18", "detail_url": "/daily/gulfstream/2026-12-11/20-18"},  # in window
            {"course": "Gulfstream", "course_slug": "gulfstream", "date": "2026-12-12", "time": "17-20", "detail_url": "/daily/gulfstream/2026-12-12/17-20"},  # tomorrow (far)
        ]

    fetched = []

    async def fake_detail(url):
        fetched.append(url)
        return [{"name": "A Horse", "odds_decimal": 3.5, "bookmakers": {"Megapari": 3.5}}]

    monkeypatch.setattr(api, "fetch_meeting_races", fake_meeting)
    monkeypatch.setattr(api, "fetch_race_detail", fake_detail)
    # no real sleeping in the test
    async def _nosleep(_):
        return None

    monkeypatch.setattr(ro_mod.asyncio, "sleep", _nosleep)

    out = await api.scan_all(target_date="2026-12-11", meetings=["Gulfstream Park"], max_details=1)
    # Only the two in-window races qualify; cap=1 means only the nearest is fetched.
    assert fetched == ["/daily/gulfstream/2026-12-11/19-47"]
    assert out["count"] == 1
    assert out["races"][0]["time"] == "19-47"


@pytest.mark.asyncio
async def test_scan_all_uses_cache_not_refetch(monkeypatch):
    api = RacingOddsAPI()
    now = datetime(2026, 12, 11, 19, 19, tzinfo=timezone.utc)
    import core_agent.skills.parsers.racing_odds_api as ro_mod

    class _Fixed(datetime):
        @classmethod
        def now(cls, tz=None):
            return now if tz else now.replace(tzinfo=None)

    monkeypatch.setattr(ro_mod, "datetime", _Fixed)

    async def fake_meeting(slug, target_date):
        return [{"course": "Gulfstream", "course_slug": "gulfstream", "date": "2026-12-11", "time": "19-47", "detail_url": "/daily/gulfstream/2026-12-11/19-47"}]

    calls = {"n": 0}

    async def fake_detail(url):
        calls["n"] += 1
        return [{"name": "A Horse", "odds_decimal": 3.5, "bookmakers": {"Megapari": 3.5}}]

    monkeypatch.setattr(api, "fetch_meeting_races", fake_meeting)
    monkeypatch.setattr(api, "fetch_race_detail", fake_detail)
    async def _nosleep(_):
        return None
    monkeypatch.setattr(ro_mod.asyncio, "sleep", _nosleep)

    await api.scan_all(target_date="2026-12-11", meetings=["Gulfstream Park"])
    await api.scan_all(target_date="2026-12-11", meetings=["Gulfstream Park"])
    assert calls["n"] == 1


def test_merge_fills_missing_price_but_never_overwrites(monkeypatch):
    from core_agent.core.adaptive_odds_monitor import _merge_ro_into

    state = {
        "events": {
            "e1": {
                "course": "Gulfstream Park",
                "t": "20:49",
                "runners": [
                    {"name": "Ruleroftheuniverse", "odds": "SP"},  # missing -> fill
                    {"name": "Amur", "odds": 4.0},                 # real -> keep
                    {"name": "No Match", "odds": 0},                # no RO price
                ],
            }
        }
    }
    ro_snapshot = {
        "events": {
            "ro1": {
                "date": datetime.now().strftime("%Y-%m-%d"),
                "course": "gulfstream",
                "t": "20:49",
                "runners": [
                    {"name": "Ruleroftheuniverse", "odds_decimal": 1.8, "bookmakers": {"Megapari": 1.8}},
                    {"name": "Amur", "odds_decimal": 9.9, "bookmakers": {"Megapari": 9.9}},
                ],
            }
        }
    }
    _merge_ro_into(state, ro_snapshot)
    runners = {r["name"]: r for r in state["events"]["e1"]["runners"]}
    assert runners["Ruleroftheuniverse"]["odds"] == 1.8
    assert runners["Ruleroftheuniverse"]["price_source"] == "racing-odds"
    assert runners["Amur"]["odds"] == 4.0  # never overwritten
    assert runners["Amur"].get("price_source") != "racing-odds"
    assert runners["No Match"]["odds"] == 0


@pytest.mark.asyncio
async def test_block_state_persists_across_monitor_cycles(monkeypatch, tmp_path):
    """A 403 back-off must survive the per-cycle monitor rebuild.

    The monitor builds a fresh ``RacingOddsAPI`` every 5 minutes, so an
    in-memory ``_blocked_until`` was thrown away and the parser retried a site
    that had already refused it ~288 times a day.
    """
    import core_agent.skills.parsers.racing_odds_api as ro_mod

    block_path = tmp_path / "racing_odds_block.json"
    monkeypatch.setattr(ro_mod, "RACING_ODDS_BLOCK_PATH", block_path)

    first = RacingOddsAPI()
    assert first._blocked_until == 0.0

    first._persist_block(ro_mod._time.time() + 3600)

    second = RacingOddsAPI()
    assert second._blocked_until > ro_mod._time.time()

    # A blocked instance must not touch the network at all.
    calls = []

    class _Exploding:
        @staticmethod
        def get(url, **kwargs):
            calls.append(url)
            raise AssertionError("blocked parser must not fetch")

    monkeypatch.setattr(ro_mod, "Fetcher", _Exploding)
    monkeypatch.setattr(ro_mod, "_SCRAPLING_AVAILABLE", True)

    assert second._fetch("/racecourse/gulfstream") is None
    assert calls == []

    # ...and scan_all stands down before any parsing work.
    monkeypatch.setattr(ro_mod, "_time", ro_mod._time)
    out = await second.scan_all(target_date="2026-12-11", meetings=["Gulfstream Park"])
    assert out == {"races": [], "count": 0}
    assert calls == []


@pytest.mark.asyncio
async def test_expired_block_file_is_ignored(monkeypatch, tmp_path):
    import core_agent.skills.parsers.racing_odds_api as ro_mod

    block_path = tmp_path / "racing_odds_block.json"
    block_path.write_text('{"blocked_until": 1000}', encoding="utf-8")
    monkeypatch.setattr(ro_mod, "RACING_ODDS_BLOCK_PATH", block_path)
    assert RacingOddsAPI()._blocked_until == 0.0


@pytest.mark.asyncio
async def test_edge_bridge_serves_html_without_network(monkeypatch):
    """Worker-fetched HTML must be parsed locally, never re-fetched."""
    import core_agent.skills.parsers.racing_odds_api as ro_mod

    api = RacingOddsAPI()
    api._bridge = {"/daily/gulfstream/2026-12-11/19-47": DETAIL_HTML}

    class _Exploding:
        @staticmethod
        def get(url, **kwargs):
            raise AssertionError("bridge hit must not hit the network")

    monkeypatch.setattr(ro_mod, "Fetcher", _Exploding)
    monkeypatch.setattr(ro_mod, "_SCRAPLING_AVAILABLE", True)

    body = api._fetch("/daily/gulfstream/2026-12-11/19-47")
    assert body == DETAIL_HTML
    assert api._bridge_hits == 1
    assert api._fetch("/daily/unknown/2026-12-11/19-47") is None


@pytest.mark.asyncio
async def test_load_bridge_populates_from_kv(monkeypatch):
    import core_agent.core.cf_kv as cf_kv
    import core_agent.skills.parsers.racing_odds_api as ro_mod

    async def fake_kv(key):
        assert key == ro_mod.RACING_ODDS_BRIDGE_KEY
        return {"pages": {"/racecourse/gulfstream": "<html>ok</html>", "/bad": 5}}

    monkeypatch.setattr(cf_kv, "configured", lambda: True)
    monkeypatch.setattr(cf_kv, "kv_get_json", fake_kv)

    api = RacingOddsAPI()
    await api._load_bridge()
    assert api._bridge == {"/racecourse/gulfstream": b"<html>ok</html>"}
