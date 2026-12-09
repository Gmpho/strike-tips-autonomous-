"""One-off paper-ledger reconciliation (2026-12-09).

A redeploy rolled bet_history.json back to its pre-cancel state while
bankroll_state.json kept the refund, so the same eight oversized Scottsville
tickets were refunded twice (R37,925.23). Real funds were never touched.

Run with: modal run scripts/reconcile_paper_balance.py
"""
import modal

app = modal.App("strike-paper-fix")

image = modal.Image.from_dockerfile("Dockerfile")
data_volume = modal.Volume.from_name("strike-tips-data", create_if_missing=True)


@app.function(image=image, volumes={"/app/data": data_volume}, timeout=600)
def adjust_paper_balance(delta: float, reason: str) -> dict:
    from core_agent.config.settings import BankrollConfig
    from core_agent.skills.bankroll_manager.governor import BankrollGovernor

    gov = BankrollGovernor(
        data_dir="/app/data",
        starting_bankroll=float(BankrollConfig.total_bankroll),
    )
    with gov._atomic_transaction():
        before = float(gov.paper_balance)
        gov.paper_balance = round(before - float(delta), 2)
        after = float(gov.paper_balance)
    data_volume.commit()
    print(f"[RECONCILE] {reason}: R{before:.2f} -> R{after:.2f} (delta -R{delta:.2f})")
    return {"before": before, "after": after, "delta": delta, "reason": reason}


@app.local_entrypoint()
def main(delta: float = 37925.23, reason: str = "duplicate refund after redeploy rollback"):
    print(adjust_paper_balance.remote(delta, reason))
