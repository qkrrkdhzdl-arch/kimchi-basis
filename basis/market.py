"""One observation of both books, taken as close to simultaneously as possible."""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from . import config
from .rpc import Rpc
from .venues import fx, upbit
from .venues.hskswap import Hskswap


@dataclass
class AssetBook:
    symbol: str
    krw_price: float
    krw_ask: float
    krw_bid: float
    krw_bid_depth_krw: float
    dex_mid_usd: float
    dex_ask_usd: float
    dex_bid_usd: float
    fair_usd: float
    gross_basis_bps: float
    basis_vs_fx_bps: float
    entry_impact_bps: float
    exit_impact_bps: float
    depth_usd: float
    probe_usd: float
    ts: float
    bithumb_krw: float | None = None

    @property
    def krw_bithumb_gap_bps(self) -> float | None:
        if not self.bithumb_krw:
            return None
        return (self.krw_price / self.bithumb_krw - 1) * 10_000

    def to_dict(self) -> dict:
        data = dict(self.__dict__)
        data["krw_bithumb_gap_bps"] = self.krw_bithumb_gap_bps
        return data


@dataclass
class Snapshot:
    ts: float
    block: int
    usdt_krw: float
    fx_usd_krw: float
    fx_source: str
    fx_as_of: str
    usdt_premium_bps: float
    gas_usd: float
    gas_gwei: float
    assets: dict[str, AssetBook] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return bool(self.assets)

    def to_dict(self) -> dict:
        return {
            "ts": self.ts,
            "block": self.block,
            "usdt_krw": self.usdt_krw,
            "fx_usd_krw": self.fx_usd_krw,
            "fx_source": self.fx_source,
            "fx_as_of": self.fx_as_of,
            "usdt_premium_bps": self.usdt_premium_bps,
            "gas_usd": self.gas_usd,
            "gas_gwei": self.gas_gwei,
            "assets": {k: v.to_dict() for k, v in self.assets.items()},
            "errors": self.errors,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Snapshot":
        fields = {k: v for k, v in data.items() if k in AssetBook.__dataclass_fields__}
        assets = {}
        for symbol, row in (data.get("assets") or {}).items():
            clean = {k: v for k, v in row.items() if k in AssetBook.__dataclass_fields__}
            assets[symbol] = AssetBook(**clean)
        return cls(
            ts=data["ts"], block=data.get("block", 0), usdt_krw=data["usdt_krw"],
            fx_usd_krw=data.get("fx_usd_krw", 0.0), fx_source=data.get("fx_source", ""),
            fx_as_of=data.get("fx_as_of", ""), usdt_premium_bps=data.get("usdt_premium_bps", 0.0),
            gas_usd=data.get("gas_usd", 0.0), gas_gwei=data.get("gas_gwei", 0.0),
            assets=assets, errors=list(data.get("errors") or []),
        )


def take_snapshot(probe_usd: float = 60.0, symbols: list[str] | None = None,
                  rpc: Rpc | None = None, assets: dict[str, config.Asset] | None = None,
                  with_bithumb: bool = True) -> Snapshot:
    assets = assets or config.ASSETS
    symbols = symbols or list(assets.keys())
    errors: list[str] = []
    dex = Hskswap(rpc or Rpc(config.HSK_MAINNET["rpc"]))
    try:
        dex.assert_chain()
        block = dex.block_number()
    except Exception as exc:  # chain guard failure must not produce a priced snapshot
        raise RuntimeError(f"HSK Chain unreachable or wrong chain: {exc}") from exc

    krw_markets = [assets[s].upbit_market for s in symbols] + ["KRW-USDT"]
    try:
        tickers = upbit.upbit_tickers(krw_markets)
    except upbit.FeedError as exc:
        raise RuntimeError(f"Korean book unavailable: {exc}") from exc
    try:
        books = upbit.upbit_books(krw_markets)
    except upbit.FeedError:
        books = {}
        errors.append("upbit orderbook unavailable; depth not shown")

    if "KRW-USDT" not in tickers:
        raise RuntimeError("Upbit KRW-USDT missing; cannot express the Korean price in dollars")
    usdt_krw = tickers["KRW-USDT"]["price"]

    reference = fx.usd_krw()
    fx_rate = reference["rate"]
    usdt_premium_bps = (usdt_krw / fx_rate - 1) * 10_000 if fx_rate else 0.0
    if not fx_rate:
        errors.append("FX reference unavailable; the USD leg is not cross-checked this cycle")

    hsk_price = dex.hsk_price_usd()
    gas_gwei = dex.gas_price_gwei()
    swap_gas = 160_000  # two-sided swap estimate on HSK Chain's Cancun EVM
    gas_usd = swap_gas * gas_gwei * 1e-9 * hsk_price if hsk_price else 0.0

    snap = Snapshot(ts=time.time(), block=block, usdt_krw=usdt_krw, fx_usd_krw=fx_rate,
                    fx_source=reference["source"], fx_as_of=reference["as_of"],
                    usdt_premium_bps=usdt_premium_bps, gas_usd=gas_usd, gas_gwei=gas_gwei,
                    errors=errors)

    for symbol in symbols:
        asset = assets[symbol]
        ticker = tickers.get(asset.upbit_market)
        if not ticker:
            snap.errors.append(f"{symbol}: no Upbit ticker")
            continue
        try:
            size = dex.price_at_size(asset, probe_usd)
            mid = size["mid_price_usd"]
            sell_rows = dex.sell_ladder(asset, [probe_usd / mid]) if mid else []
            sell = sell_rows[0] if sell_rows and sell_rows[0]["ok"] else {"exec_price_usd": mid}
            depth = dex.depth_usd(asset)
        except Exception as exc:
            snap.errors.append(f"{symbol}: HSKSwap quote failed ({exc})")
            continue

        krw_price = ticker["price"]
        fair = krw_price / usdt_krw
        gross = (fair / size["exec_price_usd"] - 1) * 10_000 if size["exec_price_usd"] else 0.0
        vs_fx = (krw_price / (size["exec_price_usd"] * fx_rate) - 1) * 10_000 if fx_rate else 0.0
        book = books.get(asset.upbit_market, {})
        bithumb = upbit.bithumb_price(asset.bithumb_market) if with_bithumb and asset.bithumb_market else None

        snap.assets[symbol] = AssetBook(
            symbol=symbol,
            krw_price=krw_price,
            krw_ask=book.get("ask", krw_price),
            krw_bid=book.get("bid", krw_price),
            krw_bid_depth_krw=book.get("bid_depth_krw", 0.0),
            dex_mid_usd=mid,
            dex_ask_usd=size["exec_price_usd"],
            dex_bid_usd=sell.get("exec_price_usd", 0.0),
            fair_usd=fair,
            gross_basis_bps=gross,
            basis_vs_fx_bps=vs_fx,
            entry_impact_bps=size["impact_bps"],
            exit_impact_bps=(mid / sell["exec_price_usd"] - 1) * 10_000 if sell.get("exec_price_usd") else 0.0,
            depth_usd=depth,
            probe_usd=probe_usd,
            ts=ticker["ts"],
            bithumb_krw=bithumb,
        )
    return snap
