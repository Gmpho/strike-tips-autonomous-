"""A failed price fetch must never blank a good card (11 Dec 2026).

Betway refused Modal's egress from 05:00 SAST while Greyville was still to
jump. Every cycle published ``events: {}``: the empty-snapshot guard had
nothing to reuse because the card had legitimately emptied overnight, and
Modal never read the good card sitting in Worker KV. The dashboard stayed
blank until a rollback happened to land on an accepted egress.

Pinned here:

- ``write_market_snapshot`` refuses to persist an empty card while the
  incumbent file still has live races, and lets a genuinely finished meeting
  go;
- ``betway_api._edge_snapshot_card`` reads the newest published KV card;
- ``get_snapshot_format`` serves that card (marked stale, feed down) when
  every Betway path has failed.
"""

import asyncio
import json
from datetime import datetime, timedelta
from unittest.mock import patch

import pytest

import core_agent.core.adaptive_odds_monitor as adaptive_odds_monitor
from core_agent.core import cf_kv, snapshot_cache, snapshot_writer
from core_agent.skills.parsers import betway_api


@pytest.fixture(autouse=True)
def _isolated_paths(tmp_path, monkeypatch):
    """Never touch the shared registry or the repo's snapshot file."""
    monkeypatch.setattr(snapshot_writer, "RACE_REGISTRY_PATH", tmp_path / "registry.json")
    path = tmp_path / "market_snapshot_latest.json"
    monkeypatch.setattr(snapshot_writer, "MARKET_SNAPSHOT_PATH", path)
    monkeypatch.setattr(snapshot_cache, "MARKET_SNAPSHOT_PATH", path)
    return path


class _FrozenDatetime(datetime):
    """Mid-morning so 13:00 is unambiguously today and still ahead."""

    @classmethod
    def now(cls, tz=None):
        return cls(2026, 9, 20, 12, 0, 0)


@pytest.fixture
def frozen_clock():
    with patch("core_agent.core.adaptive_odds_monitor.datetime", _FrozenDatetime):
        yield


def _race(off_time, number=1, course="Greyville"):
    return {
        "en": course,
        "course": course,
        "raceNumber": number,
        "t": off_time,
        "st": off_time,
        "runners": [{"name": "Seathegulls", "odds": 3.4}],
    }


# ── 1. Empty payload never overwrites a live incumbent card ─────────────────


def test_empty_write_keeps_live_incumbent(_isolated_paths, frozen_clock):
    snapshot_writer.write_market_snapshot(
        {"events": {"e1": _race("13:00")}}, source="daily_scan"
    )
    before = json.loads(_isolated_paths.read_text())
    assert set(before["events"]) == {"e1"}

    out = snapshot_writer.write_market_snapshot(
        {"events": {}}, source="scheduler_scan"
    )

    after = json.loads(_isolated_paths.read_text())
    assert set(after["events"]) == {"e1"}, "empty payload blanked a live card"
    assert after["stale"] is True
    assert after["recovered_from"] == "previous_card"
    assert after["stale_since"]
    # The caller still gets the recovered races for its own in-memory use.
    assert set(out["events"]) == {"e1"}


def test_empty_write_allowed_once_incumbent_races_finished(_isolated_paths, frozen_clock):
    # The incumbent card is real but its race went off two hours ago.
    _isolated_paths.write_text(json.dumps({
        "events": {"e1": _race("10:00")},
        "timestamp": datetime.now().isoformat(),
    }))

    snapshot_writer.write_market_snapshot({"events": {}}, source="scheduler_scan")

    after = json.loads(_isolated_paths.read_text())
    assert after["events"] == {}
    assert "recovered_from" not in after


# ── 2. KV snapshot fallback (the card another egress published) ─────────────


def _kv_card(events):
    return {
        "events": events,
        "count": len(events),
        "timestamp": datetime.now().isoformat(),
        "snapshot_source": "monitor",
    }


def test_edge_snapshot_card_returns_newest_live_card(monkeypatch):
    older = _kv_card({"old": _race("13:00", number=2)})
    older["timestamp"] = (datetime.now() - timedelta(minutes=30)).isoformat()
    newer = _kv_card({"new": _race("13:00")})

    async def fake_get(key):
        return {"odds:full_snapshot": older, "odds:full_snapshot_home": newer}.get(key)

    monkeypatch.setattr(cf_kv, "configured", lambda: True)
    monkeypatch.setattr(cf_kv, "kv_get_json", fake_get)

    card = asyncio.run(betway_api._edge_snapshot_card())

    assert card is not None
    assert set(card["events"]) == {"new"}
    assert card["fetch_ok"] is False
    assert card["stale"] is True
    assert card["recovered_from"] == "kv_snapshot"


def test_edge_snapshot_card_ignores_empty_and_missing(monkeypatch):
    async def fake_get(key):
        if key == "odds:full_snapshot":
            return {"events": {}, "timestamp": datetime.now().isoformat()}
        return None

    monkeypatch.setattr(cf_kv, "configured", lambda: True)
    monkeypatch.setattr(cf_kv, "kv_get_json", fake_get)

    assert asyncio.run(betway_api._edge_snapshot_card()) is None


def test_edge_snapshot_card_is_off_without_kv_credentials(monkeypatch):
    monkeypatch.setattr(cf_kv, "configured", lambda: False)
    assert asyncio.run(betway_api._edge_snapshot_card()) is None


def test_snapshot_format_serves_kv_card_when_fetch_fails(monkeypatch):
    card = _kv_card({"e1": _race("13:00")})

    async def fake_fetch(self):
        return {"status": "error", "error": "Max retries reached: GetDaily empty"}

    async def fake_edge():
        return dict(card, fetch_ok=False, stale=True, recovered_from="kv_snapshot")

    monkeypatch.setattr(betway_api.BetwayAPI, "fetch_racing_data", fake_fetch)
    monkeypatch.setattr(betway_api, "_edge_snapshot_card", fake_edge)

    out = asyncio.run(betway_api.BetwayAPI().get_snapshot_format())

    assert set(out["events"]) == {"e1"}
    assert out["fetch_ok"] is False
    assert out["stale"] is True
    assert "GetDaily empty" in out["fetch_error"]


def test_snapshot_format_stays_empty_when_no_card_exists(monkeypatch):
    async def fake_fetch(self):
        return {"status": "error", "error": "403"}

    async def fake_edge():
        return None

    monkeypatch.setattr(betway_api.BetwayAPI, "fetch_racing_data", fake_fetch)
    monkeypatch.setattr(betway_api, "_edge_snapshot_card", fake_edge)

    out = asyncio.run(betway_api.BetwayAPI().get_snapshot_format())

    assert out["events"] == {}
    assert out["fetch_ok"] is False
