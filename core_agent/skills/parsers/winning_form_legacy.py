"""Winning Form legacy SA race-day intel (read-only HTML).

The legacy site (``legacy.winningform.co.za``) publishes, per meeting:

* **Magic Tips** (``<code>_A.htm``) — Top Bet / Value Bet, Best Bets and the
  per-race star picks (runner name + number + jockey).
* **Money Horses** (``_M.htm``) — backed/beaten flags, run comments, the
  Specialists and Important Changes lists.
* **Who's Hot** (``_H.htm``) — jockey and trainer "Hot" ratings with previous
  30 rides/runners, today's-course record and current-season record.
* **WF Predicts** (``_P.htm``) — projected finish order per race.
* **Trainer/Jockey Combinations** (``2<code>_<race>.htm``) — current and
  previous-season strike rates for the trainer/jockey pair.

Everything here is an *enrichment* source: it never overwrites our measured
edge columns, never fills a missing rating, and never invents a value. Every
parser is written structurally (header labels, cell shape) rather than against
fixed table indexes, and any section that fails to parse is dropped instead of
guessed. When a refresh breaks — site redesign, an outage, a changed page — the
last good cache section is kept and marked stale, so the PDF keeps working and
heals itself on the next successful refresh.

The race-day request path reads the cache only (``get_cached_meeting_intel``).
Network refreshes happen via ``fetch_winning_form_intel`` / the CLI:

    python -m core_agent.skills.parsers.winning_form_legacy --track Vaal --date 2026-12-17
"""

from __future__ import annotations

import argparse
import asyncio
import html as html_lib
import json
import logging
import os
import re
from datetime import date, datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("winning-form-legacy")

BASE_URL = "https://legacy.winningform.co.za"
SCHEMA_VERSION = 2
SAST = timezone(timedelta(hours=2))

# Region folders the legacy site uses. Matching is by date first, then track
# name; this map only narrows which meeting block on cover.htm is ours.
REGION_BY_TRACK = {
    "vaal": "GAU",
    "vaal classic": "GAU",
    "turffontein": "GAU",
    "turffontein inside": "GAU",
    "turffontein standside": "GAU",
    "kenilworth": "WCP",
    "durbanville": "WCP",
    "greyville": "KZN",
    "scottsville": "KZN",
    "fairview": "ECP",
}

_SECTION_KEYS = ("magic_tips", "money_horses", "whos_hot", "wf_predicts", "jt_combos")


def _clean(value: Any) -> str:
    return " ".join(str(value or "").replace("\xa0", " ").split())


def _region_for_track(track: str) -> Optional[str]:
    key = _clean(track).lower()
    key = re.sub(r"\((?:sa|uk|ire|fra|usa|aus|ex)\)", "", key).strip()
    for prefix in ("hollywoodbets ", "tab "):
        if key.startswith(prefix):
            key = key[len(prefix):].strip()
    if key in REGION_BY_TRACK:
        return REGION_BY_TRACK[key]
    for name, region in REGION_BY_TRACK.items():
        if key.startswith(name) or name in key:
            return region
    return None


def _parse_int(value: Any) -> Optional[int]:
    m = re.search(r"-?\d+", _clean(value))
    return int(m.group(0)) if m else None


def _parse_float(value: Any) -> Optional[float]:
    m = re.search(r"-?\d+(?:\.\d+)?", _clean(value).replace(",", ""))
    return float(m.group(0)) if m else None


def _parse_iso_date(text: str) -> Optional[str]:
    """'Thursday, 17 December 2026' -> '2026-12-17' (no locale dependence)."""
    m = re.search(r"(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})", _clean(text))
    if not m:
        return None
    months = {
        "january": 1, "february": 2, "march": 3, "april": 4, "may": 5,
        "june": 6, "july": 7, "august": 8, "september": 9, "october": 10,
        "november": 11, "december": 12,
    }
    month = months.get(m.group(2).lower())
    if not month:
        return None
    try:
        return date(int(m.group(3)), month, int(m.group(1))).isoformat()
    except ValueError:
        return None


def _soup(html: str):
    try:
        from bs4 import BeautifulSoup

        return BeautifulSoup(html, "html.parser")
    except Exception as exc:  # pragma: no cover - dependency is pinned
        logger.debug("BeautifulSoup unavailable: %s", exc)
        return None


def _row_cells(tr) -> list:
    return tr.find_all(["td", "th"], recursive=False)


def _row_texts(tr) -> List[str]:
    return [_clean(c.get_text(" ", strip=True)) for c in _row_cells(tr)]


def _find_table_by_header(soup, required: List[str], *, min_cells: int = 0):
    """First table whose header row contains every label in ``required``."""
    wanted = {r.upper() for r in required}
    for table in soup.find_all("table"):
        for tr in table.find_all("tr"):
            texts = {t.upper() for t in _row_texts(tr)}
            if wanted.issubset(texts):
                if min_cells and len(_row_cells(tr)) < min_cells:
                    continue
                return table
    return None


# ----------------------------------------------------------------- parsing


def parse_update_time(html: str) -> Optional[str]:
    """Return the page's 'Previous update' timestamp as an ISO SAST string."""
    m = re.search(
        r"Previous\s+update(?:\s|&nbsp;|:)*([A-Za-z]+,\s+[A-Za-z]+\s+\d{1,2},?\s+\d{4}\s+\d{1,2}:\d{2}:\d{2})",
        html or "",
        re.I,
    )
    if not m:
        return None
    stamp = _clean(m.group(1))
    try:
        dt = datetime.strptime(stamp, "%A, %B %d, %Y %H:%M:%S")
    except ValueError:
        try:
            dt = datetime.strptime(stamp.title(), "%A, %B %d, %Y %H:%M:%S")
        except ValueError:
            return None
    return dt.replace(tzinfo=SAST).isoformat()


def _tag_strip(fragment: str) -> str:
    return _clean(html_lib.unescape(re.sub(r"<[^>]+>", " ", fragment or "")))


def parse_cover(html: str) -> List[Dict[str, Any]]:
    """Meetings advertised on cover.htm: region, code, date, track title, links."""
    meetings: List[Dict[str, Any]] = []
    # Heading spans look like:
    #   <span class="rb2">TAB Vaal Classic (GAU)<br>
    #   Thursday, 17 December 2026</span><br>
    # Attributes/order vary, so match the class token rather than the full tag.
    pattern = re.compile(
        r'<span[^>]*class=["\'][^"\']*\brb2\b[^"\']*["\'][^>]*>(.*?)</span>',
        re.I | re.S,
    )
    matches = list(pattern.finditer(html or ""))
    for idx, m in enumerate(matches):
        inner = m.group(1)
        parts = re.split(r"<br\s*/?>", inner, maxsplit=1, flags=re.I)
        title = _tag_strip(parts[0])
        if not title:
            continue
        date_text = _tag_strip(parts[1]) if len(parts) > 1 else ""
        meeting_date = _parse_iso_date(date_text)
        region_m = re.search(r"\(([A-Z]{2,4})\)", title)
        region = region_m.group(1).upper() if region_m else None
        chunk_end = matches[idx + 1].start() if idx + 1 < len(matches) else len(html)
        chunk = html[m.end():chunk_end]
        links = re.findall(r'href=["\']([^"\']+)["\']', chunk, re.I)
        code = None
        page_href = None
        race_pages: Dict[int, str] = {}
        for href in links:
            hm = re.search(r"([A-Z]{3})/(?:2)?([A-Z]\d{6})_(?:A\.htm|(\d+)\.htm)", href, re.I)
            if not hm:
                continue
            link_region = hm.group(1).upper()
            if region and link_region != region and not region_m:
                continue
            if hm.group(3):
                race_pages[int(hm.group(3))] = href
            else:
                code = hm.group(2).upper()
                page_href = href
        if not code:
            for href in links:
                hm = re.search(r"([A-Z]{3})/2([A-Z]\d{6})_\d+\.htm", href, re.I)
                if hm:
                    code = hm.group(2).upper()
                    break
        if not code or not meeting_date:
            continue
        link_region_match = re.search(r"([A-Z]{3})/", page_href or "")
        if region is None and link_region_match:
            region = link_region_match.group(1).upper()
        if not page_href:
            page_href = f"{region or 'GAU'}/{code}_A.htm"
        meetings.append(
            {
                "title": title,
                "region": region,
                "code": code,
                "date": meeting_date,
                "page_href": page_href,
                "races": sorted(race_pages),
            }
        )
    return meetings

def pick_meeting(
    meetings: List[Dict[str, Any]], track: str, race_day: str
) -> Optional[Dict[str, Any]]:
    region = _region_for_track(track)
    candidates = [m for m in meetings if m.get("date") == race_day]
    if region:
        candidates = [m for m in candidates if (m.get("region") or "").upper() == region] or candidates
    track_key = _clean(track).lower()
    # Drop common sponsor/prefix words for title matching.
    tokens = [
        t for t in re.split(r"[^a-z]+", track_key)
        if t and t not in {"tab", "hollywoodbets", "classic", "inside", "standside", "park"}
    ]
    for meeting in candidates:
        title = (meeting.get("title") or "").lower()
        if tokens and any(tok in title for tok in tokens):
            return meeting
    return candidates[0] if candidates else None


def _is_reserve_jockey(jockey: Optional[str]) -> bool:
    """True for placeholder fluid-jockey rows ('*Reserve'), never real riders."""
    return bool(jockey) and str(jockey).lstrip("*").strip().lower().startswith("reserve")


def parse_magic_tips(html: str) -> Dict[str, Any]:
    soup = _soup(html)
    if soup is None:
        return {}
    result: Dict[str, Any] = {}

    # Top Bet / Value Bet live in cells labelled "TOP BET FOR TODAY:" etc.
    def _labelled_pick(label: str) -> Optional[Dict[str, Any]]:
        for cell in soup.find_all(["td", "div"]):
            text = _clean(cell.get_text(" ", strip=True))
            if not text.upper().startswith(label):
                continue
            m = re.search(
                r"Race\s*(\d+)\s*:\s*(.+?)\s*\((\d+)\)\s*(?:\(([^)]+)\))?",
                text,
                re.I,
            )
            if not m:
                continue
            return {
                "race": int(m.group(1)),
                "horse": _clean(m.group(2)),
                "number": int(m.group(3)),
                "note": _clean(m.group(4)) or None,
            }
        return None

    top_bet = _labelled_pick("TOP BET FOR TODAY")
    if top_bet:
        result["top_bet"] = top_bet
    value_bet = _labelled_pick("VALUE BET FOR TODAY")
    if value_bet:
        result["value_bet"] = value_bet

    # Best Bets: a table whose rows are [ 'Race N:', 'HORSE(7)' ].
    best_bets: List[Dict[str, Any]] = []
    for tr in soup.find_all("tr"):
        cells = _row_texts(tr)
        if len(cells) != 2:
            continue
        rm = re.match(r"^Race\s*(\d+)\s*:$", cells[0], re.I)
        hm = re.match(r"^(.+?)\((\d+)\)$", cells[1])
        if not rm or not hm:
            continue
        best_bets.append(
            {
                "race": int(rm.group(1)),
                "horse": _clean(hm.group(1)),
                "number": int(hm.group(2)),
            }
        )
    if best_bets:
        result["best_bets"] = best_bets

    # Star picks: header row RACE / ***** / **** / *** / ** / *.
    star_table = None
    for table in soup.find_all("table"):
        for tr in table.find_all("tr"):
            texts = [t.strip("* ").upper() for t in _row_texts(tr)]
            raw = _row_texts(tr)
            if len(raw) == 6 and raw[0].upper() == "RACE" and raw[1:] == ["*****", "****", "***", "**", "*"]:
                star_table = table
                break
            # tolerate a stray header star count cell that lost its asterisks
            if len(texts) == 6 and texts[0] == "RACE":
                star_table = table
                break
        if star_table is not None:
            break

    races: Dict[str, List[Dict[str, Any]]] = {}
    if star_table is not None:
        seen_header = False
        for tr in star_table.find_all("tr"):
            if not seen_header:
                raw = _row_texts(tr)
                if len(raw) == 6 and raw[0].upper() == "RACE":
                    seen_header = True
                continue
            cells = _row_cells(tr)
            if len(cells) != 6:
                continue
            race_no = _parse_int(cells[0].get_text("\n", strip=True).splitlines()[0] if cells[0].get_text("\n", strip=True).splitlines() else cells[0].get_text())
            if not race_no:
                continue
            picks: List[Dict[str, Any]] = []
            for idx, cell in enumerate(cells[1:6]):
                stars = 5 - idx
                lines = [_clean(x) for x in cell.get_text("\n", strip=True).splitlines() if _clean(x)]
                horse = number = jockey = None
                if len(lines) >= 2 and re.fullmatch(r"\d+", lines[1]):
                    horse = lines[0]
                    number = int(lines[1])
                    jockey = _clean(" ".join(lines[2:])).lstrip("!").strip() or None
                else:
                    joined = _clean(" ".join(lines))
                    m = re.match(r"^(.+?)\s+(\d+)\s*!?\s*([A-Za-z].*)?$", joined)
                    if m:
                        horse = _clean(m.group(1))
                        number = int(m.group(2))
                        jockey = _clean(m.group(3)).lstrip("!").strip() or None
                if not horse or number is None:
                    continue
                if _is_reserve_jockey(jockey):
                    continue
                picks.append(
                    {
                        "stars": stars,
                        "horse": horse,
                        "number": number,
                        "jockey": jockey,
                    }
                )
            if picks:
                races[str(race_no)] = picks
    if races:
        result["races"] = races
    return result


def _join_name_with_claim(value: str) -> str:
    return _clean(value).lstrip("!").strip()


def parse_money_horses(html: str) -> Dict[str, Any]:
    soup = _soup(html)
    if soup is None:
        return {}
    result: Dict[str, Any] = {}

    def _looks_like_header(cells: List[str]) -> bool:
        upper = [c.upper() for c in cells]
        return "HORSE" in upper and ("O.P." in upper or "S.P." in upper or "FIN" in upper)

    for table in soup.find_all("table"):
        rows = table.find_all("tr")
        if not rows:
            continue
        header = _row_texts(rows[0])
        if not _looks_like_header(header):
            continue
        runners: List[Dict[str, Any]] = []
        for tr in rows[1:]:
            cells = _row_texts(tr)
            if len(cells) < 8:
                continue
            race_no = _parse_int(cells[0])
            number = _parse_int(cells[1])
            horse = cells[2]
            if race_no is None or number is None or not horse:
                continue
            # Column layout: Rc | No | Horse | backing | O.P. | S.P. | Fin | Comment | Date | Crs | Class | Dist | Jockey
            backing = cells[3] if len(cells) > 3 else ""
            op = cells[4] if len(cells) > 4 else ""
            sp = cells[5] if len(cells) > 5 else ""
            fin = cells[6] if len(cells) > 6 else ""
            comment = cells[7] if len(cells) > 7 else ""
            run_date = cells[8] if len(cells) > 8 else ""
            course = cells[9] if len(cells) > 9 else ""
            klass = cells[10] if len(cells) > 10 else ""
            dist = cells[11] if len(cells) > 11 else ""
            jockey = _join_name_with_claim(cells[12]) if len(cells) > 12 else ""
            if _is_reserve_jockey(jockey):
                continue
            runners.append(
                {
                    "race": race_no,
                    "number": number,
                    "horse": horse,
                    "backing": backing or None,
                    "op": op or None,
                    "sp": sp or None,
                    "finish": fin or None,
                    "comment": comment or None,
                    "date": run_date or None,
                    "course": course or None,
                    "class": klass or None,
                    "distance": dist or None,
                    "jockey": jockey or None,
                }
            )
        if runners:
            result["runners"] = runners
            break

    # Specialists / Important lists: located by their banner image when
    # present, otherwise by note wording. Failure to classify keeps the list
    # under "notes" rather than dropping it silently.
    specialists: List[Dict[str, Any]] = []
    important: List[Dict[str, Any]] = []
    notes: List[Dict[str, Any]] = []

    def _scan_list_table(table, bucket: str) -> None:
        for tr in table.find_all("tr")[1:]:
            cells = _row_texts(tr)
            if len(cells) < 4:
                continue
            race_no = _parse_int(cells[0])
            number = _parse_int(cells[1])
            horse = cells[2]
            note = _clean(" ".join(cells[3:]))
            if race_no is None or number is None or not horse or not note:
                continue
            entry = {"race": race_no, "number": number, "horse": horse, "note": note}
            if bucket == "specialists":
                specialists.append(entry)
            elif bucket == "important":
                important.append(entry)
            else:
                notes.append(entry)

    imgs = soup.find_all("img")
    found_by_banner = False
    for img in imgs:
        title = _clean(img.get("title") or img.get("alt") or "").lower()
        if "specialist" in title:
            table = img.find_next("table")
            if table is not None:
                _scan_list_table(table, "specialists")
                found_by_banner = True
        elif "important" in title:
            table = img.find_next("table")
            if table is not None:
                _scan_list_table(table, "important")
                found_by_banner = True

    if not found_by_banner:
        # Structural fallback: 4-column Rc/No/Horse tables we have not already
        # used for the runners list.
        for table in soup.find_all("table"):
            rows = table.find_all("tr")
            if len(rows) < 2:
                continue
            header = _row_texts(rows[0])
            if not (len(header) == 4 and [h.upper() for h in header[:3]] == ["RC", "NO", "HORSE"]):
                continue
            if _looks_like_header(header):
                continue
            body_text = " ".join(_row_texts(tr)[-1] for tr in rows[1:] if len(_row_texts(tr)) >= 4).lower()
            if "strike" in body_text or "changed stables" in body_text:
                _scan_list_table(table, "important")
            elif "distance winner" in body_text or "winner," in body_text:
                _scan_list_table(table, "specialists")
            else:
                _scan_list_table(table, "notes")

    if specialists:
        result["specialists"] = specialists
    if important:
        result["important"] = important
    if notes:
        result["notes"] = notes
    return result


def parse_whos_hot(html: str) -> Dict[str, Any]:
    soup = _soup(html)
    if soup is None:
        return {}
    result: Dict[str, List[Dict[str, Any]]] = {}

    def _stat_block(cells: List[str], start: int) -> Dict[str, Optional[float]]:
        return {
            "runs": _parse_int(cells[start]) if len(cells) > start else None,
            "wins": _parse_int(cells[start + 1]) if len(cells) > start + 1 else None,
            "seconds": _parse_int(cells[start + 2]) if len(cells) > start + 2 else None,
            "thirds": _parse_int(cells[start + 3]) if len(cells) > start + 3 else None,
            "win_pct": _parse_float(cells[start + 4]) if len(cells) > start + 4 else None,
            "place_pct": _parse_float(cells[start + 5]) if len(cells) > start + 5 else None,
        }

    for table in soup.find_all("table"):
        rows = table.find_all("tr")
        header_idx = None
        role = None
        for i, tr in enumerate(rows):
            cells = _row_texts(tr)
            upper = [c.upper() for c in cells]
            if "HOT" in upper:
                if "JOCKEY" in upper:
                    role = "jockeys"
                elif "TRAINER" in upper:
                    role = "trainers"
                if role:
                    header_idx = i
                    break
        if header_idx is None or role is None:
            continue
        entries: List[Dict[str, Any]] = []
        for tr in rows[header_idx + 1:]:
            cells = _row_texts(tr)
            if len(cells) < 8:
                continue
            hot = _parse_int(cells[0])
            name = cells[1]
            if hot is None or not name:
                continue
            entry: Dict[str, Any] = {
                "name": name,
                "hot": hot,
                "last30": _stat_block(cells, 2),
            }
            if len(cells) >= 15:
                entry["course"] = _stat_block(cells, 9)
            if len(cells) >= 22:
                entry["season"] = _stat_block(cells, 16)
            if len(cells) >= 24:
                entry["los_seq"] = _parse_int(cells[23])
            entries.append(entry)
        if entries:
            result[role] = entries
    return result


def parse_predicts(html: str) -> Dict[str, Any]:
    """WF Predicts: projected finish order per race (PredLbh)."""
    soup = _soup(html)
    if soup is None:
        return {}
    pending_races: List[int] = []
    races: Dict[str, List[Dict[str, Any]]] = {}
    for table in soup.find_all("table"):
        rows = table.find_all("tr")
        if not rows:
            continue
        first_cells = _row_texts(rows[0])
        # Race header strip: ['1', 'Workriders Maiden Plate (F) 12.15', '1200m 9 Runners']
        if (
            len(first_cells) == 3
            and _parse_int(first_cells[0]) is not None
            and "runner" in first_cells[2].lower()
        ):
            pending_races.append(int(_parse_int(first_cells[0])))
            continue
        header = [c.upper() for c in _row_texts(rows[0])]
        if header[:3] != ["NO", "HORSE", "PREDLBH"]:
            continue
        race_no = pending_races.pop(0) if pending_races else None
        if race_no is None:
            continue
        entries: List[Dict[str, Any]] = []
        for tr in rows[1:]:
            cells = _row_texts(tr)
            if len(cells) < 7:
                continue
            number = _parse_int(cells[0])
            horse = cells[1]
            if number is None or not horse:
                continue
            jockey = cells[3].lstrip("!").strip()
            if _is_reserve_jockey(jockey):
                continue
            entries.append(
                {
                    "number": number,
                    "horse": horse,
                    "pred_lbh": _parse_float(cells[2]),
                    "jockey": jockey or None,
                    "mass": _parse_float(cells[4]),
                    "draw": _parse_int(cells[5]),
                    "mr": _parse_int(cells[6]),
                }
            )
        if entries:
            races[str(race_no)] = entries
    return {"races": races} if races else {}


def parse_jt_combos(html: str) -> List[Dict[str, Any]]:
    """Trainer/Jockey Combination table rows on a race page."""
    soup = _soup(html)
    if soup is None:
        return []
    for table in soup.find_all("table"):
        text = table.get_text(" ", strip=True)
        if "Trainer/Jockey Combinations" not in text:
            continue
        rows = table.find_all("tr")
        header_idx = None
        for i, tr in enumerate(rows):
            cells = [_clean(c) for c in _row_texts(tr)]
            if len(cells) >= 9 and cells[0].upper() == "NO" and cells[1].upper() == "TRAINER":
                header_idx = i
                break
        if header_idx is None:
            continue
        entries: List[Dict[str, Any]] = []
        for tr in rows[header_idx + 1:]:
            cells = _row_texts(tr)
            if len(cells) < 9 or len(cells) % 9 != 0:
                continue
            for start in range(0, len(cells), 9):
                block = cells[start:start + 9]
                if _parse_int(block[0]) is None:
                    continue
                trainer = block[1].strip()
                jockey = block[2].lstrip("!").strip()
                if not trainer or not jockey:
                    continue
                # Reserve declarations have no real rider/stats and clutter the PDF.
                if _is_reserve_jockey(jockey):
                    continue
                entries.append(
                    {
                        "trainer": trainer,
                        "jockey": jockey,
                        "runs": _parse_int(block[3]),
                        "wins": _parse_int(block[4]),
                        "seconds": _parse_int(block[5]),
                        "thirds": _parse_int(block[6]),
                        "win_pct": _parse_float(block[7]),
                        "place_pct": _parse_float(block[8]),
                    }
                )
        if entries:
            return entries
    return []


# ------------------------------------------------------------------- cache


def _cache_dir(cache_dir: Optional[str] = None) -> Path:
    if cache_dir:
        return Path(cache_dir)
    try:
        from core_agent.config.paths import DATA_DIR

        return Path(DATA_DIR) / "pdf_cache"
    except Exception:
        return Path("data") / "pdf_cache"


def _cache_path(track: str, race_day: str, cache_dir: Optional[str] = None) -> Path:
    region = _region_for_track(track) or "sa"
    slug = re.sub(r"[^a-z0-9]+", "_", _clean(track).lower()).strip("_") or "meeting"
    # Region+date identifies the meeting even if the legacy letter code changes;
    # the slug keeps track-specific meetings apart.
    return _cache_dir(cache_dir) / f"winning_form_{region}_{slug}_{race_day}.json"


def _has_any_section(payload: Dict[str, Any]) -> bool:
    return any(bool(payload.get(k)) for k in _SECTION_KEYS)


def _load_cache_file(path: Path) -> Optional[Dict[str, Any]]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return None
    if not isinstance(data, dict) or not data.get("available"):
        return None
    return data


def get_cached_meeting_intel(
    track: str, race_day: str, cache_dir: Optional[str] = None
) -> Optional[Dict[str, Any]]:
    """Read a previously refreshed Winning Form payload. Never hits the network.

    Track names come from the live board and vary ("Vaal", "Vaal Classic",
    "TAB Vaal Classic"), while the cached filename includes a track slug. Read
    the exact path first, then fall back to region+date matches so naming drift
    never hides a good cache.
    """
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", race_day or ""):
        return None
    candidates = [_cache_path(track, race_day, cache_dir)]
    region = _region_for_track(track)
    if region:
        base = _cache_dir(cache_dir)
        try:
            candidates.extend(
                sorted(base.glob(f"winning_form_{region}_*_{race_day}.json"))
            )
        except OSError:
            pass
    seen: set[str] = set()
    for path in candidates:
        key = str(path)
        if key in seen:
            continue
        seen.add(key)
        data = _load_cache_file(path)
        if not data:
            continue
        if data.get("schema_version") != SCHEMA_VERSION:
            # Older cache is still usable if it has sections; stamp the schema
            # so callers see the current shape, never discard real data.
            data = {**data, "schema_version": SCHEMA_VERSION}
        return data
    return None

def _atomic_write(path: Path, payload: Dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
        os.replace(tmp, path)
    except OSError as exc:
        logger.debug("Winning Form cache write failed: %s", exc)
        return
    # Best-effort: make the cache visible to sibling Modal containers.
    try:
        from core_agent.core.volume_sync import commit_volume

        commit_volume()
    except Exception:
        pass


def _decode(raw: bytes) -> str:
    return raw.decode("iso-8859-1", errors="replace")


async def _get_text(client, url: str, timeout: float = 15.0) -> Optional[str]:
    try:
        resp = await asyncio.wait_for(client.get(url), timeout=timeout)
        if getattr(resp, "status_code", 0) != 200:
            logger.debug("Winning Form %s -> HTTP %s", url, getattr(resp, "status_code", "?"))
            return None
        content = getattr(resp, "content", b"")
        return _decode(content if isinstance(content, (bytes, bytearray)) else str(content).encode("latin-1", "replace"))
    except Exception as exc:
        logger.debug("Winning Form fetch failed %s: %s", url, exc)
        return None


def _merge_sections(
    previous: Optional[Dict[str, Any]], fresh: Dict[str, Any]
) -> Tuple[Dict[str, Any], List[str]]:
    """Prefer freshly parsed sections; keep last good ones when a section breaks."""
    merged: Dict[str, Any] = {}
    degraded: List[str] = []
    for key in _SECTION_KEYS:
        new_val = fresh.get(key)
        if new_val:
            merged[key] = new_val
        elif previous and previous.get(key):
            merged[key] = previous[key]
            degraded.append(key)
    return merged, degraded


async def fetch_winning_form_intel(
    track: str,
    race_day: str,
    *,
    cache_dir: Optional[str] = None,
    client=None,
) -> Dict[str, Any]:
    """Refresh Winning Form intel for a track/day and cache it.

    Fail-closed and self-healing:
    * discovery or page failures never raise;
    * newly failed sections keep the last good cached section (marked degraded);
    * a completely broken parse never overwrites a good cache file.
    """
    from core_agent.core.http_client import get_async_client

    cache_path = _cache_path(track, race_day, cache_dir)
    try:
        date.fromisoformat(race_day)
    except Exception:
        return {"available": False, "reason": "invalid race_day"}
    previous = _load_cache_file(cache_path)
    region = _region_for_track(track)
    if not region:
        return previous or {"available": False, "reason": "track not covered"}

    own_client = client is None
    http = client or get_async_client(timeout=15)
    try:
        cover_html = await _get_text(http, f"{BASE_URL}/cover.htm")
        meeting = None
        if cover_html:
            try:
                meeting = pick_meeting(parse_cover(cover_html), track, race_day)
            except Exception as exc:
                logger.debug("Winning Form cover parse failed: %s", exc)
                meeting = None

        if meeting is None and previous and previous.get("meeting"):
            # Self-heal: cover layout changed or site down — reuse last known
            # meeting coordinates to fetch the pages directly.
            prev_meeting = previous.get("meeting") or {}
            if prev_meeting.get("code") and prev_meeting.get("region") == region:
                meeting = prev_meeting

        if not meeting or not meeting.get("code"):
            if previous:
                return {**previous, "stale": True, "degraded_sections": list(_SECTION_KEYS)}
            return {"available": False, "reason": "meeting not found"}

        meeting_region = (meeting.get("region") or region).upper()
        code = str(meeting["code"]).upper()
        base = f"{BASE_URL}/{meeting_region}"
        prefixes = {
            "magic_tips": f"{base}/{code}_A.htm",
            "money_horses": f"{base}/{code}_M.htm",
            "whos_hot": f"{base}/{code}_H.htm",
            "wf_predicts": f"{base}/{code}_P.htm",
        }
        race_numbers = list(meeting.get("races") or [])
        # Pages may have changed race count; at least the ones advertised are
        # fetched. If cover had no race links, fall back to 1..8.
        if not race_numbers:
            race_numbers = list(range(1, 9))

        urls = dict(prefixes)
        for n in race_numbers:
            urls[f"race_{n}"] = f"{base}/2{code}_{n}.htm"

        results = await asyncio.gather(
            *[_get_text(http, url) for url in urls.values()], return_exceptions=False
        )
        pages = dict(zip(urls.keys(), results))

        fresh: Dict[str, Any] = {}
        as_of_candidates: List[str] = []
        parser_map = {
            "magic_tips": parse_magic_tips,
            "money_horses": parse_money_horses,
            "whos_hot": parse_whos_hot,
            "wf_predicts": parse_predicts,
        }
        for key, parser in parser_map.items():
            html = pages.get(key)
            if not html:
                continue
            parsed = parser(html)
            if parsed:
                fresh[key] = parsed
                stamp = parse_update_time(html)
                if stamp:
                    as_of_candidates.append(stamp)

        jt_races: Dict[str, List[Dict[str, Any]]] = {}
        for n in race_numbers:
            html = pages.get(f"race_{n}")
            if not html:
                continue
            combos = parse_jt_combos(html)
            if combos:
                jt_races[str(n)] = combos
                stamp = parse_update_time(html)
                if stamp:
                    as_of_candidates.append(stamp)
        if jt_races:
            fresh["jt_combos"] = {"races": jt_races}

        if not _has_any_section(fresh):
            if previous:
                return {
                    **previous,
                    "stale": True,
                    "degraded_sections": [
                        k for k in _SECTION_KEYS if previous.get(k)
                    ],
                }
            return {
                "available": False,
                "reason": "no parseable sections (site layout may have changed)",
            }

        merged, degraded = _merge_sections(previous, fresh)
        now = datetime.now(SAST)
        as_of = max(as_of_candidates) if as_of_candidates else now.isoformat()
        payload: Dict[str, Any] = {
            "available": True,
            "schema_version": SCHEMA_VERSION,
            "source": "Winning Form (legacy site)",
            "source_url": urls["magic_tips"],
            "as_of": as_of,
            "fetched_at": now.isoformat(),
            "meeting": {
                "title": meeting.get("title"),
                "region": meeting_region,
                "code": code,
                "date": race_day,
            },
            "stale": bool(degraded),
            "degraded_sections": degraded,
            **merged,
        }
        _atomic_write(cache_path, payload)
        return payload
    except Exception as exc:
        logger.warning("Winning Form refresh failed for %s %s: %s", track, race_day, exc)
        if previous:
            return {**previous, "stale": True, "degraded_sections": list(_SECTION_KEYS)}
        return {"available": False, "reason": "refresh failed"}
    finally:
        if own_client:
            try:
                await http.close()
            except Exception:
                pass


async def _cli() -> None:
    parser = argparse.ArgumentParser(description="Refresh Winning Form legacy cache")
    parser.add_argument("--track", required=True)
    parser.add_argument("--date", required=True, help="YYYY-MM-DD")
    parser.add_argument("--cache-dir", default=None)
    args = parser.parse_args()
    payload = await fetch_winning_form_intel(
        args.track, args.date, cache_dir=args.cache_dir
    )
    print(
        json.dumps(
            {
                "available": payload.get("available"),
                "stale": payload.get("stale"),
                "sections": [k for k in _SECTION_KEYS if payload.get(k)],
                "degraded_sections": payload.get("degraded_sections", []),
                "as_of": payload.get("as_of"),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    asyncio.run(_cli())
