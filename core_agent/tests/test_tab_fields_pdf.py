"""TAB fields-sheet parser (Dec-2026).

The sheet is the only source that prices a USA meeting: Betway returns every
Gulfstream runner as "SP", so without this parser the scan had a card and no
market. The fixture below is the real text layer of
``FieldsPDF/International/GULFSTREAM PARK(USA)@2026.12.10.pdf`` (race 7), kept
verbatim — including the PDF's habit of splitting a horse name across two words
("BOD ACIOUS QUEEN") while the forecast line prints it whole.
"""

import pytest

from core_agent.skills.parsers.tab_fields_pdf import (
    fractional_to_decimal,
    parse_fields_sheet,
)

SHEET = """RACE 7: 22:20 - Claiming - (Three Years Old and Upward) Dirt  Stake: $32,000   1207m
No Hor se   Age,Colour,Sex; Wins,Places,Runs Trainer Draw Jockey *=App Wgt 3rd Last Run 2nd Last Run Last Run and Date
1  BOD ACIOUS QUEEN  3Bf  1-4-10  T Moubarak 1 D A Herrera 55.3  6G10 (4.00) 1G11 (0.10) 2G12 (0.50) 01Nov26
 Earn: $33,165 Black, White Horsehead, White Diamond on Sleeves, Black Cap
2  BRENNA  4Dkf  4-5-22  S Pulgarin 2 M A Vasquez 55.3  2G12 (2.25) 5G12 (8.25) 1G11 (4.00) 16Oct26
 Earn: $75,872 Gray with Blue Blocks, Gray Cap
3  MISS MAGICAL  3Bf  2-7-14  B S Dibona 3 J Ocasio 55.3  3G13 (10.75) 2G13 (3.25) 1G16 (2.25) 13Nov26
4  NOON TIME TIDE  3Dkf  1-0-5  E Owens, Jr 4 E Perez 55.3  1M12 (1.00) 7M12 (6.85) 7D16 (38.60) 10Oct26
5  UBIQUE  3Bf  1-1-3  S A Joseph, Jr 5 P Lopez 55.3  2G11 (2.00) 1A14 (2.50) 7S16 (10.00) 19Jul26
6  WARM UP THE BUS  3Bf  2-4-13  J K Sweezey 6 J E Morelos 54.4  5E12 (7.00) 5S12 (5.00) 1G12 (0.50) 01Nov26
7  FULLY ENTITLED  5Bm  5-10-20  K Davey 7 L Reyes 55.3  3G12 (4.00) 7G14 (15.55) 6G12 (14.75) 28Nov26
FORECAST BETTING: 8-5 UBIQUE; 3-1 MISS MAGICAL; 7-2 BRENNA; 9-2 WARM UP THE BUS; 8-1 BODACIOUS QUEEN AND 12-1 AND
UPWARDS OTHERS.
TIPS: 5 UBIQUE 3 MISS MAGICAL 2 BRENNA 6 WARM UP THE BUS
RACE 8: 22:50 - Maiden Claiming - (Three Years Old and Upward) Turf  Stake: $30,000   1609m
2  PARNASSUS  3Bg  0-4-7  J F D'Angelo 2 L Reyes 55.3  2G16 (0.25) 3G16 (2.25) 3G16 (3.00) 20Nov26
3  CHARCOAL BLUE  3Gr/roc  0-0-1  C L Perez 3 J M Rios 55.3     7G16 (46.50) 30Oct26
FORECAST BETTING: 2-1 ROCKON ROCKALL; 5-2 PARNASSUS.
"""


@pytest.fixture()
def races():
    return parse_fields_sheet(
        SHEET, track="Gulfstream Park", jurisdiction="USA", meeting_date="2026-12-10"
    )


def test_two_race_blocks_in_order(races):
    assert [r["race_number"] for r in races] == [7, 8]


def test_header_fields(races):
    r7 = races[0]
    assert r7["race_time"] == "22:20"
    assert r7["race_class"] == "Claiming"
    assert r7["conditions"] == "Three Years Old and Upward"
    assert r7["surface"] == "Dirt"
    assert r7["distance"] == 1207
    assert r7["stake"] == 32000.0


def test_runners_and_columns(races):
    r7 = {r["number"]: r for r in races[0]["runners"]}
    assert sorted(r7) == [1, 2, 3, 4, 5, 6, 7]
    ubique = r7[5]
    assert ubique["horse_name"] == "UBIQUE"
    assert ubique["career"] == "1-1-3"
    assert ubique["trainer"] == "S A Joseph, Jr"
    assert ubique["draw"] == 5
    assert ubique["jockey"] == "P Lopez"
    assert ubique["weight"] == 55.3
    assert ubique["age"] == 3
    assert ubique["form"] == "217"  # oldest -> newest, like ATR form


def test_trainer_with_suffix_keeps_draw(races):
    noon = {r["number"]: r for r in races[0]["runners"]}[4]
    assert noon["trainer"] == "E Owens, Jr"
    assert noon["draw"] == 4
    assert noon["jockey"] == "E Perez"


def test_forecast_prices_become_decimal_odds(races):
    priced = {r["horse_name"]: r["odds_decimal"] for r in races[0]["runners"]}
    assert priced["UBIQUE"] == 2.6  # 8-5
    assert priced["MISS MAGICAL"] == 4.0  # 3-1
    assert priced["BRENNA"] == 4.5  # 7-2
    assert priced["WARM UP THE BUS"] == 5.5  # 9-2


def test_split_name_still_matches_its_price(races):
    """The text layer prints "BOD ACIOUS QUEEN"; the forecast says "BODACIOUS"."""
    bod = {r["number"]: r for r in races[0]["runners"]}[1]
    assert bod["odds_decimal"] == 9.0  # 8-1


def test_unpriced_runner_is_not_priced(races):
    """A horse absent from the forecast line has no price — never a sentinel."""
    noon = {r["number"]: r for r in races[0]["runners"]}[4]
    assert noon["odds_decimal"] is None
    assert noon["odds_fractional"] is None


def test_tips_are_ordered_saddlecloth_numbers(races):
    assert races[0]["tips"] == [5, 3, 2, 6]


def test_end_of_meeting_and_legend_are_not_runners():
    text = SHEET + """
HOW TO READ FIELDS: Runner info shown as follows: Number; Horse; Age; colour;
— END MEETING GULFSTREAM PARK THURSDAY 10 DECEMBER 2026 —
"""
    parsed = parse_fields_sheet(text, track="Gulfstream Park", jurisdiction="USA")
    assert [r["race_number"] for r in parsed] == [7, 8]
    assert sum(len(r["runners"]) for r in parsed) == 9


def test_empty_text_returns_no_races():
    assert parse_fields_sheet("", track="Gulfstream Park") == []


@pytest.mark.parametrize(
    "text,expected",
    [("8-5", 2.6), ("3-1", 4.0), ("1-2", 1.5), ("EVS", 2.0), ("10-1", 11.0), ("", None), ("junk", None)],
)
def test_fractional_to_decimal(text, expected):
    assert fractional_to_decimal(text) == expected
