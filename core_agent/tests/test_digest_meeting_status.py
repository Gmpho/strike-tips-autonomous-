"""Digest meeting-status pins (Oct-2026).

Symptom: the Europe Intelligence digest showed "Found 7 value bet(s)" /
"Haydock — 7 selections" while the other four scanned meetings
(newcastle, redcar, uttoxeter, dundalk) vanished. Their analysis had
silently failed (Groq TPD + Gemini free-tier exhausted → empty AI
responses), and send_daily_tips gated every meeting on `vb_count > 0`,
so a failed meeting read exactly like "no value today".

Every scanned meeting must now be listed with an explicit status.
"""
import asyncio

from core_agent.skills.notifications.telegram_bot import TelegramNotifier


def _capture():
    """Notifier with broadcast stubbed, capturing the rendered digest."""
    notifier = TelegramNotifier.__new__(TelegramNotifier)
    sent = {}

    async def fake_broadcast(text, parse_mode="HTML"):
        sent["text"] = text
        return True

    notifier.broadcast = fake_broadcast
    return notifier, sent


def _race(number, **kw):
    base = {"track": "x", "race_number": number, "value_bets": []}
    base.update(kw)
    return base


def test_failed_meeting_no_longer_virtualised_as_no_value():
    """A meeting with an empty result list must be flagged, not dropped."""
    notifier, sent = _capture()
    scan = {
        "haydock": [_race(1, value_bets=[
            {"horse": "A", "odds_decimal": 3.0, "edge": 12.0}])],
        "dundalk": [],
    }

    asyncio.run(notifier.send_daily_tips(scan, title="Europe Intelligence Report"))
    text = sent["text"]

    assert "Haydock" in text and "1 selections" in text
    assert "Dundalk" in text
    assert "analysis unavailable" in text


def test_insight_but_no_bets_reads_as_no_value():
    """Zero bets WITH a parsed insight is genuinely 'no value', not a failure."""
    notifier, sent = _capture()
    scan = {"newcastle": [_race(1, ai_insight="No edge in this field.")]}

    asyncio.run(notifier.send_daily_tips(scan))
    text = sent["text"]

    assert "Newcastle" in text
    assert "no value found" in text
    assert "analysis unavailable" not in text
    assert "💡 No edge in this field." in text


def test_zero_value_meetings_still_render_insight_lines():
    """Insights must render even when a meeting has no value bets."""
    notifier, sent = _capture()
    scan = {"redcar": [_race(3, ai_insight="Raw")]}

    asyncio.run(notifier.send_daily_tips(scan))
    assert "R3: 💡 Raw" in sent["text"]


def test_non_dict_races_do_not_crash_the_digest():
    notifier, sent = _capture()
    scan = {"uttoxeter": [None, "junk", _race(1, ai_insight="ok")]}

    asyncio.run(notifier.send_daily_tips(scan))
    text = sent["text"]
    assert "Uttoxeter" in text
    assert "R1: 💡 ok" in text


def test_digest_shows_scan_floor_below_floor_best_and_watchlist():
    """Silent 'no value' hid the real result: flags existed below 5.0%.

    The digest must show when it ran, the edge floor, the best selection that
    missed it, and clearly mark 5.0-5.5% picks as watch-list (not staked).
    """
    notifier, sent = _capture()
    scan = {
        "uttoxeter": [
            _race(
                2,
                ai_insight="Competitive hurdle where Big Win is a fair second pick.",
                below_floor_best={
                    "horse": "Big Win",
                    "edge_percent": 4.2,
                    "odds_decimal": 7.0,
                },
            ),
            _race(
                6,
                ai_insight="No edge for the market leaders.",
                below_floor_best={
                    "horse": "Placeholder",
                    "edge_percent": 1.1,
                },
            ),
        ],
        "southwell": [
            _race(
                8,
                ai_insight="Staying test where King Kernow is slightly overpriced.",
                value_bets=[
                    {
                        "horse": "King Kernow",
                        "odds_decimal": 4.5,
                        "edge_percent": 5.2,
                        "watchlist_only": True,
                    }
                ],
            )
        ],
    }

    asyncio.run(
        notifier.send_daily_tips(
            scan,
            title="Europe Intelligence Report",
            scan_time="18 Dec 2026, 15:46 SAST",
            min_edge=5.0,
            stake_min_edge=5.5,
        )
    )
    text = sent["text"]

    assert "18 Dec 2026, 15:46 SAST" in text
    assert "edge floor ≥5.0%" in text
    assert "0 paper-staked" in text
    assert "<b>Uttoxeter</b> — 0 matched ≥5.0% (best +4.2% R2 Big Win)" in text
    assert "King Kernow @ 4.5 (+5.2%)" in text
    assert "👀 watch-list (under 5.5% — not staked)" in text
    assert "Watch-list = 5.0–5.5% edge" in text
    assert "not staked." in text


def test_digest_sorts_races_by_race_number():
    notifier, sent = _capture()
    scan = {
        "ascot": [
            _race(6, ai_insight="six"),
            _race(2, ai_insight="two"),
            _race(1, ai_insight="one"),
            _race(4, ai_insight="four"),
        ]
    }

    asyncio.run(notifier.send_daily_tips(scan, title="Europe Intelligence Report"))
    text = sent["text"]

    positions = [text.index(f"R{n}: 💡") for n in (1, 2, 4, 6)]
    assert positions == sorted(positions)


def test_digest_truncates_at_word_boundary_and_cleans_text():
    from core_agent.skills.notifications.telegram_bot import (
        _clean_digest_text,
        _truncate_insight,
    )

    assert _clean_digest_text("Stand\u2011out \u202f horse\ud800") == "Stand-out horse"
    assert _clean_digest_text("A\u00a0B") == "A B"
    long = (
        "Alpha beta gamma delta epsilon zeta eta theta iota kappa lambda "
        "mu nu xi omicron pi rho sigma tau upsilon phi chi psi omega"
    )
    shown = _truncate_insight(long, 40)
    assert len(shown) <= 41
    assert shown.endswith("…")
    assert long.startswith(shown[:-1])
    assert not shown[:-1].endswith(" ")
    # A complete first sentence inside the budget is kept whole.
    first = "First sentence is done. Second sentence runs well past the cap."
    assert _truncate_insight(first, 45) == "First sentence is done."
