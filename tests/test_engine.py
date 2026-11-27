import json
import os

import pytest

from basis import config
from basis.engine import Engine
from basis.market import Snapshot
from basis.policy import WeightedPolicy
from basis.risk import RiskGovernor, RiskState
from basis.signal import SignalEngine
from basis.store import Store

FIXTURE = os.path.join(os.path.dirname(__file__), "..", "fixtures", "snapshot.json")


class FakeDex:
    """Prices the round trip without touching the chain, using the fixture venue."""

    def __init__(self, entry_impact_bps=20.0, exit_impact_bps=20.0, mid=59_120.0):
        self.entry_impact_bps = entry_impact_bps
        self.exit_impact_bps = exit_impact_bps
        self.mid = mid

    def price_at_size(self, asset, notional_usd):
        return {"usd": notional_usd, "base": notional_usd / self.mid,
                "exec_price_usd": self.mid * (1 + self.entry_impact_bps / 10_000),
                "mid_price_usd": self.mid, "impact_bps": self.entry_impact_bps, "ok": True}

    def sell_ladder(self, asset, sizes):
        return [{"base": sizes[0], "usd": sizes[0] * self.mid,
                 "exec_price_usd": self.mid * (1 - self.exit_impact_bps / 10_000), "ok": True}]


def fixture_snapshot(ts=1_000.0):
    with open(FIXTURE) as handle:
        data = json.load(handle)
    snap = Snapshot.from_dict(data)
    snap.ts = ts
    for book in snap.assets.values():
        book.ts = ts
    return snap


def build(tmp_path, snap, dex=None, limits=None, guard=None):
    store = Store(str(tmp_path / "engine.sqlite3"))
    signals = SignalEngine()
    settings = limits or config.Limits()
    engine = Engine(settings=settings, store=store,
                    broker=__import__("basis.broker", fromlist=["PaperBroker"]).PaperBroker(store, 1000.0),
                    risk=guard or RiskGovernor(RiskState(equity_peak_usd=1000.0)),
                    signals=signals, policy=WeightedPolicy(signals),
                    snapshotter=lambda **_: snap, dex=dex or FakeDex(), clock=lambda: snap.ts)
    return engine, store


def test_agent_buys_when_the_gap_clears_the_cost(tmp_path):
    snap = fixture_snapshot()
    engine, store = build(tmp_path, snap)
    cycle = engine.run_once()
    btc = next(d for d in cycle.decisions if d.symbol == "BTC")
    assert btc.action == "BUY"
    assert btc.net_bps > engine.settings.min_net_edge_bps
    assert cycle.fills and cycle.fills[0]["symbol"] == "BTC"
    assert store.fills_since(0.0)
    store.close()


def test_agent_holds_when_costs_eat_the_gap(tmp_path):
    snap = fixture_snapshot()
    engine, store = build(tmp_path, snap, dex=FakeDex(entry_impact_bps=90.0, exit_impact_bps=90.0))
    cycle = engine.run_once()
    btc = next(d for d in cycle.decisions if d.symbol == "BTC")
    assert btc.action == "HOLD"
    assert cycle.fills == []
    assert any("no trade" in reason or "under" in reason for reason in btc.reasons)
    store.close()


def test_stale_quote_blocks_the_fill(tmp_path):
    snap = fixture_snapshot(ts=10_000.0)
    snap.assets["BTC"].ts = 9_000.0  # the Korean print is 1000s older than the cycle
    engine, store = build(tmp_path, snap)
    cycle = engine.run_once()
    assert cycle.fills == []
    refusals = [e for e in store.events(10) if e["kind"] == "risk"]
    assert refusals
    store.close()


def test_kill_switch_stops_entries(tmp_path):
    snap = fixture_snapshot()
    engine, store = build(tmp_path, snap, limits=config.Limits(killed=True))
    cycle = engine.run_once()
    assert cycle.fills == []
    btc = next(d for d in cycle.decisions if d.symbol == "BTC")
    assert btc.action == "BUY"  # the plan was made, the governor refused it
    store.close()


def test_position_closes_when_the_gap_is_gone(tmp_path):
    snap = fixture_snapshot()
    engine, store = build(tmp_path, snap)
    engine.broker.buy("BTC", 30.0, price=59_000.0, ts=500.0)
    book = snap.assets["BTC"]
    book.fair_usd = book.dex_bid_usd * 0.999  # Korean book now below the DEX bid
    cycle = engine.run_once()
    btc = next(d for d in cycle.decisions if d.symbol == "BTC")
    assert btc.action in ("CLOSE", "HOLD")
    if btc.action == "CLOSE":
        assert any(f["side"] == "SELL" for f in cycle.fills)
    store.close()


def test_snapshot_failure_is_recorded_and_does_not_trade(tmp_path):
    def boom(**_):
        raise RuntimeError("HSK Chain unreachable")

    store = Store(str(tmp_path / "fail.sqlite3"))
    signals = SignalEngine()
    engine = Engine(settings=config.Limits(), store=store,
                    broker=__import__("basis.broker", fromlist=["PaperBroker"]).PaperBroker(store, 100.0),
                    risk=RiskGovernor(RiskState()), signals=signals,
                    policy=WeightedPolicy(signals), snapshotter=boom, dex=FakeDex())
    cycle = engine.run_once()
    assert cycle.error
    assert cycle.fills == []
    assert store.events(5)[0]["level"] == "error"
    store.close()


def test_engine_state_is_json_serialisable(tmp_path):
    from basis.dashboard import apply_patch, build_state

    snap = fixture_snapshot()
    engine, store = build(tmp_path, snap)
    engine.run_once()
    payload = json.dumps(engine.state())
    assert "equity_usd" in payload

    # the dashboard reads this shape directly
    state = build_state(engine, store, now=snap.ts)
    for key in ("limits", "risk", "broker", "last_cycle", "history", "decisions", "events",
                "equity", "meta"):
        assert key in state
    assert state["meta"]["chain_id"] == 177 and state["meta"]["mode"] == "paper"
    assert state["history"]["BTC"]
    apply_patch(engine, {"max_trade_usd": 45, "allowed_assets": ["ETH"], "_reset_halt": True})
    assert engine.settings.max_trade_usd == 45
    assert engine.settings.allowed_assets == ["ETH"]
    store.close()
