"""USD/KRW reference, used to separate the two layers of the Korean premium.

An on-chain trader who holds USDT already sees the asset basis at Upbit's own
USDT rate. The reference rate is what tells the reader how much of the gap is
the Korean dollar premium itself, and it is why two markets can both say
"1.8%" and still not be the same trade.
"""

from __future__ import annotations

import json
import time
import urllib.request

PRIMARY = "https://api.frankfurter.dev/v1/latest?base=USD&symbols=KRW"
SECONDARY = "https://open.er-api.com/v6/latest/USD"


def _fetch(url: str, timeout: float = 6.0) -> dict:
    request = urllib.request.Request(url, headers={"User-Agent": "kimchi-basis/0.1"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode())


def usd_krw(timeout: float = 6.0) -> dict:
    """Return {'rate': float, 'source': str, 'as_of': str} or a 0.0 rate on failure."""
    try:
        payload = _fetch(PRIMARY, timeout)
        rate = float(payload["rates"]["KRW"])
        return {"rate": rate, "source": "ECB via frankfurter.dev", "as_of": payload.get("date", "")}
    except Exception:
        pass
    try:
        payload = _fetch(SECONDARY, timeout)
        rate = float(payload["rates"]["KRW"])
        return {"rate": rate, "source": "exchangerate-api", "as_of": payload.get("time_last_update_utc", "")}
    except Exception:
        return {"rate": 0.0, "source": "unavailable", "as_of": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
