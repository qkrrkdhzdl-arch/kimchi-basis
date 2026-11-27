"""Risk governor.

Nothing reaches the broker without going through here, and every refusal is
recorded with the limit that refused it. The limits live in the store, so a
restart cannot hand the agent a fresh daily loss budget.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from .config import Limits


@dataclass
class RiskState:
    equity_peak_usd: float = 0.0
    day: str = ""
    day_start_equity_usd: float = 0.0
    realized_today_usd: float = 0.0
    trades_today: int = 0
    trade_times: list[float] = field(default_factory=list)
    last_loss_ts: float = 0.0
    consecutive_errors: int = 0
    halted_reason: str = ""


@dataclass
class Verdict:
    approved: bool
    reasons: list[str]

    def to_dict(self) -> dict:
        return {"approved": self.approved, "reasons": self.reasons}


def _day(ts: float | None = None) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(ts if ts is not None else time.time()))


class RiskGovernor:
    def __init__(self, state: RiskState | None = None, max_consecutive_errors: int = 3):
        self.state = state or RiskState()
        self.max_consecutive_errors = max_consecutive_errors
        self.state.day = _day()

    # ------------------------------------------------------------------ bookkeeping
    def roll_day(self, equity_usd: float, now: float | None = None) -> None:
        today = _day(now)
        if today != self.state.day:
            self.state.day = today
            self.state.day_start_equity_usd = equity_usd
            self.state.realized_today_usd = 0.0
            self.state.trades_today = 0
            self.state.trade_times = []

    def mark_equity(self, equity_usd: float) -> None:
        self.state.equity_peak_usd = max(self.state.equity_peak_usd, equity_usd)
        if self.state.day_start_equity_usd == 0.0:
            self.state.day_start_equity_usd = equity_usd

    def note_fill(self, realized_usd: float, equity_usd: float, now: float | None = None) -> None:
        ts = now if now is not None else time.time()
        self.state.trades_today += 1
        self.state.trade_times.append(ts)
        self.state.realized_today_usd += realized_usd
        if realized_usd < 0:
            self.state.last_loss_ts = ts
        self.mark_equity(equity_usd)

    def note_error(self) -> None:
        self.state.consecutive_errors += 1
        if self.state.consecutive_errors >= self.max_consecutive_errors:
            self.state.halted_reason = "feed circuit breaker: repeated data or chain errors"

    def note_success(self) -> None:
        self.state.consecutive_errors = 0
        if self.state.halted_reason.startswith("feed circuit breaker"):
            self.state.halted_reason = ""

    def reset_halt(self) -> None:
        self.state.halted_reason = ""
        self.state.consecutive_errors = 0

    # ----------------------------------------------------------------------- gates
    def precheck(self, *, now: float, quote_ts: float, limits: Limits) -> Verdict:
        reasons: list[str] = []
        if limits.killed:
            reasons.append("kill switch is on")
        if self.state.halted_reason:
            reasons.append(self.state.halted_reason)
        age = now - quote_ts
        if age > limits.max_quote_age_s:
            reasons.append(f"quote is {age:.1f}s old, limit {limits.max_quote_age_s:.0f}s")
        return Verdict(not reasons, reasons)

    def approve(
        self,
        *,
        size_usd: float,
        price_usd: float,
        limits: Limits,
        equity_usd: float,
        position_usd: float,
        net_bps: float,
        slippage_bps: float,
        now: float | None = None,
        side: str = "BUY",
    ) -> Verdict:
        ts = now if now is not None else time.time()
        self.roll_day(equity_usd, ts)
        reasons: list[str] = []

        if limits.killed:
            reasons.append("kill switch is on")
        if self.state.halted_reason:
            reasons.append(self.state.halted_reason)
        if size_usd <= 0:
            reasons.append("size is zero")
        if side == "BUY":
            if size_usd > limits.max_trade_usd + 1e-9:
                reasons.append(f"size {size_usd:.2f} over per-trade limit {limits.max_trade_usd:.2f}")
            if position_usd + size_usd > limits.max_position_usd + 1e-9:
                reasons.append(f"position would reach {position_usd + size_usd:.2f}, cap {limits.max_position_usd:.2f}")
            if net_bps < limits.min_net_edge_bps:
                reasons.append(f"net edge {net_bps:.1f}bps below required {limits.min_net_edge_bps:.1f}bps")
            if slippage_bps > limits.max_slippage_bps:
                reasons.append(f"impact {slippage_bps:.1f}bps over cap {limits.max_slippage_bps:.1f}bps")
            hourly = [t for t in self.state.trade_times if ts - t < 3600]
            if len(hourly) >= limits.max_trades_per_hour:
                reasons.append(f"{len(hourly)} trades in the last hour, limit {limits.max_trades_per_hour}")
            if self.state.last_loss_ts and ts - self.state.last_loss_ts < limits.cooldown_after_loss_s:
                remaining = limits.cooldown_after_loss_s - (ts - self.state.last_loss_ts)
                reasons.append(f"cooldown after loss, {remaining:.0f}s left")

        loss_today = -min(0.0, self.state.realized_today_usd)
        if loss_today >= limits.max_daily_loss_usd:
            reasons.append(f"daily loss {loss_today:.2f} reached limit {limits.max_daily_loss_usd:.2f}")
        if self.state.equity_peak_usd > 0:
            drawdown = (self.state.equity_peak_usd - equity_usd) / self.state.equity_peak_usd * 100
            if drawdown >= limits.max_drawdown_pct:
                reasons.append(f"drawdown {drawdown:.1f}% reached limit {limits.max_drawdown_pct:.1f}%")
        return Verdict(not reasons, reasons)

    def snapshot(self, equity_usd: float) -> dict:
        loss_today = -min(0.0, self.state.realized_today_usd)
        drawdown = 0.0
        if self.state.equity_peak_usd > 0:
            drawdown = (self.state.equity_peak_usd - equity_usd) / self.state.equity_peak_usd * 100
        return {
            "equity_usd": equity_usd,
            "equity_peak_usd": self.state.equity_peak_usd,
            "realized_today_usd": self.state.realized_today_usd,
            "loss_today_usd": loss_today,
            "drawdown_pct": drawdown,
            "trades_today": self.state.trades_today,
            "trades_last_hour": len([t for t in self.state.trade_times if time.time() - t < 3600]),
            "halted_reason": self.state.halted_reason,
            "consecutive_errors": self.state.consecutive_errors,
        }
