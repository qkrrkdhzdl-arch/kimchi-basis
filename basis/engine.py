"""The loop: observe, cost, decide, gate, fill, record.

One cycle touches both venues once, writes what it saw, and either trades or
writes down why it did not. A failure in a feed never produces a trade; it
produces an event and, after three in a row, a halt.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable

from . import config
from .broker import PaperBroker
from .config import Limits
from .cost import CostBreakdown, round_trip
from .llm import Narrator
from .market import AssetBook, Snapshot, take_snapshot
from .policy import Decision, WeightedPolicy, narrate
from .risk import RiskGovernor
from .signal import SignalEngine
from .store import Store
from .venues.hskswap import Hskswap


@dataclass
class Cycle:
    ts: float
    snapshot: Snapshot | None
    decisions: list[Decision] = field(default_factory=list)
    fills: list[dict] = field(default_factory=list)
    equity_usd: float = 0.0
    error: str = ""

    def to_dict(self) -> dict:
        return {
            "ts": self.ts,
            "snapshot": self.snapshot.to_dict() if self.snapshot else None,
            "decisions": [d.to_dict() for d in self.decisions],
            "fills": self.fills,
            "equity_usd": self.equity_usd,
            "error": self.error,
        }


class Engine:
    def __init__(
        self,
        *,
        settings: Limits,
        store: Store,
        broker: PaperBroker,
        risk: RiskGovernor,
        signals: SignalEngine,
        policy: WeightedPolicy,
        narrator: Narrator | None = None,
        snapshotter: Callable[..., Snapshot] | None = None,
        dex: Hskswap | None = None,
        clock: Callable[[], float] = time.time,
    ):
        self.settings = settings
        self.store = store
        self.broker = broker
        self.risk = risk
        self.signals = signals
        self.policy = policy
        self.narrator = narrator or Narrator()
        self.snapshotter = snapshotter or take_snapshot
        self.dex = dex or Hskswap()
        self.clock = clock
        self.last_cycle: Cycle | None = None

    # ------------------------------------------------------------------ settings
    def update_settings(self, patch: dict) -> Limits:
        merged = self.settings.to_dict()
        merged.update({k: v for k, v in patch.items() if k in self.settings.__dataclass_fields__})
        self.settings = Limits.from_dict(merged)
        self.store.set_state("limits", self.settings.to_dict())
        return self.settings

    def load_settings(self) -> Limits:
        stored = self.store.get_state("limits")
        if stored:
            self.settings = Limits.from_dict(stored)
        return self.settings

    # ---------------------------------------------------------------------- cycle
    def costs_at(self, snapshot: Snapshot, asset: config.Asset, book: AssetBook,
                 notional_usd: float) -> CostBreakdown:
        """Price the whole round trip at the size we are about to trade.

        The snapshot prices a fixed probe size. A decision to buy 15 USD should
        not be costed with the impact of a 60 USD order, or the agent talks
        itself out of every trade it can actually afford.
        """
        notional = max(5.0, notional_usd)
        entry = self.dex.price_at_size(asset, notional)
        mid = entry.get("mid_price_usd") or book.dex_mid_usd
        base = notional / mid if mid else 0.0
        sell_rows = self.dex.sell_ladder(asset, [base]) if base else []
        sell = sell_rows[0] if sell_rows and sell_rows[0]["ok"] else {"exec_price_usd": mid}
        exit_ratio = (sell["exec_price_usd"] / mid) if mid else 1.0
        exec_entry = entry["exec_price_usd"] or book.dex_ask_usd
        return round_trip(
            entry_exec_usd=exec_entry,
            exit_value_usd=book.fair_usd * exit_ratio,
            size_usd=notional,
            entry_impact_bps=entry.get("impact_bps", book.entry_impact_bps),
            exit_impact_bps=(mid / sell["exec_price_usd"] - 1) * 10_000 if sell.get("exec_price_usd") else 0.0,
            gas_usd=snapshot.gas_usd,
            safety_margin_bps=self.settings.safety_margin_bps,
        )

    def run_once(self) -> Cycle:
        now = self.clock()
        try:
            snapshot = self.snapshotter(probe_usd=max(5.0, self.settings.max_trade_usd),
                                        symbols=list(self.settings.allowed_assets))
        except Exception as exc:
            self.risk.note_error()
            self.store.event("feed", f"snapshot failed: {exc}", level="error", ts=now)
            cycle = Cycle(ts=now, snapshot=None, error=str(exc))
            self.last_cycle = cycle
            return cycle

        self.risk.note_success()
        # Equity is marked at the DEX mid; exits are stress-tested against the bid,
        # so the position is not marked down by a spread it has not paid yet.
        marks = {sym: (book.dex_mid_usd or book.dex_bid_usd) for sym, book in snapshot.assets.items()}
        equity = self.broker.equity_usd(marks)
        self.risk.mark_equity(equity)
        self.risk.roll_day(equity, now)

        cycle = Cycle(ts=now, snapshot=snapshot, equity_usd=equity)
        for symbol, book in snapshot.assets.items():
            self.signals.observe(symbol, book.gross_basis_bps, snapshot.ts, book.dex_mid_usd)
            features = self.signals.features(symbol, self.settings.min_net_edge_bps)
            position = self.broker.positions.get(symbol)
            position_usd = (position.qty * book.dex_bid_usd) if position else 0.0

            headroom = max(0.0, self.settings.max_position_usd - position_usd)
            size_probe = min(self.settings.max_trade_usd, headroom) if not position else 0.0
            costs = self.costs_at(snapshot, config.ASSETS[symbol], book,
                                  max(5.0, size_probe or min(self.settings.max_trade_usd,
                                                             self.settings.max_position_usd)), )

            decision = self.policy.decide(book=book, costs=costs, features=features,
                                          limits=self.settings, position=position,
                                          equity_usd=equity, now=snapshot.ts)
            if decision.action == "BUY" and decision.size_usd > 0:
                costs = self.costs_at(snapshot, config.ASSETS[symbol], book, decision.size_usd)
                decision = self.policy.decide(book=book, costs=costs, features=features,
                                              limits=self.settings, position=position,
                                              equity_usd=equity, now=snapshot.ts)
            decision.narration = self.narrator.explain({
                "symbol": symbol,
                "krw_price": book.krw_price,
                "usdt_krw": snapshot.usdt_krw,
                "fair_usd": round(book.fair_usd, 2),
                "dex_ask_usd": round(book.dex_ask_usd, 2),
                "dex_bid_usd": round(book.dex_bid_usd, 2),
                "gross_bps": round(book.gross_basis_bps, 2),
                "net_bps": round(costs.net_bps, 2),
                "cost_bps": round(costs.total_bps, 2),
                "size_usd": round(decision.size_usd, 2),
                "action": decision.action,
                "reasons": decision.reasons,
                "confidence": round(decision.confidence, 3),
            }) or narrate(decision, book, costs, snapshot.usdt_krw)

            pre = self.risk.precheck(now=snapshot.ts, quote_ts=book.ts, limits=self.settings)
            verdict = pre
            if decision.action == "BUY" and pre.approved:
                verdict = self.risk.approve(
                    size_usd=decision.size_usd, price_usd=book.dex_ask_usd, limits=self.settings,
                    equity_usd=equity, position_usd=position_usd, net_bps=costs.net_bps,
                    slippage_bps=book.entry_impact_bps, now=snapshot.ts, side="BUY")
            approved = verdict.approved and decision.action in ("BUY", "CLOSE")

            self.store.insert_decision({
                "ts": decision.ts, "symbol": symbol, "action": decision.action,
                "size_usd": decision.size_usd, "confidence": decision.confidence,
                "net_bps": decision.net_bps, "price_usd": decision.price_usd,
                "approved": int(approved and decision.action != "HOLD"),
                "reasons": decision.reasons + ([] if verdict.approved else verdict.reasons),
            })
            self.store.insert_observation({
                "ts": snapshot.ts, "symbol": symbol, "block": snapshot.block,
                "gross_bps": book.gross_basis_bps, "net_bps": costs.net_bps,
                "krw_price": book.krw_price, "fair_usd": book.fair_usd,
                "dex_mid_usd": book.dex_mid_usd, "dex_ask_usd": book.dex_ask_usd,
                "usdt_krw": snapshot.usdt_krw, "fx_usd_krw": snapshot.fx_usd_krw,
                "depth_usd": book.depth_usd,
            })

            if decision.action == "BUY" and approved:
                fill = self.broker.buy(symbol, decision.size_usd, costs.entry_exec_usd,
                                       gas_usd=snapshot.gas_usd, ts=snapshot.ts)
                self.risk.note_fill(fill["realized_usd"], self.broker.equity_usd(marks), snapshot.ts)
                cycle.fills.append(fill)
                self.store.event("fill", f"paper buy {fill['qty']:.6f} {symbol} at "
                                         f"{costs.entry_exec_usd:,.2f} for {fill['usd']:.2f} USD",
                                 level="trade", ts=snapshot.ts)
            elif decision.action == "CLOSE" and approved and position and position.qty > 0:
                rows = self.dex.sell_ladder(config.ASSETS[symbol], [position.qty])
                exit_price = rows[0]["exec_price_usd"] if rows and rows[0]["ok"] else book.dex_bid_usd
                fill = self.broker.sell(symbol, position.qty, exit_price,
                                        gas_usd=snapshot.gas_usd, ts=snapshot.ts)
                self.risk.note_fill(fill["realized_usd"], self.broker.equity_usd(marks), snapshot.ts)
                cycle.fills.append(fill)
                self.store.event("fill", f"paper close {fill['qty']:.6f} {symbol} at "
                                         f"{exit_price:,.2f}, realised {fill['realized_usd']:+.2f} USD",
                                 level="trade", ts=snapshot.ts)

            if decision.action != "HOLD" and not verdict.approved:
                self.store.event("risk", f"{symbol} {decision.action} refused: " + "; ".join(verdict.reasons),
                                 level="warn", ts=snapshot.ts)
            cycle.decisions.append(decision)

            if self.narrator.enabled:
                self.store.set_state(f"narration:{symbol}", {"ts": snapshot.ts, "text": decision.narration})

        equity = self.broker.equity_usd(marks)
        cycle.equity_usd = equity
        self.store.insert_equity(snapshot.ts, equity, self.broker.cash_usd,
                                 self.broker.position_usd(marks))
        self.last_cycle = cycle
        return cycle

    # ------------------------------------------------------------------- reporting
    def state(self) -> dict:
        marks = {}
        if self.last_cycle and self.last_cycle.snapshot:
            marks = {s: (b.dex_mid_usd or b.dex_bid_usd) for s, b in self.last_cycle.snapshot.assets.items()}
        equity = self.broker.equity_usd(marks) if marks else self.broker.cash_usd + self.broker.position_usd({})
        return {
            "limits": self.settings.to_dict(),
            "risk": self.risk.snapshot(equity),
            "broker": self.broker.snapshot(marks),
            "last_cycle": self.last_cycle.to_dict() if self.last_cycle else None,
        }
