"""HSKSwap execution, prepared but not armed.

The paper broker fills at the price this module would trade at. `plan_swap`
builds the exact SwapRouter02 call so a reader can see the agent is not hiding a
different code path, and `send_swap` refuses to broadcast unless an explicit key
is present in the environment. Until that key is provided by the operator, there
is no way for this repository to move funds.
"""

from __future__ import annotations

import os

from . import config
from .keccak import selector

SEL_EXACT_INPUT_SINGLE = selector(
    "exactInputSingle((address,address,uint24,address,uint256,uint256,uint160))"
)
SEL_APPROVE = selector("approve(address,uint256)")


def encode_exact_input_single(*, token_in: str, token_out: str, fee_bps: int, recipient: str,
                              amount_in: int, min_amount_out: int) -> bytes:
    return (SEL_EXACT_INPUT_SINGLE
            + _addr(token_in) + _addr(token_out) + _uint(fee_bps * 100) + _addr(recipient)
            + _uint(amount_in) + _uint(min_amount_out) + _uint(0))


def encode_approve(spender: str, amount: int) -> bytes:
    return SEL_APPROVE + _addr(spender) + _uint(amount)


def _addr(value: str) -> bytes:
    return bytes.fromhex(value.lower().removeprefix("0x")).rjust(32, b"\x00")


def _uint(value: int) -> bytes:
    if value < 0:
        raise ValueError("uint cannot be negative")
    return value.to_bytes(32, "big")


def plan_swap(*, asset: config.Asset, notional_usd: float, exec_price_usd: float,
              slippage_bps: float = 50.0, recipient: str | None = None) -> dict:
    """Prepare the exact call for buying `asset` with USDT on HSKSwap."""
    if exec_price_usd <= 0:
        raise ValueError("need an executable price")
    recipient = recipient or os.environ.get("BASIS_ACCOUNT_ADDRESS") or "0x" + "0" * 40
    usdt_units = int(round(notional_usd * 10 ** config.TOKENS["USDT"][1]))
    expected_base = notional_usd / exec_price_usd
    min_out = int(round(expected_base * (1 - slippage_bps / 10_000) * 10 ** asset.decimals))
    calldata = encode_exact_input_single(
        token_in=config.TOKENS["USDT"][0], token_out=asset.token_address,
        fee_bps=asset.pool_fee_bps, recipient=recipient, amount_in=usdt_units,
        min_amount_out=min_out)
    return {
        "chain_id": config.HSK_MAINNET["chain_id"],
        "router": config.HSK_MAINNET["router"],
        "approve_to": config.HSK_MAINNET["router"],
        "approve_amount": usdt_units,
        "usdt_units": usdt_units,
        "min_base_units": min_out,
        "calldata": "0x" + calldata.hex(),
        "armed": bool(os.environ.get("BASIS_LIVE_KEY")),
    }


def send_swap(plan: dict) -> dict:
    """Broadcast only when the operator armed the process. Not exercised in CI."""
    key = os.environ.get("BASIS_LIVE_KEY")
    if not key:
        return {"sent": False, "reason": "BASIS_LIVE_KEY is not set; dry run only", "plan": plan}
    raise RuntimeError(
        "Live broadcasting is intentionally not wired into the repository. "
        "Deploy BasisOracle, set the key in your own signer, and review the calldata first."
    )
