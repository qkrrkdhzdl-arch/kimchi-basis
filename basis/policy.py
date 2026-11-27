"""The decision layer.

Exit rules are checked before entry, every time, because a position that cannot
be closed is not a position, it is a commitment. The policy returns a plan; the
risk governor is the only thing that can turn a plan into a fill.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from .broker import Position
from .config import Limits
from .cost import CostBreakdown, position_size
from .market import AssetBook
from .signal import SignalEngine


@dataclass
class Decision:
    symbol: str
    ts: float
    action: str  # BUY | CLOSE | HOLD
    size_usd: float
    confidence: float
    net_bps: float
    price_usd: float
    reasons: list[str] = field(default_factory=list)
    narration: str = ""
    gap_left_bps: float = 0.0

    def to_dict(self) -> dict:
        return dict(self.__dict__)


@dataclass
class ExitRules:
    take_profit_gap_bps: float = 0.0   # close when the remaining gap is gone
    stop_loss_bps: float = 250.0       # close if the position is 2.5% under water
    max_hold_s: float = 6 * 3600.0


class WeightedPolicy:
    def __init__(self, signals: SignalEngine, exit_rules: ExitRules | None = None):
        self.signals = signals
        self.exit_rules = exit_rules or ExitRules()

    def decide(
        self,
        *,
        book: AssetBook,
        costs: CostBreakdown,
        features: dict[str, float],
        limits: Limits,
        position: Position | None,
        equity_usd: float,
        now: float | None = None,
    ) -> Decision:
        ts = now if now is not None else time.time()
        notes: list[str] = []
        gap_now_bps = (book.fair_usd / book.dex_bid_usd - 1) * 10_000 if book.dex_bid_usd else 0.0

        if position and position.qty > 0:
            holding_bps = (book.dex_bid_usd / position.avg_cost_usd - 1) * 10_000 if position.avg_cost_usd else 0.0
            age = ts - position.opened_ts if position.opened_ts else 0.0
            if gap_now_bps <= self.exit_rules.take_profit_gap_bps:
                notes.append(f"target reached: remaining gap {gap_now_bps:.1f}bps")
                return Decision(book.symbol, ts, "CLOSE", position.qty * book.dex_bid_usd,
                                1.0, gap_now_bps, book.dex_bid_usd, notes, gap_left_bps=gap_now_bps)
            if holding_bps <= -self.exit_rules.stop_loss_bps:
                notes.append(f"stop loss: position {holding_bps:.1f}bps")
                return Decision(book.symbol, ts, "CLOSE", position.qty * book.dex_bid_usd,
                                1.0, gap_now_bps, book.dex_bid_usd, notes, gap_left_bps=gap_now_bps)
            if age >= self.exit_rules.max_hold_s:
                notes.append(f"max hold {age / 3600:.1f}h reached")
                return Decision(book.symbol, ts, "CLOSE", position.qty * book.dex_bid_usd,
                                1.0, gap_now_bps, book.dex_bid_usd, notes, gap_left_bps=gap_now_bps)
            notes.append(f"holding {position.qty:.6f} at {position.avg_cost_usd:.2f}, "
                         f"{gap_now_bps:.1f}bps of gap left, {holding_bps:+.1f}bps on the position")
            return Decision(book.symbol, ts, "HOLD", 0.0, 0.0, gap_now_bps, book.dex_bid_usd,
                            notes, gap_left_bps=gap_now_bps)

        if costs.net_bps < limits.min_net_edge_bps:
            notes.append(
                f"no trade: gross {book.gross_basis_bps:.1f}bps, "
                f"cost {costs.total_bps:.1f}bps (impact in {book.entry_impact_bps:.1f}, "
                f"impact out {book.exit_impact_bps:.1f}, gas {costs.gas_bps:.1f}), "
                f"net {costs.net_bps:.1f}bps under the {limits.min_net_edge_bps:.1f}bps floor"
            )
            return Decision(book.symbol, ts, "HOLD", 0.0, 0.0, costs.net_bps, book.dex_ask_usd,
                            notes, gap_left_bps=gap_now_bps)

        confidence, conf_notes = self.signals.confidence(
            net_bps=costs.net_bps, min_net_bps=limits.min_net_edge_bps, features=features,
            depth_usd=book.depth_usd, size_usd=limits.max_trade_usd,
            quote_age_s=max(0.0, ts - book.ts), max_age_s=limits.max_quote_age_s,
        )
        notes.extend(conf_notes)
        size = position_size(
            equity_usd=equity_usd,
            risk_appetite=limits.risk_appetite,
            net_bps=costs.net_bps,
            min_net_edge_bps=limits.min_net_edge_bps,
            max_trade_usd=limits.max_trade_usd,
            max_position_usd=limits.max_position_usd,
            current_position_usd=0.0,
            depth_usd=book.depth_usd,
            max_pool_share_pct=limits.max_pool_share_pct,
        )
        size = round(size * (0.6 + 0.4 * confidence), 2)
        if size < 5.0:
            notes.append(f"size {size:.2f} USD below the 5 USD dust floor")
            return Decision(book.symbol, ts, "HOLD", 0.0, confidence, costs.net_bps,
                            book.dex_ask_usd, notes, gap_left_bps=gap_now_bps)
        notes.append(
            f"buy {size:.2f} USD of {book.symbol}: net {costs.net_bps:.1f}bps over a "
            f"{limits.min_net_edge_bps:.0f}bps floor, gap held "
            f"{features.get('persistence', 0) * 100:.0f}% of the last "
            f"{int(min(features.get('samples', 0), self.signals.persistence_window))} samples"
        )
        return Decision(book.symbol, ts, "BUY", size, confidence, costs.net_bps, book.dex_ask_usd,
                        notes, gap_left_bps=gap_now_bps)


def narrate(decision: Decision, book: AssetBook, costs: CostBreakdown, usdt_krw: float) -> str:
    """Deterministic desk note. No advice, no adjectives, only what was measured."""
    head = (f"{book.symbol}: Upbit {book.krw_price:,.0f} KRW is {book.fair_usd:,.2f} USD at the "
            f"book's own USDT rate of {usdt_krw:,.1f}. HSKSwap fills {costs.size_usd:,.0f} USD at "
            f"{costs.entry_exec_usd:,.2f}, and the exit is quoted at {costs.exit_exec_usd:,.2f}.")
    cost = (f"Gross {book.gross_basis_bps:.1f}bps, exit impact {costs.exit_impact_bps:.1f}bps, "
            f"gas {costs.gas_bps:.2f}bps, margin {costs.safety_bps:.0f}bps, net {costs.net_bps:.1f}bps.")
    if decision.action == "BUY":
        tail = f"Action: buy {decision.size_usd:,.2f} USD at {decision.confidence * 100:.0f}% confidence."
    elif decision.action == "CLOSE":
        tail = f"Action: close {decision.size_usd:,.2f} USD. {decision.reasons[0] if decision.reasons else ''}"
    else:
        tail = "Action: hold, and the reason is written above with the number that decided it."
    return " ".join([head, cost, tail])
