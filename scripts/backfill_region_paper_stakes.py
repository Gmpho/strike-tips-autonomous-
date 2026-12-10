"""Backfill stakes on the analysis-only UK/IRE paper rows (2026-12-10).

Why: the UK/IRE leg of the region scan used to be appended to the ledger by
hand with ``stake: 0.0`` ("UK paper value bet (analysis only)"), bypassing the
governor and the R2,500 paper day. Those tickets show R0.00 staked, return
R0.00, and move nothing in the day's P&L even when they win — three of them
won on 2026-12-10. The scan now stakes that leg through ``place_bet``; this
script fixes the rows that were written before the change.

It only touches rows whose notes carry the old "analysis only" marker and
whose stake is zero. Sizing is the same formula placement uses (real-book
Kelly cap, 5% ceiling, shared daily paper ceiling). WON/LOST rows get their
return and P&L recomputed; the paper balance moves by the same amount, so the
ledger and the account stay consistent. Real money is never involved.

Dry run (default) prints the plan; ``--apply`` writes it:

    modal run scripts/backfill_region_paper_stakes.py
    modal run scripts/backfill_region_paper_stakes.py --apply
"""
import modal

app = modal.App("strike-region-stake-backfill")

image = modal.Image.from_dockerfile("Dockerfile")
data_volume = modal.Volume.from_name("strike-tips-data", create_if_missing=True)

SETTLEABLE = ("WON", "LOST")


def _stake_for(gov, bet, room: float) -> float:
    """The stake placement would have given this ticket, capped by the day."""
    from core_agent.core.strike_tips import _stake_sizing_base

    base = _stake_sizing_base(gov)
    if base <= 0:
        return 0.0
    try:
        ceil = gov.calculate_max_stake(
            float(bet.edge_percent or 0),
            str(bet.track),
            int(bet.race_number or 0),
            odds=float(bet.odds or 0),
            balance=base,
        )
    except Exception:
        ceil = base * 0.05
    stake = min(ceil, base * 0.05)
    if room > 0:
        stake = min(stake, room)
    return round(max(stake, 0.0), 2)


@app.function(image=image, volumes={"/app/data": data_volume}, timeout=600)
def backfill(apply: bool = False, date: str = "") -> dict:
    from collections import defaultdict

    from core_agent.config.settings import BankrollConfig
    from core_agent.core.strike_tips import _paper_daily_stake_cap
    from core_agent.skills.bankroll_manager.governor import BankrollGovernor

    gov = BankrollGovernor(
        data_dir="/app/data",
        starting_bankroll=float(BankrollConfig.total_bankroll),
    )

    cap = _paper_daily_stake_cap(gov)
    # Stakes already committed per day count against the shared ceiling.
    staked_by_day = defaultdict(float)
    for b in gov._bets:
        if (b.stake or 0) > 0 and (b.status or "").upper() != "VOID":
            staked_by_day[str(b.date)] += float(b.stake or 0)

    def _is_region_paper_zero(b) -> bool:
        if (b.stake or 0) > 0:
            return False
        if not bool(getattr(b, "is_paper", False)):
            return False
        status = (getattr(b, "status", "") or "").upper()
        if status not in ("PENDING", "WON", "LOST"):
            return False
        notes = str(getattr(b, "notes", "") or "").lower()
        # Old UK/IRE region-scan rows were recorded at R0 as "analysis only".
        if "analysis only" in notes:
            return True
        # Once auto-settled, the result tracker rewrote notes to
        # "PAPER | Auto-settled..." so the "analysis only" marker is gone.
        # These are the same R0 paper tickets (UK/IRE scan) — still no money
        # moved, still need a real sized stake.
        if notes.startswith("paper |") and "auto-settled" in notes:
            return True
        return False

    targets = [b for b in gov._bets if _is_region_paper_zero(b)]
    if date:
        targets = [b for b in targets if str(b.date) == str(date)]
    targets.sort(key=lambda b: (str(b.date), str(b.track), int(b.race_number or 0)))

    plan = []
    balance_delta = 0.0
    for b in targets:
        day = str(b.date)
        room = (cap - staked_by_day[day]) if cap > 0 else 0.0
        stake = _stake_for(gov, b, room)
        if stake <= 0:
            plan.append({"bet_id": b.bet_id, "skipped": "no daily room"})
            continue
        staked_by_day[day] += stake
        odds = float(b.odds or 0)
        row = {
            "bet_id": b.bet_id,
            "date": day,
            "track": b.track,
            "race": int(b.race_number or 0),
            "horse": b.horse,
            "status": (b.status or "").upper(),
            "odds": odds,
            "old_stake": 0.0,
            "stake": stake,
            "potential_return": round(stake * odds, 2),
        }
        status = (b.status or "").upper()
        if status == "WON":
            row["actual_return"] = round(stake * odds, 2)
            row["profit_loss"] = round(stake * (odds - 1.0), 2)
        elif status == "LOST":
            row["actual_return"] = 0.0
            row["profit_loss"] = round(-stake, 2)
        else:  # PENDING keeps its unresolved P&L
            row["actual_return"] = None
            row["profit_loss"] = None
        if row["profit_loss"] is not None:
            balance_delta += float(row["profit_loss"])
        else:
            # A pending ticket still pays its stake out of the paper account.
            balance_delta -= stake
        plan.append(row)

    # Mutations must happen INSIDE the transaction: entering it reloads the
    # ledger from disk, so objects touched before it would be discarded.
    if apply and plan:
        with gov._atomic_transaction():
            key = lambda b: (
                str(b.bet_id),
                str(b.date),
                str(b.track).lower(),
                int(b.race_number or 0),
                str(b.horse).lower(),
            )
            live = {key(b): b for b in gov._bets}
            applied = 0
            for row in plan:
                if row.get("skipped"):
                    continue
                b = live.get(
                    (
                        str(row["bet_id"]),
                        str(row["date"]),
                        str(row["track"]).lower(),
                        int(row["race"]),
                        str(row["horse"]).lower(),
                    )
                )
                if b is None:
                    print(f"[WARN] {row['bet_id']} vanished between plan and apply")
                    continue
                b.stake = row["stake"]
                b.potential_return = row["potential_return"]
                b.actual_return = row["actual_return"]
                b.profit_loss = row["profit_loss"]
                b.notes = (
                    f"{(b.notes or '').split(' (analysis only)')[0].strip()} "
                    f"(staked on backfill)"
                ).strip()
                applied += 1
            gov.paper_balance = round(float(gov.paper_balance) + balance_delta, 2)
            print(f"[APPLY] {applied} ticket(s) rewritten, paper balance now R{gov.paper_balance:.2f}")
        data_volume.commit()

    total_stake = sum(r.get("stake") or 0 for r in plan)
    for r in plan:
        if r.get("skipped"):
            print(f"[SKIP] {r['bet_id']}: {r['skipped']}")
            continue
        pl = r.get("profit_loss")
        print(
            f"[{'STAKED' if apply else 'WOULD STAKE'}] {r['date']} R{r['race']} "
            f"{r['track']}/{r['horse']} @ {r['odds']} -> R{r['stake']:.2f} "
            f"[{r['status']}]" + (f" P&L R{pl:+.2f}" if pl is not None else "")
        )
    print(
        f"\n{len([r for r in plan if not r.get('skipped')])} ticket(s), "
        f"R{total_stake:.2f} staked, paper balance delta R{balance_delta:+.2f}, "
        f"cap R{cap:.2f}/day  ({'APPLIED' if apply else 'DRY RUN'})"
    )
    return {
        "applied": apply,
        "tickets": len([r for r in plan if not r.get("skipped")]),
        "total_stake": round(total_stake, 2),
        "balance_delta": round(balance_delta, 2),
        "plan": plan,
    }


@app.local_entrypoint()
def main(apply: bool = False, date: str = ""):
    print(backfill.remote(apply=apply, date=date))
