import logging
import os
import re
import json
import time
import httpx
import io
import fitz
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo
from bs4 import BeautifulSoup
from core_agent.skills.parsers.pdf_discovery import PDFDiscoveryService
from core_agent.skills.parsers.race_dates import meeting_date_from_text as _meeting_date_from_text

logger = logging.getLogger("pdf-harvester")

# How long a "no PDF today" answer is trusted (see get_latest_racing_intelligence).
_MISS_TTL_SECS = 90 * 60
_SA_LOOKAHEAD_DAYS = 3


def _sast_today() -> date:
    """Return today's date in SAST (Africa/Johannesburg)."""
    return datetime.now(ZoneInfo("Africa/Johannesburg")).date()


def _clean_text(s: str) -> str:
    """Strip PDF control artifacts like backspace (\\x08) and collapse spaces."""
    if not s:
        return ""
    return re.sub(r"\s+", " ", s.replace("\x08", "")).strip()


def _norm_horse_name(name: str) -> str:
    """Normalize horse name for cross-section matching."""
    n = _clean_text(name).replace("\u2019", "'").replace("\u2018", "'")
    n = re.sub(r"\s*\([A-Z]{2,3}\)\s*$", "", n)
    return n.upper()


class PDFHarvester:
    CDN_BASE = "https://aztabstorage.blob.core.windows.net/tabonline-blob/FieldsPDF"

    INTELLIGENCE_URLS = {
        "Computaform SA": f"{CDN_BASE}/ComputaformSA/{{track}}@{{date}}.pdf",
        "Computaform UK": f"{CDN_BASE}/ComputaformUK/{{track}}(UK)@{{date}}.pdf",
        "Daily Tips": f"{CDN_BASE}/Tips/TIPPINGSHEET@{{date}}.pdf",
    }

    SPONSORED_TRACKS = {
        "greyville": "HOLLYWOODBETS GREYVILLE",
    }

    def __init__(self, cache_dir: Optional[str] = None, memory=None):
        self.cache_dir = cache_dir or os.path.join("data", "pdf_cache")
        os.makedirs(self.cache_dir, exist_ok=True)
        self.memory = memory

    def _get_track_code(self, track: str) -> str:
        lowered = track.lower()
        if lowered in self.SPONSORED_TRACKS:
            return self.SPONSORED_TRACKS[lowered]
        return track.upper()

    def _candidate_urls(
        self,
        track: str,
        intelligence_type: str,
        cand_date: str,
        precomputed_url: Optional[str],
    ) -> List[str]:
        if precomputed_url:
            return [precomputed_url]
        formatted_date = cand_date.replace("-", ".")
        code = self._get_track_code(track)
        if intelligence_type == "Computaform UK":
            return [
                f"{self.CDN_BASE}/ComputaformUK/{code}(UK)@{formatted_date}.pdf",
                f"{self.CDN_BASE}/ComputaformUK/{code}@{formatted_date}.pdf",
            ]
        url_template = self.INTELLIGENCE_URLS.get(intelligence_type, "")
        if not url_template:
            return []
        return [url_template.format(track=code, date=formatted_date)]

    def _needs_enrichment_upgrade(self, cached: Dict) -> bool:
        """True when a cached Computaform payload predates the enriched schema."""
        if not cached.get("raw_text"):
            return False
        source = (cached.get("source") or "").lower()
        if "daily tips" in source or source == "stub":
            return False
        if "meeting_stats" not in cached:
            return True
        races = cached.get("races") or {}
        if isinstance(races, dict) and races:
            first_race = next(iter(races.values()))
            if isinstance(first_race, dict) and "top_cform" not in first_race:
                return True
        runners = cached.get("runners") or []
        if runners and isinstance(runners, list):
            has_jt = any(
                isinstance(r, dict)
                and (r.get("trainer_win_pct") is not None or r.get("jockey_win_pct") is not None)
                for r in runners
            )
            raw = cached.get("raw_text") or ""
            if not has_jt and ("Jockey & Win%" in raw or "Trainer & Win%" in raw or "No L3" in raw):
                return True
        return False

    async def get_latest_racing_intelligence(
        self,
        track: str,
        intelligence_type: str = "Computaform SA",
        specific_date: Optional[str] = None,
        precomputed_url: Optional[str] = None,
    ) -> Dict:
        base_today = _sast_today()
        if specific_date:
            candidate_dates = [specific_date]
        elif intelligence_type == "Computaform SA":
            candidate_dates = [
                (base_today + timedelta(days=offset)).isoformat()
                for offset in range(_SA_LOOKAHEAD_DAYS + 1)
            ]
        else:
            candidate_dates = [base_today.isoformat()]

        all_missing_cached = True
        for cand_date in candidate_dates:
            cache_key = f"{track}_{intelligence_type}_{cand_date}".replace(" ", "_").lower()
            cache_file = os.path.join(self.cache_dir, f"{cache_key}.json")

            if os.path.exists(cache_file):
                with open(cache_file) as f:
                    cached = json.load(f)
                if not cached.get("meeting_date"):
                    cached["meeting_date"] = _meeting_date_from_text(
                        cached.get("raw_text") or ""
                    )
                if self._needs_enrichment_upgrade(cached):
                    cached = self._apply_enrichment(
                        cached,
                        cached.get("raw_text") or "",
                        track,
                        intelligence_type,
                    )
                    try:
                        with open(cache_file, "w") as f:
                            json.dump(cached, f, indent=2)
                    except OSError:
                        pass
                return {**cached, "cached": True}

            miss_file = os.path.join(self.cache_dir, f"{cache_key}.missing")
            miss_fresh = False
            try:
                if os.path.exists(miss_file) and (
                    time.time() - os.path.getmtime(miss_file) < _MISS_TTL_SECS
                ):
                    miss_fresh = True
            except OSError:
                pass
            if miss_fresh:
                logger.debug(f"[PDF] {track} ({cand_date}): known missing (cached)")
                continue
            all_missing_cached = False

            # Check ChromaDB before hitting Azure
            memory_result = await self._check_memory_cache(
                track, cand_date, intelligence_type
            )
            if memory_result:
                with open(cache_file, "w") as f:
                    json.dump(memory_result, f, indent=2)
                memory_result["cached"] = True
                return memory_result

            from core_agent.core.http_client import get_async_client

            client = get_async_client(timeout=15)
            urls = self._candidate_urls(track, intelligence_type, cand_date, precomputed_url)
            try:
                response = None
                for url in urls:
                    resp = await client.get(url, allow_redirects=True)
                    if resp.status_code == 200:
                        response = resp
                        break
                    response = resp

                if (response is None or response.status_code == 404) and not precomputed_url:
                    discovered_url = None
                    if intelligence_type == "Computaform SA":
                        discovered_url = await PDFDiscoveryService.get_live_pdf_url(
                            track, cand_date
                        )
                    if not discovered_url:
                        try:
                            from core_agent.skills.parsers.tab_content import (
                                find_computaform_entry,
                            )

                            region = "UK" if intelligence_type == "Computaform UK" else "SA"
                            entry = await find_computaform_entry(
                                track,
                                region=region,
                                day=cand_date,
                                days_ahead=0,
                            )
                            if entry and entry.get("path"):
                                discovered_url = entry["path"]
                        except Exception as disc_err:
                            logger.debug(f"[PDF] tab_content discovery failed: {disc_err}")
                    if discovered_url:
                        logger.info(f"[PDF] Discovery successful: {discovered_url}")
                        response = await client.get(
                            discovered_url, allow_redirects=True
                        )

                if response is not None and response.status_code == 200:
                    parsed = await self._parse_pdf_bytes(
                        response.content,
                        track,
                        cand_date,
                        intelligence_type,
                        cache_file,
                    )
                    if parsed.get("source") != "stub":
                        return parsed
            except Exception as e:
                logger.error(f"Download failed for {track} ({cand_date}): {e}")

            try:
                os.makedirs(self.cache_dir, exist_ok=True)
                with open(miss_file, "w") as f:
                    f.write(cand_date)
            except OSError:
                pass

        stub = self._stub_intelligence(track, candidate_dates[0])
        if all_missing_cached:
            stub["missing_cached"] = True
        return stub

    async def _parse_pdf_bytes(
        self,
        pdf_bytes: bytes,
        track: str,
        today: str,
        intelligence_type: str,
        cache_file: str,
    ) -> Dict:
        if pdf_bytes.strip().lower().startswith(b"<!"):
            return self._stub_intelligence(track, today)

        try:
            doc = fitz.open(stream=pdf_bytes, filetype="pdf")
            num_pages = len(doc)
            raw_text = "\n".join(page.get_text() or "" for page in doc)
            doc.close()
        except Exception as e:
            logger.error(f"Failed to parse PDF for {track}: {e}")
            return self._stub_intelligence(track, today)

        if self._is_uk_computaform(raw_text, intelligence_type):
            uk_parsed = self._parse_uk_computaform(raw_text)
            runners = uk_parsed["runners"]
            races = uk_parsed["races"]
            meeting_stats = uk_parsed["meeting_stats"]
            effective_source = (
                "Computaform UK"
                if intelligence_type in ("Computaform UK", "Computaform SA", "")
                else intelligence_type
            )
            self_check = {
                "pages": num_pages,
                "races_found": len(races),
                "tables_detected": len(races),
                "runners_parsed": len(runners),
                "parser_ok": (len(runners) > 0 or len(races) == 0),
            }
            result = {
                "source": effective_source,
                "track": track,
                "date": today,
                "meeting_date": _meeting_date_from_text(raw_text),
                "runners": runners,
                "races": races,
                "meeting_stats": meeting_stats,
                "parsed_tips": [
                    {"race_number": r["race_number"], "selections": r["name"]}
                    for r in runners
                ],
                "raw_text": raw_text,
                "cached": False,
                "self_check": self_check,
            }
            with open(cache_file, "w") as f:
                json.dump(result, f, indent=2)
            if self.memory and hasattr(self.memory, "store_pdf_racecard"):
                self.memory.store_pdf_racecard(result)
            return result

        runners = []
        current_race = None
        in_horse_table = False
        race_header_count = 0
        table_count = 0
        races = {}

        current_horse = None
        awaiting = "IDLE"

        lines = raw_text.split("\n")
        for i, raw_line in enumerate(lines):
            line = raw_line.strip()
            if not line and awaiting != "COMMENT":
                continue

            race_match = re.search(r"RACE\s+(\d+)\s*@", line, re.IGNORECASE)
            if race_match:
                current_race = int(race_match.group(1))
                race_header_count += 1
                in_horse_table = False
                continue

            if line.startswith("HORSE") and "NET WGT" in line:
                in_horse_table = True
                table_count += 1
                continue

            if "COMPUTAFORM RATINGS" in line or "SPEED RATINGS" in line:
                in_horse_table = False
                if current_horse and current_horse.get("name"):
                    runners.append(current_horse)
                current_horse = None
                awaiting = "IDLE"
                continue

            inline_race = re.match(r"^(\d+)$", line)
            if inline_race and not in_horse_table:
                if i + 1 < len(lines):
                    next_line = lines[i + 1].strip()
                    if re.match(r"\d+:\d+\s*-\s*R\d", next_line):
                        rn = int(inline_race.group(1))
                        current_race = rn
                        race_header_count += 1
                        if rn not in races:
                            races[rn] = {}
                        detail_line = next_line
                        j = i + 2
                        while j < len(lines):
                            nxt = lines[j].strip()
                            if not nxt:
                                j += 1
                                continue
                            if re.match(r"\d+:\d+\s*-\s*R\d", nxt):
                                break
                            if "NO-" in nxt or "COMPUTAFORM" in nxt or "SPEED" in nxt:
                                break
                            if re.search(r"\d+m\s+\w+$", nxt):
                                detail_line += " " + nxt
                                break
                            detail_line += " " + nxt
                            j += 1
                        det = re.match(
                            r"(\d+:\d+)\s*-\s*(R[\d ,]+)\s+(.+?)\s+(\d+m)\s+(\w+)",
                            detail_line,
                        )
                        if det:
                            clean_name = re.sub(
                                r"\s*FOR HOSPITALITY BOOKINGS?\s+CALL\s+[\d\s]+\s*",
                                " ",
                                det.group(3).strip(),
                            ).strip()
                            races[rn].update(
                                {
                                    "time": det.group(1),
                                    "prize": det.group(2),
                                    "race_name": clean_name,
                                    "distance_m": int(
                                        re.sub(r"[^\d]", "", det.group(4))
                                    ),
                                    "surface": det.group(5),
                                }
                            )
                        st = lines[i + 2].strip() if i + 2 < len(lines) else ""
                        if "Same Trainer" in st:
                            races[rn]["same_trainer"] = st
                        pool_match = re.search(
                            r"(BIPOT|PICK6|JACKPOT|PA|SWINGER)(?:\s*\d+)?\s+LEG", st
                        )
                        # Computaform bundles pool info and "Same Trainer" on one line,
                        # so capture leg_info independently of the same_trainer branch.
                        if pool_match:
                            # Collect every pool-leg phrase on the line, e.g.
                            # "BIPOT LEG 1. PICK6 LEG 1." -> "BIPOT LEG 1. PICK6 LEG 1."
                            pool_phrases = []
                            for pm in re.finditer(
                                r"(BIPOT|PICK6|JACKPOT|PA|SWINGER)(?:\s*\d+)?\s+LEG\s+\d+", st
                            ):
                                seg_end = st.find(".", pm.start())
                                if seg_end == -1:
                                    seg_end = st.find(" Same", pm.start())
                                seg = (
                                    st[pm.start():].strip()
                                    if seg_end == -1
                                    else st[pm.start():seg_end].strip() + "."
                                )
                                if seg not in pool_phrases:
                                    pool_phrases.append(seg)
                            if pool_phrases:
                                races[rn]["leg_info"] = " ".join(pool_phrases)
                        continue

            if not in_horse_table:
                continue

            horse_start = re.match(r"^(\d+)\s*-\s*(\d+)\s*(.*)", line)
            if horse_start:
                if current_horse and current_horse.get("name"):
                    runners.append(current_horse)

                current_horse = {
                    "race_number": current_race,
                    "horse_number": int(horse_start.group(1)),
                    "draw": int(horse_start.group(2)),
                }
                rest = horse_start.group(3).strip()
                if rest:
                    nm = re.match(
                        r"([A-Z][A-Z\s\'’\-\.\(\)/]+)\s+(\d+\.?\d*)\s*$", rest
                    )
                    if nm and len(nm.group(1).strip()) > 2:
                        current_horse["name"] = nm.group(1).strip()
                        current_horse["weight_kg"] = float(nm.group(2))
                        awaiting = "FORM"
                    else:
                        awaiting = "NAME"
                else:
                    awaiting = "NAME"
                continue

            if awaiting == "NAME" and current_horse and "name" not in current_horse:
                nm = re.match(r"([A-Z][A-Z\s\'’\-\.\(\)/]+)\s+(\d+\.?\d*)\s*$", line)
                if nm and len(nm.group(1).strip()) > 2:
                    current_horse["name"] = nm.group(1).strip()
                    current_horse["weight_kg"] = float(nm.group(2))
                    awaiting = "FORM"
                else:
                    awaiting = "IDLE"
                continue

            if awaiting == "FORM":
                current_horse["form_flag"] = ""
                if line.startswith("XX"):
                    current_horse["form_flag"] = "XX"
                elif line.startswith("X") and (len(line) == 1 or line[1] in ' \t'):
                    current_horse["form_flag"] = "X"
                rest = re.sub(r"^X{0,2}\s*", "", line).strip()
                if rest:
                    current_horse["comment"] = rest
                    current_horse["has_won"] = current_horse["form_flag"] in ("X", "XX")
                    awaiting = "ODDS"
                else:
                    awaiting = "COMMENT"
                continue

            if awaiting == "COMMENT":
                current_horse["comment"] = line if line else ""
                current_horse["has_won"] = current_horse.get("form_flag", "") in ("X", "XX")
                awaiting = "ODDS"
                continue

            if awaiting == "ODDS":
                om = re.match(r"^(\d+)/(\d+)", line)
                if om:
                    num, den = int(om.group(1)), int(om.group(2))
                    current_horse["odds"] = om.group(0)
                    current_horse["odds_decimal"] = round((num / den) + 1, 2) if den > 0 else None
                runners.append(current_horse)
                current_horse = None
                awaiting = "IDLE"
                continue

        # Parse expanded "No L3 Name R-1-2-3" section for trainer/jockey/ratings
        self._parse_expanded_section(raw_text, runners)

        meeting_stats = {"top_jockeys": [], "whos_hot": [], "top_trainers": []}
        if "daily tips" not in intelligence_type.lower():
            meeting_stats = self._enrich_sa_data(raw_text, races, runners, track)

        self_check = {
            "pages": num_pages,
            "races_found": race_header_count,
            "tables_detected": table_count,
            "runners_parsed": len(runners),
            "parser_ok": (len(runners) > 0 or table_count == 0),
        }

        if table_count > 0 and len(runners) == 0:
            logger.warning(
                f"SELF-CHECK FAILED: {table_count} tables but 0 runners "
                f"({num_pages} pages, {race_header_count} races)"
            )
        elif race_header_count > 0 and table_count == 0:
            logger.warning(
                f"SELF-CHECK: {race_header_count} races but no horse tables "
                f"({num_pages} pages)"
            )
        elif len(runners) > 0:
            logger.info(
                f"PDF OK: {num_pages}pgs, {race_header_count}R, "
                f"{table_count}T, {len(runners)} runners"
            )
        else:
            logger.info(
                f"PDF: {num_pages}pgs, no race data (off-day or non-standard PDF)"
            )

        result = {
            "source": intelligence_type,
            "track": track,
            "date": today,
            # The meeting date the PDF itself states (TAB/Computaform publish
            # the NEXT meeting early, so "today" is not a safe assumption —
            # Nov-2026: a Saturday card was published as today's and its
            # exotics landed under "Today" on the board). None = not stated.
            "meeting_date": _meeting_date_from_text(raw_text),
            "runners": runners,
            "races": races,
            "meeting_stats": meeting_stats,
            "parsed_tips": [
                {"race_number": r["race_number"], "selections": r["name"]}
                for r in runners
            ],
            "raw_text": raw_text,
            "cached": False,
            "self_check": self_check,
        }
        with open(cache_file, "w") as f:
            json.dump(result, f, indent=2)

        if self.memory and hasattr(self.memory, "store_pdf_racecard"):
            self.memory.store_pdf_racecard(result)

        return result

    async def _check_memory_cache(
        self, track: str, today: str, intelligence_type: str
    ) -> Optional[Dict]:
        """Reconstruct PDF result from ChromaDB if previously stored."""
        if not self.memory or not hasattr(self.memory, "get_pdf_racecards"):
            return None
        try:
            rows = self.memory.get_pdf_racecards(track=track, date=today)
            if not rows:
                return None

            runners, races, parsed_by_race = [], {}, {}

            for row in rows:
                m = row["metadata"]
                runner = {
                    "race_number": m["race_number"],
                    "horse_number": m["horse_number"],
                    "draw": m["draw"],
                    "name": m["horse_name"],
                    "form_flag": m["form_flag"],
                    "has_won": m["has_won"],
                    "weight_kg": m["weight_kg"],
                    "odds_decimal": m["odds_decimal"],
                    "comment": m["comment"],
                    "trainer": m.get("trainer", ""),
                    "jockey": m.get("jockey", ""),
                    "trainer_win_pct": m.get("trainer_win_pct", 0),
                    "jockey_win_pct": m.get("jockey_win_pct", 0),
                    "hmr": m.get("hmr", 0),
                    "cmr": m.get("cmr", 0),
                    "forecast_odds_decimal": m.get("forecast_odds_decimal", 0),
                    "career_runs": m.get("career_runs", 0),
                    "career_wins": m.get("career_wins", 0),
                    "career_places": m.get("career_places", 0),
                }
                rn = m["race_number"]
                runners.append(runner)
                if rn not in parsed_by_race:
                    parsed_by_race[rn] = []
                parsed_by_race[rn].append(runner["name"])
                if rn not in races:
                    races[rn] = {
                        "distance_m": m.get("distance_m", 0),
                        "surface": m.get("surface", ""),
                    }

            logger.info(
                f"[PDF] Memory cache hit: {track} {today} ({len(runners)} runners)"
            )
            return {
                "source": intelligence_type,
                "track": track,
                "date": today,
                "runners": runners,
                "races": races,
                "parsed_tips": [
                    {"race_number": rn, "selections": names[0] if len(names) == 1 else ", ".join(names)}
                    for rn, names in parsed_by_race.items()
                ],
                "raw_text": "",
                "cached": True,
            }
        except Exception as e:
            logger.warning(f"[PDF] Memory cache check failed: {e}")
            return None

    # ─── Expanded Section Parser ────────────────────────────────────────────

    _EXPANDED_HEADER = re.compile(r'No\s+L3\s+Name\s+R-1-2-3')

    @staticmethod
    def _clean_pct(val: str) -> float:
        """Clean a percentage value with PDF encoding artifacts (e.g. 14→3% -> 14.3)."""
        val = val.rstrip('%')
        if not val:
            return 0.0
        val = val.replace('\uFFFD', '.').replace('\ufffd', '.')
        try:
            return float(val)
        except ValueError:
            return 0.0

    def _parse_expanded_section(self, raw_text: str, runners: List[Dict]) -> int:
        """Parse the expanded 'No L3 Name R-1-2-3' sections from Computaform PDF.

        These appear after each race's horse table and contain trainer/jockey
        names with win%, HMR/CMR ratings, career stats, and forecast odds.

        Cross-references by horse name to attach fields to the runner dicts.
        Returns count of runners enriched.
        """
        if not runners:
            return 0

        lines = raw_text.split("\n")
        in_expanded = False
        enriched = 0

        for raw_line in lines:
            line = raw_line.strip()
            if not line:
                continue

            if self._EXPANDED_HEADER.search(line):
                in_expanded = True
                continue

            if not in_expanded:
                continue

            if "FAST FORM" in line or "CFORM RATINGS" in line:
                in_expanded = False
                continue

            if "COMPUTAFORM RATINGS" in line or "SPEED RATINGS" in line:
                in_expanded = False
                continue

            if "Crse Record" in line or re.match(r'^\d{5}$', line):
                continue

            if self._parse_expanded_row(line, runners):
                enriched += 1

        if enriched:
            logger.info(f"[PDF] Expanded section enriched {enriched} runners")
        return enriched

    def _parse_expanded_row(self, line: str, runners: List[Dict]) -> bool:
        """Parse a single expanded-section row by matching horse name."""
        # Normalize apostrophes to handle PDF encoding differences
        n_line = line.replace('\u2019', "'").replace('\u2018', "'")
        for runner in runners:
            name = runner.get("name", "")
            if not name:
                continue
            n_name = name.replace('\u2019', "'").replace('\u2018', "'")
            if n_name not in n_line:
                continue

            name_idx = n_line.index(n_name)
            right = n_line[name_idx + len(n_name):].strip()
            if not right:
                continue

            rt = right.split()
            if len(rt) < 8:
                continue

            idx = 0

            # R-1-2-3 may be concatenated with F3% (e.g. "2-0-1-1100%")
            r_match = re.match(r'(\d+)-(\d+)-(\d+)-(\d+?)(\d*%)?$', rt[idx])
            if not r_match:
                continue

            runner["career_runs"] = int(r_match.group(1))
            runner["career_wins"] = int(r_match.group(2))
            runner["career_seconds"] = int(r_match.group(3))
            runner["career_thirds"] = int(r_match.group(4))
            runner["career_places"] = (
                runner["career_wins"] + runner["career_seconds"] + runner["career_thirds"]
            )

            if r_match.group(5):
                # F3% was attached to R-1-2-3
                runner["f3_pct"] = int(r_match.group(5).rstrip('%'))
                idx = 1
            else:
                # F3% is a separate token
                idx = 1
                try:
                    runner["f3_pct"] = int(rt[idx].rstrip('%'))
                except ValueError:
                    runner["f3_pct"] = 0
                idx = 2

            # Earnings + Ave Earn
            runner["pdf_earnings"] = rt[idx]
            runner["pdf_ave_earnings"] = rt[idx + 1]
            idx += 2

            # ACs (age/sex/something)
            runner["pdf_acs"] = rt[idx]
            idx += 1

            # Weight
            try:
                runner["pdf_weight_kg"] = float(rt[idx])
            except ValueError:
                pass
            idx += 1

            # Draw
            try:
                runner["pdf_draw"] = int(rt[idx])
            except ValueError:
                pass
            idx += 1

            # Remaining: trainer name+win% + jockey name+win% + HMR CMR + comment + Fcst
            remaining = rt[idx:]
            pct_indices = [i for i, t in enumerate(remaining) if t.endswith('%')]

            if len(pct_indices) >= 2:
                # Trainer name = tokens before first %
                trainer_tokens = remaining[:pct_indices[0]]
                runner["trainer"] = " ".join(trainer_tokens)
                runner["trainer_win_pct"] = self._clean_pct(remaining[pct_indices[0]])

                # Jockey name = tokens between first % and second %
                jockey_start = pct_indices[0] + 1
                jockey_tokens = remaining[jockey_start:pct_indices[1]]
                runner["jockey"] = " ".join(jockey_tokens)
                runner["jockey_win_pct"] = self._clean_pct(remaining[pct_indices[1]])

                # Post jockey: HMR CMR (comment...) Fcst
                post = remaining[pct_indices[1] + 1:]
                if len(post) >= 3:
                    hmr_val = post[0]
                    cmr_val = post[1]
                    runner["hmr"] = int(hmr_val) if hmr_val != '--' else 0
                    runner["cmr"] = int(cmr_val) if cmr_val != '--' else 0

                    fcst_str = post[-1]
                    fcst_m = re.match(r'(\d+)-(\d+)', fcst_str)
                    if fcst_m:
                        num, den = int(fcst_m.group(1)), int(fcst_m.group(2))
                        runner["forecast_odds_raw"] = fcst_str
                        runner["forecast_odds_decimal"] = (
                            round((num / den) + 1, 2) if den > 0 else 0
                        )

                    if len(post) > 3:
                        pdf_comment = " ".join(post[2:-1])
                        if pdf_comment and pdf_comment not in ('--', ''):
                            runner["pdf_comment"] = pdf_comment
                elif len(post) == 2:
                    runner["hmr"] = int(post[0]) if post[0] != '--' else 0
                    runner["cmr"] = int(post[1]) if post[1] != '--' else 0

            elif len(pct_indices) == 1:
                # Only trainer win% — jockey data might be in a different format
                trainer_tokens = remaining[:pct_indices[0]]
                runner["trainer"] = " ".join(trainer_tokens)
                runner["trainer_win_pct"] = self._clean_pct(remaining[pct_indices[0]])

            return True

        return False

    def _stub_intelligence(self, track: str, today: str) -> Dict:
        return {
            "source": "stub",
            "track": track,
            "date": today,
            "parsed_tips": [],
            "raw_text": "",
            "cached": False,
        }

    # ─── Computaform SA & UK Enrichment ─────────────────────────────────────

    @staticmethod
    def _is_uk_computaform(raw_text: str, intelligence_type: str = "") -> bool:
        """Detect Computaform OnLine UK format from intelligence_type or text."""
        if intelligence_type == "Computaform UK":
            return True
        if not raw_text:
            return False
        has_top3 = "Top 3 Computer Ratings" in raw_text
        has_uk_marker = (
            "OnLine UK" in raw_text
            or "RUNNERS COMMENTS:" in raw_text
            or "END RUNNERS (" in raw_text
        )
        return has_top3 and has_uk_marker

    def _apply_enrichment(
        self,
        payload: Dict,
        raw_text: str,
        track: str,
        intelligence_type: str = "Computaform SA",
    ) -> Dict:
        """Re-apply SA or UK Computaform enrichment onto an existing payload."""
        if not raw_text:
            return payload
        if self._is_uk_computaform(raw_text, intelligence_type):
            uk = self._parse_uk_computaform(raw_text)
            payload["races"] = uk["races"]
            payload["runners"] = uk["runners"]
            payload["meeting_stats"] = uk["meeting_stats"]
            if payload.get("source") in (None, "", "Computaform SA"):
                payload["source"] = "Computaform UK"
            return payload

        races = payload.get("races") or {}
        runners = payload.get("runners") or []
        meeting_stats = self._enrich_sa_data(raw_text, races, runners, track)
        payload["races"] = races
        payload["runners"] = runners
        payload["meeting_stats"] = meeting_stats
        return payload

    def enrich_from_raw_text(
        self,
        raw_text: str,
        track: str = "",
        intelligence_type: str = "Computaform SA",
    ) -> Dict:
        """Parse enrichment fields directly from raw PDF text (helper & testing)."""
        if self._is_uk_computaform(raw_text, intelligence_type):
            uk = self._parse_uk_computaform(raw_text)
            return {
                "source": "Computaform UK",
                "meeting_date": _meeting_date_from_text(raw_text),
                "races": uk["races"],
                "runners": uk["runners"],
                "meeting_stats": uk["meeting_stats"],
            }
        races: Dict = {}
        runners: List[Dict] = []
        meeting_stats = self._enrich_sa_data(raw_text, races, runners, track)
        return {
            "source": intelligence_type or "Computaform SA",
            "meeting_date": _meeting_date_from_text(raw_text),
            "races": races,
            "runners": runners,
            "meeting_stats": meeting_stats,
        }

    # ── SA Computaform Parsers ──────────────────────────────────────────────

    @staticmethod
    def _ensure_race_slot(races: Dict, rn: int) -> Dict:
        """Return race dict for rn regardless of int vs str keys."""
        if rn in races:
            return races[rn]
        if str(rn) in races:
            return races[str(rn)]
        races[rn] = {}
        return races[rn]

    @staticmethod
    def _parse_int_safe(val: str) -> Optional[int]:
        v = _clean_text(val).replace("%", "")
        if not v or v in ("--", "-", "X", "x", "N/A"):
            return None
        try:
            return int(float(v))
        except ValueError:
            return None

    @staticmethod
    def _parse_float_safe(val: str) -> Optional[float]:
        v = _clean_text(val).replace("%", "")
        if not v or v in ("--", "-", "X", "x", "N/A"):
            return None
        try:
            return float(v)
        except ValueError:
            return None

    def _parse_fast_form_block(self, block: str) -> Optional[Dict]:
        """Parse SA Computaform 6-column FAST FORM block."""
        hdr_idx = block.find("BEST WEIGHTED")
        if hdr_idx == -1:
            return None
        body = block[hdr_idx + len("BEST WEIGHTED"):]
        raw_lines = body.split("\n")
        cells: List[Tuple[str, str, str]] = []
        i = 0
        while i < len(raw_lines):
            line = raw_lines[i]
            if "\t" in line:
                parts = line.split("\t", 1)
                num_part = _clean_text(parts[0])
                rest = parts[1].replace("\x08", "\x00")
                if "\x00" in rest:
                    name_part, val_part = rest.split("\x00", 1)
                    name_part = _clean_text(name_part)
                    val_part = _clean_text(val_part)
                else:
                    name_part = _clean_text(rest)
                    val_part = ""
                if not val_part and i + 1 < len(raw_lines) and "\t" not in raw_lines[i + 1]:
                    val_part = _clean_text(raw_lines[i + 1])
                    i += 1
                cells.append((num_part, name_part, val_part))
            i += 1

        if not cells:
            return None

        cols: List[List[Tuple[int, str, str]]] = [[] for _ in range(6)]
        for idx, (num_s, name_s, val_s) in enumerate(cells):
            if not num_s or not name_s:
                continue
            try:
                hn = int(num_s)
            except ValueError:
                continue
            cols[idx % 6].append((hn, name_s, val_s))

        cform_ratings = [
            {"horse_number": hn, "name": nm, "rating": self._parse_int_safe(val)}
            for hn, nm, val in cols[0]
        ]
        cf_speed_ratings = [
            {"horse_number": hn, "name": nm, "rating": self._parse_int_safe(val)}
            for hn, nm, val in cols[1]
        ]
        top_1st3_this_dc = [
            {"horse_number": hn, "name": nm, "pct": self._parse_int_safe(val)}
            for hn, nm, val in cols[2]
        ]
        top_1st3_at_track = [
            {"horse_number": hn, "name": nm, "pct": self._parse_int_safe(val)}
            for hn, nm, val in cols[3]
        ]
        best_vs_ave_this_dc = [
            {"horse_number": hn, "name": nm, "value": self._parse_float_safe(val)}
            for hn, nm, val in cols[4]
        ]
        best_weighted = [
            {"horse_number": hn, "name": nm, "rating": self._parse_int_safe(val)}
            for hn, nm, val in cols[5]
        ]

        return {
            "cform_ratings": cform_ratings,
            "top_cform": [e["name"] for e in cform_ratings[:3]],
            "cf_speed_ratings": cf_speed_ratings,
            "top_speed_horse": cf_speed_ratings[0]["name"] if cf_speed_ratings else None,
            "top_1st3_this_dc": top_1st3_this_dc,
            "top_1st3_at_track": top_1st3_at_track,
            "best_vs_ave_this_dc": best_vs_ave_this_dc,
            "best_weighted": best_weighted,
        }

    def _parse_sa_collateral_formlines(
        self, block_text: str, race_number: int
    ) -> List[Dict]:
        """Parse COLLATERAL FORMLINES ... END COLLATERAL FORMLINES RACE N."""
        hdr = block_text.find("Fin/Lth")
        body = block_text[hdr + len("Fin/Lth"):] if hdr != -1 else block_text
        lines = [_clean_text(l) for l in body.split("\n") if _clean_text(l)]
        date_re = re.compile(r"^(\d{1,2}[A-Z][a-z]{2}\d{2})\s+([A-Z]{2,5})$")
        date_idxs = [i for i, l in enumerate(lines) if date_re.match(l)]
        entries: List[Dict] = []
        prev_horse = ""

        for k, di in enumerate(date_idxs):
            horse_cand = lines[di - 1] if di > 0 else ""
            if not horse_cand or re.match(r"^[\d.\s+\-/]+$", horse_cand):
                horse = prev_horse
            else:
                horse = horse_cand
                prev_horse = horse

            end = date_idxs[k + 1] - 1 if k + 1 < len(date_idxs) else len(lines)
            chunk = lines[di:end]
            dm = date_re.match(chunk[0])
            if not dm:
                continue
            date_s, crs_s = dm.group(1), dm.group(2)
            going = chunk[1] if len(chunk) > 1 else ""
            race_cls = chunk[2] if len(chunk) > 2 else ""
            dist_sh = chunk[3] if len(chunk) > 3 else ""
            dist_m = re.match(r"^(\d+)", dist_sh)
            dist_str = f"{dist_m.group(1)}m" if dist_m else dist_sh

            dr_idx = None
            for idx in range(4, len(chunk)):
                if re.match(r"^\d+-\d+$", chunk[idx]):
                    dr_idx = idx
                    break

            jockey = ""
            wgt = ""
            draw_s = chunk[dr_idx] if dr_idx is not None else ""
            if dr_idx is not None and dr_idx >= 5:
                wgt = chunk[dr_idx - 1]
                if dr_idx - 2 >= 4 and not re.match(r"^\d+$", chunk[dr_idx - 2]):
                    jockey = chunk[dr_idx - 2]

            sp = ""
            fin = ""
            lth = ""
            winner = ""
            w_time = ""
            if dr_idx is not None:
                rest = chunk[dr_idx + 1:]
                odds_tokens = [t.split()[0] for t in rest[:4] if "/" in t]
                if odds_tokens:
                    sp = odds_tokens[-1]
                for wi, tok in enumerate(rest):
                    if re.match(r"^\*?[A-Za-z].*\s+\d+(?:\.\d+)?$", tok) and not re.match(
                        r"^\d", tok
                    ):
                        winner = tok
                        if wi >= 1 and " " in rest[wi - 1]:
                            parts = rest[wi - 1].split()
                            if len(parts) == 2:
                                fin, lth = parts[0], parts[1]
                        elif wi >= 2:
                            fin, lth = rest[wi - 2], rest[wi - 1]
                        if wi + 1 < len(rest):
                            wt_m = re.match(r"^(\d+\.\d+)", rest[wi + 1])
                            if wt_m:
                                w_time = wt_m.group(1)
                        break

            margin = f"{fin} ({lth}L)" if fin and lth else fin
            entries.append(
                {
                    "race": str(race_number),
                    "horse": horse,
                    "runner": horse,
                    "date": date_s,
                    "course": crs_s,
                    "track": crs_s,
                    "going": going,
                    "race_class": race_cls,
                    "distance": dist_str,
                    "jockey": jockey,
                    "weight": f"{wgt}kg" if wgt else "",
                    "draw": draw_s,
                    "sp": sp,
                    "fin": fin,
                    "lengths": lth,
                    "winner_or_second": winner,
                    "winner": winner,
                    "margin": margin,
                    "w_time": w_time,
                    "text": (
                        f"SP {sp}" + (f" · W/T {w_time}" if w_time else "")
                        if sp
                        else ""
                    ),
                }
            )
        return entries

    def _parse_sa_stat_table(
        self, raw_text: str, heading_pattern: str, has_dlw: bool = False, track: str = ""
    ) -> List[Dict]:
        """Parse an SA Computaform statistics table (Top Jockeys, Who's Hot, Top Trainers)."""
        matches = list(re.finditer(heading_pattern, raw_text, re.IGNORECASE))
        if not matches:
            return []

        track_clean = re.sub(r"[^a-z0-9]", "", (track or "").lower())
        regional_tokens = (
            "SOUTH AFRICA",
            "WESTERN CAPE",
            "EASTERN CAPE",
            "HIGHVELD",
            "KWAZULU",
            "GAUTENG",
            "NORTHERN CAPE",
        )

        def _score_match(m: re.Match) -> Tuple[int, int]:
            hdr = m.group(0).upper()
            hdr_clean = re.sub(r"[^a-z0-9]", "", hdr.lower())
            if track_clean and track_clean in hdr_clean:
                return (3, -m.start())
            if not any(rt in hdr for rt in regional_tokens):
                return (2, -m.start())
            if "SOUTH AFRICA" not in hdr:
                return (1, -m.start())
            return (0, -m.start())

        best_match = max(matches, key=_score_match)
        tail = raw_text[best_match.end():best_match.end() + 5000]
        stakes_hdr = tail.find("\nSTAKES")
        if stakes_hdr == -1:
            return []
        body = tail[stakes_hdr + len("\nSTAKES"):]
        lines = [_clean_text(l) for l in body.split("\n") if _clean_text(l)]

        step = 12 if has_dlw else 11
        rows: List[Dict] = []
        i = 0
        while i + step - 1 < len(lines):
            if not re.match(r"^\d+$", lines[i]):
                break
            rank = int(lines[i])
            if rank != len(rows) + 1 and rank > 50:
                break
            name = lines[i + 1]
            if re.match(r"^\d+$", name) or name.startswith("STATISTICS"):
                break
            runs_or_rides = self._parse_int_safe(lines[i + 2])
            wins = self._parse_int_safe(lines[i + 3])
            win_pct = self._parse_float_safe(lines[i + 4])
            if has_dlw:
                dlw = self._parse_int_safe(lines[i + 5])
                seconds = self._parse_int_safe(lines[i + 6]) or 0
                thirds = self._parse_int_safe(lines[i + 7]) or 0
                fourths = self._parse_int_safe(lines[i + 8]) or 0
                first3_pct = self._parse_float_safe(lines[i + 9])
                r1_win = self._parse_float_safe(lines[i + 10])
                stakes = lines[i + 11]
            else:
                dlw = None
                seconds = self._parse_int_safe(lines[i + 5]) or 0
                thirds = self._parse_int_safe(lines[i + 6]) or 0
                fourths = self._parse_int_safe(lines[i + 7]) or 0
                first3_pct = self._parse_float_safe(lines[i + 8])
                r1_win = self._parse_float_safe(lines[i + 9])
                stakes = lines[i + 10]

            entry: Dict = {
                "rank": rank,
                "name": name,
                "runs": runs_or_rides,
                "rides": runs_or_rides,
                "wins": wins,
                "win_pct": win_pct,
                "seconds": seconds,
                "thirds": thirds,
                "fourths": fourths,
                "places": (wins or 0) + seconds + thirds,
                "first3_pct": first3_pct,
                "r1_win": r1_win,
                "stakes": stakes,
            }
            if has_dlw:
                entry["dlw"] = dlw
            rows.append(entry)
            i += step
        return rows

    def _enrich_sa_runner_details(
        self, section_text: str, race_number: int, runners_by_key: Dict[Tuple[int, str], Dict],
        runners_by_num: Dict[Tuple[int, int], Dict], runners_list: List[Dict]
    ) -> None:
        """Extract speed_rating, cf_rating, and jt_stat from SA horse detail blocks."""
        # Locate each horse detail block up to Collaterals / end of race
        end_coll = section_text.find("COLLATERAL FORMLINES")
        detail_area = section_text[:end_coll] if end_coll != -1 else section_text

        # Find each Shoes..Sp Rate..RR block and look back for horse header & J+T
        for m in re.finditer(
            r"Shoes\s*\nCF Rate Headgear\s*\nJockey\s*\nKGs\s*\nMR\s*\nDraw\s*\n"
            r"([\s\S]{1,220}?)"
            r"Sp Rate\s*\nRR\s*\n([^\n]+)\s*\n([^\n]+)",
            detail_area,
        ):
            lookback = detail_area[max(0, m.start() - 1200):m.start()]

            # J+T stat
            jt_matches = list(re.finditer(r"J\+T:\s*([^\n]+)", lookback))
            jt_stat = _clean_text(jt_matches[-1].group(1)) if jt_matches else None

            # Horse number + name from lookback
            # Format: "\n1 FLYING SKITT \n3 B g ..." or "\n1\nFLYING SKITT\n..."
            hdr_matches = list(
                re.finditer(
                    r"(?:^|\n)(\d{1,2})\s+([A-Z][A-Z0-9\s\'’\-\.\(\)/]+?)\s*\n"
                    r"(?=\d\s+[A-Za-z]|Foaled:|FIRST RUN)",
                    lookback,
                )
            )
            horse_num = None
            horse_name = ""
            if hdr_matches:
                horse_num = int(hdr_matches[-1].group(1))
                horse_name = _clean_text(hdr_matches[-1].group(2))

            # CF Rate: first integer line in middle block (after optional single-letter shoe)
            mid_lines = [_clean_text(l) for l in m.group(1).split("\n") if _clean_text(l)]
            cf_rating: Optional[int] = None
            for ml in mid_lines:
                if re.match(r"^[A-Za-z]$", ml):
                    continue
                if re.match(r"^\d+$", ml):
                    cf_rating = int(ml)
                    break

            # Sp Rate: integer or 'X' (first run)
            sp_tok = _clean_text(m.group(2))
            speed_rating = int(sp_tok) if re.match(r"^\d+$", sp_tok) else None

            runner = None
            if horse_name:
                runner = runners_by_key.get((race_number, _norm_horse_name(horse_name)))
            if runner is None and horse_num is not None:
                runner = runners_by_num.get((race_number, horse_num))
            if runner is None and horse_name:
                runner = {
                    "race_number": race_number,
                    "horse_number": horse_num,
                    "name": horse_name,
                }
                runners_list.append(runner)
                runners_by_key[(race_number, _norm_horse_name(horse_name))] = runner
                if horse_num is not None:
                    runners_by_num[(race_number, horse_num)] = runner

            if runner is not None:
                if speed_rating is not None:
                    runner["speed_rating"] = speed_rating
                elif "speed_rating" not in runner:
                    runner["speed_rating"] = None
                if cf_rating is not None:
                    runner["cf_rating"] = cf_rating
                if jt_stat:
                    runner["jt_stat"] = jt_stat

    def _enrich_sa_data(
        self, raw_text: str, races: Dict, runners: List[Dict], track: str = ""
    ) -> Dict:
        """Enrich SA Computaform races, runners, and meeting_stats from raw_text."""
        # Strip legend page ("COMPUTAFORM IS PACKED WITH INFO...") so it is never parsed as a race
        legend_idx = raw_text.find("COMPUTAFORM IS PACKED")
        card_text = raw_text[:legend_idx] if legend_idx != -1 else raw_text

        meeting_stats = {
            "top_jockeys": self._parse_sa_stat_table(
                card_text, r"[^\n]*TOP JOCKEYS BY WINS", has_dlw=False, track=track
            ),
            "whos_hot": self._parse_sa_stat_table(
                card_text,
                r"[^\n]*WHO[’']S HOT - TOP JOCKEYS BY 1ST3% LAST 28 DAYS",
                has_dlw=True,
                track=track,
            ),
            "top_trainers": self._parse_sa_stat_table(
                card_text, r"[^\n]*TOP TRAINERS BY STAKES[^\n]*", has_dlw=False, track=track
            ),
        }

        # Index existing runners for fast matching
        runners_by_key: Dict[Tuple[int, str], Dict] = {}
        runners_by_num: Dict[Tuple[int, int], Dict] = {}
        for r in runners:
            rn = r.get("race_number")
            if rn is None:
                continue
            rn_int = int(rn)
            if r.get("name"):
                runners_by_key[(rn_int, _norm_horse_name(r["name"]))] = r
            if r.get("horse_number") is not None:
                runners_by_num[(rn_int, int(r["horse_number"]))] = r

        # Locate each race's detailed section via "<rn>\nDC:"
        dc_markers = list(re.finditer(r"(?:^|\n)(\d{1,2})\s*\nDC:", card_text))
        sections: List[Tuple[int, int, int]] = []
        if dc_markers:
            for idx, m in enumerate(dc_markers):
                rn = int(m.group(1))
                start = m.start()
                end = dc_markers[idx + 1].start() if idx + 1 < len(dc_markers) else len(card_text)
                sections.append((rn, start, end))
        else:
            # Fallback if a fixture only has FAST FORM / COLLATERAL FORMLINES
            ff_markers = list(re.finditer(r"FAST FORM", card_text))
            for idx, m in enumerate(ff_markers):
                end = ff_markers[idx + 1].start() if idx + 1 < len(ff_markers) else len(card_text)
                end_coll = re.search(
                    r"END COLLATERAL FORMLINES RACE (\d+)", card_text[m.start():end]
                )
                rn = int(end_coll.group(1)) if end_coll else idx + 1
                sections.append((rn, m.start(), end))

        for rn, start, end in sections:
            sec = card_text[start:end]
            # Skip the "HOW TO READ COMPUTAFORM" legend page if it appears before
            # the "COMPUTAFORM IS PACKED" footer.
            if (
                "Se Agabor" in sec
                or "LONDON CALL" in sec
                or "HOW TO READ IT" in sec
                or "COMPUTAFORM IS PACKED" in sec
            ):
                continue
            race_slot = self._ensure_race_slot(races, rn)

            # 0. Multi-line "No L3 Name ... Fcst" fallback for trainer/jockey win%
            nl3_match = re.search(r"No\s+L3\s+Name", sec)
            nl3_idx = nl3_match.start() if nl3_match else -1
            ff_idx = sec.find("FAST FORM")
            if nl3_idx != -1:
                exp_end = ff_idx if ff_idx != -1 else len(sec)
                exp_block = sec[nl3_idx:exp_end]
                exp_lines = [_clean_text(l) for l in exp_block.split("\n") if _clean_text(l)]
                exp_blob = " ".join(exp_lines)
                norm_blob = exp_blob.replace("\u2019", "'").replace("\u2018", "'")
                race_runners = [r for r in runners if r.get("race_number") == rn and r.get("name")]
                # Find start offset of each runner name in norm_blob so slices never overlap
                positions: List[Tuple[int, Dict]] = []
                search_from = 0
                for rr in race_runners:
                    n_name = _norm_horse_name(rr["name"])
                    pos = norm_blob.upper().find(n_name, search_from)
                    if pos == -1:
                        pos = norm_blob.upper().find(n_name)
                    if pos != -1:
                        positions.append((pos, rr))
                        search_from = pos + len(n_name)
                positions.sort(key=lambda x: x[0])
                for p_idx, (pos, rr) in enumerate(positions):
                    if rr.get("jockey_win_pct") is not None and rr.get("trainer_win_pct") is not None:
                        continue
                    end_pos = positions[p_idx + 1][0] if p_idx + 1 < len(positions) else len(norm_blob)
                    slice_str = norm_blob[pos:end_pos]
                    # Trim trailing next-horse number/form tokens before next horse name
                    slice_str = re.sub(r"\s+\d{1,2}(?:\s+[0-9X]+)?(?:\s+[a-z])?\s*$", "", slice_str)
                    self._parse_expanded_row(slice_str, [rr])
            if ff_idx != -1:
                ff_end = sec.find("TIPSTER", ff_idx)
                if ff_end == -1:
                    ff_end = sec.find("WINS/RUNS FROM DRAW", ff_idx)
                if ff_end == -1:
                    ff_end = sec.find("PREVIEW:", ff_idx)
                if ff_end == -1:
                    ff_end = min(len(sec), ff_idx + 1500)
                parsed_ff = self._parse_fast_form_block(sec[ff_idx:ff_end])
                if parsed_ff:
                    race_slot.update(parsed_ff)

            # 2. TIPSTER
            tip_m = re.search(
                r"TIPSTER\s+([^\n]+?)(?=\n(?:Pick\s|Bipot|Jackpot|Double|Place|WINS/RUNS|PREVIEW:|Same Trainer|$))",
                sec,
                re.IGNORECASE,
            )
            if tip_m:
                race_slot["tipster"] = _clean_text(tip_m.group(1))

            # 3. WINS/RUNS FROM DRAW
            draw_m = re.search(
                r"WINS/RUNS FROM DRAW:\s*([\s\S]+?)(?=\n(?:PREVIEW:|Same Trainer|\d+\s+[A-Z]{2,}|\Z))",
                sec,
            )
            if draw_m:
                draw_str = _clean_text(draw_m.group(1))
                race_slot["draw_bias"] = draw_str
                draw_entries = []
                for dm in re.finditer(
                    r"(\d+)\s*-\s*(\d+)/(\d+)\s*\((\d+(?:\.\d+)?)%\)", draw_str
                ):
                    draw_entries.append(
                        {
                            "draw": int(dm.group(1)),
                            "wins": int(dm.group(2)),
                            "runs": int(dm.group(3)),
                            "win_pct": float(dm.group(4)),
                        }
                    )
                race_slot["wins_runs_from_draw"] = draw_entries

            # 4. COLLATERAL FORMLINES
            coll_m = re.search(
                r"COLLATERAL FORMLINES\s*\n([\s\S]*?)END COLLATERAL FORMLINES RACE (\d+)",
                sec,
            )
            if coll_m:
                race_slot["collateral_formlines"] = self._parse_sa_collateral_formlines(
                    coll_m.group(1), int(coll_m.group(2))
                )
            elif "collateral_formlines" not in race_slot:
                race_slot["collateral_formlines"] = []

            # 5. Per-runner detailed stats (speed_rating, cf_rating, jt_stat)
            self._enrich_sa_runner_details(
                sec, rn, runners_by_key, runners_by_num, runners
            )

            # Fallback fill runner cf_rating / speed_rating from FAST FORM if missing
            for item in race_slot.get("cform_ratings") or []:
                r_match = runners_by_num.get((rn, item["horse_number"])) or runners_by_key.get(
                    (rn, _norm_horse_name(item["name"]))
                )
                if r_match and r_match.get("cf_rating") is None and item.get("rating") is not None:
                    r_match["cf_rating"] = item["rating"]

            for item in race_slot.get("cf_speed_ratings") or []:
                r_match = runners_by_num.get((rn, item["horse_number"])) or runners_by_key.get(
                    (rn, _norm_horse_name(item["name"]))
                )
                if r_match and r_match.get("speed_rating") is None and item.get("rating") is not None:
                    r_match["speed_rating"] = item["rating"]

            # Fallback top_speed_horse from highest runner speed_rating if FAST FORM missed it
            if not race_slot.get("top_speed_horse"):
                race_runners = [
                    r for r in runners
                    if r.get("race_number") == rn and isinstance(r.get("speed_rating"), int)
                ]
                if race_runners:
                    best_r = max(race_runners, key=lambda r: r["speed_rating"])
                    race_slot["top_speed_horse"] = best_r["name"]

        return meeting_stats

    # ── UK Computaform OnLine Parser ────────────────────────────────────────

    def _parse_uk_computaform(self, raw_text: str) -> Dict:
        """Parse Computaform OnLine UK PDF text into races, runners, and meeting_stats."""
        races: Dict[int, Dict] = {}
        runners: List[Dict] = []

        # Meeting-level draw comment from page 1 if available
        page_draw = None
        dm = re.search(r"DRAW:\s*([^\n]+)", raw_text[:4000])
        if dm:
            page_draw = _clean_text(dm.group(1))

        # Locate each race block via "Top 3 Computer Ratings"
        top3_matches = list(re.finditer(r"Top 3 Computer Ratings", raw_text))
        for idx, tm in enumerate(top3_matches):
            # Look backwards to "WIN • PLACE" (or "WIN - PLACE") for race header
            hdr_start = raw_text.rfind("WIN", max(0, tm.start() - 1200), tm.start())
            if hdr_start != -1:
                line_start = raw_text.rfind("\n", max(0, hdr_start - 30), hdr_start)
                block_start = line_start + 1 if line_start != -1 else hdr_start
            else:
                block_start = max(0, tm.start() - 600)

            block_end = (
                top3_matches[idx + 1].start() - 600
                if idx + 1 < len(top3_matches)
                else len(raw_text)
            )
            # Tightly bound by END RUNNERS (...) RACE N if present
            end_run_m = re.search(
                r"END RUNNERS\s*\(\d+\)\s*RACE\s*(\d+)[^\n]*",
                raw_text[tm.start():],
            )
            if end_run_m:
                block_end = tm.start() + end_run_m.end()

            hdr_text = raw_text[block_start:tm.start()]
            hdr_lines = [_clean_text(l) for l in hdr_text.split("\n") if _clean_text(l)]

            rn: Optional[int] = int(end_run_m.group(1)) if end_run_m else None
            if rn is None and hdr_lines and re.match(r"^\d{1,2}$", hdr_lines[0]):
                rn = int(hdr_lines[0])
            if rn is None:
                rn = idx + 1

            surface = ""
            distance_m = 0
            race_name_parts: List[str] = []
            for hl in hdr_lines:
                if re.match(r"^\d{1,2}$", hl) or "WIN • PLACE" in hl or "WIN - PLACE" in hl:
                    continue
                if hl in ("AW", "Turf", "TURF", "POLY", "Poly", "Sand", "Fibresand", "Tapeta"):
                    surface = hl
                    continue
                dist_m = re.match(r"^(\d{3,4})m$", hl, re.IGNORECASE)
                if dist_m:
                    distance_m = int(dist_m.group(1))
                    continue
                if (
                    "Hand Turn" in hl
                    or "Straight" in hl
                    or hl.startswith("Course Record")
                    or hl.startswith("Class ")
                    or hl in ("Flat", "No", "Yes", "Hurdle", "Chase", "NH Flat")
                    or hl.startswith("(")
                ):
                    continue
                race_name_parts.append(hl)

            race_block = raw_text[tm.start():block_end]

            # Parse Top 3 Computer Ratings + time + TIPSTER
            after_top3 = race_block[len("Top 3 Computer Ratings"):]
            top3_lines = [_clean_text(l) for l in after_top3.split("\n") if _clean_text(l)]
            top_cform: List[str] = []
            race_time = ""
            ti = 0
            while ti < len(top3_lines) and len(top_cform) < 3:
                if re.match(r"^\d{1,2}:\d{2}$", top3_lines[ti]):
                    race_time = top3_lines[ti]
                    break
                if re.match(r"^\d{1,2}$", top3_lines[ti]) and ti + 1 < len(top3_lines):
                    top_cform.append(top3_lines[ti + 1])
                    ti += 2
                    continue
                ti += 1
            if not race_time:
                tm_m = re.search(r"\n(\d{1,2}:\d{2})\s*\nGross Stake:", race_block)
                if tm_m:
                    race_time = tm_m.group(1)

            tipster = None
            tip_m = re.search(
                r"TIPSTER:\s*\n?([\s\S]+?)(?=\n\d+\s*\n)",
                race_block,
            )
            if tip_m:
                tipster = _clean_text(tip_m.group(1))

            down_in_class = None
            dic_m = re.search(
                r"DOWN IN CLASS:\s*([\s\S]+?)(?=\n(?:BETTING:|RUNNERS COMMENTS:|END RUNNERS))",
                race_block,
            )
            if dic_m:
                down_in_class = _clean_text(dic_m.group(1))

            betting = None
            bet_m = re.search(
                r"BETTING:\s*([\s\S]+?)(?=\n(?:RUNNERS COMMENTS:|END RUNNERS))",
                race_block,
            )
            if bet_m:
                betting = _clean_text(bet_m.group(1))

            # Parse RUNNERS COMMENTS: {horse_num -> comment}
            comments_by_num: Dict[int, str] = {}
            rc_m = re.search(
                r"RUNNERS COMMENTS:\s*\n([\s\S]+?)(?=\n\s*END RUNNERS|\Z)",
                race_block,
            )
            if rc_m:
                rc_lines = [_clean_text(l) for l in rc_m.group(1).split("\n") if _clean_text(l)]
                cur_num: Optional[int] = None
                buf: List[str] = []
                for rl in rc_lines:
                    if re.match(r"^\d{1,2}$", rl):
                        if cur_num is not None and buf:
                            comments_by_num[cur_num] = " ".join(buf)
                        cur_num = int(rl)
                        buf = []
                    else:
                        buf.append(rl)
                if cur_num is not None and buf:
                    comments_by_num[cur_num] = " ".join(buf)

            # Parse individual UK runners in race_block
            # Anchored on trainer stats line: "<TRAINER> <runs>-<wins>(<pct>%)-<places>"
            race_runners: List[Dict] = []
            rb_lines = [_clean_text(l) for l in race_block.split("\n")]
            trainer_re = re.compile(
                r"^(.+?)\s+(\d+-\d+\((\d+(?:\.\d+)?)%\)-\d+)$"
            )
            jockey_re = re.compile(
                r"^(?:(\d+|[Xx\-]+)\s+)?(.+?)\s+(\d+-\d+\((\d+(?:\.\d+)?)%\)-\d+)$"
            )

            li = 0
            while li < len(rb_lines):
                tm_tr = trainer_re.match(rb_lines[li])
                if tm_tr and li >= 2 and re.match(r"^\d{1,2}$", rb_lines[li - 2]):
                    h_num = int(rb_lines[li - 2])
                    h_name = rb_lines[li - 1]
                    # Skip if this accidentally matched inside Top 3 or non-runner text
                    if not h_name or h_name.startswith("Gross Stake") or h_name.startswith("TIPSTER"):
                        li += 1
                        continue
                    trainer = _clean_text(tm_tr.group(1))
                    trainer_stats = tm_tr.group(2)
                    trainer_win_pct = float(tm_tr.group(3))

                    # Find "Drw" header after trainer line
                    drw_idx = None
                    for scan in range(li + 1, min(len(rb_lines), li + 15)):
                        if rb_lines[scan] == "Drw":
                            drw_idx = scan
                            break

                    sr_val: Optional[int] = None
                    jockey = ""
                    jockey_stats = ""
                    jockey_win_pct: Optional[float] = None
                    weight_kg: Optional[float] = None
                    hr_val: Optional[int] = None
                    draw_val: Optional[int] = None

                    if drw_idx is not None:
                        for jscan in range(drw_idx + 1, min(len(rb_lines), drw_idx + 6)):
                            jm = jockey_re.match(rb_lines[jscan])
                            if jm:
                                if jm.group(1) and re.match(r"^\d+$", jm.group(1)):
                                    sr_val = int(jm.group(1))
                                elif jscan > drw_idx + 1 and re.match(r"^\d+$", rb_lines[jscan - 1]):
                                    sr_val = int(rb_lines[jscan - 1])
                                jockey = _clean_text(jm.group(2))
                                jockey_stats = jm.group(3)
                                jockey_win_pct = float(jm.group(4))
                                # Following 3 non-empty lines: Wght, HR, Drw
                                rem = [
                                    rb_lines[k]
                                    for k in range(jscan + 1, min(len(rb_lines), jscan + 5))
                                    if rb_lines[k]
                                ]
                                if len(rem) >= 1:
                                    wm = re.match(r"^(\d+(?:\.\d+)?)", rem[0])
                                    if wm:
                                        weight_kg = float(wm.group(1))
                                if len(rem) >= 2:
                                    hr_val = self._parse_int_safe(rem[1])
                                if len(rem) >= 3:
                                    draw_val = self._parse_int_safe(rem[2])
                                break

                    raw_comment = comments_by_num.get(h_num, "")
                    if raw_comment and raw_comment.upper().startswith(h_name.upper()):
                        pdf_comment = raw_comment[len(h_name):].strip()
                    else:
                        pdf_comment = raw_comment or None

                    runner_obj = {
                        "race_number": rn,
                        "horse_number": h_num,
                        "draw": draw_val,
                        "name": h_name,
                        "weight_kg": weight_kg,
                        "speed_rating": sr_val,
                        "cf_rating": None,
                        "hr": hr_val,
                        "trainer": trainer,
                        "trainer_stats": trainer_stats,
                        "trainer_win_pct": trainer_win_pct,
                        "jockey": jockey,
                        "jockey_stats": jockey_stats,
                        "jockey_win_pct": jockey_win_pct,
                        "pdf_comment": pdf_comment,
                    }
                    race_runners.append(runner_obj)
                    runners.append(runner_obj)
                    li = (drw_idx + 5) if drw_idx is not None else (li + 1)
                    continue
                li += 1

            top_speed_horse = None
            sr_candidates = [r for r in race_runners if isinstance(r.get("speed_rating"), int)]
            if sr_candidates:
                top_speed_horse = max(sr_candidates, key=lambda r: r["speed_rating"])["name"]

            races[rn] = {
                "time": race_time,
                "race_name": " ".join(race_name_parts).strip(),
                "distance_m": distance_m,
                "surface": surface,
                "top_cform": top_cform,
                "top_speed_horse": top_speed_horse,
                "tipster": tipster,
                "down_in_class": down_in_class,
                "betting": betting,
                "draw_bias": page_draw,
                "collateral_formlines": [],
            }

        return {
            "races": races,
            "runners": runners,
            "meeting_stats": {"top_jockeys": [], "whos_hot": [], "top_trainers": []},
        }
