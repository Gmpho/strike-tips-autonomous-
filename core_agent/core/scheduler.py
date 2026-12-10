"""
Strike Tips - Scheduler
Automated daily race scanning and notifications
Uses dynamic track discovery via RaceScheduleService.
APScheduler with timezone support (Africa/Johannesburg).
"""

import sys
import os
import json
from core_agent.core.market_watcher import MarketWatcher
import asyncio
from datetime import datetime, date, timedelta
from threading import Thread, Event
from typing import List, Dict
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from apscheduler.jobstores.memory import MemoryJobStore
from apscheduler.executors.pool import ThreadPoolExecutor

from core_agent.core.strike_tips import StrikeTips, resolve_auto_bet_odds
from core_agent.config.settings import TRACKS, NOTIFICATIONS


import io
import sys


_emoji_filter_installed = False


def setup_emoji_filter():
    """Swap sys.stdout for an emoji-rewriting wrapper (process entry only).

    Must NEVER run at import time: the wrapper pins the current stdout
    buffer, so importing this module under pytest permanently redirects
    later tests at a closed capture file (Sep-2026: one scheduler test
    failed and ~150 later tests errored after it). Call from main().
    Idempotent — repeat calls are no-ops.
    """
    global _emoji_filter_installed
    if _emoji_filter_installed:
        return

    class EmojiFilter(io.TextIOWrapper):
        def __init__(self, buffer):
            super().__init__(buffer, encoding="utf-8", errors="replace")

        def write(self, text):
            replacements = {
                "[RUN]": "🏇",
                "[DATE]": "📅",
                "[OK]": "✅",
                "[ERR]": "❌",
                "[SCAN]": "🔄",
                "[HIT]": "🎯",
                "[TIME]": "⏰",
                "[LOC]": "📍",
                "[MAF]": "🧠",
                "[STOP]": "🛑",
                "[START]": "🚀",
                "[WORLD]": "🌍",
                "[SA]": "🇿🇦",
                "[UK]": "🇬🇧",
                "[AU]": "🇦🇺",
                "[US]": "🇺🇸",
                "[IE]": "🇮🇪",
                "[FR]": "🇫🇷",
                "[HK]": "🇭🇰",
                "[JP]": "🇯🇵",
                "[WARN]": "⚠️",
                "[STATS]": "📊",
                "[LOOKUP]": "🔍",
                "[LIST]": "📋",
                "[BOT]": "🤖",
                "[CHAT]": "💬",
                "[HEALTH]": "🏥",
                "[SEC]": "🔐",
            }
            for tag, emoji in replacements.items():
                text = text.replace(tag, emoji)
            super().write(text)

    buffer = getattr(sys.stdout, "buffer", None)
    if buffer is None:
        return  # non-console stdout (captured/redirected) — leave it alone
    sys.stdout = EmojiFilter(buffer)
    _emoji_filter_installed = True


class StrikeTipsScheduler:
    def __init__(self, scan_time: str = None, data_dir: str = "./data"):
        # SCAN_TIME env staggers the heavy daily AI scan per side (Oct-2026:
        # docker and Modal both fired it at 11:00 — twin Groq stampedes and
        # twin digests. Modal keeps the 11:00 default; docker sets 10:30).
        self.scan_time = scan_time or os.getenv("SCAN_TIME", "11:00")
        self.data_dir = data_dir
        self.strike = None
        self.running = False
        self._shutdown = Event()
        self.scheduler = None
        # Single-owner map (Oct-2026): local + cloud both run this file, so
        # every job would fire twice. SCHEDULER_DISABLE (comma job ids)
        # opts a side out; unset = today's behavior (Modal side untouched).
        # Intentionally dual-homed (idempotent, guarded): check_results.
        self._disabled = {
            j.strip()
            for j in os.getenv("SCHEDULER_DISABLE", "").split(",")
            if j.strip()
        }

        # Parse scan_time (format "HH:MM" in SAST)
        hour, minute = map(int, self.scan_time.split(":"))

        # APScheduler with SAST timezone
        jobstores = {"default": MemoryJobStore()}
        executors = {"default": ThreadPoolExecutor(max_workers=3)}
        job_defaults = {"coalesce": True, "max_instances": 1, "misfire_grace_time": 300}

        self.scheduler = BackgroundScheduler(
            jobstores=jobstores,
            executors=executors,
            job_defaults=job_defaults,
            timezone="Africa/Johannesburg",
        )

        # Schedule jobs in SAST
        self._add(
            self.daily_scan_job,
            CronTrigger(hour=hour, minute=minute, timezone="Africa/Johannesburg"),
            "daily_scan",
        )
        # Europe wave (Oct-2026, docker method): UK/IRE manifest scan at
        # 12:30 SAST — mirrors the Modal piggyback so docker covers it when
        # Modal is quiet. Digest-only + paper alerts, same as Modal path.
        self._add(
            self.europe_scan_job,
            CronTrigger(hour=12, minute=30, timezone="Africa/Johannesburg"),
            "europe_scan",
        )
        self._add(
            self.run_daily_grounding_job,
            CronTrigger(hour=6, minute=0, timezone="Africa/Johannesburg"),
            "daily_grounding",
        )
        # Ledger reconciliation (Oct-2026 hardening, fix 5): JSON vs Postgres
        # drift check 06:30 daily. Telegram alert on drift; silence on match.
        self._add(
            self.reconcile_ledger_job,
            CronTrigger(hour=6, minute=30, timezone="Africa/Johannesburg"),
            "reconcile_ledger",
        )
        self._add(
            self.pre_warm_tomorrow_job,
            CronTrigger(hour=20, minute=0, timezone="Africa/Johannesburg"),
            "pre_warm_tomorrow",
        )
        self._add(
            self.continuous_scan_job,
            IntervalTrigger(minutes=15, timezone="Africa/Johannesburg"),
            "continuous_scan",
        )
        self._add(
            self.check_race_results_job,
            IntervalTrigger(minutes=5, timezone="Africa/Johannesburg"),
            "check_results",
        )
        self._add(
            self._end_of_day_report,
            CronTrigger(hour=20, minute=0, timezone="Africa/Johannesburg"),
            "end_of_day_report",
        )
        self._add(
            self._morning_report,
            CronTrigger(hour=7, minute=0, timezone="Africa/Johannesburg"),
            "morning_report",
        )
        self._add(
            self.update_learning_job,
            CronTrigger(hour=21, minute=0, timezone="Africa/Johannesburg"),
            "update_learning",
        )

    def _add(self, job, trigger, job_id):
        """Register a job unless opted out via SCHEDULER_DISABLE."""
        if job_id in self._disabled:
            print(f"[SKIP] Job '{job_id}' disabled by SCHEDULER_DISABLE")
            return
        self.scheduler.add_job(job, trigger, id=job_id, replace_existing=True)

    def run_daily_grounding_job(self):
        """Syncs all track PDFs into memory via strike_tips.py."""
        print(
            f"\n[TIME] Starting daily PDF memory grounding at {datetime.now().strftime('%H:%M')}"
        )
        try:
            # We use a subprocess call to trigger the sync logic defined in strike_tips.py
            import subprocess

            subprocess.run(
                ["python3", "core_agent/core/strike_tips.py", "sync_pdfs"], check=True
            )
            print("[OK] Daily grounding complete.")
        except Exception as e:
            print(f"[ERR] PDF grounding failed: {e}")

    def pre_warm_tomorrow_job(self):
        print(
            f"\n[TIME] Pre-warming tomorrow's data at {datetime.now().strftime('%H:%M')}"
        )
        try:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            loop.run_until_complete(self._pre_warm_tomorrow_async())
        except Exception as e:
            print(f"[ERR] Error pre-warming tomorrow: {e}")

    async def _pre_warm_tomorrow_async(self):
        from core_agent.skills.race_schedule import RaceScheduleService

        service = RaceScheduleService()
        tracks = await service.get_tomorrows_tracks()
        sa_tracks = [t for t in tracks.keys() if t in TRACKS]

        if sa_tracks:
            print(f"[CACHE] Pre-warming skipped — Betway API needs no pre-cache. {len(sa_tracks)} tracks for tomorrow: {', '.join(sa_tracks)}")

    def daily_scan_job(self):
        print(
            f"\n{'=' * 60}\n[TIME] Daily scan starting at {datetime.now().strftime('%H:%M')}\n{'=' * 60}"
        )
        try:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            result = loop.run_until_complete(self._daily_scan_async())
        except Exception as e:
            print(f"[ERR] Daily scan failed: {e}")

    async def _daily_scan_async(self):
        self.strike = StrikeTips(data_dir=self.data_dir)
        try:
            return await self.strike.run_daily_scan()
        finally:
            await self.strike.close()

    def europe_scan_job(self):
        # Single-owner: the Modal heartbeat owns the daily Europe scan and
        # stamps /app/data/.europe_scan_date. Stand down if it already ran
        # today (prevents double scans + double digests on lucky container
        # days). Docker keeps its SCHEDULER_DISABLE=europe_scan line too.
        try:
            import datetime as _dt
            try:
                from zoneinfo import ZoneInfo as _ZI
                _tz = _ZI("Africa/Johannesburg")
            except Exception:
                _tz = None
            _today = (_dt.datetime.now(_tz) if _tz else _dt.datetime.now()).date().isoformat()
            with open(os.path.join(self.data_dir, ".europe_scan_date")) as _f:
                if (_f.read() or "").strip() == _today:
                    print(f"[SKIP] Europe scan already ran {_today} (heartbeat)")
                    return
        except Exception:
            pass
        print(
            f"\n{'=' * 60}\n[TIME] Europe scan starting at {datetime.now().strftime('%H:%M')}\n{'='*60}"
        )
        try:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            result = loop.run_until_complete(self._europe_scan_async())
            print(f"[OK] Europe scan done: {result.get('total_value_bets', 0)} flags")
        except Exception as e:
            print(f"[ERR] Europe scan failed: {e}")

    async def _europe_scan_async(self):
        self.strike = StrikeTips(data_dir=self.data_dir)
        try:
            return await self.strike.run_region_scan(["UK", "IRE"])
        finally:
            await self.strike.close()

    def check_race_results_job(self):
        """Auto-settle open bets by searching race results via ResultTracker"""
        try:
            # Use the singleton brain instance (set up by API startup)
            from core_agent.core.strike_brain import brain
            from core_agent.core.volume_sync import sync_volume

            # Fresh volume view first: sibling containers (scans, repairs)
            # may have placed/voided bets since this process last synced.
            try:
                sync_volume(max_age_secs=0)
            except Exception:
                pass

            if not brain or not brain.strike or not brain.strike.bankroll:
                return

            open_bets = brain.strike.bankroll.get_open_bets()
            if not open_bets:
                return

            print(
                f"[RESULT] Checking {len(open_bets)} open bet(s) for race results..."
            )

            async def _check_and_settle():
                from core_agent.skills.result_tracker import ResultTracker

                tracker = ResultTracker(bankroll_governor=brain.strike.bankroll)
                return await tracker.check_and_settle_open_bets()

            settled = asyncio.run(_check_and_settle())
            if settled:
                print(f"[OK] Auto-settled {len(settled)} bet(s)")
        except Exception as e:
            print(f"[ERR] Auto-settlement failed: {e}")

    _scan_failures = 0

    def continuous_scan_job(self):
        """Lightweight scan for value bets on today's active races (runs every 15min).
        Uses exponential backoff: after 3 failures → 1h, 10 failures → 4h.
        """
        try:
            from core_agent.core.strike_brain import brain
            if not brain or not brain.strike:
                return
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            loop.run_until_complete(self._continuous_scan_async(brain))
            self._scan_failures = 0  # reset on success
            # Reset to 15min interval on success
            if self.scheduler and self.scheduler.get_job("continuous_scan"):
                self.scheduler.reschedule_job(
                    "continuous_scan",
                    trigger=IntervalTrigger(minutes=15, timezone="Africa/Johannesburg"),
                )
        except Exception as e:
            self._scan_failures += 1
            delay = 15  # minutes — default
            if self._scan_failures > 10:
                delay = 240  # 4 hours
            elif self._scan_failures > 3:
                delay = 60  # 1 hour
            print(f"[ERR] Continuous scan #{self._scan_failures} failed: {e} (next in {delay}min)")
            # Reschedule with backoff using APScheduler
            if self.scheduler and self.scheduler.get_job("continuous_scan"):
                self.scheduler.reschedule_job(
                    "continuous_scan",
                    trigger=IntervalTrigger(minutes=delay, timezone="Africa/Johannesburg"),
                )

    async def _continuous_scan_async(self, brain):
        """Fetch Betway snapshot, detect mid-day schedule/race changes, and run targeted scans."""
        print(f"[SCAN] Continuous scan starting at {datetime.now().strftime('%H:%M')}")
        
        # 1. Fetch latest Betway snapshot
        try:
            snapshot = await brain.strike.betway.get_snapshot_format()
        except Exception as e:
            print(f"[WARN] Failed to fetch Betway snapshot: {e}")
            return
            
        events = snapshot.get("events", {})
        if not events:
            print("[SCAN] No active events in snapshot.")
            return

        # 2. Save latest market snapshot to file (for HUD dashboard)
        #    MUST go through write_market_snapshot: a raw dump here wiped the
        #    monitor's pruning and re-served finished races for hours
        #    (Sep-2026: 58 live ↔ 126-race morning card oscillation).
        try:
            from core_agent.core.snapshot_writer import write_market_snapshot

            saved = write_market_snapshot(snapshot, source="scheduler_scan")
            print(f"[SCAN] Saved market snapshot ({len(saved.get('events', {}))} live races)")
        except Exception as e:
            print(f"[WARN] Failed to save market snapshot: {e}")

        # 3. Load daily scan results to see what has already been scanned
        today_iso = date.today().isoformat()
        daily_scan_path = os.path.join(self.data_dir, f"daily_scan_{today_iso}.json")
        scanned_races = {}  # Maps track -> set of race numbers
        if os.path.exists(daily_scan_path):
            try:
                with open(daily_scan_path) as f:
                    scanned_data = json.load(f)
                    for track, races in scanned_data.items():
                        if isinstance(races, list):
                            scanned_races[track.lower()] = {
                                r.get("race_number") for r in races if isinstance(r, dict) and "race_number" in r
                            }
            except Exception as e:
                print(f"[WARN] Failed to load daily scan results: {e}")

        # 4. Find tracks/races in the current snapshot that haven't been scanned yet
        tracks_to_rescan = set()
        for eid, event in events.items():
            course = event.get("course", "").strip()
            race_num = event.get("race_number")
            if not course or race_num is None:
                continue
            
            # If the track/race is not in our scanned list, mark the track for a rescan
            course_lower = course.lower()
            if course_lower not in scanned_races or race_num not in scanned_races[course_lower]:
                print(f"[SCAN] Detected unscanned mid-day race: {course} Race {race_num}")
                tracks_to_rescan.add(course)

        # 5. Execute targeted scrape and analysis on tracks with changes
        if not tracks_to_rescan:
            print("[SCAN] No new mid-day races detected. All snapshot events are already scanned.")
            return

        print(f"[SCAN] Triggering mid-day rescans for tracks: {', '.join(tracks_to_rescan)}")
        
        # Load settings for auto-bet check
        settings_path = os.path.join(self.data_dir, "settings.json")
        auto_bet_enabled = False
        min_edge = 5.5
        if os.path.exists(settings_path):
            try:
                with open(settings_path) as f:
                    settings = json.load(f)
                    auto_bet_enabled = settings.get("auto_bet_enabled", False)
                    min_edge = float(settings.get("auto_bet_min_edge", 5.5))
            except Exception:
                pass

        # Load existing results to update them
        existing_results = {}
        if os.path.exists(daily_scan_path):
            try:
                with open(daily_scan_path) as f:
                    existing_results = json.load(f)
            except Exception:
                pass

        for track in tracks_to_rescan:
            try:
                print(f"[SCAN] Rescanning track: {track}")
                results = await brain.strike.scrape_and_analyze_track(track)
                if not results:
                    continue
                
                # Update our daily scan file with the rescanned track
                existing_results[track] = results
                with open(daily_scan_path, "w") as f:
                    json.dump(existing_results, f, indent=2, default=str)
                
                # Ground the new race info in memory
                if brain.memory:
                    for race in results:
                        brain.memory.add_form_insight(
                            horse=f"Track_{race['track']}_R{race['race_number']}",
                            insight=(
                                f"OFFICIAL RACE CARD: {race['track']} Race {race['race_number']} at {race['race_time']}. "
                                f"Condition: {race['condition']}. Runners: {race['runners']}."
                            ),
                            metadata={
                                "date": today_iso,
                                "track": race["track"],
                                "type": "official_card",
                            },
                        )

                # Auto-bet on any new value bets from this rescan.
                # Midday gate (Sep-2026 bleed inquiry): the morning scan owns
                # discovery. Midday places ONLY when (a) no PENDING ticket
                # exists yet for that track+race today (no stacking on fresh
                # nondeterministic AI rolls), and (b) edge clears a higher
                # bar than morning (8.0%). Same-horse dupes are already
                # refused inside record_bet.
                _open_races = set()
                try:
                    _gov = brain.strike.bankroll if brain and brain.strike else None
                    _today = datetime.now().strftime("%Y-%m-%d")
                    for _b in (_gov.get_open_bets() if _gov else []):
                        if getattr(_b, "status", "") == "PENDING" and str(getattr(_b, "date", ""))[:10] == _today:
                            _open_races.add((str(getattr(_b, "track", "") or "").lower(),
                                             str(getattr(_b, "race_number", ""))))
                except Exception:
                    _open_races = set()
                if auto_bet_enabled:
                    for race in results:
                        if not isinstance(race, dict):
                            continue
                        for vb in race.get("value_bets", []):
                            horse = vb.get("horse") or ""
                            if not horse:
                                continue
                            raw_edge = vb.get("edge_percent") or vb.get("edge") or vb.get("estimated_edge") or 0
                            edge = float(raw_edge)
                            if 0 < edge < 1:
                                edge *= 100
                            if edge < min_edge:
                                continue
                            if edge < 8.0:
                                continue
                            _rk = (str(track or "").lower(), str(race.get("race_number", 0)))
                            if _rk in _open_races:
                                continue
                            odds = resolve_auto_bet_odds(vb)
                            if odds is None:
                                print(f"[AUTO-BET] Skip {horse} @ {track} R{race.get('race_number')}: no bettable market odds")
                                continue
                            ok_budget, budget_why = brain.strike.bankroll.within_budget()
                            if not ok_budget:
                                print(f"[AUTO-BET] Skip {horse} @ {track}: {budget_why}")
                                break

                            # Place the bet!
                            brain.strike.place_bet(
                                horse=horse,
                                track=track,
                                race_number=race.get("race_number", 0),
                                odds=odds,
                                edge_percent=edge,
                                confidence="AUTO_MIDDAY",
                                distance=race.get("distance"),
                            )
                            print(f"[AUTO-BET] Placed mid-day auto-bet on {horse} @ {track} R{race.get('race_number')} edge={edge}%")

                # Send individual value bet notifications via Telegram based on settings
                if brain.strike.telegram:
                    try:
                        telegram_enabled = True
                        priority_only = False
                        if os.path.exists(settings_path):
                            with open(settings_path) as f:
                                settings = json.load(f)
                            telegram_enabled = settings.get("telegramEnabled", True)
                            priority_only = settings.get("valueBetAlerts", False)

                        if telegram_enabled:
                            for race in results:
                                if not isinstance(race, dict):
                                    continue
                                for vb in race.get("value_bets", []):
                                    horse = vb.get("horse") or ""
                                    if not horse:
                                        continue
                                    raw_edge = vb.get("edge_percent") or vb.get("edge") or vb.get("estimated_edge") or 0
                                    edge = float(raw_edge)
                                    if 0 < edge < 1:
                                        edge *= 100

                                    # Filter for priority alerts (edge >= 15.0%) if configured
                                    if priority_only and edge < 15.0:
                                        continue

                                    raw_odds = vb.get("odds_decimal") or vb.get("offered_odds") or vb.get("bookmaker_odds") or vb.get("odds") or 2.0
                                    odds = float(raw_odds)

                                    # Calculate advised stake using Half-Kelly for the notification
                                    max_stake = brain.strike.bankroll.calculate_max_stake(
                                        edge, track, race.get("race_number"), odds=odds
                                    )
                                    advised_stake = min(max_stake, brain.strike.bankroll.current_bankroll * 0.05)

                                    # Determine confidence category
                                    confidence = "STRONG_VALUE" if edge >= 15.0 else "VALUE" if edge >= 8.0 else "MARGINAL"

                                    # Same delusion gate as placement.
                                    try:
                                        _sane = brain.strike.bankroll.is_sane_edge(edge, odds)
                                    except Exception:
                                        _sane = True
                                    if not _sane:
                                        continue

                                    await brain.strike.telegram.send_value_bet(
                                        horse=horse,
                                        track=track,
                                        race_number=race.get("race_number", 0),
                                        race_time=race.get("race_time", "TBD"),
                                        odds=odds,
                                        edge_percent=edge,
                                        stake=advised_stake,
                                        confidence=confidence,
                                        reasoning=vb.get("reasoning", "Value detected by AI model analysis during continuous scan."),
                                        is_paper=bool(getattr(brain.strike.bankroll, "is_paper_mode", False)),
                                    )
                    except Exception as e:
                        print(f"[ERR] Failed to send continuous scan individual value bet alerts: {e}")
            except Exception as e:
                print(f"[ERR] Continuous scan rescan failed for {track}: {e}")
        print("[SCAN] Continuous scan job complete.")

    def reconcile_ledger_job(self):
        """Daily JSON-vs-Postgres drift check (Oct-2026 hardening, fix 5).

        Skips quietly without RECONCILE_USER_ID or Supabase env. Telegram
        alert only on drift; matches stay in logs.
        """
        import os as _os
        user_id = _os.getenv("RECONCILE_USER_ID", "")
        if not user_id:
            print("[RECONCILE] skipped (RECONCILE_USER_ID not set)")
            return
        try:
            from core_agent.db.compare import compare_ledger
            from core_agent.config.paths import DATA_DIR
            result = compare_ledger(user_id, str(DATA_DIR))
            if result["match"]:
                print("[OK] Ledger reconcile MATCH")
                return
            print(f"[WARN] Ledger drift: {result['notes']}")
            try:
                from core_agent.core.strike_brain import brain
                if brain and brain.strike and brain.strike.telegram:
                    import asyncio as _aio
                    _msg = ("⚠️ <b>Ledger drift detected</b>\n" +
                            "\n".join(f"• {n}" for n in result["notes"]))
                    try:
                        _loop = _aio.get_running_loop()
                    except RuntimeError:
                        _loop = None
                    if _loop:
                        _loop.create_task(
                            brain.strike.telegram.broadcast(_msg))
                    else:
                        _aio.run(brain.strike.telegram.broadcast(_msg))
            except Exception as e:
                print(f"[ERR] Drift alert failed: {e}")
        except Exception as e:
            print(f"[ERR] Reconcile failed: {e}")

    def update_learning_job(self):
        """Trigger AdaptiveAnalyzer to learn from today's results and update form insights."""
        try:
            from core_agent.core.strike_brain import brain
            if not brain or not brain.strike or not brain.strike.learning:
                return
            brain.strike.learning.analyze_recent_results()
            print(f"[OK] Learning update complete at {datetime.now().strftime('%H:%M')}")
        except Exception as e:
            print(f"[ERR] Learning update failed: {e}")

    async def _send_report_async(self, report: str, title: str):
        from core_agent.core.strike_brain import brain
        if not brain or not brain.strike or not brain.strike.telegram:
            return
        await brain.strike.telegram.send_message(
            f"📊 <b>{title}</b>\n\n<pre>{report[:2000]}</pre>"
        )

    async def _send_eod_report_async(self, report: str):
        await self._send_report_async(report, "End of Day Report")

    def _morning_report(self):
        """Morning recap (07:00 SAST): yesterday's settled performance."""
        try:
            from core_agent.core.strike_brain import brain
            if not brain or not brain.strike:
                return
            yesterday = (date.today() - timedelta(days=1)).isoformat()
            report = brain.strike.generate_report(report_date=yesterday)
            print(f"\n{'='*60}\n[REPORT] Morning Recap for {yesterday}\n{'='*60}")
            print(report)
            if brain.strike.telegram:
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                try:
                    loop.run_until_complete(
                        self._send_report_async(report, f"Morning Recap — {yesterday}")
                    )
                finally:
                    loop.close()
            print("[OK] Morning recap sent")
        except Exception as e:
            print(f"[ERR] Morning recap failed: {e}")

    def _end_of_day_report(self):
        """Generate and send end-of-day performance report + auto-learn from results."""
        try:
            from core_agent.core.strike_brain import brain
            if not brain or not brain.strike:
                return
            report = brain.strike.generate_report()
            print(f"\n{'='*60}\n[REPORT] End of Day Report\n{'='*60}")
            print(report)
            if brain.strike.telegram:
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                try:
                    loop.run_until_complete(self._send_eod_report_async(report))
                finally:
                    loop.close()
            print("[OK] End-of-day report sent")

            # Auto-learn from settled bet performance
            try:
                from core_agent.skills.memory.self_improve import analyze_performance_and_learn
                if brain.strike.bankroll:
                    learn_results = analyze_performance_and_learn(brain.strike.bankroll)
                    saved = sum(1 for r in learn_results if r.get("status") == "SAVED")
                    if saved:
                        print(f"[AUTO-LEARN] Generated {saved} new learned insight(s) from performance data")
            except Exception as e:
                print(f"[WARN] Auto-learn step failed: {e}")
        except Exception as e:
            print(f"[ERR] End-of-day report failed: {e}")

    def start(self):
        self.running = True
        self._shutdown.clear()
        self.scheduler.start()
        print("[RUN] Strike Tips Scheduler Started (SAST timezone)")
        try:
            self._shutdown.wait()
        except KeyboardInterrupt:
            self.stop()

    def stop(self):
        self.running = False
        self._shutdown.set()
        if self.scheduler:
            self.scheduler.shutdown(wait=True)
        print("[STOP] Strike Tips Scheduler Stopped")


async def run_immediate_scan_async():
    print("[RUN] Running immediate scan...")
    # Add your robust daily scan logic here
    print("[OK] Immediate scan complete.")


def run_immediate_scan():
    asyncio.run(run_immediate_scan_async())


def main():
    import argparse

    parser = argparse.ArgumentParser(description="Strike Tips Scheduler")
    parser.add_argument("command", choices=["start", "scan"])
    args = parser.parse_args()
    setup_emoji_filter()
    if args.command == "start":
        StrikeTipsScheduler().start()
    elif args.command == "scan":
        run_immediate_scan()


if __name__ == "__main__":
    main()
