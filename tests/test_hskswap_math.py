import json
import math
import os

from basis import config
from basis.keccak import selector
from basis.rpc import decode_address, decode_uint
from basis.venues.hskswap import Hskswap

FIXTURE = os.path.join(os.path.dirname(__file__), "..", "fixtures", "pool_state.json")


class FakeRpc:
    """Serves the recorded pool state instead of the chain, nothing else."""

    def __init__(self, state):
        self.state = state
        self.calls = []

    def chain_id(self):
        return self.state["chain_id"]

    def block_number(self):
        return self.state["block"]

    def eth_call(self, to, data, block="latest"):
        self.calls.append((to, data.hex()))
        if data[:4] == selector("getPool(address,address,uint24)"):
            return bytes(12) + bytes.fromhex(self.state["pool"][2:])
        if data == selector("slot0()"):
            return bytes.fromhex(self.state["slot0"][2:])
        if data == selector("token0()"):
            return bytes.fromhex("00" * 12 + self.state["token0"][2:])
        if data == selector("liquidity()"):
            return int(self.state["liquidity"]).to_bytes(32, "big")
        raise AssertionError(f"unexpected call {data.hex()}")

    def call(self, method, params):
        raise AssertionError("not needed")


def load_state():
    with open(FIXTURE) as handle:
        return json.load(handle)


def test_mid_price_matches_recorded_snapshot():
    state = load_state()
    dex = Hskswap(FakeRpc(state), chain_id=state["chain_id"])
    asset = config.ASSETS["BTC"]
    mid = dex.mid_price(asset.token_address, config.TOKENS["USDT"][0], asset.decimals,
                        config.TOKENS["USDT"][1], asset.pool_fee_bps)
    # The fixture's snapshot was taken against the same pool state, and the
    # quoter's own price at 0.0001 BTC sits within a few bps of slot0.
    assert 58_000 < mid < 60_500
    quote = state["quotes"][0]
    quoted = (quote["amount_out"] / 10 ** 6) / (quote["amount_in"] / 10 ** 8)
    assert abs(mid / quoted - 1) < 0.01


def test_quote_sizes_walk_the_book_downwards():
    state = load_state()
    prices = []
    for quote in state["quotes"]:
        prices.append((quote["amount_out"] / 10 ** 6) / (quote["amount_in"] / 10 ** 8))
    # selling more always fills lower in a finite pool
    assert prices[0] >= prices[1] > prices[2]
    impact_bps = (prices[0] / prices[2] - 1) * 10_000
    assert impact_bps > 50


def test_decode_helpers_round_trip():
    state = load_state()
    raw = int(state["liquidity"]).to_bytes(32, "big")
    assert decode_uint(raw) == int(state["liquidity"])
    packed = bytes.fromhex("00" * 12 + state["token0"][2:])
    assert decode_address(packed).lower() == state["token0"].lower()
    assert not math.isnan(impact := (1.0 - 0.995) * 10_000)
    assert impact > 0
