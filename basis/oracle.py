"""Publishing side of BasisOracle, without a web3 dependency.

The agent already speaks JSON-RPC for quotes, so it also builds the publish call
itself. The transaction still has to be signed by the operator's key; this module
produces the exact `data` for that transaction and can print a ready-to-review
line for `cast send` or a wallet.
"""

from __future__ import annotations

from .keccak import keccak256, selector

SEL_PUBLISH = selector("publish(bytes32,int256,int256,uint256,uint256,uint256,uint64,uint64)")


def asset_id(symbol: str, quote: str = "USDT", venue: str = "HSK") -> bytes:
    return keccak256(f"{symbol}/{quote}:{venue}".encode())


def _word(value: int) -> bytes:
    if value < 0:
        return (value & ((1 << 256) - 1)).to_bytes(32, "big")
    return value.to_bytes(32, "big")


def encode_publish(*, asset: bytes, gross_bps: float, net_bps: float, krw_price: float,
                   fair_usd: float, dex_exec_usd: float, observed_at: float, block: int) -> str:
    """ABI-encode `publish` for one observation.

    Prices are scaled as the contract documents: KRW whole units, USD at 8 decimals.
    """
    data = (SEL_PUBLISH
            + _word(int.from_bytes(asset, "big"))
            + _word(int(round(gross_bps)))
            + _word(int(round(net_bps)))
            + _word(int(round(krw_price)))
            + _word(int(round(fair_usd * 10 ** 8)))
            + _word(int(round(dex_exec_usd * 10 ** 8)))
            + _word(int(observed_at))
            + _word(int(block)))
    return "0x" + data.hex()


def cast_command(*, oracle: str, data: str, rpc: str = "https://mainnet.hsk.xyz") -> str:
    return f"cast send {oracle} --data {data} --rpc-url {rpc}"
