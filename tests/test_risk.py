import time

import pytest

from basis.config import Limits
from basis.risk import RiskGovernor, RiskState

NOW = 1_800_000_000.0  # a fixed wall clock, still inside one local day boundary risk


def governor(peak=1000.0):
    gov = RiskGovernor(RiskState(equity_peak_usd=peak))
    gov.state.day = time.strftime("%Y-%m-%d", time.localtime(NOW))
    return gov


def approve(gov, **overrides):
    params = dict(size_usd=50.0, price_usd=59_000.0, limits=Limits(), equity_usd=1000.0,
                  position_usd=0.0, net_bps=80.0, slippage_bps=30.0, now=NOW)
    params.update(overrides)
    return gov.approve(**params)


def test_clean_trade_is_approved():
    verdict = approve(governor())
    assert verdict.approved
    assert verdict.reasons == []


def test_size_over_per_trade_limit_is_refused():
    verdict = approve(governor(), size_usd=500.0)
    assert not verdict.approved
    assert any("per-trade" in reason for reason in verdict.reasons)


def test_position_cap_is_refused():
    verdict = approve(governor(), size_usd=50.0, position_usd=180.0,
                      limits=Limits(max_position_usd=200.0))
    assert not verdict.approved
    assert any("position would reach" in reason for reason in verdict.reasons)


def test_edge_below_floor_is_refused():
    verdict = approve(governor(), net_bps=10.0)
    assert not verdict.approved
    assert any("net edge" in reason for reason in verdict.reasons)


def test_impact_over_cap_is_refused():
    verdict = approve(governor(), slippage_bps=250.0)
    assert not verdict.approved
    assert any("impact" in reason for reason in verdict.reasons)


def test_frequency_cap_is_refused():
    gov = governor()
    for i in range(6):
        gov.note_fill(1.0, 1000.0, now=NOW - 60 + i)
    verdict = approve(gov, now=NOW)
    assert not verdict.approved
    assert any("trades in the last hour" in reason for reason in verdict.reasons)


def test_cooldown_after_a_loss():
    gov = governor()
    gov.note_fill(-5.0, 995.0, now=NOW - 60)
    verdict = approve(gov, now=NOW)
    assert not verdict.approved
    assert any("cooldown" in reason for reason in verdict.reasons)


def test_daily_loss_cap_blocks_new_entries():
    gov = governor()
    gov.note_fill(-40.0, 960.0, now=NOW - 3000)
    verdict = approve(gov, now=NOW)
    assert not verdict.approved
    assert any("daily loss" in reason for reason in verdict.reasons)


def test_drawdown_blocks_new_entries():
    gov = governor()
    gov.mark_equity(1000.0)
    verdict = approve(gov, equity_usd=930.0, now=NOW)
    assert not verdict.approved
    assert any("drawdown" in reason for reason in verdict.reasons)


def test_kill_switch_blocks_everything():
    verdict = approve(governor(), limits=Limits(killed=True))
    assert not verdict.approved
    assert any("kill switch" in reason for reason in verdict.reasons)


def test_stale_quote_is_caught_before_sizing():
    verdict = governor().precheck(now=NOW, quote_ts=NOW - 30, limits=Limits(max_quote_age_s=20))
    assert not verdict.approved
    assert any("old" in reason for reason in verdict.reasons)


def test_circuit_breaker_after_repeated_errors():
    gov = governor()
    for _ in range(3):
        gov.note_error()
    verdict = approve(gov)
    assert not verdict.approved
    assert any("circuit breaker" in reason for reason in verdict.reasons)
    gov.note_success()
    assert approve(gov).approved


def test_day_roll_resets_realized_loss():
    gov = governor()
    gov.state.realized_today_usd = -30.0
    gov.state.trade_times = [NOW]
    gov.roll_day(equity_usd=970.0, now=NOW + 86_400)
    assert gov.state.realized_today_usd == 0.0
    assert gov.state.trades_today == 0
