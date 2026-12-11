"""USA racecard prices: forecast is labelled, an absent price is not a price.

Dec-2026, observed live: the evening USA wave reported 22 value bets, every one
at 5.0, two of them "STRONG VALUE" at +30% and +21.7% edge. No such prices
existed — the TAB fields sheet parsed to 0 races on prod PDFs and the snapshot
fallback rewrote every "SP" runner to 5.0. These tests pin the three rules that
came out of it:

* the sheet is read in reading order (and a second extractor is tried),
* an unpriced runner stays unpriced, so no edge is emitted for it,
* prices state where they came from, and the digest says "forecast".
"""

import json
from datetime import datetime, timedelta, timezone

import pytest

from core_agent.core import strike_tips as st

# ── A minimal real-shaped fields sheet ──────────────────────────────────────
# Mirrors the layout of GULFSTREAM PARK(USA)@2026.12.11.pdf closely enough for
# parse_fields_sheet: RACE header, runner rows, FORECAST BETTING line.
_SHEET = """\
GULFSTREAM PARK - 11 Dec 2026
RACE 1: {t1} - Maiden Claiming - (Three Years Old and Upward) Dirt  Stake: $30,000   1609m
No Hor se   Age,Colour,Sex; Wins,Places,Runs Trainer Draw Jockey *=App Wgt 3rd Last Run
2  PARNASSUS  3Bg  0-4-7  J F D'Angelo 2 L Reyes 55.3  2G16 (0.25) 3G16 (2.25) 20Nov22
Earn: $28,495 Red, White and Green
3  UBIQUE  4Ch  1-2-3  A Trainer 5 J Jockey 54.0  1G16 (1.00) 4G16 (3.50) 18Nov22
Earn: $12,300 Blue and White
FORECAST BETTING: 3-1 PARNASSUS; 5-2 UBIQUE; AND 12-1 AND UPWARDS OTHERS.
TIPS: 2 PARNASSUS 3 UBIQUE
RACE 2: {t2} - Claiming - (Four Years Old and Upward) Dirt  Stake: $18,000   1400m
No Hor se   Age,Colour,Sex; Wins,Places,Runs Trainer Draw Jockey *=App Wgt 3rd Last Run
1  ROCKON  5Bg  3-2-9  B Trainer 1 C Jockey 56.0  5G16 (4.00) 2G16 (0.50) 10Nov22
FORECAST BETTING: 2-1 ROCKON; AND 12-1 AND UPWARDS OTHERS.
"""


def _today() -> str:
    return datetime.now(timezone(timedelta(hours=2))).date().isoformat()


def _sheet(t1="19:20", t2="19:47") -> str:
    """The fixture sheet with off times the SAST gate will still accept."""
    return _SHEET.format(t1=t1, t2=t2)


def _future_sheet() -> str:
    now = datetime.now(timezone(timedelta(hours=2)))
    return _sheet(
        t1=(now + timedelta(minutes=120)).strftime("%H:%M"),
        t2=(now + timedelta(minutes=150)).strftime("%H:%M"),
    )


@pytest.fixture
def sheet_manifest(monkeypatch):
    """Manifest with today's Gulfstream sheet, and a stubbed PDF download."""
    today_dotted = _today().replace("-", ".")
    entry = {
        "meeting": "gulfstream_park",
        "region": "USA",
        "date": today_dotted,
        "path": "https://example.test/FieldsPDF/International/GULFSTREAM PARK(USA)"
        f"@{today_dotted}.pdf",
        "tag": "International",
    }

    async def _manifest(*a, **k):
        return {"International": [entry], "Small": [dict(entry, tag="Small")]}

    import core_agent.skills.parsers.tab_content as tab_content

    monkeypatch.setattr(tab_content, "fetch_manifest", _manifest)

    class _Resp:
        status_code = 200
        content = b"%PDF-1.4 fake"

    class _Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, *a, **k):
            return _Resp()

    import httpx

    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **k: _Client())
    return entry


@pytest.mark.asyncio
async def test_sheet_prices_arrive_tagged_forecast(sheet_manifest, monkeypatch):
    monkeypatch.setattr(
        st, "_tab_pdf_text_attempts", lambda content: [("pymupdf(sorted)", _future_sheet())]
    )
    races = await st._races_from_tab_fields_pdf("gulfstream_park", _today())
    assert [r.race_number for r in races] == [1, 2]
    priced = [run for run in races[0].runners if run.odds_decimal > 1.0]
    assert len(priced) == 2
    assert {run.horse_name for run in priced} == {"PARNASSUS", "UBIQUE"}
    # Every price is TAB's forecast line, never presented as a live quote.
    assert all(run.price_source == "tab_forecast" for run in priced)
    # Meeting name is readable, not the manifest slug.
    assert races[0].track == "Gulfstream Park"


@pytest.mark.asyncio
async def test_shorter_sheet_name_keeps_a_second_extractor(sheet_manifest, monkeypatch):
    """The first extractor yielding 0 races must not end the attempt."""
    # Reading-order text that the parser finds nothing in (the real symptom:
    # column-major extraction interleaves rows so no RACE header survives).
    column_major = "PARNASSUS\nUBIQUE\nGULFSTREAM PARK\n"
    monkeypatch.setattr(
        st,
        "_tab_pdf_text_attempts",
        lambda content: [("pymupdf(sorted)", column_major), ("pypdf", _future_sheet())],
    )
    races = await st._races_from_tab_fields_pdf("gulfstream_park", _today())
    assert len(races) == 2


@pytest.mark.asyncio
async def test_no_extractor_finds_races_returns_empty(sheet_manifest, monkeypatch):
    monkeypatch.setattr(
        st,
        "_tab_pdf_text_attempts",
        lambda content: [("pymupdf(sorted): empty", ""), ("pypdf: missing", "")],
    )
    assert await st._races_from_tab_fields_pdf("gulfstream_park", _today()) == []


@pytest.mark.asyncio
async def test_a_different_meeting_is_not_used(sheet_manifest, monkeypatch):
    monkeypatch.setattr(
        st, "_tab_pdf_text_attempts", lambda content: [("pymupdf(sorted)", _future_sheet())]
    )
    assert await st._races_from_tab_fields_pdf("belmont_park", _today()) == []


# ── Unpriced means unpriced ─────────────────────────────────────────────────


def test_market_snapshot_never_invents_a_price(tmp_path):
    snap = {
        "timestamp": f"{_today()}T10:00:00",
        "events": {
            "e1": {
                "course": "Gulfstream Park",
                "raceNumber": 3,
                "bf_off_time": "21:19",
                "runners": [
                    {"outcomeName": "A", "odds": "SP"},
                    {"outcomeName": "B", "odds": 0},
                    {"outcomeName": "C", "odds": None},
                ],
            }
        },
    }
    (tmp_path / "market_snapshot_latest.json").write_text(json.dumps(snap))
    races = st._races_from_market_snapshot(
        str(tmp_path), "Gulfstream Park", _today()
    )
    assert len(races) == 1
    assert [r.odds_decimal for r in races[0].runners] == [0.0, 0.0, 0.0]
    assert all(r.price_source is None for r in races[0].runners)


def test_any_priced_runner_detects_an_unpriced_card(tmp_path):
    from core_agent.skills.parsers.tab4racing import ScrapedRace, ScrapedRunner

    unpriced = [
        ScrapedRace(
            track="Gulfstream Park",
            race_number=1,
            race_time="21:19",
            distance=None,
            track_condition="Dirt",
            runners=[
                ScrapedRunner(horse_name="A", odds_decimal=0.0),
                ScrapedRunner(horse_name="B", odds_decimal=0.0),
            ],
        )
    ]
    assert st._any_priced_runner(unpriced) is False
    unpriced[0].runners[1].odds_decimal = 2.4
    assert st._any_priced_runner(unpriced) is True
    assert st._any_priced_runner([]) is False


# ── Digest hygiene ──────────────────────────────────────────────────────────


def test_digest_says_forecast_and_uses_a_readable_name():
    from core_agent.skills.notifications.telegram_bot import (
        TelegramNotifier,
        _analysis_unavailable_reason,
        _meeting_label,
    )

    assert _meeting_label("gulfstream_park") == "Gulfstream Park"
    assert _meeting_label("USA") == "USA"
    assert _analysis_unavailable_reason(
        [{"race_number": 1, "runners": ["A", "B"], "prices_available": False}]
    ) == "no prices yet"

    notifier = TelegramNotifier.__new__(TelegramNotifier)
    sent = {}

    async def _broadcast(text, *a, **k):
        sent["text"] = text
        return True

    notifier.broadcast = _broadcast
    import asyncio

    asyncio.run(
        notifier.send_daily_tips(
            {
                "gulfstream_park": [
                    {
                        "race_number": 4,
                        "runners": ["PARNASSUS", "UBIQUE"],
                        "prices_available": True,
                        "ai_insight": "Tight maiden claimer.",
                        "value_bets": [
                            {
                                "horse": "PARNASSUS",
                                "odds_decimal": 4.0,
                                "edge_percent": 9.0,
                                "price_source": "tab_forecast",
                            }
                        ],
                    }
                ]
            },
            title="USA",
        )
    )
    assert "Gulfstream Park" in sent["text"]
    assert "gulfstream_park" not in sent["text"]
    assert "forecast" in sent["text"]
