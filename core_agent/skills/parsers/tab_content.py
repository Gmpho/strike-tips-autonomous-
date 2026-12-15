"""TAB content manifest (Oct-2026 international work).

Front door for non-SA cards: one cheap JSON call lists what's carded today
(Computaform PDFs + race cards + tips per tag group) with direct Azure-blob
PDF links. Replaces the dead tab.co.za/api JSON schedule (HTML shell).
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
import logging
import re
from typing import Dict, List, Optional
from zoneinfo import ZoneInfo

logger = logging.getLogger("tab-content")

BASE = ("https://totex-col.4racing.com/PRODUCTS/webservice/phumelelaV4"
        "/get/Content/4RACINGWEB_TAB")

SA_LOOKAHEAD_DAYS = 3

TAG_GROUPS = {
    "computaform": "ComputaformSA,ComputaformUK,ComputaformIRE,ComputaformEX",
    "cards": "SouthAfrican,International,Small",
    "tips": "Tips,HongKong,France,Sweden",
}

# "KEMPTON(UK)@2026.10.05.pdf" -> ("kempton", "UK"); pool files like
# "BIPOT QUICKMIX@2026.10.05.pdf" carry no region — folder decides.
NAME_RE = re.compile(r"^(?P<meeting>.+?)(?:\((?P<region>[A-Z]{2,3})\))?@(?P<date>\d{4}\.\d{2}\.\d{2})\.pdf$", re.IGNORECASE)

# Blob folder -> region fallback when the filename carries none.
FOLDER_REGION = {
    "SouthAfrican": "SA",
    "International": "INTL",
    "ComputaformSA": "SA",
    "ComputaformUK": "UK",
    "ComputaformIRE": "IRE",
    "ComputaformEX": "INTL",
}


def sast_today() -> date:
    """Return today's date in SAST (Africa/Johannesburg)."""
    return datetime.now(ZoneInfo("Africa/Johannesburg")).date()


def parse_name(filename: str, folder: str = "") -> Dict:
    """Split a TAB PDF filename into meeting/region/date. Never raises."""
    m = NAME_RE.match((filename or "").strip())
    if not m:
        return {"meeting": (filename or "").strip(), "region": FOLDER_REGION.get(folder, ""),
                "date": "", "path": ""}
    meeting = m.group("meeting").strip().lower().replace(" ", "_")
    return {"meeting": meeting, "region": (m.group("region") or "").upper()
            or FOLDER_REGION.get(folder, ""), "date": m.group("date"), "path": ""}


def _parse_manifest_entries(
    data: Dict,
    today_dotted: str,
    sa_dotted_dates: set[str],
) -> List[Dict]:
    items: List[Dict] = []
    for _tag, entries in (data or {}).items():
        is_sa_tag = _tag in ("ComputaformSA", "SouthAfrican")
        for e in entries or []:
            parsed = parse_name(e.get("name", ""), _tag)
            parsed["path"] = e.get("path", "")
            parsed["tag"] = _tag
            allowed_dates = sa_dotted_dates if is_sa_tag else {today_dotted}
            if parsed["date"] in allowed_dates:
                items.append(parsed)
    return items


async def fetch_manifest(
    day: str | None = None,
    sa_days_ahead: int = SA_LOOKAHEAD_DAYS,
) -> Dict[str, List[Dict]]:
    """Manifest per tag group for a day (YYYY-MM-DD, default TODAY SAST).

    SAST, not container UTC: at 00:00–02:00 SAST the UTC date is still
    yesterday (Oct-2026: pulled 10-05 cards at 2am on the 6th). Racing days
    are SAST days, always.

    ComputaformSA cards publish ahead, so ``ComputaformSA`` checks
    ``today..today+sa_days_ahead`` (default 3 days, SAST), while
    UK/IRE/INTL check ``today`` (SAST) only.
    """
    import httpx

    base_date = date.fromisoformat(day) if day else sast_today()
    day_iso = base_date.isoformat()
    today_dotted = day_iso.replace("-", ".")
    sa_window = max(0, int(sa_days_ahead))
    sa_dotted_dates = {
        (base_date + timedelta(days=offset)).isoformat().replace("-", ".")
        for offset in range(sa_window + 1)
    }

    out: Dict[str, List[Dict]] = {}
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            for group, tags in TAG_GROUPS.items():
                url = f"{BASE}?sub_action=getComputaform&tag={tags}&date={day_iso}"
                r = await client.get(url, headers={"Referer": "https://www.tab.co.za/"})
                items: List[Dict] = []
                if r.status_code == 200:
                    try:
                        data = r.json().get("data", {})
                    except Exception:
                        data = {}
                    items.extend(_parse_manifest_entries(data, today_dotted, sa_dotted_dates))

                # ComputaformSA publishes ahead; probe today+1..today+sa_window too.
                if group == "computaform" and sa_window > 0:
                    seen = {(it["meeting"], it["date"], it.get("tag")) for it in items}
                    for offset in range(1, sa_window + 1):
                        ahead_iso = (base_date + timedelta(days=offset)).isoformat()
                        sa_url = f"{BASE}?sub_action=getComputaform&tag=ComputaformSA&date={ahead_iso}"
                        try:
                            sr = await client.get(
                                sa_url, headers={"Referer": "https://www.tab.co.za/"}
                            )
                            if sr.status_code != 200:
                                continue
                            sdata = sr.json().get("data", {})
                        except Exception:
                            continue
                        for it in _parse_manifest_entries(
                            sdata, today_dotted, sa_dotted_dates
                        ):
                            key = (it["meeting"], it["date"], it.get("tag"))
                            if key not in seen:
                                seen.add(key)
                                items.append(it)
                out[group] = items
    except Exception as e:
        logger.warning("[TAB-CONTENT] manifest fetch failed LOUDLY: %r", e)
        return {}
    total = sum(len(v) for v in out.values())
    logger.info("[TAB-CONTENT] %s: %d dated entries", day_iso, total)
    return out


async def find_computaform_entry(
    track: str,
    region: str = "SA",
    day: str | None = None,
    days_ahead: Optional[int] = None,
) -> Optional[Dict]:
    """Find a Computaform manifest entry for ``track`` and ``region``.

    SA defaults to checking ``today..today+3`` (SAST); UK/IRE/INTL check
    ``today`` (SAST) only.
    """
    reg = (region or "SA").upper()
    window = (
        SA_LOOKAHEAD_DAYS if (days_ahead is None and reg == "SA") else max(0, days_ahead or 0)
    )
    manifest = await fetch_manifest(day=day, sa_days_ahead=window if reg == "SA" else 0)
    entries = manifest.get("computaform") or []
    want = re.sub(r"[^a-z0-9]", "", (track or "").lower())
    if not want:
        return None

    candidates: List[Dict] = []
    for e in entries:
        e_reg = (e.get("region") or "").upper()
        if e_reg and e_reg != reg:
            continue
        m_slug = re.sub(r"[^a-z0-9]", "", (e.get("meeting") or "").lower())
        if not m_slug:
            continue
        if want == m_slug or want in m_slug or m_slug in want:
            candidates.append(e)

    if not candidates:
        return None
    candidates.sort(key=lambda e: e.get("date") or "")
    return candidates[0]


def meetings_for_regions(manifest: Dict[str, List[Dict]], regions: List[str]) -> List[Dict]:
    """Filter dated manifest entries to region codes (UK, IRE, FRA, SA...).

    Matching is substring on region so UK matches UK-only and callers can
    pass broad groups. UNKNOWN-region entries are excluded — scan the card,
    never the mystery.
    """
    wants = {r.upper() for r in regions}
    out = []
    for entries in manifest.values():
        for e in entries:
            if e.get("region", "").upper() in wants:
                out.append(e)
    seen, deduped = set(), []
    for e in out:
        key = (e["meeting"], e["date"])
        if key not in seen:
            seen.add(key)
            deduped.append(e)
    return deduped
