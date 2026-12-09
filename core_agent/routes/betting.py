"""
Strike Tips - Betting Routes
Endpoints for placing, settling, and managing bets.
"""

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel
from typing import Optional, List, Dict, Any
from datetime import datetime
import json
import os
from core_agent.core.strike_brain import brain
from core_agent.models.betting import BetRecord, DailyStats, BankrollState
from core_agent.config.paths import DATA_DIR
from core_agent.config.settings import BankrollConfig

router = APIRouter(tags=["betting"])


def _load_json(filename: str) -> Any:
    """Load JSON from data directory, refreshing the Modal volume first.

    serve_api containers never idle, so their /app/data mount stays at the
    boot snapshot; scans settle from sibling containers (Oct-2026: fresh
    ledger/exotics invisible until a rotation).
    """
    try:
        from core_agent.core.volume_sync import sync_volume
        sync_volume(max_age_secs=15)
    except Exception:
        pass
    path = str(DATA_DIR / filename)
    if os.path.exists(path):
        with open(path, "r") as f:
            return json.load(f)
    return None


class BetRequest(BaseModel):
    track: str
    race_number: int
    horse: str
    odds: float
    edge_percent: float
    confidence: str
    stake: Optional[float] = None


class BetSettleRequest(BaseModel):
    bet_id: str
    won: bool
    notes: Optional[str] = ""


class BetVoidRequest(BaseModel):
    bet_id: str
    action: str = "void"  # "void" (reverse a wrongful settle -> PENDING+refund)
                          # or "cancel" (scrap a PENDING phantom -> VOID+refund)
    reason: Optional[str] = ""


class BettingRootResponse(BaseModel):
    """Lightweight betting route index for endpoint discovery."""

    service: str
    endpoints: Dict[str, str]


@router.get("/", response_model=BettingRootResponse)
async def get_betting_root():
    """Return the canonical betting endpoint map."""
    return BettingRootResponse(
        service="betting",
        endpoints={
            "history": "/api/betting/history",
            "open": "/api/betting/open",
            "stats": "/api/betting/stats",
            "accountSummary": "/api/betting/account-summary",
            "place": "/api/betting/place",
            "settle": "/api/betting/settle",
        },
    )


@router.post("/place")
async def place_bet(bet: BetRequest):
    """Place a new bet"""
    if not brain.strike:
        raise HTTPException(status_code=503, detail="System not initialized")
    try:
        result = brain.strike.place_bet(
            track=bet.track,
            race_number=bet.race_number,
            horse=bet.horse,
            odds=bet.odds,
            edge_percent=bet.edge_percent,
            confidence=bet.confidence,
            override_stake=bet.stake,
        )
    except Exception as e:
        logger.error(f"Failed to place bet: {e}")
        raise HTTPException(status_code=400, detail=f"Failed to place bet: {e}")
    if result:
        return {"success": True, "bet": result}
    raise HTTPException(status_code=400, detail="Failed to place bet (governor rejected)")


@router.post("/settle")
async def settle_bet(request: BetSettleRequest):
    """Settle a bet"""
    if not brain.strike:
        raise HTTPException(status_code=503, detail="System not initialized")
    try:
        result = brain.strike.settle_bet(request.bet_id, request.won, request.notes or "")
    except Exception as e:
        logger.error(f"Failed to settle bet: {e}")
        raise HTTPException(status_code=400, detail=f"Failed to settle bet: {e}")
    # Oct-2026: the governor returns success=False when the bet isn't found
    # or isn't PENDING. Report it honestly — a silent success:true with
    # settled:false once left a dead jackpot ticket open for a day.
    if isinstance(result, dict) and result.get("settled") is False:
        raise HTTPException(
            status_code=404,
            detail=f"Bet {request.bet_id} not settled: not found or not PENDING",
        )
    return {"success": True, "result": result}


@router.post("/void")
async def void_bet(request: BetVoidRequest):
    """Admin remediation: reverse a wrongful settlement ("void") or scrap a
    PENDING phantom ticket ("cancel", refunds stake, marks VOID). Keyed by
    the global auth middleware like all /api/* paths."""
    if not brain.strike:
        raise HTTPException(status_code=503, detail="System not initialized")
    gov = brain.strike.bankroll
    if not gov:
        raise HTTPException(status_code=503, detail="Bankroll not initialized")
    action = (request.action or "void").lower()
    try:
        if action == "cancel":
            ok = gov.cancel_pending_bet(request.bet_id, request.reason or "")
        elif action == "void":
            ok = gov.void_settlement(request.bet_id, request.reason or "")
        else:
            raise HTTPException(status_code=400, detail="action must be 'void' or 'cancel'")
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to void bet {request.bet_id}: {e}")
        raise HTTPException(status_code=400, detail=f"Failed to void bet: {e}")
    if not ok:
        raise HTTPException(status_code=404, detail="Bet not found or not eligible")
    return {"success": True, "bet_id": request.bet_id, "action": action}


@router.get("/history")
async def get_bets(limit: Optional[int] = Query(default=None, ge=1)):
    """Get all bets - reads from bet_history.json.

    ``?limit=N`` returns the N most recent bets (by file order, newest
    last) with the full ``count`` — paint fast, fetch full on demand
    (Sep-2026: the 455 KB / 1.4k-row payload blocked bankroll LCP).
    Omitted limit keeps the legacy full payload.
    """
    bets_data = _load_json("bet_history.json")
    if not bets_data:
        return {"bets": [], "count": 0}

    total = len(bets_data) if isinstance(bets_data, list) else 0
    window = bets_data[-limit:] if isinstance(bets_data, list) and limit else bets_data

    # Convert to BetRecord format with camelCase
    bets = []
    for b in window if isinstance(window, list) else []:
        settled = b.get("status") in ["WON", "LOST"]
        won = b.get("status") == "WON" if settled else None
        bets.append(
            BetRecord(
                id=b.get("bet_id", ""),
                track=b.get("track", ""),
                raceNumber=b.get("race_number", 1),
                horse=b.get("horse", ""),
                odds=b.get("odds", 0.0),
                edgePercent=b.get("edge_percent", 0.0),
                stake=b.get("stake", 0.0),
                confidence=b.get("confidence", "VALUE"),
                placedAt=b.get("timestamp", datetime.now().isoformat()),
                settled=settled,
                won=won,
                payout=b.get("actual_return", 0.0) if won else None,
                status=b.get("status", "PENDING"),
                notes=b.get("notes", ""),
                is_paper=bool(b.get("is_paper", False)),
            ).model_dump(by_alias=True, exclude_none=True)
        )
    return {"bets": bets, "count": total}


@router.get("/open")
async def get_open_bets():
    """Get pending bets (status not WON or LOST)"""
    bets_data = _load_json("bet_history.json")
    if not bets_data or not isinstance(bets_data, list):
        return {"bets": [], "count": 0}

    # Filter for pending bets (VOIDed tickets are terminal, like settled ones)
    pending = [b for b in bets_data if b.get("status") == "PENDING"]

    bets = []
    for b in pending:
        bets.append(
            BetRecord(
                id=b.get("bet_id", ""),
                track=b.get("track", ""),
                raceNumber=b.get("race_number", 1),
                horse=b.get("horse", ""),
                odds=b.get("odds", 0.0),
                edgePercent=b.get("edge_percent", 0.0),
                stake=b.get("stake", 0.0),
                confidence=b.get("confidence", "VALUE"),
                placedAt=b.get("timestamp", datetime.now().isoformat()),
                settled=False,
                notes=b.get("notes", ""),
                status=b.get("status", "PENDING"),
            ).model_dump(by_alias=True, exclude_none=True)
        )
    return {"bets": bets, "count": len(bets)}


@router.get("/stats")
async def get_bet_stats():
    """All-time stats. VOID/EXPIRED are refunds, never "pending"."""
    from core_agent.services.bet_analytics import compute_bet_stats

    bets_data = _load_json("bet_history.json")
    if not bets_data or not isinstance(bets_data, list):
        return compute_bet_stats([])
    return compute_bet_stats(bets_data)


@router.get("/learning/roi-by-track")
async def get_roi_by_track():
    """ROI by track computed from the ledger, with sample/recency gates.

    Was served from learning_stats.json, which the auto-settler never fed —
    it froze in mid-Oct and reported turffontein at -34% while the ledger
    booked +413%. The ledger is the source of truth; the engine is not.
    """
    from core_agent.services.bet_analytics import compute_calibration, compute_track_stats

    bets_data = _load_json("bet_history.json") or []
    result = compute_track_stats(bets_data)
    cal = compute_calibration(bets_data)
    # `compute_track_stats` already returns `books` (track-shaped). Nest the
    # calibration one so the two per-book payloads cannot overwrite each
    # other, and keep the flat keys the older HUD reads.
    result["calibration"] = cal
    result.update({
        "accuracy": cal["accuracy"],
        "samples": cal["samples"],
        "actualWinRate": cal["actualWinRate"],
        "impliedWinRate": cal["impliedWinRate"],
    })
    best = result.get("bestTrack")
    result["topTrack"] = best["name"] if best else "N/A"
    return result


@router.get("/learning/roi-by-odds-range")
async def get_roi_by_odds_range():
    """Get settled bets ROI and stats grouped by odds range"""
    from collections import defaultdict
    bets_data = _load_json("bet_history.json") or []
    settled = [b for b in bets_data if b.get("status") in ("WON", "LOST")]

    def bracket(odds: float) -> str:
        if odds < 2.0:
            return "odds_under_2"
        if odds < 4.0:
            return "odds_2_to_4"
        if odds < 7.0:
            return "odds_4_to_7"
        return "odds_7_plus"

    groups: dict[str, dict] = defaultdict(
        lambda: {"total": 0, "wins": 0, "staked": 0.0, "returned": 0.0, "roi": 0.0}
    )
    for b in settled:
        b_name = bracket(b.get("odds", 0.0))
        g = groups[b_name]
        g["total"] += 1
        g["staked"] += b.get("stake", 0.0)
        if b.get("status") == "WON":
            g["wins"] += 1
            g["returned"] += b.get("actual_return", 0.0)

    for g in groups.values():
        if g["staked"] > 0:
            g["roi"] = round((g["returned"] - g["staked"]) / g["staked"] * 100, 1)

    return dict(groups)


@router.get("/bankroll-history")
async def get_bankroll_history():
    """Get bankroll balance history points for charts"""
    if brain and brain.strike and brain.strike.bankroll:
        return {"history": brain.strike.bankroll.get_bankroll_history()}

    # Fallback from bet_history.json
    bets_data = _load_json("bet_history.json") or []
    start_balance = float(BankrollConfig.total_bankroll)
    history = [{"t": "Start", "balance": start_balance}]
    running = start_balance
    for b in bets_data:
        if b.get("status") in ("WON", "LOST"):
            running += b.get("profit_loss", 0.0) or 0.0
            history.append({
                "t": b.get("date") or b.get("timestamp", "")[:10],
                "balance": round(running, 2)
            })
    return {"history": history}


@router.get("/bankroll")
@router.get("/account-summary")
async def get_bankroll_state():
    """Get current bankroll state - reads from bankroll_state.json"""
    data = _load_json("bankroll_state.json")
    _settings_path = os.path.join(DATA_DIR, "settings.json")
    _settings = {}
    if os.path.exists(_settings_path):
        try:
            with open(_settings_path) as _f:
                _settings = json.load(_f)
        except Exception:
            pass
    paper_mode = _settings.get("paper_mode", False)

    if not data:
        # No state on disk yet: surface a null balance instead of inventing a
        # fake R1,000 — the HUD renders "—" until the governor seeds state.
        return {
            "balance": None,
            "dailyLimit": 0.0,
            "dailyLoss": 0.0,
            "maxStake": 0.0,
            "totalExposure": 0.0,
            "paperMode": paper_mode,
            "paperBalance": None,
            "realBalance": None,
        }

    # Use brain if available for more accurate data
    if brain and brain.strike and brain.strike.bankroll:
        bankroll = brain.strike.bankroll
        today_stats = bankroll.get_today_stats()
        # Active exposure only (stale backlog excluded) — matches governor limits.
        total_exposure = bankroll.get_open_exposure()
        active_balance = (
            getattr(bankroll, "paper_balance", _settings.get("paper_balance", BankrollConfig.total_bankroll))
            if paper_mode
            else bankroll.current_bankroll
        )
        # Limits must describe the money actually at risk. Ticket sizing runs
        # off the real book (paper mode only floors a drained book), so quoting
        # 5% of the R177k simulated ledger advertised a R8,877 "max stake" —
        # the 2026-12-09 blow-up read as if it were allowed.
        try:
            from core_agent.core.strike_tips import _stake_sizing_base

            limit_base = _stake_sizing_base(bankroll)
        except Exception:
            limit_base = 0.0
        if limit_base <= 0:
            limit_base = active_balance
        # Paper money is stopped by its flat daily stake cap (settings
        # paper_daily_stake_cap, R2,500 default), not by the live loss limit —
        # the HUD's "Daily Limit" must quote the brake that actually applies.
        if paper_mode:
            try:
                from core_agent.core.strike_tips import _paper_daily_stake_cap

                daily_limit = _paper_daily_stake_cap(bankroll)
            except Exception:
                daily_limit = limit_base * (bankroll.DAILY_LOSS_LIMIT_PERCENT / 100.0)
        else:
            daily_limit = limit_base * (bankroll.DAILY_LOSS_LIMIT_PERCENT / 100.0)

        result = BankrollState(
            balance=round(active_balance, 2),
            dailyLimit=round(daily_limit, 2),
            dailyLoss=round(abs(today_stats.profit_loss) if today_stats.profit_loss < 0 else 0.0, 2),
            maxStake=round(limit_base * (bankroll.MAX_BET_PERCENT / 100.0), 2),
            totalExposure=round(total_exposure, 2),
        ).model_dump(by_alias=True)
        result["paperMode"] = paper_mode
        result["paperBalance"] = getattr(bankroll, "paper_balance", _settings.get("paper_balance", BankrollConfig.total_bankroll))
        result["realBalance"] = bankroll.current_bankroll
        result["sizingBase"] = round(limit_base, 2)
        try:
            from core_agent.core.strike_tips import _paper_staked_today

            staked_today = _paper_staked_today(bankroll)
        except Exception:
            staked_today = float(today_stats.total_staked or 0.0)
        result["stakedToday"] = round(staked_today, 2)
        return result

    # Fallback to JSON file
    _default_start = float(BankrollConfig.total_bankroll)
    active_balance = data.get("paper_balance", _default_start) if paper_mode else data.get("current_bankroll", _default_start)
    tpl = data.get("total_profit_loss", 0.0)
    daily_loss = abs(tpl) if tpl < 0 else 0.0
    # Same sizing base rule as the governor: real book first, starting
    # bankroll as the floor — never the inflated simulated ledger.
    _real = float(data.get("current_bankroll") or 0)
    if _real > 0:
        _limit_base = _real
    else:
        _paper_cfg = float(data.get("paper_balance") or 0)
        _limit_base = min(_paper_cfg, _default_start) if _paper_cfg > 0 else _default_start
    return {
        "balance": round(active_balance, 2),
        "dailyLimit": round(
            float(_settings.get("paper_daily_stake_cap") or 2500.0)
            if paper_mode
            else _limit_base * 0.20,
            2,
        ),
        "dailyLoss": round(daily_loss, 2),
        "maxStake": round(_limit_base * 0.05, 2),
        "totalExposure": 0.0,
        "paperMode": paper_mode,
        "paperBalance": data.get("paper_balance", _default_start),
        "realBalance": data.get("current_bankroll", _default_start),
        "sizingBase": round(_limit_base, 2),
        "stakedToday": 0.0,
    }
