"""Ticket sizing must stay in the same R100–R200 band it always had.

Regression for 2026-12-09: sizing was switched to the paper ledger
(R139,632), so auto-bets recorded R2,084–R6,717 "paper" tickets — a day
total of R37,957 against a usual R300–R1,650. The real bankroll is the
sizing base; paper mode may only supply a floor when the real book is
drained (the 2026-12-07 R0.00 tickets).
"""
import json
from datetime import date

import pytest

from core_agent.core.strike_tips import (
    _paper_daily_stake_room,
    _paper_staked_today,
    _stake_sizing_base,
)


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


class _Bet:
    def __init__(self, stake, status="PENDING", day=None):
        self.stake = stake
        self.status = status
        self.date = day or date.today().isoformat()


class _BankrollWithDay(_Bankroll):
    DAILY_LOSS_LIMIT_PERCENT = 20.0

    def __init__(self, current_bankroll, data_dir, bets):
        super().__init__(current_bankroll, data_dir)
        self._bets = bets

    def refresh_from_disk(self):
        return None

    def get_today_stats(self):
        raise AssertionError("the paper cap must not count refunded VOID rows")


def test_paper_daily_room_tops_up_to_the_cap(tmp_path):
    """Default paper ceiling is R2,500 of stakes per day."""
    d = _settings_dir(tmp_path, paper_mode=True, paper_balance=139632.40)
    b = _BankrollWithDay(3799.56, d, bets=[_Bet(2400.0)])

    assert _paper_daily_stake_room(b, 190.0) == pytest.approx(100.0)


def test_paper_daily_room_blocks_a_spent_day(tmp_path):
    """Over the cap: no more tickets that day."""
    d = _settings_dir(tmp_path, paper_mode=True, paper_balance=139632.40)
    b = _BankrollWithDay(3799.56, d, bets=[_Bet(2884.64)])
    assert _paper_daily_stake_room(b, 150.0) == 0.0


def test_voided_tickets_do_not_consume_the_cap(tmp_path):
    """2026-12-09: the eight cancelled R37,930 tickets are refunds, not spend."""
    d = _settings_dir(tmp_path, paper_mode=True, paper_balance=139632.40)
    b = _BankrollWithDay(
        3799.56,
        d,
        bets=[
            _Bet(6817.64, "VOID"),
            _Bet(2084.55, "VOID"),
            _Bet(1630.00, "PENDING"),
            _Bet(100.00, "WON"),
            _Bet(5000.00, day="2026-12-08"),
        ],
    )
    assert _paper_staked_today(b) == pytest.approx(1730.0)
    assert _paper_daily_stake_room(b, 500.0) == pytest.approx(500.0)
    assert _paper_daily_stake_room(b, 900.0) == pytest.approx(770.0)


def test_paper_daily_cap_reads_settings(tmp_path):
    """paper_daily_stake_cap overrides the R2,500 default without a deploy."""
    d = _settings_dir(tmp_path, paper_mode=True, paper_balance=139632.40)
    path = d / "settings.json"
    data = json.loads(path.read_text())
    data["paper_daily_stake_cap"] = 300.0
    path.write_text(json.dumps(data))
    b = _BankrollWithDay(3799.56, d, bets=[_Bet(100.0)])
    assert _paper_daily_stake_room(b, 190.0) == pytest.approx(190.0)
    assert _paper_daily_stake_room(b, 250.0) == pytest.approx(200.0)


def test_paper_daily_room_ignores_live_mode(tmp_path):
    d = _settings_dir(tmp_path, paper_mode=False, paper_balance=139632.40)
    b = _BankrollWithDay(3799.56, d, bets=[_Bet(99999.0)])
    assert _paper_daily_stake_room(b, 190.0) == pytest.approx(190.0)
