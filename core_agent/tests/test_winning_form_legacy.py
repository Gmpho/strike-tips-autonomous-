"""Offline tests for Winning Form legacy enrichment (fixtures, cache, self-heal)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from core_agent.skills.parsers import winning_form_legacy as wf

FIXTURES = Path(__file__).parent / "fixtures" / "winning_form"


def _fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="latin-1")


def test_parse_cover_lists_meetings_with_codes_and_races():
    meetings = wf.parse_cover(_fixture("cover.htm"))
    assert len(meetings) >= 5
    pick = wf.pick_meeting(meetings, "TAB Vaal Classic", "2026-12-17")
    assert pick is not None
    assert pick["region"] == "GAU"
    assert pick["code"] == "R261217"
    assert pick["date"] == "2026-12-17"
    assert pick["races"] == [1, 2, 3, 4, 5, 6, 7, 8]


def test_parse_magic_tips_preserves_names_numbers_and_jockeys():
    parsed = wf.parse_magic_tips(_fixture("magic_tips.htm"))
    assert parsed["top_bet"]["horse"] == "RAPTOR KING"
    assert parsed["top_bet"]["race"] == 6
    assert parsed["top_bet"]["number"] == 7
    assert parsed["value_bet"]["horse"] == "CASUS BELLI"
    assert parsed["best_bets"][0] == {
        "race": 2,
        "horse": "HUMILITY",
        "number": 4,
    }
    race1 = parsed["races"]["1"]
    assert len(race1) == 5
    assert race1[0] == {
        "stars": 5,
        "horse": "NIXIE GIRL",
        "number": 7,
        "jockey": "Valjalo S",
    }


def test_parse_money_horses_includes_comments_and_lists():
    parsed = wf.parse_money_horses(_fixture("money_horses.htm"))
    runners = parsed["runners"]
    assert len(runners) >= 10
    first = runners[0]
    assert first["horse"] == "KOMHIESO PRINCESS"
    assert first["backing"] == "Beaten,Backed In"
    assert first["comment"] == "Never dangerous"
    assert first["jockey"] == "Mlangeni P"
    assert parsed["specialists"]
    assert parsed["specialists"][0]["horse"] == "ROSY LEMON"
    assert parsed["important"]
    assert parsed["important"][0]["horse"] == "GIRL FOR ME"


def test_parse_whos_hot_and_update_time():
    parsed = wf.parse_whos_hot(_fixture("whos_hot.htm"))
    assert parsed["jockeys"][0]["name"] == "De Melo K"
    assert parsed["jockeys"][0]["hot"] == 106
    assert parsed["jockeys"][0]["last30"]["wins"] == 8
    assert parsed["trainers"]
    assert wf.parse_update_time(_fixture("magic_tips.htm")) == (
        "2026-12-17T08:52:01+02:00"
    )


def test_parse_predicts_and_trainer_jockey_combos():
    predicts = wf.parse_predicts(_fixture("predicts.htm"))
    assert sorted(predicts["races"], key=int) == [str(n) for n in range(1, 9)]
    assert predicts["races"]["1"][0]["horse"] == "DESTINY'S DREAM"
    assert predicts["races"]["1"][0]["jockey"] == "Sithetho V"

    combos = wf.parse_jt_combos(_fixture("race3.htm"))
    assert combos
    assert combos[0]["trainer"] == "Habib F"
    assert combos[0]["jockey"] == "Michel M"
    assert combos[0]["runs"] == 14
    assert combos[0]["wins"] == 1
    assert combos[0]["win_pct"] == 7.0


class _Response:
    def __init__(self, text: str | None, status: int = 200):
        self.status_code = status if text is not None else 404
        self.content = (text or "").encode("latin-1", "replace")


class _FakeClient:
    """Serve fixture pages by relative URL; unknown pages 404."""

    def __init__(self, pages: dict[str, str | None]):
        self.pages = pages
        self.urls: list[str] = []

    async def get(self, url: str):
        self.urls.append(url)
        rel = url.replace(wf.BASE_URL + "/", "")
        return _Response(self.pages.get(rel))


def _pages(overrides: dict[str, str | None] | None = None) -> dict[str, str | None]:
    pages: dict[str, str | None] = {
        "cover.htm": _fixture("cover.htm"),
        "GAU/R261217_A.htm": _fixture("magic_tips.htm"),
        "GAU/R261217_M.htm": _fixture("money_horses.htm"),
        "GAU/R261217_H.htm": _fixture("whos_hot.htm"),
        "GAU/R261217_P.htm": _fixture("predicts.htm"),
        "GAU/2R261217_3.htm": _fixture("race3.htm"),
    }
    if overrides:
        pages.update(overrides)
    return pages


@pytest.mark.asyncio
async def test_fetch_caches_payload_and_reads_it_without_network(tmp_path):
    client = _FakeClient(_pages())
    payload = await wf.fetch_winning_form_intel(
        "Vaal Classic", "2026-12-17", cache_dir=str(tmp_path), client=client
    )
    assert payload["available"] is True
    assert payload["source"] == "Winning Form (legacy site)"
    assert payload["as_of"].startswith("2026-12-17T08:52:")
    assert payload["magic_tips"]["top_bet"]["horse"] == "RAPTOR KING"
    assert payload["jt_combos"]["races"]["3"][0]["trainer"] == "Habib F"
    assert any(u.endswith("GAU/2R261217_3.htm") for u in client.urls)

    # Cache file exists and read helper resolves it even with a board-style name.
    cached = wf.get_cached_meeting_intel(
        "TAB Vaal Classic", "2026-12-17", cache_dir=str(tmp_path)
    )
    assert cached is not None
    assert cached["available"] is True
    assert cached["magic_tips"]["best_bets"][0]["horse"] == "HUMILITY"


@pytest.mark.asyncio
async def test_refresh_keeps_last_good_section_when_site_changes(tmp_path):
    good = _FakeClient(_pages())
    first = await wf.fetch_winning_form_intel(
        "Vaal", "2026-12-17", cache_dir=str(tmp_path), client=good
    )
    assert first["available"] is True
    assert not first.get("stale")

    # One page breaks (layout change / outage). Other pages still refresh.
    broken = _FakeClient(_pages({"GAU/R261217_A.htm": None}))
    second = await wf.fetch_winning_form_intel(
        "Vaal", "2026-12-17", cache_dir=str(tmp_path), client=broken
    )
    assert second["available"] is True
    assert second["stale"] is True
    assert "magic_tips" in second["degraded_sections"]
    # Last good Magic Tips section survives; fresh sections are still present.
    assert second["magic_tips"]["top_bet"]["horse"] == "RAPTOR KING"
    assert second["whos_hot"]["jockeys"][0]["name"] == "De Melo K"


@pytest.mark.asyncio
async def test_refresh_returns_stale_cache_when_site_is_completely_down(tmp_path):
    await wf.fetch_winning_form_intel(
        "Vaal",
        "2026-12-17",
        cache_dir=str(tmp_path),
        client=_FakeClient(_pages()),
    )
    down = _FakeClient({})
    payload = await wf.fetch_winning_form_intel(
        "Vaal", "2026-12-17", cache_dir=str(tmp_path), client=down
    )
    assert payload["available"] is True
    assert payload["stale"] is True
    assert payload["magic_tips"]["top_bet"]["horse"] == "RAPTOR KING"


@pytest.mark.asyncio
async def test_unknown_track_fails_closed(tmp_path):
    payload = await wf.fetch_winning_form_intel(
        "Wolverhampton",
        "2026-12-17",
        cache_dir=str(tmp_path),
        client=_FakeClient(_pages()),
    )
    assert payload == {"available": False, "reason": "track not covered"}


@pytest.mark.asyncio
async def test_pdf_enrichment_reads_winning_form_cache_without_live_fetch(
    tmp_path, monkeypatch
):
    from core_agent.routes import racing as racing_routes
    from core_agent.skills.parsers.pdf_harvester import PDFHarvester

    cache_dir = tmp_path / "pdf_cache"
    cache_dir.mkdir(parents=True)
    await wf.fetch_winning_form_intel(
        "Vaal Classic",
        "2026-12-17",
        cache_dir=str(cache_dir),
        client=_FakeClient(_pages()),
    )

    async def _no_live_fetch(*args, **kwargs):
        raise AssertionError("PDF enrichment must never fetch Winning Form live")

    async def _stub_harvest(self, track, intelligence_type="Computaform SA", specific_date=None, precomputed_url=None):
        return {"source": "stub", "track": track, "date": specific_date}

    monkeypatch.setattr(racing_routes, "DATA_DIR", tmp_path)
    monkeypatch.setattr(wf, "fetch_winning_form_intel", _no_live_fetch)
    monkeypatch.setattr(PDFHarvester, "get_latest_racing_intelligence", _stub_harvest)

    res = await racing_routes.get_pdf_enrichment(
        track="TAB Vaal Classic", race_day="2026-12-17"
    )
    assert res["available"] is True
    assert res["source_pdf"] is None
    block = res["winning_form"]
    assert block["available"] is True
    assert block["source"] == "Winning Form"
    assert block["as_of"].startswith("2026-12-17T08:52:")
    assert block["magic_tips"]["top_bet"]["horse"] == "RAPTOR KING"
    assert block["magic_tips"]["races"]["1"][0]["horse"] == "NIXIE GIRL"
    assert block["money_horses"]["runners"][0]["comment"] == "Never dangerous"
    assert block["whos_hot"]["jockeys"][0]["name"] == "De Melo K"
    assert block["jt_combos"]["races"]["3"][0]["jockey"] == "Michel M"
    # No bookmaker name leaks through the payload contract.
    printed = json.dumps(block).lower()
    for name in ("betway", "hollywoodbets", "tabgold", "supabets"):
        assert name not in printed


def test_reserve_jockey_rows_are_filtered_from_winning_form_tables():
    predicts = wf.parse_predicts(_fixture("predicts.htm"))
    assert predicts["races"]
    assert all(
        not wf._is_reserve_jockey(entry.get("jockey"))
        for rows in predicts["races"].values()
        for entry in rows
    )

    magic_html = (
        "<table>"
        "<tr><td>RACE</td><td>*****</td><td>****</td><td>***</td><td>**</td><td>*</td></tr>"
        "<tr><td>1</td>"
        "<td>REAL HORSE<br>3<br>Jockey A</td>"
        "<td>RESERVE HORSE<br>4<br>*Reserve</td>"
        "<td></td><td></td><td></td></tr>"
        "</table>"
    )
    parsed = wf.parse_magic_tips(magic_html)
    picks = parsed["races"]["1"]
    assert [p["horse"] for p in picks] == ["REAL HORSE"]

    jt_html = (
        "<table>"
        "<tr><td colspan='9'>Trainer/Jockey Combinations for RACE 1</td></tr>"
        "<tr><td>NO</td><td>TRAINER</td><td>JOCKEY</td><td>RUNS</td><td>WINS</td>"
        "<td>2NDS</td><td>3RDS</td><td>WIN%</td><td>PLC%</td></tr>"
        "<tr><td>1</td><td>Tarry S G</td><td>*Reserve</td><td>0</td><td>0</td>"
        "<td>0</td><td>0</td><td>0</td><td>0</td></tr>"
        "<tr><td>2</td><td>Habib F</td><td>Michel M</td><td>14</td><td>1</td>"
        "<td>2</td><td>1</td><td>7.0</td><td>28.0</td></tr>"
        "</table>"
    )
    combos = wf.parse_jt_combos(jt_html)
    assert [c["jockey"] for c in combos] == ["Michel M"]
