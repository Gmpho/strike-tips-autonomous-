"""Ticket sizing must stay in the same R100–R200 band it always had.

Regression for 2026-12-09: sizing was switched to the paper ledger
(R139,632), so auto-bets recorded R2,084–R6,717 "paper" tickets — a day
total of R37,957 against a usual R300–R1,650. The real bankroll is the
sizing base; paper mode may only supply a floor when the real book is
drained (the 2026-12-07 R0.00 tickets).
"""
import json

import pytest

from core_agent.core.strike_tips import _stake_sizing_base


class _Bankroll:
    def __init__(self, current_bankroll, data_dir):
        self.current_bankroll = current_bankroll
        self.data_dir = str(data_dir)


def _settings_dir(tmp_path, *, paper_mode, paper_balance):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"paper_mode": paper_mode, "paper_balance": paper_balance}))
    return tmp_path


def test_real_bankroll_is_the_sizing_base_even_in_paper_mode(tmp_path):
    """Paper mode must not inflate stakes to the simulated R139k ledger."""
    d = _settings_dir(tmp_path, paper_mode=True, paper_balance=139632.40)
    base = _stake_sizing_base(_Bankroll(3799.56, d))

    assert base == pytest.approx(3799.56)
    assert base * 0.05 == pytest.approx(189.98, abs=0.01)
    assert base * 0.05 < 300


def test_drained_real_book_falls_back_to_starting_bankroll(tmp_path):
    """Real book at 0 (2026-12-07) must still stake something sane, not R0/R6k."""
    d = _settings_dir(tmp_path, paper_mode=True, paper_balance=139632.40)
    base = _stake_sizing_base(_Bankroll(0.0, d))

    assert base == pytest.approx(1000.0)
    assert 0 < base * 0.05 <= 50


def test_small_configured_paper_balance_is_respected(tmp_path):
    d = _settings_dir(tmp_path, paper_mode=True, paper_balance=400.0)
    assert _stake_sizing_base(_Bankroll(0.0, d)) == pytest.approx(400.0)


def test_drained_real_book_without_paper_mode_stays_zero(tmp_path):
    d = _settings_dir(tmp_path, paper_mode=False, paper_balance=139632.40)
    assert _stake_sizing_base(_Bankroll(0.0, d)) == 0.0
