"""HSKSwap (Uniswap V3 fork on HSK Chain) pricing.

The agent does not read a price. It asks the pool what it would pay at the size
it intends to trade, walking a ladder so the cost model sees real depth instead
of a mid price that nobody could fill.
"""

from __future__ import annotations

from dataclasses import dataclass

from .. import config
from ..keccak import selector
from ..rpc import Rpc, RpcError, address_word, decode_address, decode_uint, uint_word

SEL_GET_POOL = selector("getPool(address,address,uint24)")
SEL_QUOTE = selector("quoteExactInputSingle((address,address,uint256,uint24,uint160))")
SEL_SLOT0 = selector("slot0()")
SEL_LIQUIDITY = selector("liquidity()")
SEL_GET_GAS_PRICE = selector("gasPrice()")


@dataclass(frozen=True)
class PoolQuote:
    token_in: str
    token_out: str
    amount_in: int
    amount_out: int
    gas_estimate: int
    block: int

    @property
    def exec_price(self) -> float:
        if self.amount_in == 0:
            return 0.0
        return self.amount_out / self.amount_in


class Hskswap:
    def __init__(self, rpc: Rpc | None = None, chain_id: int = config.HSK_MAINNET["chain_id"]):
        self.rpc = rpc or Rpc(config.HSK_MAINNET["rpc"])
        self.chain_id = chain_id
        self.pools: dict[tuple[str, str, int], str] = {}
        self._cache: dict[tuple, object] = {}
        self._block = 0

    # ---------------------------------------------------------------- chain guard
    def assert_chain(self) -> int:
        actual = self.rpc.chain_id()
        if actual != self.chain_id:
            raise RpcError(f"refusing to price on chain {actual}, expected {self.chain_id}")
        return actual

    # ---------------------------------------------------------------------- pools
    def pool(self, token_a: str, token_b: str, fee_bps: int = 30) -> str:
        key = (token_a.lower(), token_b.lower(), fee_bps)
        if key in self.pools:
            return self.pools[key]
        fee = fee_bps * 100  # 30 bps -> 3000 in Uniswap fee units
        data = SEL_GET_POOL + address_word(token_a) + address_word(token_b) + uint_word(fee)
        pool = decode_address(self.rpc.eth_call(config.HSK_MAINNET["factory"], data))
        if int(pool, 16) == 0:
            raise RpcError(f"no HSKSwap pool for {token_a}/{token_b} at {fee_bps} bps")
        self.pools[key] = pool
        return pool

    def mid_price(self, base: str, quote_token: str, base_decimals: int, quote_decimals: int,
                  fee_bps: int = 30) -> float:
        """Quote-token price of one base token from slot0, no size, no fee."""
        key = ("mid", base, quote_token, fee_bps)
        if key in self._cache:
            return self._cache[key]  # type: ignore[return-value]
        pool = self.pool(base, quote_token, fee_bps)
        slot0 = self.rpc.eth_call(pool, SEL_SLOT0)
        sqrt_price_x96 = decode_uint(slot0, 0)
        token0 = decode_address(self.rpc.eth_call(pool, selector("token0()")))
        ratio = (sqrt_price_x96 / 2 ** 96) ** 2  # token1 raw units per token0 raw unit
        decimals0 = base_decimals if token0.lower() == base.lower() else quote_decimals
        decimals1 = quote_decimals if decimals0 == base_decimals else base_decimals
        price_token1_per_token0 = ratio * 10 ** (decimals0 - decimals1)
        price = price_token1_per_token0 if token0.lower() == base.lower() else 1 / price_token1_per_token0
        self._cache[key] = price
        return price

    # -------------------------------------------------------------------- quoting
    def quote(self, token_in: str, token_out: str, amount_in: int, fee_bps: int = 30,
              block: int | None = None) -> PoolQuote:
        data = (SEL_QUOTE + address_word(token_in) + address_word(token_out)
                + uint_word(amount_in) + uint_word(fee_bps * 100) + uint_word(0))
        raw = self.rpc.eth_call(config.HSK_MAINNET["quoter"], data)
        return PoolQuote(
            token_in=token_in,
            token_out=token_out,
            amount_in=amount_in,
            amount_out=decode_uint(raw, 0),
            gas_estimate=decode_uint(raw, 3),
            block=block or self._block,
        )

    def buy_ladder(self, asset: config.Asset, notional_usd: list[float]) -> list[dict]:
        """Average price paid buying `asset` with USDT, per notional in USD."""
        out = []
        for usd in notional_usd:
            if usd <= 0:
                continue
            units = int(round(usd * 10 ** config.TOKENS["USDT"][1]))
            quote = self.quote(config.TOKENS["USDT"][0], asset.token_address, units, asset.pool_fee_bps)
            base = quote.amount_out / 10 ** asset.decimals
            price = usd / base if base else 0.0
            out.append({"usd": usd, "base": base, "exec_price_usd": price, "gas": quote.gas_estimate,
                        "ok": base > 0})
        return out

    def sell_ladder(self, asset: config.Asset, sizes_base: list[float]) -> list[dict]:
        out = []
        for size in sizes_base:
            if size <= 0:
                continue
            units = int(round(size * 10 ** asset.decimals))
            if units == 0:
                continue
            quote = self.quote(asset.token_address, config.TOKENS["USDT"][0], units, asset.pool_fee_bps)
            usd = quote.amount_out / 10 ** config.TOKENS["USDT"][1]
            price = usd / size if size else 0.0
            out.append({"base": size, "usd": usd, "exec_price_usd": price, "gas": quote.gas_estimate,
                        "ok": usd > 0})
        return out

    def price_at_size(self, asset: config.Asset, notional_usd: float) -> dict:
        """Best executable buy quote for a target notional, plus the impact."""
        mid = self.mid_price(asset.token_address, config.TOKENS["USDT"][0], asset.decimals,
                            config.TOKENS["USDT"][1], asset.pool_fee_bps)
        rows = self.buy_ladder(asset, [notional_usd])
        if not rows or not rows[0]["ok"]:
            return {"usd": notional_usd, "exec_price_usd": 0.0, "mid_price_usd": mid,
                    "impact_bps": float("inf"), "slippage_bps": float("inf"), "ok": False}
        row = rows[0]
        impact = (row["exec_price_usd"] / mid - 1) * 10_000 if mid else float("inf")
        return {**row, "mid_price_usd": mid, "impact_bps": impact, "slippage_bps": impact, "ok": True}

    def depth_usd(self, asset: config.Asset, max_impact_bps: float = 100.0) -> float:
        """Largest notional (USD) that still fills inside `max_impact_bps`."""
        mid = self.mid_price(asset.token_address, config.TOKENS["USDT"][0], asset.decimals,
                            config.TOKENS["USDT"][1], asset.pool_fee_bps)
        best = 0.0
        for size in asset.ladder:
            row = self.sell_ladder(asset, [size])[0]
            if not row["ok"]:
                continue
            impact = (mid / row["exec_price_usd"] - 1) * 10_000 if row["exec_price_usd"] else float("inf")
            if impact <= max_impact_bps:
                best = max(best, row["usd"])
        return best

    # ------------------------------------------------------------------------ gas
    def block_number(self) -> int:
        self._block = self.rpc.block_number()
        return self._block

    def hsk_price_usd(self) -> float:
        """HSK gas token price, read from the WHSK/USDT pool the same way."""
        try:
            quote = self.quote(config.TOKENS["WHSK"][0], config.TOKENS["USDT"][0], 10 ** 18, 30,
                               block=self._block)
            return quote.amount_out / 10 ** config.TOKENS["USDT"][1]
        except RpcError:
            return 0.0

    def gas_price_gwei(self) -> float:
        result = self.rpc.call("eth_gasPrice", [])
        return int(result, 16) / 1e9
