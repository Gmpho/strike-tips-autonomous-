import json
import pytest
from unittest.mock import AsyncMock, patch

from core_agent.services import podcast_service


@pytest.fixture
def temp_podcasts_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(podcast_service, "DATA_DIR", tmp_path)
    monkeypatch.setattr(podcast_service, "PODCASTS_PATH", tmp_path / "podcasts.json")
    return tmp_path


def test_save_and_load_episodes_dedup_and_cap(temp_podcasts_dir):
    for i in range(35):
        podcast_service.save_episode(
            {"id": f"ep-{i}", "title": f"Ep {i}", "dialogue": [{"speaker": "host", "text": "Hi"}]},
            kind="manual",
        )
    loaded = podcast_service.load_episodes()
    assert len(loaded) == podcast_service.MAX_SAVED_EPISODES
    assert loaded[0]["id"] == "ep-34"


def test_select_daily_multi_region_slate_all_three():
    events = {
        "e1": {
            "course": "Kenilworth",
            "raceNumber": 7,
            "t": "15:30",
            "runners": [{"name": "Firealley", "odds": 4.2, "edge": 8.4}],
        },
        "e2": {
            "course": "Ascot",
            "raceNumber": 3,
            "t": "16:00",
            "runners": [{"name": "Baaeed", "odds": 2.5, "edge": 5.1}],
        },
        "e3": {
            "course": "Finger Lakes",
            "raceNumber": 5,
            "t": "19:15",
            "runners": [{"name": "Speedy", "odds": 3.8, "edge": 4.2}],
        },
    }
    slate = podcast_service.select_daily_multi_region_slate(events)
    assert slate["regions"] == ["SA", "UK", "USA"]
    assert slate["sa_dark_day"] is False
    assert len(slate["runners"]) == 3


def test_select_daily_multi_region_slate_mon_tue_sa_dark_day():
    events = {
        "e2": {
            "course": "Wolverhampton",
            "raceNumber": 4,
            "t": "17:00",
            "runners": [{"name": "Night Star", "odds": 3.1}],
        },
        "e3": {
            "course": "Mahoning Valley",
            "raceNumber": 2,
            "t": "18:30",
            "runners": [{"name": "Valley King", "odds": 5.0}],
        },
    }
    slate = podcast_service.select_daily_multi_region_slate(events)
    assert slate["regions"] == ["UK", "USA"]
    assert slate["sa_dark_day"] is True
    assert len(slate["runners"]) == 2


@pytest.mark.asyncio
async def test_generate_daily_autonomous_podcast_idempotent(temp_podcasts_dir):
    events = {
        "e2": {
            "course": "Ascot",
            "raceNumber": 1,
            "t": "14:00",
            "runners": [{"name": "Runner A", "odds": 2.4}],
        }
    }
    fake_script = {
        "id": "pod-auto-1",
        "title": "UK Daily",
        "track": "Daily Multi-Region (UK)",
        "raceFocus": "Ascot R1",
        "headline": "Daily roundup",
        "durationEst": "2m 0s",
        "timestamp": "09:30 UTC",
        "dialogue": [{"speaker": "host", "speakerName": "Sipho Ndlovu", "roleTitle": "Lead", "voice": "Kore", "avatar": "🎙️", "text": "Hello"}],
        "summary": ["Point 1"],
    }
    with patch.object(podcast_service, "_load_snapshot_events", return_value=events), \
         patch.object(podcast_service, "generate_podcast_script", new=AsyncMock(return_value=fake_script)) as mock_gen:
        ep1 = await podcast_service.generate_daily_autonomous_podcast()
        assert ep1 is not None
        assert ep1["kind"] == "autonomous"
        assert mock_gen.await_count == 1

        # Second call same day returns existing without regenerating
        ep2 = await podcast_service.generate_daily_autonomous_podcast()
        assert ep2 is not None
        assert ep2["id"] == ep1["id"]
        assert mock_gen.await_count == 1


@pytest.mark.asyncio
async def test_generate_podcast_script_uses_gemini_38(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    fake_json = {
        "title": "Kenilworth R7",
        "headline": "Sharp edge",
        "summary": ["Edge 8%"],
        "dialogue": [{"speaker": "host", "text": "Welcome trackside!"}],
    }
    with patch.object(podcast_service, "_call_gemini_script", new=AsyncMock(return_value=fake_json)) as mock_gem:
        ep = await podcast_service.generate_podcast_script(
            track="Kenilworth",
            race_number="Race 7",
            topic="Value",
            runners=[{"name": "Firealley", "odds": 4.2}],
            engine="gemini",
        )
        assert mock_gem.await_args.args[1] == "gemini-3.8-flash"
        assert ep["dialogue"][0]["voice"] == "Kore"


def test_gather_swarm_pdf_and_scan_context(temp_podcasts_dir):
    from datetime import datetime, timezone
    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    pdf_dir = temp_podcasts_dir / "pdf_cache"
    pdf_dir.mkdir(parents=True, exist_ok=True)
    # 1. SA + UK TAB Daily Tipping Sheet
    (pdf_dir / f"any_daily_tips_{today_str}.json").write_text(
        json.dumps({
            "date": today_str,
            "raw_text": "BRIGHTON\nRACE 1: 2 JENSON BENSON\nBEST BETS\nKenilworth Race 7: Firealley",
        }),
        encoding="utf-8",
    )
    # 2. Computaform SA PDF
    (pdf_dir / f"kenilworth_computaform_sa_{today_str}.json").write_text(
        json.dumps({
            "track": "Kenilworth",
            "races": {
                "7": {
                    "runners": [
                        {"name": "Firealley", "form": "1-2-1", "official_rating": 108, "gear": "Blinkers"}
                    ]
                }
            },
        }),
        encoding="utf-8",
    )
    # 3. Telegram Daily Scan
    (temp_podcasts_dir / f"daily_scan_{today_str}.json").write_text(
        json.dumps({
            "Kenilworth": [
                {
                    "race_number": 7,
                    "value_bets": [{"horse": "Firealley", "odds": 4.2, "edge_percent": 8.4}],
                }
            ]
        }),
        encoding="utf-8",
    )
    # 4. ATR UK Predictor
    (temp_podcasts_dir / "atr_predictor_snapshot.json").write_text(
        json.dumps({"predictions": [{"track": "Ascot", "race_number": 3, "selection": "Baaeed"}]}),
        encoding="utf-8",
    )

    ctx_sa = podcast_service.gather_swarm_pdf_and_scan_context(track="Kenilworth", race_number="Race 7")
    assert ctx_sa["pdfTipsFound"] >= 1
    assert ctx_sa["computaformRunners"] == 1
    assert ctx_sa["telegramScanBets"] == 1
    assert "Firealley" in ctx_sa["summaryText"]
    assert "Blinkers" in ctx_sa["summaryText"]

    ctx_all = podcast_service.gather_swarm_pdf_and_scan_context()
    assert ctx_all["atrSignals"] == 1
    assert "Baaeed" in ctx_all["summaryText"]
    assert "Telegram Daily Scan" in ctx_all["summaryText"]
