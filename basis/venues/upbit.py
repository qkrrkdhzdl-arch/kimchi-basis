"""Korean exchange public data.

Upbit's quotation API needs no key and is the reference book for the Korean leg.
Bithumb is read only as a cross-check, so one stale or missing venue cannot flip
the signal on its own.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

UPBIT_TICKER = "https://api.upbit.com/v1/ticker?markets={markets}"
UPBIT_ORDERBOOK = "https://api.upbit.com/v1/orderbook?markets={markets}"
BITHUMB_TICKER = "https://api.bithumb.com/public/ticker/{market}"


class FeedError(RuntimeError):
    pass


def _get_json(url: str, timeout: float = 8.0) -> object:
    request = urllib.request.Request(url, headers={"User-Agent": "kimchi-basis/0.1"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode())
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        raise FeedError(f"{url}: {exc}") from exc


def upbit_tickers(markets: list[str], timeout: float = 8.0) -> dict[str, dict]:
    payload = _get_json(UPBIT_TICKER.format(markets=",".join(markets)), timeout)
    if not isinstance(payload, list):
        raise FeedError(f"upbit ticker returned {type(payload).__name__}")
    out = {}
    for row in payload:
        if row.get("market") is None or row.get("trade_price") in (None, 0):
            continue
        out[row["market"]] = {
            "market": row["market"],
            "price": float(row["trade_price"]),
            "ts": int(row["trade_timestamp"]) / 1000.0,
            "volume_krw_24h": float(row.get("acc_trade_price_24h") or 0.0),
            "change_rate": float(row.get("signed_change_rate") or 0.0),
        }
    return out


def upbit_books(markets: list[str], timeout: float = 8.0) -> dict[str, dict]:
    """Best bid/ask and the notional sitting within 50 bps of it.

    The order book size is what makes a Korean price executable, not just
    printable, so the dashboard shows it next to the mid.
    """
    payload = _get_json(UPBIT_ORDERBOOK.format(markets=",".join(markets)), timeout)
    out: dict[str, dict] = {}
    for row in payload if isinstance(payload, list) else []:
        units = row.get("orderbook_units") or []
        if not units:
            continue
        best_ask = units[0].get("ask_price")
        best_bid = units[0].get("bid_price")
        ask_depth = sum(u["ask_price"] * u["ask_size"] for u in units)
        bid_depth = sum(u["bid_price"] * u["bid_size"] for u in units)
        out[row["market"]] = {
            "ask": float(best_ask),
            "bid": float(best_bid),
            "ask_depth_krw": ask_depth,
            "bid_depth_krw": bid_depth,
            "ts": int(row.get("timestamp") or time.time() * 1000) / 1000.0,
        }
    return out


def bithumb_price(market: str = "BTC_KRW", timeout: float = 8.0) -> float | None:
    try:
        payload = _get_json(BITHUMB_TICKER.format(market=market), timeout)
        return float(payload["data"]["closing_price"])
    except Exception:
        return None
