"""Freeze one real observation so the test suite can run offline.

Run it against live HSK Chain and Upbit, then commit the JSON. Tests read the
fixture and assert against the same numbers a reader can re-derive from the
explorer, which is the point: the fixture is evidence, not a mock.

    python scripts/record_fixtures.py
"""

from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from basis import config  # noqa: E402
from basis.keccak import selector  # noqa: E402
from basis.market import take_snapshot  # noqa: E402
from basis.rpc import Rpc, decode_address, decode_uint  # noqa: E402
from basis.venues.hskswap import Hskswap  # noqa: E402

FIXTURES = os.path.join(os.path.dirname(__file__), "..", "fixtures")


def main() -> int:
    os.makedirs(FIXTURES, exist_ok=True)
    snap = take_snapshot(probe_usd=60.0)
    with open(os.path.join(FIXTURES, "snapshot.json"), "w") as handle:
        json.dump(snap.to_dict(), handle, indent=2)

    dex = Hskswap(Rpc(config.HSK_MAINNET["rpc"]))
    asset = config.ASSETS["BTC"]
    pool = dex.pool(asset.token_address, config.TOKENS["USDT"][0], asset.pool_fee_bps)
    state = {
        "chain_id": dex.assert_chain(),
        "block": snap.block,
        "pool": pool,
        "slot0": "0x" + dex.rpc.eth_call(pool, selector("slot0()")).hex(),
        "token0": decode_address(dex.rpc.eth_call(pool, selector("token0()"))),
        "liquidity": str(decode_uint(dex.rpc.eth_call(pool, selector("liquidity()")))),
        "quotes": [],
    }
    for size in (0.0001, 0.001, 0.01):
        quote = dex.quote(asset.token_address, config.TOKENS["USDT"][0],
                          int(size * 10 ** asset.decimals), asset.pool_fee_bps)
        state["quotes"].append({"size_btc": size, "amount_in": quote.amount_in,
                                "amount_out": quote.amount_out, "gas": quote.gas_estimate})
    with open(os.path.join(FIXTURES, "pool_state.json"), "w") as handle:
        json.dump(state, handle, indent=2)
    print(f"wrote fixtures for block {snap.block}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
