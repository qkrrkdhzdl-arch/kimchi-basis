"""Paper broker.

The agent has one execution path and it is honest about it: fills are simulated
against the price HSKSwap actually quoted at the size, with gas charged in USD.
The live executor in `executors.py` builds the same call but refuses to sign
without an explicit key, so nothing here can quietly become a real trade.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from .store import Store


@dataclass
class Position:
    symbol: str
    qty: float = 0.0
    avg_cost_usd: float = 0.0
    opened_ts: float = 0.0

    @property
    def cost_basis_usd(self) -> float:
        return self.qty * self.avg_cost_usd


class PaperBroker:
    def __init__(self, store: Store, starting_cash_usd: float = 1000.0):
        self.store = store
        self.starting_cash_usd = starting_cash_usd
        self.cash_usd = starting_cash_usd
        self.fees_usd = 0.0
        self.gas_usd = 0.0
        self.positions: dict[str, Position] = {}
        self.replay()

    # --------------------------------------------------------------------- state
    def replay(self) -> None:
        """Rebuild cash and positions from the fills table, so restarts agree."""
        self.cash_usd = self.starting_cash_usd
        self.fees_usd = 0.0
        self.gas_usd = 0.0
        self.positions = {}
        for fill in self.store.fills_since(0.0):
            self._apply(fill["symbol"], fill["side"], fill["qty"], fill["price_usd"],
                        fill["gas_usd"], fill["fee_usd"], fill["ts"])

    def _apply(self, symbol: str, side: str, qty: float, price: float, gas_usd: float,
               fee_usd: float, ts: float) -> float:
        position = self.positions.setdefault(symbol, Position(symbol=symbol))
        self.fees_usd += fee_usd
        self.gas_usd += gas_usd
        if side == "BUY":
            cost = qty * price + gas_usd + fee_usd
            self.cash_usd -= cost
            new_qty = position.qty + qty
            position.avg_cost_usd = ((position.qty * position.avg_cost_usd) + (qty * price)) / new_qty if new_qty else 0.0
            position.qty = new_qty
            position.opened_ts = ts
            return 0.0
        proceeds = qty * price - gas_usd - fee_usd
        self.cash_usd += proceeds
        realized = proceeds - qty * position.avg_cost_usd
        position.qty = max(0.0, position.qty - qty)
        if position.qty <= 1e-12:
            position.qty = 0.0
            position.avg_cost_usd = 0.0
        return realized

    # --------------------------------------------------------------------- trades
    def buy(self, symbol: str, usd: float, price: float, gas_usd: float = 0.0,
            fee_usd: float = 0.0, ts: float | None = None) -> dict:
        if price <= 0 or usd <= 0:
            raise ValueError("buy needs positive price and size")
        spend = min(usd, max(0.0, self.cash_usd - gas_usd - fee_usd))
        if spend <= 0:
            raise ValueError("no cash")
        qty = spend / price
        stamp = ts if ts is not None else time.time()
        row = {"ts": stamp, "symbol": symbol, "side": "BUY", "qty": qty, "price_usd": price,
               "usd": spend, "gas_usd": gas_usd, "fee_usd": fee_usd, "realized_usd": 0.0,
               "mode": "paper"}
        self.store.insert_fill(row)
        self._apply(symbol, "BUY", qty, price, gas_usd, fee_usd, stamp)
        return row

    def sell(self, symbol: str, qty: float, price: float, gas_usd: float = 0.0,
             fee_usd: float = 0.0, ts: float | None = None) -> dict:
        position = self.positions.get(symbol)
        if not position or position.qty <= 0 or price <= 0:
            raise ValueError("nothing to sell")
        qty = min(qty, position.qty)
        stamp = ts if ts is not None else time.time()
        expected = qty * price - gas_usd - fee_usd
        realized = expected - qty * position.avg_cost_usd
        row = {"ts": stamp, "symbol": symbol, "side": "SELL", "qty": qty, "price_usd": price,
               "usd": qty * price, "gas_usd": gas_usd, "fee_usd": fee_usd,
               "realized_usd": realized, "mode": "paper"}
        self.store.insert_fill(row)
        self._apply(symbol, "SELL", qty, price, gas_usd, fee_usd, stamp)
        return row

    # ------------------------------------------------------------------ valuation
    def position_usd(self, marks: dict[str, float]) -> float:
        return sum(p.qty * marks.get(p.symbol, p.avg_cost_usd) for p in self.positions.values())

    def equity_usd(self, marks: dict[str, float]) -> float:
        return self.cash_usd + self.position_usd(marks)

    def unrealized(self, marks: dict[str, float]) -> dict[str, float]:
        return {p.symbol: (marks.get(p.symbol, p.avg_cost_usd) - p.avg_cost_usd) * p.qty
                for p in self.positions.values()}

    def snapshot(self, marks: dict[str, float]) -> dict:
        positions = []
        for p in self.positions.values():
            mark = marks.get(p.symbol, p.avg_cost_usd)
            positions.append({
                "symbol": p.symbol,
                "qty": p.qty,
                "avg_cost_usd": p.avg_cost_usd,
                "mark_usd": mark,
                "position_usd": p.qty * mark,
                "unrealized_usd": (mark - p.avg_cost_usd) * p.qty,
                "unrealized_bps": (mark / p.avg_cost_usd - 1) * 10_000 if p.avg_cost_usd else 0.0,
                "opened_ts": p.opened_ts,
            })
        return {
            "cash_usd": self.cash_usd,
            "starting_cash_usd": self.starting_cash_usd,
            "position_usd": self.position_usd(marks),
            "equity_usd": self.equity_usd(marks),
            "fees_usd": self.fees_usd,
            "gas_usd": self.gas_usd,
            "positions": positions,
        }
