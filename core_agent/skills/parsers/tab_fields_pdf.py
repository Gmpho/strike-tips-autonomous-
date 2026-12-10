"""TAB "Fields" PDF parser (International / Small card sheets).

Why this exists (Dec-2026): TAB publishes a *fields sheet* per meeting under
``FieldsPDF/International`` and ``FieldsPDF/Small`` — the same sheet it sells
at the counter. Those sheets are the only place a USA meeting carries a price:
Betway returns the Gulfstream card with ``SP`` on every runner, so the scan
had a full card and no market, which means no edge, no value flag, and no
line in the report. The sheet carries a ``FORECAST BETTING`` line
(``8-5 UBIQUE; 3-1 MISS MAGICAL; ... AND 12-1 AND UPWARDS OTHERS``), a
``TIPS`` line, and each runner's last three runs with dates.

Format (one race block, real Gulfstream sheet)::

    RACE 8: 22:50 - Maiden Claiming - (Three Years Old and Upward) Turf  Stake: $30,000   1609m
    No Hor se   Age,Colour,Sex; Wins,Places,Runs Trainer Draw Jockey *=App Wgt 3rd Last Run ...
    2  PARNASSUS  3Bg  0-4-7  J F D’Angelo 2 L Reyes 55.3  2G16 (0.25) 3G16 (2.25) 3G16 (3.00) 20Nov22
     Earn: $28,495 Red, White and Green ‘S,’ ...
    FORECAST BETTING: 2-1 ROCKON ROCKALL; 5-2 PARNASSUS; ...
    TIPS: 7 ROCKON ROCKALL 2 PARNASSUS 8 THUNDER ZEUS 6 SOUPER POWER TAPIT

Conventions the parser relies on:
- Race blocks start with ``RACE <n>: <HH:MM> -``; a sheet ends at
  ``— END MEETING ...`` or the "HOW TO READ FIELDS" legend.
- Runner lines start with the saddlecloth number. ``Earn:`` lines (owner
  colours/earnings) and the colour description that follows each runner are
  skipped — they never start with a saddlecloth number plus a horse name.
- Columns are NOT consistently multi-space separated (``G Baxter 1 M Meneses``),
  so trainer/draw/jockey are split by locating the draw (the last bare integer
  before the weight) rather than by column position.
- Times on the sheet are SAST, which is what the HUD shows and what the
  settlement sidecar expects.

Nothing here guesses: a missing weight, form, or price stays ``None``.
"""

from __future__ import annotations

import re
from typing import Dict, List, Optional

_RACE_RE = re.compile(r"^RACE\s+(?P<num>\d{1,2})\s*:\s*(?P<time>\d{1,2}:\d{2})\s*-\s*(?P<rest>.*)$")
_NUM_NAME_RE = re.compile(r"^(?P<num>\d{1,2})\s{1,4}(?P<name>[^\s].*?)\s{2,}(?P<tail>.*)$")
_AGE_SEX_RE = re.compile(r"^(?P<age>\d{1,2})\s*(?P<sex>[A-Z][A-Za-z/]{1,7})\b")
_CAREER_RE = re.compile(r"^(?P<wins>\d{1,2})-(?P<places>\d{1,2})-(?P<runs>\d{1,3})\b")
_WEIGHT_RE = re.compile(r"(?<![\d.])(?P<kg>\d{1,3}\.\d)\b")
_RUN_RE = re.compile(r"(?P<pos>\d{1,2}|-)(?P<course>[A-Z])(?P<dist>\d{1,4})")
_DATE_RE = re.compile(r"(?P<d>\d{1,2})(?P<m>[A-Za-z]{3})(?P<y>\d{2})")
_DIST_M_RE = re.compile(r"(?P<dist>\d{3,4})\s*m\b")
_STAKE_RE = re.compile(r"Stake:\s*\$?\s*(?P<amt>[\d,]+)")
_SURFACE_RE = re.compile(r"\b(Turf|Dirt|All Weather|Polytrack|Sand|Tapeta)\b", re.IGNORECASE)

_NOISE_PREFIXES = (
    "NO HOR", "EARN:", "FORECAST BETTING", "TIPS:", "HOW TO READ", "DISCLAIMER",
    "TELEVISION", "FREE TAB SHEET", "TAB BETS", "GULFSTREAM", "BELMONT",
    "RACE ", "—", "BIPOT", "JPOT", "PLACE ACC",
)


def _clean(name: str) -> str:
    """Normalise the sheet's unicode quotes/spacing in horse and people names."""
    out = str(name or "")
    for src, dst in (("\u2019", "'"), ("\u2018", "'"), ("\u201c", '"'), ("\u201d", '"')):
        out = out.replace(src, dst)
    return re.sub(r"\s+", " ", out).strip()


def fractional_to_decimal(frac: str) -> Optional[float]:
    """``"8-5"`` -> 2.6, ``"EVS"`` -> 2.0, ``"1-2"`` -> 1.5. None when unusable."""
    t = str(frac or "").strip().upper().replace(" ", "")
    if not t:
        return None
    if t in ("EVS", "EVEN", "EVENS", "1-1"):
        return 2.0
    m = re.fullmatch(r"(\d{1,3})\s*-\s*(\d{1,3})", t)
    if not m:
        return None
    num, den = int(m.group(1)), int(m.group(2))
    if num <= 0 or den <= 0:
        return None
    dec = (num + den) / den
    return round(dec, 3) if dec > 1.0 else None


def _parse_forecast(block_text: str) -> Dict[str, float]:
    """Forecast betting line -> {horse: decimal odds}.

    The line wraps across pages ("... AND 12-1 AND / UPWARDS OTHERS."), and the
    tail means "everything else is 12-1 or longer" — it is not a horse, so it is
    dropped rather than priced.
    """
    prices: Dict[str, float] = {}
    m = re.search(r"FORECAST BETTING:\s*(.+?)(?:\n\s*TIPS:|\n\s*HOW TO READ|\Z)", block_text, re.S)
    if not m:
        return prices
    body = re.sub(r"\s*\n\s*", " ", m.group(1))
    for chunk in re.split(r";", body):
        part = chunk.strip().strip(".")
        if not part:
            continue
        nm = re.match(r"^(?P<frac>\d{1,3}\s*-\s*\d{1,3}|EVS|EVEN|EVENS)\s+(?P<name>.+)$", part, re.I)
        if not nm:
            continue
        name = re.sub(r"\s+AND\s+.*$", "", nm.group("name")).strip()
        if not name or "OTHERS" in name.upper():
            continue
        dec = fractional_to_decimal(nm.group("frac"))
        if dec:
            key = _clean(name).lower()
            prices[key] = dec
            # Whitespace-free alias: the PDF text layer splits some horse names
            # ("BOD ACIOUS QUEEN") that the forecast line prints whole.
            prices[re.sub(r"\s+", "", key)] = dec
    return prices


def _parse_tips(block_text: str) -> List[int]:
    m = re.search(r"\n\s*TIPS:\s*(.+?)(?:\n|HOW TO READ|\Z)", block_text, re.S)
    if not m:
        return []
    out: List[int] = []
    for tok in re.findall(r"\b(\d{1,2})\b(?:\s+[A-Z])", m.group(1) + " "):
        n = int(tok)
        if n not in out:
            out.append(n)
    return out[:4]


def _split_trainer_draw_jockey(middle: str) -> tuple[str, Optional[int], str]:
    """``"J F D'Angelo 2 L Reyes"`` -> ("J F D'Angelo", 2, "L Reyes").

    The draw is the last bare integer in the middle run: gate numbers are small
    integers, while trainer/jockey names are alphabetic (an owner-less senior
    suffix such as ", Jr" is not an integer). Everything left is the trainer and
    everything right is the jockey.
    """
    toks = [t for t in str(middle or "").split(" ") if t]
    idx = None
    for i in range(len(toks) - 1, -1, -1):
        if re.fullmatch(r"\d{1,2}", toks[i]):
            idx = i
            break
    if idx is None:
        return _clean(middle), None, ""
    trainer = _clean(" ".join(toks[:idx]))
    jockey = _clean(" ".join(toks[idx + 1:]))
    if jockey.startswith("*"):
        jockey = jockey.lstrip("*").strip()
    return trainer, int(toks[idx]), jockey


def _parse_runner(line: str) -> Optional[Dict]:
    """One runner line -> dict. Returns None when the line is not a runner."""
    m = _NUM_NAME_RE.match(line)
    if not m:
        return None
    horse = _clean(m.group("name"))
    if not horse or len(horse) < 2 or horse.upper().startswith(("HORSE", "HOR SE")):
        return None
    tail = m.group("tail")

    age = sex = career = None
    am = _AGE_SEX_RE.match(tail)
    if am:
        age = int(am.group("age"))
        sex = am.group("sex")
        tail = tail[am.end():].lstrip()
    cm = _CAREER_RE.match(tail)
    if cm:
        career = f"{cm.group('wins')}-{cm.group('places')}-{cm.group('runs')}"
        tail = tail[cm.end():].lstrip()

    # The weight is the last "NN.N" before the run-form block. Splitting there
    # keeps trainer/jockey names that contain digits intact.
    weights = list(_WEIGHT_RE.finditer(tail))
    if not weights:
        return None
    wm = weights[-1]
    middle = tail[: wm.start()].rstrip()
    form_blob = tail[wm.end():].strip()
    try:
        weight = float(wm.group("kg"))
    except ValueError:
        weight = None

    trainer, draw, jockey = _split_trainer_draw_jockey(middle)

    runs: List[str] = []
    for rm in _RUN_RE.finditer(form_blob):
        pos = rm.group("pos")
        runs.append("-" if pos == "-" else str(int(pos)))
    last_run_date = None
    dm = _DATE_RE.search(form_blob)
    if dm:
        last_run_date = f"{dm.group('d')}{dm.group('m')}{dm.group('y')}"

    first_run = "FIRST RUN" in form_blob.upper()
    return {
        "number": int(m.group("num")),
        "horse_name": horse,
        "age": age,
        "sex": sex,
        "career": career,
        "trainer": trainer or None,
        "draw": draw,
        "jockey": jockey or None,
        "weight": weight,
        # Newest run is on the right on TAB sheets, so the finished positions
        # read left-to-right oldest -> newest, exactly like ATR's "426" form.
        "form": ("".join(runs) if runs else None) if not first_run else None,
        "last_run_date": last_run_date,
        "first_run": first_run,
        "odds_decimal": None,
        "odds_fractional": None,
    }


def _parse_header(rest: str) -> Dict:
    """``"Maiden Claiming - (Two Years Old) Turf  Stake: $30,000   1609m"``."""
    text = re.sub(r"\s+", " ", str(rest or "")).strip()
    surface = None
    sm = _SURFACE_RE.search(text)
    if sm:
        surface = sm.group(1).title()
    stake = None
    stm = _STAKE_RE.search(text)
    if stm:
        try:
            stake = float(stm.group("amt").replace(",", ""))
        except ValueError:
            stake = None
    distance = None
    dm = _DIST_M_RE.search(text)
    if dm:
        try:
            distance = int(dm.group("dist"))
        except ValueError:
            distance = None
    # Class = text before the eligibility bracket; conditions = the bracket.
    before = text.split("(")[0].strip(" -")
    race_class = before.split(" - ")[0].strip() if before else None
    conditions = None
    bm = re.search(r"\(([^)]+)\)", text)
    if bm:
        conditions = bm.group(1).strip()
    return {
        "race_class": race_class or None,
        "conditions": conditions,
        "surface": surface,
        "stake": stake,
        "distance": distance,
    }


def parse_fields_sheet(
    text: str,
    *,
    track: str,
    jurisdiction: str = "",
    meeting_date: Optional[str] = None,
) -> List[Dict]:
    """Parse a TAB fields sheet into races with runners and forecast prices.

    Args:
        text: Extracted PDF text (PyMuPDF/``fitz`` output).
        track: Display name for the meeting (``"Gulfstream Park"``).
        jurisdiction: Manifest region code (``"USA"``, ``"UK"``...).
        meeting_date: ISO date of the card; ``None`` when the sheet is undated.

    Returns:
        One dict per race, in race-number order. Empty when nothing parsed —
        the caller must treat that as "no card", never as "no runners".
    """
    raw = str(text or "")
    if not raw.strip():
        return []
    # Never parse the back-page legend as runners.
    cut = raw.find("HOW TO READ FIELDS")
    if cut > 0:
        raw = raw[:cut]
    end = raw.find("END MEETING")
    if end > 0:
        raw = raw[:end]

    lines = [ln.rstrip() for ln in raw.splitlines()]
    blocks: List[tuple[int, str, str, List[str]]] = []
    i = 0
    while i < len(lines):
        m = _RACE_RE.match(lines[i].strip())
        if not m:
            i += 1
            continue
        num = int(m.group("num"))
        time_s = m.group("time")
        rest = m.group("rest")
        body: List[str] = []
        i += 1
        while i < len(lines) and not _RACE_RE.match(lines[i].strip()):
            body.append(lines[i])
            i += 1
        blocks.append((num, time_s, rest, body))

    out: List[Dict] = []
    for num, time_s, rest, body in blocks:
        block_text = "\n".join(body)
        header = _parse_header(rest)
        prices = _parse_forecast(block_text)
        runners: List[Dict] = []
        seen_numbers = set()
        for ln in body:
            stripped = ln.strip()
            if not stripped:
                continue
            up = stripped.upper()
            if up.startswith(_NOISE_PREFIXES):
                continue
            run = _parse_runner(ln)
            if not run:
                continue
            if run["number"] in seen_numbers:
                # Coupled entry (1, 1A) reuses the number: keep both, keyed by
                # name, but never let one overwrite the other.
                pass
            seen_numbers.add(run["number"])
            # The PDF text layer splits some names ("BOD ACIOUS QUEEN") while
            # the forecast line prints them whole ("BODACIOUS QUEEN"), so match
            # with whitespace removed before giving up on the price.
            dec = prices.get(run["horse_name"].lower()) or prices.get(
                re.sub(r"\s+", "", run["horse_name"]).lower()
            )
            if dec:
                run["odds_decimal"] = dec
                # Show the sheet's own fractional price; never invent one.
                run["odds_fractional"] = _fractional_text(dec)
            runners.append(run)
        if not runners:
            continue
        out.append({
            "track": track,
            "jurisdiction": (jurisdiction or "").upper(),
            "meeting_date": meeting_date,
            "race_number": num,
            "race_time": time_s,
            "conditions": header["conditions"],
            "race_class": header["race_class"],
            "surface": header["surface"],
            "stake": header["stake"],
            "distance": header["distance"],
            "runners": runners,
            "tips": _parse_tips(block_text),
            "priced_runners": sum(1 for r in runners if r.get("odds_decimal")),
        })
    out.sort(key=lambda r: r["race_number"])
    return out


def _fractional_text(dec: float) -> Optional[str]:
    """2.6 -> "8-5" for display. Only for the exact fractions TAB prints."""
    table = {
        2.0: "1-1", 1.5: "1-2", 2.5: "6-4", 2.6: "8-5", 2.75: "7-4", 3.0: "2-1",
        3.25: "9-4", 3.5: "5-2", 3.75: "11-4", 4.0: "3-1", 4.5: "7-2", 5.0: "4-1",
        5.5: "9-2", 6.0: "5-1", 6.5: "11-2", 7.0: "6-1", 8.0: "7-1", 9.0: "8-1",
        10.0: "9-1", 11.0: "10-1", 13.0: "12-1", 15.0: "14-1", 17.0: "16-1",
        21.0: "20-1", 26.0: "25-1", 34.0: "33-1", 41.0: "40-1", 51.0: "50-1",
        67.0: "66-1", 101.0: "100-1",
    }
    return table.get(round(float(dec), 2))
