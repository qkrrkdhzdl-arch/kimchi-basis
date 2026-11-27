"""Venue addresses, assets under watch, and default limits.

Every address below was read from HSK Chain mainnet or from HashKey's published
token list, and `python -m basis.cli verify` re-checks them on chain. Nothing here
is a guess: if a pool disappears the quote call fails loudly instead of pricing
against a dead pool.
"""

from __future__ import annotations

from dataclasses import dataclass, field

HSK_MAINNET = {
    "chain_id": 177,
    "rpc": "https://mainnet.hsk.xyz",
    "rpc_fallback": "https://hsk-mainnet.hashkey.com",
    "explorer": "https://hashkey.blockscout.com",
    "factory": "0x972cA9D1662F5e029cD18327D29026532E84c742",
    "quoter": "0x1095A23A4812185344D9abd5143191D8a3A7E36f",
    "router": "0x2c16f75b95Cf1390c328aB70e2CEE7f4b80bD8F3",
}

TOKENS = {
    "WHSK": ("0xB210D2120d57b758EE163cFfb43e73728c471Cf1", 18),
    "WETH": ("0xefd4bC9afD210517803f293ABABd701CaeeCdfd0", 18),
    "USDT": ("0xf1b50ed67a9e2cc94ad3c477779e2d4cbfff9029", 6),
    "USDC": ("0x054ed45810DbBAb8B27668922D110669c9D88D0a", 6),
    "WBTC": ("0x6119ca49a79f5825c8b345f8d7ac36b272565b14", 8),
}


@dataclass(frozen=True)
class Asset:
    symbol: str
    upbit_market: str
    token: str
    decimals: int
    pool_fee_bps: int
    ladder: tuple[float, ...]  # base-asset sizes to quote, smallest first
    bithumb_market: str | None = None

    @property
    def token_address(self) -> str:
        return TOKENS[self.token][0]


ASSETS: dict[str, Asset] = {
    "BTC": Asset(
        symbol="BTC",
        upbit_market="KRW-BTC",
        bithumb_market="BTC_KRW",
        token="WBTC",
        decimals=8,
        pool_fee_bps=30,
        ladder=(0.0002, 0.0005, 0.001, 0.0025, 0.005, 0.01, 0.02),
    ),
    "ETH": Asset(
        symbol="ETH",
        upbit_market="KRW-ETH",
        bithumb_market="ETH_KRW",
        token="WETH",
        decimals=18,
        pool_fee_bps=30,
        ladder=(0.02, 0.05, 0.1, 0.25, 0.5, 1.0),
    ),
}

STABLES = {
    "USDT": ("KRW-USDT", "USDT_KRW"),
    "USDC": ("KRW-USDC", "USDC_KRW"),
}


@dataclass
class Limits:
    """Everything a judge should be able to read in one screen."""

    max_position_usd: float = 200.0
    max_trade_usd: float = 60.0
    max_daily_loss_usd: float = 40.0
    max_drawdown_pct: float = 6.0
    max_trades_per_hour: int = 6
    min_net_edge_bps: float = 25.0
    max_slippage_bps: float = 100.0
    max_quote_age_s: float = 20.0
    max_pool_share_pct: float = 20.0
    cooldown_after_loss_s: float = 600.0
    safety_margin_bps: float = 15.0
    risk_appetite: float = 0.6  # 0 = flat, 1 = full size when the edge is there
    killed: bool = False
    allowed_assets: list[str] = field(default_factory=lambda: ["BTC", "ETH"])

    def to_dict(self) -> dict:
        return dict(self.__dict__)

    @classmethod
    def from_dict(cls, data: dict) -> "Limits":
        known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        return cls(**known)


FEE_DEFAULTS = {
    "upbit_fee_bps": 5.0,      # 0.05% KRW market maker/taker
    "bithumb_fee_bps": 25.0,   # 0.25% standard
    "exit_pool_fee_bps": 30,   # HSKSwap 0.3% tier, paid again on the way out
    "bridge_bps": 0.0,         # only used when a cross-venue exit is enabled
}
