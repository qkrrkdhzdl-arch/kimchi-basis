"""Command line entry point.

    python -m basis verify
    python -m basis snapshot
    python -m basis paper --minutes 10
    python -m basis serve --port 8787
    python -m basis report
"""

from __future__ import annotations

import argparse
import json
import time

from . import config
from .broker import PaperBroker
from .config import Limits
from .engine import Engine
from .policy import WeightedPolicy
from .risk import RiskGovernor, RiskState
from .signal import SignalEngine
from .store import Store


def _fmt(value: float, places: int = 2) -> str:
    return f"{value:,.{places}f}"


def cmd_verify(args) -> int:
    from .rpc import Rpc
    from .venues.hskswap import Hskswap

    dex = Hskswap(Rpc(config.HSK_MAINNET["rpc"]))
    chain = dex.assert_chain()
    block = dex.block_number()
    print(f"chain {chain} ok, block {block}")
    for symbol, asset in config.ASSETS.items():
        pool = dex.pool(asset.token_address, config.TOKENS["USDT"][0], asset.pool_fee_bps)
        mid = dex.mid_price(asset.token_address, config.TOKENS["USDT"][0], asset.decimals,
                            config.TOKENS["USDT"][1], asset.pool_fee_bps)
        quote = dex.price_at_size(asset, 50.0)
        print(f"{symbol}: pool {pool} mid {mid:,.2f} USD, 50 USD buy fills at "
              f"{quote['exec_price_usd']:,.2f} (impact {quote['impact_bps']:.1f}bps)")
    print(f"gas {dex.gas_price_gwei():.3f} gwei, HSK {dex.hsk_price_usd():.4f} USD")
    return 0


def cmd_snapshot(args) -> int:
    from .market import take_snapshot

    snap = take_snapshot(probe_usd=args.probe, symbols=[args.asset] if args.asset else None)
    if args.json:
        print(json.dumps(snap.to_dict(), indent=2, ensure_ascii=False))
        return 0
    print(f"block {snap.block}  USDT/KRW {snap.usdt_krw:,.1f}  FX {snap.fx_usd_krw:,.1f} "
          f"({snap.fx_source})  USDT premium {snap.usdt_premium_bps:+.1f}bps  gas {snap.gas_usd:.4f} USD")
    print(f"{'asset':5} {'upbit KRW':>13} {'fair USD':>10} {'dex mid':>10} {'dex ask':>10} "
          f"{'gross bps':>10} {'impact':>8} {'depth USD':>10}")
    for symbol, book in snap.assets.items():
        print(f"{symbol:5} {book.krw_price:>13,.0f} {book.fair_usd:>10,.2f} {book.dex_mid_usd:>10,.2f} "
              f"{book.dex_ask_usd:>10,.2f} {book.gross_basis_bps:>10,.1f} {book.entry_impact_bps:>7,.1f} "
              f"{book.depth_usd:>10,.0f}")
    for error in snap.errors:
        print("note:", error)
    return 0


def _build_engine(args) -> tuple[Engine, Store]:
    store = Store(args.db)
    signals = SignalEngine()
    risk = RiskGovernor(RiskState(equity_peak_usd=args.cash), max_consecutive_errors=3)
    engine = Engine(settings=Limits(), store=store, broker=PaperBroker(store, args.cash),
                    risk=risk, signals=signals, policy=WeightedPolicy(signals))
    engine.load_settings()
    return engine, store


def cmd_paper(args) -> int:
    engine, store = _build_engine(args)
    deadline = time.time() + args.minutes * 60 if args.minutes else None
    interval = args.interval
    print(f"paper trading, chain {config.HSK_MAINNET['chain_id']}, every {interval:g}s, db {args.db}")
    try:
        while True:
            cycle = engine.run_once()
            if cycle.error:
                print(f"{time.strftime('%H:%M:%S')} error: {cycle.error}")
            else:
                parts = []
                for decision in cycle.decisions:
                    parts.append(f"{decision.symbol} {decision.action} {decision.net_bps:+.1f}bps")
                fills = len(cycle.fills)
                print(f"{time.strftime('%H:%M:%S')} equity {_fmt(cycle.equity_usd)} "
                      f"fills {fills} | " + " | ".join(parts))
            if deadline and time.time() >= deadline:
                break
            time.sleep(interval)
    except KeyboardInterrupt:
        print("stopped")
    print_summary(store)
    store.close()
    return 0


def cmd_scan(args) -> int:
    from .market import take_snapshot

    store = Store(args.db)
    deadline = time.time() + args.minutes * 60
    count = 0
    while time.time() < deadline:
        try:
            snap = take_snapshot(probe_usd=args.probe, symbols=[args.asset] if args.asset else None,
                                 with_bithumb=False)
        except Exception as exc:
            store.event("feed", f"scan failed: {exc}", level="error")
            time.sleep(args.interval)
            continue
        for symbol, book in snap.assets.items():
            store.insert_observation({
                "ts": snap.ts, "symbol": symbol, "block": snap.block,
                "gross_bps": book.gross_basis_bps, "net_bps": 0.0, "krw_price": book.krw_price,
                "fair_usd": book.fair_usd, "dex_mid_usd": book.dex_mid_usd,
                "dex_ask_usd": book.dex_ask_usd, "usdt_krw": snap.usdt_krw,
                "fx_usd_krw": snap.fx_usd_krw, "depth_usd": book.depth_usd,
            })
            print(f"{time.strftime('%H:%M:%S')} {symbol} gross {book.gross_basis_bps:+.1f}bps "
                  f"mid {book.dex_mid_usd:,.2f} upbit {book.krw_price:,.0f}")
            count += 1
        time.sleep(args.interval)
    print(f"recorded {count} observations into {args.db}")
    store.close()
    return 0


def cmd_serve(args) -> int:
    from .dashboard import serve

    engine, store = _build_engine(args)
    serve(engine, store, host=args.host, port=args.port,
          interval=None if args.no_loop else args.interval)
    store.close()
    return 0


def cmd_report(args) -> int:
    store = Store(args.db)
    print_summary(store)
    store.close()
    return 0


def print_summary(store: Store) -> None:
    fills = store.fills_since(0.0)
    if not fills:
        print("no fills recorded")
    realized = sum(f["realized_usd"] for f in fills)
    buys = [f for f in fills if f["side"] == "BUY"]
    sells = [f for f in fills if f["side"] == "SELL"]
    print(f"fills {len(fills)} ({len(buys)} buys, {len(sells)} closes), "
          f"realised {realized:+.2f} USD, gas {sum(f['gas_usd'] for f in fills):.4f} USD")
    decisions = store.recent_decisions(1000)
    actions: dict[str, int] = {}
    for decision in decisions:
        actions[decision["action"]] = actions.get(decision["action"], 0) + 1
    print("decisions:", ", ".join(f"{k} {v}" for k, v in sorted(actions.items())) or "none")
    obs = store.observations_since(0.0)
    if obs:
        span = obs[-1]["ts"] - obs[0]["ts"]
        print(f"observations {len(obs)} over {span / 60:.1f} min")


def cmd_plan(args) -> int:
    from .executors import plan_swap
    from .market import take_snapshot

    snap = take_snapshot(probe_usd=args.usd, symbols=[args.asset])
    book = snap.assets[args.asset]
    plan = plan_swap(asset=config.ASSETS[args.asset], notional_usd=args.usd,
                     exec_price_usd=book.dex_ask_usd, slippage_bps=args.slippage,
                     recipient=args.recipient)
    print(json.dumps(plan, indent=2))
    return 0


def cmd_oracle(args) -> int:
    from .market import take_snapshot
    from .oracle import asset_id, cast_command, encode_publish

    snap = take_snapshot(probe_usd=args.usd, symbols=[args.asset])
    book = snap.assets[args.asset]
    entry = book.dex_ask_usd
    exit_ratio = book.dex_bid_usd / book.dex_mid_usd if book.dex_mid_usd else 1.0
    exit_value = book.fair_usd * exit_ratio
    gas_bps = (snap.gas_usd * 2 / args.usd) * 10_000
    net_bps = (exit_value / entry - 1) * 10_000 - gas_bps - args.margin
    data = encode_publish(asset=asset_id(args.asset), gross_bps=book.gross_basis_bps,
                          net_bps=net_bps, krw_price=book.krw_price, fair_usd=book.fair_usd,
                          dex_exec_usd=entry, observed_at=book.ts, block=snap.block)
    print(json.dumps({
        "asset": args.asset,
        "asset_id": "0x" + asset_id(args.asset).hex(),
        "gross_bps": round(book.gross_basis_bps, 2),
        "net_bps": round(net_bps, 2),
        "block": snap.block,
        "calldata": data,
        "cast": cast_command(oracle=args.oracle, data=data),
    }, indent=2))
    return 0


def cmd_chat(args) -> int:
    from . import chat

    store = Store(args.db)
    engine, _ = _build_engine(args)
    reply = chat.parse(args.text, engine.settings, engine.state())
    if reply.patch:
        from .dashboard import apply_patch
        apply_patch(engine, reply.patch)
    print(reply.text)
    store.event("chat", f"{args.text} -> {reply.text[:120]}")
    store.close()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="basis", description="Kimchi basis agent for HSK Chain")
    parser.add_argument("--db", default="basis.sqlite3")
    parser.add_argument("--cash", type=float, default=1000.0)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("verify", help="check chain, pools and quotes")
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser("snapshot", help="one observation from both books")
    p.add_argument("--asset", choices=list(config.ASSETS))
    p.add_argument("--probe", type=float, default=50.0)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_snapshot)

    p = sub.add_parser("scan", help="record observations without trading")
    p.add_argument("--minutes", type=float, default=5.0)
    p.add_argument("--interval", type=float, default=10.0)
    p.add_argument("--probe", type=float, default=50.0)
    p.add_argument("--asset", choices=list(config.ASSETS))
    p.set_defaults(func=cmd_scan)

    p = sub.add_parser("paper", help="run the paper agent")
    p.add_argument("--minutes", type=float, default=0.0)
    p.add_argument("--interval", type=float, default=15.0)
    p.set_defaults(func=cmd_paper)

    p = sub.add_parser("serve", help="dashboard")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8787)
    p.add_argument("--interval", type=float, default=15.0)
    p.add_argument("--no-loop", action="store_true")
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("report", help="summary from the ledger")
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("plan", help="dry-run HSKSwap calldata")
    p.add_argument("--asset", default="BTC", choices=list(config.ASSETS))
    p.add_argument("--usd", type=float, default=50.0)
    p.add_argument("--slippage", type=float, default=50.0)
    p.add_argument("--recipient", default=None)
    p.set_defaults(func=cmd_plan)

    p = sub.add_parser("oracle", help="build the BasisOracle publish calldata")
    p.add_argument("--asset", default="BTC", choices=list(config.ASSETS))
    p.add_argument("--usd", type=float, default=60.0)
    p.add_argument("--margin", type=float, default=15.0)
    p.add_argument("--oracle", default="0x0000000000000000000000000000000000000000")
    p.set_defaults(func=cmd_oracle)

    p = sub.add_parser("chat", help="one conversational instruction")
    p.add_argument("text")
    p.set_defaults(func=cmd_chat)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
