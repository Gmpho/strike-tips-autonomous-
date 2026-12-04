"""Honest digest reasons for a meeting with no insight and no value bets.

Dec-2026: a whole morning of UK meetings printed the same opaque
"⚠️ analysis unavailable", which could mean a broken feed, an empty card, or a
model that simply returned nothing. The digest now names the gap.
"""

from core_agent.skills.notifications.telegram_bot import _analysis_unavailable_reason


def test_no_races_at_all():
    assert _analysis_unavailable_reason([]) == "no races returned"
    assert _analysis_unavailable_reason(None) == "no races returned"


def test_races_with_no_runners():
    assert _analysis_unavailable_reason(
        [{"race_number": 1, "runners": []}, {"race_number": 2}]
    ) == "no runners"


def test_scan_shape_with_named_runners_blames_the_model():
    # Scan results store runners as names and cannot carry a price, so the
    # honest reason is the model, never "no live prices".
    races = [{"race_number": 1, "runners": ["Alpha", "Beta"], "value_bets": []}]
    assert _analysis_unavailable_reason(races) == "model returned nothing"


def test_unpriced_runner_dicts_report_no_live_prices():
    races = [
        {
            "race_number": 1,
            "runners": [{"name": "Alpha", "odds": None}, {"name": "Beta"}],
        }
    ]
    assert _analysis_unavailable_reason(races) == "no live prices"


def test_priced_runner_dicts_blame_the_model():
    races = [{"race_number": 1, "runners": [{"name": "Alpha", "odds": 3.5}]}]
    assert _analysis_unavailable_reason(races) == "model returned nothing"
