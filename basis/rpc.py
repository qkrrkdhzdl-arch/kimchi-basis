"""Minimal JSON-RPC client for HSK Chain.

Only two things are needed: read the chain id once to refuse the wrong network,
and make eth_call against HSKSwap. Everything goes through urllib so the agent
has no install step.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Any

MAINNET_RPC = "https://mainnet.hsk.xyz"
MAINNET_CHAIN_ID = 177
TESTNET_RPC = "https://testnet.hsk.xyz"
TESTNET_CHAIN_ID = 133
FALLBACK_RPC = "https://hsk-mainnet.hashkey.com"


class RpcError(RuntimeError):
    pass


def _hex(value: str) -> int:
    return int(value, 16)


class Rpc:
    def __init__(self, url: str = MAINNET_RPC, timeout: float = 12.0, retries: int = 2):
        self.url = url
        self.timeout = timeout
        self.retries = retries
        self._next_id = 0
        self._chain_id: int | None = None

    def _post(self, payload: dict[str, Any]) -> Any:
        body = json.dumps(payload).encode()
        last: Exception | None = None
        for attempt in range(self.retries + 1):
            request = urllib.request.Request(
                self.url,
                data=body,
                headers={"Content-Type": "application/json", "User-Agent": "kimchi-basis/0.1"},
            )
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    parsed = json.loads(response.read().decode())
                if "error" in parsed:
                    raise RpcError(str(parsed["error"]))
                return parsed.get("result")
            except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
                last = exc
                if attempt < self.retries:
                    time.sleep(0.4 * (attempt + 1))
        raise RpcError(f"rpc failed: {last}")

    def call(self, method: str, params: list[Any]) -> Any:
        self._next_id += 1
        return self._post({"jsonrpc": "2.0", "id": self._next_id, "method": method, "params": params})

    def chain_id(self) -> int:
        if self._chain_id is None:
            self._chain_id = _hex(self.call("eth_chainId", []))
        return self._chain_id

    def block_number(self) -> int:
        return _hex(self.call("eth_blockNumber", []))

    def eth_call(self, to: str, data: bytes, block: str = "latest") -> bytes:
        result = self.call("eth_call", [{"to": to, "data": "0x" + data.hex()}, block])
        if not result:
            raise RpcError("empty eth_call result")
        raw = result[2:] if result.startswith("0x") else result
        return bytes.fromhex(raw)


def address_word(address: str) -> bytes:
    return bytes.fromhex(address.lower().removeprefix("0x")).rjust(32, b"\x00")


def uint_word(value: int) -> bytes:
    return value.to_bytes(32, "big", signed=False)


def decode_address(data: bytes, index: int = 0) -> str:
    return "0x" + data[index * 32 + 12:(index + 1) * 32].hex()


def decode_uint(data: bytes, index: int = 0) -> int:
    return int.from_bytes(data[index * 32:(index + 1) * 32], "big")
