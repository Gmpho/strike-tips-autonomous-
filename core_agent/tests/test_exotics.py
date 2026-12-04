import pytest
from core_agent.skills.exotics import (
    extract_form_string,
    detect_jockey_trainer,
    get_jockey_trainer_multiplier,
    compute_win_probability,
    build_exotics_blueprint,
    convention_pool_starts,
)
from core_agent.tools.maf_tool_registry import analyze_full_race_card


def test_extract_form_string():
    assert extract_form_string("#5 Act Of Grace (60.5kg) (2-247-217)") == "2-247-217"
    assert extract_form_string("#10 Sommerstern (60.5kg) won last start (21-1321)") == "21-1321"
    assert extract_form_string("#10 Double Grand Slam (60kg) - 5yo, form 11-4112") == "11-4112"
    assert extract_form_string("#2 Town Crier (60kg) - 3yo, form 143891") == "143891"
    assert extract_form_string("") == ""
    assert extract_form_string("no form data here") == ""


def test_detect_jockey_trainer():
    jockey, trainer = detect_jockey_trainer("Trainer Glen Kotzen, jockey Chad Little – flying.")
    assert jockey == "Chad Little"
    assert trainer == "Glen Kotzen"

    jockey, trainer = detect_jockey_trainer("Justin Snaith/R Fourie")
    assert jockey == "R Fourie"
    assert trainer == "Justin Snaith"

    jockey, trainer = detect_jockey_trainer("Calvin Habib on a Sean Tarry runner")
    assert jockey == "Habib"
    assert trainer == "Tarry"

    jockey, trainer = detect_jockey_trainer("unknown rider")
    assert jockey == ""
    assert trainer == ""


def test_get_jockey_trainer_multiplier():
    assert get_jockey_trainer_multiplier("Fourie", "Snaith") == 1.10
    assert get_jockey_trainer_multiplier("Unknown", "Unknown") == 1.00
    assert get_jockey_trainer_multiplier("Fourie", "Unknown") == 1.05
    assert get_jockey_trainer_multiplier("Unknown", "Snaith") == 1.05


def test_compute_win_probability():
    prob = compute_win_probability("1-2-1", 60.5, "Fourie", "Snaith", 10)
    assert 0.01 <= prob <= 0.75
    # Higher weight reduces probability
    prob_heavy = compute_win_probability("1-2-1", 62.0, "Fourie", "Snaith", 10)
    assert prob_heavy < prob


def test_build_exotics_blueprint():
    races = [
        {
            "number": 1,
            "runners": [{"number": 1, "name": "H1", "weight": 58, "jockey": "", "trainer": "", "form": "111", "prob": 0.3}],
            "pools": ["JP1"],
            "header": "Race 1 (JP1 Leg 1)"
        },
        {
            "number": 2,
            "runners": [{"number": 2, "name": "H2", "weight": 58, "jockey": "", "trainer": "", "form": "111", "prob": 0.3}],
            "pools": ["BI1"],
            "header": "Race 2 (BI1 Leg 1)"
        },
        {
            "number": 3,
            "runners": [{"number": 3, "name": "H3", "weight": 58, "jockey": "", "trainer": "", "form": "111", "prob": 0.3}],
            "pools": ["PA"],
            "header": "Race 3 (PA Leg 1)"
        },
        {
            "number": 4,
            "runners": [{"number": 4, "name": "H4", "weight": 58, "jockey": "", "trainer": "", "form": "111", "prob": 0.3}],
            "pools": ["P6"],
            "header": "Race 4 (P6 Leg 1)"
        }
    ]

    blueprints, starts = build_exotics_blueprint(races)

    assert starts["JP1"] == 1
    assert starts["BI1"] == 2
    assert starts["PA"] == 3
    assert starts["P6"] == 4
    assert "Jackpot 1" in blueprints
    assert "Bipot 1" in blueprints


def test_pool_detection_exceeds_races():
    """Test that pools exceeding total races are handled gracefully."""
    races = [{"number": i, "runners": [{"number": 1, "name": f"H{i}", "weight": 58, "jockey": "", "trainer": "", "form": "111", "prob": 0.3}], "pools": [], "header": f"Race {i}"} for i in range(1, 6)]
    # 5 races, JP2 starts at race 6 (doesn't exist) — should be omitted
    _, starts = build_exotics_blueprint(races)
    assert "JP2" not in starts


def test_convention_pool_starts_per_card_size():
    """Single TAB-standard table (Sep-2026: 8-race Greyville carded Bipot
    R2-7; TAB runs R1-6 on 8-race cards)."""
    assert convention_pool_starts(8) == {"BI1": 1, "PA": 2, "P6": 3, "JP1": 4, "JP2": 5}
    assert convention_pool_starts(9) == {"BI1": 2, "PA": 3, "P6": 4, "JP1": 5, "JP2": 6}
    assert convention_pool_starts(10) == {"BI1": 2, "PA": 3, "P6": 4, "JP1": 4, "JP2": 7}
    assert convention_pool_starts(6) == {"BI1": 1, "P6": 1, "JP1": 3}
    assert convention_pool_starts(5) == {"JP1": 1}


def test_blueprint_fallback_uses_convention_starts():
    """8 tag-less races fall back to Bipot R1 (not R2)."""
    races = [{"number": i, "runners": [{"number": 1, "name": f"H{i}", "weight": 58, "jockey": "", "trainer": "", "form": "111", "prob": 0.3}], "pools": [], "header": f"Race {i}"} for i in range(1, 9)]
    _, starts = build_exotics_blueprint(races)
    assert starts["BI1"] == 1
    assert starts["PA"] == 2
    assert starts["JP2"] == 5


@pytest.mark.asyncio
async def test_analyze_full_race_card():
    card = """
Race 1 – 11:45 (JP1 Leg 1)
#5 Act Of Grace (60.5kg) – trainer Glen Kotzen, jockey Chad Little (2-247-217)
#10 Sommerstern (60.5kg) – Callan Murray up, Lucinda Woodruff (21-1321)

Race 2 – 12:25 (BI1 Leg 1)
#5 Imilenzeyokududuma (59.5kg) – S Veale/G Puller (6-54542)
#3 Magic Verse (60.5kg) – Justin Snaith/Zac Lloyd (5-25944)
"""
    result = await analyze_full_race_card(card)
    assert result["status"] == "success"
    assert "STRIKE TIPS L7 RACE ANALYSIS" in result["report"]
    assert "Detected Pool Starts" in result["report"]


def test_exotics_module_reimport():
    """Verify the exotics module re-exports work from maf_tool_registry."""
    from core_agent.tools.maf_tool_registry import extract_form_string as reg_extract
    assert reg_extract("#5 Test (60kg) (1-2-3)") == "1-2-3"


def test_empty_form_empty_return():
    """Edge case: empty form should not crash."""
    prob = compute_win_probability("", 58.0, "", "", 10)
    assert 0.01 <= prob <= 0.75


def test_validate_value_bets_caps_per_race():
    """Oct-2026: uncapped lists put 8 singles on one race. Top-3 by edge."""
    from core_agent.core.strike_tips import StrikeTips
    s = StrikeTips.__new__(StrikeTips)
    vbs = [{"horse": f"H{i}", "edge_percent": float(50 - i * 5)} for i in range(8)]
    horses = [f"H{i}" for i in range(8)]
    out = s._validate_value_bets(vbs, horses)
    assert [v["horse"] for v in out] == ["H0", "H1", "H2"]
    # hallucinations still rejected
    out2 = s._validate_value_bets([{"horse": "Ghost", "edge_percent": 99.0}], horses)
    assert out2 == []


def test_validate_value_bets_accepts_case_and_apostrophe_differences():
    """Nov-2026: the card spells runners in caps, the model in sentence case.

    The old exact-match rejected them as "hallucinated" while printing the
    very same name in its runner list, so valid picks were silently dropped.
    """
    from core_agent.core.strike_tips import StrikeTips
    s = StrikeTips.__new__(StrikeTips)
    horses = ["AYZAL", "SHE'S CHOSEN", "MUSIC OF THE NIGHT"]
    out = s._validate_value_bets(
        [
            {"horse": "Ayzal", "edge_percent": 10.0},
            {"horse": "She's Chosen", "edge_percent": 9.0},
            {"horse": "Music of the Night", "edge_percent": 8.0},
            {"horse": "Genuinely Missing", "edge_percent": 99.0},
        ],
        horses,
    )
    assert [v["horse"] for v in out] == [
        "AYZAL", "SHE'S CHOSEN", "MUSIC OF THE NIGHT",
    ]


def test_validate_single_race_pools():
    """Oct-2026: TRIFECTA/QUARTET/EXACTA (1 leg) and PICK 3 (3 legs) survive layout validation."""
    from core_agent.core.strike_tips import _validate_exotic_layout
    plays = [
        {"pool": "TRIFECTA", "legs": [7]},
        {"pool": "QUARTET", "legs": [6]},
        {"pool": "EXACTA", "legs": [4]},
        {"pool": "PICK 3", "legs": [5, 6, 7]},
        {"pool": "QUARTET", "legs": [6, 7]},  # wrong count -> dropped
        {"pool": "MYSTERY", "legs": [1]},  # unknown family -> dropped
    ]
    out = _validate_exotic_layout(plays, 8)
    assert sorted(p["pool"] for p in out) == ["EXACTA", "PICK 3", "QUARTET", "TRIFECTA"]


@pytest.mark.asyncio
async def test_single_race_topup_parses():
    """Focused single-race call returns validated Quartet/Trifecta plays."""
    from core_agent.core.strike_tips import StrikeTips
    import json as _json

    payload = {"exotic_plays": [
        {"pool": "QUARTET", "legs": [7],
         "combinations": [{"race": 7, "banker": "A", "savers": ["B", "C", "D"]}],
         "estimated_dividend": 900.0, "reasoning": "box chaos"},
        {"pool": "TRIFECTA", "legs": [6],
         "combinations": [{"race": 6, "banker": "M", "savers": ["N", "O"]}],
         "estimated_dividend": 400.0, "reasoning": "banker multi"},
    ]}

    class FakeResp:
        status_code = 200

        def json(self):
            return {"choices": [{"message": {"content": _json.dumps(payload)}}]}

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, *a, **k):
            return FakeResp()

    import httpx
    import pytest as _pt
    monkeypatch = _pt.MonkeyPatch()
    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    try:
        s = StrikeTips.__new__(StrikeTips)
        races = [
            {"race_number": 7, "runners": [{"name": n} for n in
             ["A", "B", "C", "D", "E", "F", "G", "H", "I", "J", "K", "L"]]},
            {"race_number": 6, "runners": [{"name": n} for n in
             ["M", "N", "O", "P", "Q", "R", "S", "T"]]},
        ]
        out = await s._analyze_single_race_pools("key", races, "vaal")
    finally:
        monkeypatch.undo()
    assert sorted(p["pool"] for p in out) == ["QUARTET", "TRIFECTA"]


def test_validate_drops_incomplete_combinations():
    """Oct-2026: AI returned the right leg count but omitted a leg's
    selections. Those tickets were carded and bet even though they can never
    win their pool. A partial fill must now be dropped."""
    from core_agent.core.strike_tips import _validate_exotic_layout
    plays = [
        # JACKPOT 4-7 with only leg 4 populated -> dropped
        {"pool": "JACKPOT 1", "legs": [4, 5, 6, 7],
         "combinations": [{"race": 4, "banker": "Casperita", "savers": ["Queen Amina"]}]},
        # PICK 6 3-8 with only legs 3-7 populated -> dropped
        {"pool": "PICK 6", "legs": [3, 4, 5, 6, 7, 8],
         "combinations": [{"race": r, "banker": f"H{r}", "savers": []} for r in range(3, 8)]},
        # Fully populated PICK 6 (all 6 legs) -> kept
        {"pool": "PICK 6", "legs": [3, 4, 5, 6, 7, 8],
         "combinations": [{"race": r, "banker": f"K{r}", "savers": []} for r in range(3, 9)]},
    ]
    out = _validate_exotic_layout(plays, 8)
    assert len(out) == 1
    assert out[0]["pool"] == "PICK 6"
    assert [c["race"] for c in out[0]["combinations"]] == [3, 4, 5, 6, 7, 8]


def test_pool_estimate_dividend_never_sentinel():
    """A missing estimate must scale with the pool family/leg count and never
    fall back to the 2.0 sentinel that produced a bogus potential_return."""
    from core_agent.core.strike_tips import _pool_estimate_dividend

    # Neutral race (no field/odds context): one base band per pool family, not
    # one flat number for every pool.
    assert _pool_estimate_dividend("EXACTA", [4]) == 120.0
    assert _pool_estimate_dividend("TRIFECTA", [7]) == 420.0
    assert _pool_estimate_dividend("QUARTET", [6]) == 1600.0
    assert _pool_estimate_dividend("BIPOT 1", [2, 3, 4, 5, 6, 7]) == 500.0
    assert _pool_estimate_dividend("JACKPOT 1", [4, 5, 6, 7]) == 3000.0
    assert _pool_estimate_dividend("PICK 6", [3, 4, 5, 6, 7, 8]) == 9000.0
    assert _pool_estimate_dividend(None, None) == 450.0
    # Short AI/fallback codes resolve to their family band.
    assert _pool_estimate_dividend("JP1", [4, 5, 6, 7]) == 3000.0
    assert _pool_estimate_dividend("PA", [1, 2, 3, 4, 5, 6, 7]) == 700.0
    # A big, wide-open field pays more than a small formful one — the flat
    # constant (R600 on every Quartet) was the Dec-2026 complaint.
    assert _pool_estimate_dividend("QUARTET", [5], 16, 8.0) > 1600.0
    assert _pool_estimate_dividend("QUARTET", [5], 6, 1.8) < 1600.0
    # Never the 2.0 sentinel, never below the R50 floor.
    assert _pool_estimate_dividend("EXACTA", [1], 2, 1.1) >= 50.0
