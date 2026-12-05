"""Betway edge-KV daily augmentation (Dec-2026).

When Betway GetEvent is refused, the monitor falls back to the edge-KV priced
batch. That batch only contains races whose GetEvent once answered, so a
blocked morning can hide whole meetings. The daily GetDaily cache is the
authoritative race list; the edge-KV path must refresh it when stale and park
price-less rows under a dedicated KV key so readers can show NO PRICES YET.
"""

import json
import time
from datetime import datetime, timedelta, timezone

import pytest

from core_agent.core import cf_kv
from core_agent.skills.parsers import betway_api as mod
from core_agent.skills.parsers.betway_api import BetwayAPI


DAY = 86400


def _iso(seconds_ago: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(seconds=seconds_ago)).isoformat()


def _slot(events, age_secs):
    return {"ts": _iso(age_secs), "events": events}


def _sast_noon_epoch(days: int = 0) -> float:
    """Epoch for SAST noon ``days`` from today — stable regardless of run hour."""
    today_sast = (datetime.now(timezone.utc) + timedelta(hours=2)).date()
    day = today_sast + timedelta(days=days)
    return datetime(
        day.year, day.month, day.day, 12, 0, tzinfo=timezone(timedelta(hours=2))
    ).timestamp()


def _daily_payload(events):
    # Anchor offsets to today's SAST noon: a raw "now + 6h" crosses midnight for
    # an evening test run and the new day filter would (correctly) skip it.
    now = _sast_noon_epoch()
    return {
        "regions": [
            {
                "name": "South Africa",
                "sportEvents": [
                    {
                        "eventId": eid,
                        "isFinished": False,
                        "league": league,
                        "name": name,
                        "expectedStartEpoch": int(now + off),
                        "raceEventDetails": {
                            "racers": [
                                {"horseNumber": 1, "name": f"Horse {eid}", "jockeyName": "J", "trainerName": "T", "form": "1", "weight": "55"}
                            ]
                        },
                    }
                    for eid, league, name, off in events
                ],
            }
        ]
    }


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("CF_ACCOUNT_ID", "acct-test")
    monkeypatch.setenv("CF_API_TOKEN", "tok-test")
    monkeypatch.setenv("CF_KV_NAMESPACE_ID", "ns-test")
    monkeypatch.setattr(mod, "_EGRESS_STATE_PATH", tmp_path / "egress.json")
    monkeypatch.setattr(mod, "_DAILY_CACHE_PATH", tmp_path / "daily.json")
    monkeypatch.setattr(mod, "_REFRESH_CACHE", {})
    monkeypatch.setattr(mod, "_REFRESH_STATE_PATH", tmp_path / "budget.json")


@pytest.mark.asyncio
async def test_edge_kv_reader_includes_modal_daily_key(monkeypatch):
    """The dedicated unpriced-daily key is read like any other modal slot."""
    daily = _slot(
        {"99": {"payload": {"eventId": "99", "price_source": "daily"}, "region": "South Africa", "league": "Greyville"}},
        30,
    )

    async def fake_get(key):
        return daily if key == cf_kv.MODAL_DAILY_KEY else None

    monkeypatch.setattr(cf_kv, "kv_get_json", fake_get)
    result = await BetwayAPI().fetch_from_edge_kv()
    assert result is not None
    assert [d["eventId"] for d in result["details"]] == ["99"]
    assert result["details"][0]["price_source"] == "daily"


@pytest.mark.asyncio
async def test_parked_daily_row_from_an_earlier_day_is_not_read(monkeypatch):
    """A 12h-lived parked row must not resurrect yesterday's abandoned meeting."""
    yesterday_ms = int((time.time() - DAY) * 1000)
    today_ms = int(time.time() * 1000)
    daily = _slot(
        {
            "17563065": {
                "payload": {
                    "eventId": "17563065",
                    "price_source": "daily",
                    "result": {"events": [{"expectedStartEpoch": yesterday_ms}]},
                },
                "region": "South Africa",
                "league": "Fairview",
            },
            "17567191": {
                "payload": {
                    "eventId": "17567191",
                    "price_source": "daily",
                    "result": {"events": [{"expectedStartEpoch": today_ms}]},
                },
                "region": "South Africa",
                "league": "Kenilworth",
            },
        },
        30,
    )

    async def fake_get(key):
        return daily if key == cf_kv.MODAL_DAILY_KEY else None

    monkeypatch.setattr(cf_kv, "kv_get_json", fake_get)
    result = await BetwayAPI().fetch_from_edge_kv()
    assert result is not None
    assert [d["eventId"] for d in result["details"]] == ["17567191"]


@pytest.mark.asyncio
async def test_put_daily_details_writes_dedicated_key(monkeypatch):
    writes = []

    async def fake_put(key, value, ttl_secs=None):
        writes.append((key, value, ttl_secs))
        return True

    monkeypatch.setattr(cf_kv, "kv_put_json", fake_put)
    ok = await cf_kv.put_daily_details(
        [{"eventId": "17563100", "regionName": "South Africa", "leagueName": "Greyville", "price_source": "daily"}],
        now_iso="2026-12-04T06:00:00+00:00",
    )
    assert ok is True
    assert len(writes) == 1
    key, payload, ttl = writes[0]
    assert key == cf_kv.MODAL_DAILY_KEY
    assert ttl == cf_kv.MODAL_TTL_SECS
    assert payload["events"]["17563100"]["payload"]["price_source"] == "daily"


@pytest.mark.asyncio
async def test_edge_kv_early_return_refreshes_stale_daily_and_augments(tmp_path, monkeypatch):
    """A stale disk cache must not block daily augmentation on the edge path."""
    # Stale cache from 26 Nov — same situation as prod.
    stale = {"ts": time.time() - 8 * DAY, "payload": _daily_payload([(1, "Vaal", "09:40 Vaal", 3600)])}
    (tmp_path / "daily.json").write_text(json.dumps(stale))

    fresh_daily = _daily_payload([
        (17563068, "Fairview", "10:10 Fairview", 3600),
        (17563100, "Greyville", "16:37 Greyville", 6 * 3600),
    ])

    priced_edge = _slot(
        {"17563068": {"payload": {"eventId": "17563068", "result": {}}, "region": "South Africa", "league": "Fairview"}},
        60,
    )
    kv_writes = []

    async def fake_get(key):
        if key == "betway:raw:modal:0":
            return priced_edge
        return None

    async def fake_put(key, value, ttl_secs=None):
        kv_writes.append((key, value))
        return True

    monkeypatch.setattr(cf_kv, "kv_get_json", fake_get)
    monkeypatch.setattr(cf_kv, "kv_put_json", fake_put)

    api = BetwayAPI()

    async def fake_http_get(path, qs, headers):
        if path == "GetDaily":
            return fresh_daily
        return None

    monkeypatch.setattr(api, "_http_get", fake_http_get)

    out = await api.fetch_racing_data()

    assert out["edge_kv"] is True
    ids = {str(d.get("eventId")) for d in out["details"]}
    assert "17563068" in ids, "priced edge race preserved"
    assert "17563100" in ids, "missing Greyville race added from refreshed GetDaily"
    added = [d for d in out["details"] if str(d.get("eventId")) == "17563100"][0]
    assert added["price_source"] == "daily"

    # Cache was refreshed to disk.
    saved = json.loads((tmp_path / "daily.json").read_text())
    saved_ids = {
        e["eventId"]
        for r in (saved.get("payload") or {}).get("regions", [])
        for e in (r.get("sportEvents") or [])
    }
    assert 17563100 in saved_ids

    # Unpriced daily row was parked in the dedicated key.
    daily_writes = [w for w in kv_writes if w[0] == cf_kv.MODAL_DAILY_KEY]
    assert daily_writes, "daily rows should be parked for other readers"





@pytest.mark.asyncio
async def test_edge_kv_refresh_falls_back_to_worker_kv_daily(tmp_path, monkeypatch):
    """When direct/worker-proxy GetDaily fails, read betway:raw:daily from KV."""
    stale = {"ts": time.time() - 8 * DAY, "payload": _daily_payload([(1, "Vaal", "09:40 Vaal", 3600)])}
    (tmp_path / "daily.json").write_text(json.dumps(stale))

    fresh_daily = _daily_payload([
        (17563068, "Fairview", "10:10 Fairview", 3600),
        (17563096, "Greyville", "17:00 Greyville", 6 * 3600),
    ])
    priced_edge = _slot(
        {"17563068": {"payload": {"eventId": "17563068", "result": {}}, "region": "South Africa", "league": "Fairview"}},
        60,
    )

    async def fake_get(key):
        if key == "betway:raw:modal:0":
            return priced_edge
        if key == "betway:raw:daily":
            return {"ts": "2026-12-04T07:00:00Z", "daily": fresh_daily}
        return None

    async def fake_put(key, value, ttl_secs=None):
        return True

    monkeypatch.setattr(cf_kv, "kv_get_json", fake_get)
    monkeypatch.setattr(cf_kv, "kv_put_json", fake_put)

    api = BetwayAPI()

    async def fake_http_get(path, qs, headers):
        return None  # direct + worker proxy both refused

    monkeypatch.setattr(api, "_http_get", fake_http_get)

    out = await api.fetch_racing_data()

    ids = {str(d.get("eventId")) for d in out["details"]}
    assert "17563096" in ids, "missing race added from Worker KV daily card"
    added = [d for d in out["details"] if str(d.get("eventId")) == "17563096"][0]
    assert added["price_source"] == "daily"
