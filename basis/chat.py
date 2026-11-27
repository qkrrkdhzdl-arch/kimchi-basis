"""Conversational control.

Track 1 asks for an interface where a person can see position and PnL and change
size, frequency, risk appetite and assets in conversation. This parser is
deterministic on purpose: a misheard instruction about money should fail visibly,
not be interpreted creatively. Anything it cannot map comes back as a list of what
it does understand.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

NUM = r"([0-9]+(?:\.[0-9]+)?)"


@dataclass
class Reply:
    text: str
    patch: dict = field(default_factory=dict)
    confirm: bool = False
    unknown: bool = False

    def to_dict(self) -> dict:
        return dict(self.__dict__)


def _num(match: re.Match) -> float:
    return float(match.group(1))


HELP = (
    "I can change: size <USD>, position <USD>, edge <bps>, slippage <bps>, "
    "frequency <trades per hour>, risk <0 to 1>, assets <BTC ETH>, pause, resume. "
    "Ask why, status, or pnl to see the numbers behind the last cycle. "
    "Korean works too: 크기, 보유한도, 최소수익, 슬리피지, 빈도, 위험도, 자산, 멈춰, 재개, 왜."
)


def parse(text: str, limits, state: dict | None = None) -> Reply:
    raw = (text or "").strip()
    low = raw.lower()
    if not low:
        return Reply("Say something like 'status' or 'size 50'.", unknown=True)

    if re.search(r"\b(help|commands|what can you do)\b|도움말|뭐 할 수 있", low):
        return Reply(HELP)

    m = re.search(r"(?:^|\b)(?:max\s*trade|trade\s*size|size)\s*" + NUM + r"|크기\s*" + NUM, low)
    if m:
        value = float(m.group(1) or m.group(2))
        if not 5 <= value <= 5_000:
            return Reply(f"A per-trade size of {value:g} USD is outside what I will accept (5 to 5000).")
        return Reply(f"Per-trade size is now {value:g} USD.", {"max_trade_usd": value})

    m = re.search(r"(?:position|보유\s*한도|포지션)\s*" + NUM, low)
    if m:
        value = _num(m)
        if not 10 <= value <= 20_000:
            return Reply(f"A position cap of {value:g} USD is outside what I will accept (10 to 20000).")
        return Reply(f"Position cap is now {value:g} USD.", {"max_position_usd": value})

    m = re.search(r"(?:edge|최소\s*수익)\s*" + NUM, low)
    if m:
        value = _num(m)
        if not 0 <= value <= 1_000:
            return Reply("Minimum edge has to be between 0 and 1000 bps.")
        return Reply(f"Minimum net edge is now {value:g} bps.", {"min_net_edge_bps": value})

    m = re.search(r"(?:slippage|슬리피지)\s*" + NUM, low)
    if m:
        value = _num(m)
        if not 1 <= value <= 1_000:
            return Reply("Slippage cap has to be between 1 and 1000 bps.")
        return Reply(f"Impact cap is now {value:g} bps.", {"max_slippage_bps": value})

    m = re.search(r"(?:frequency|빈도|per hour)\s*" + NUM, low)
    if m:
        value = int(_num(m))
        if not 1 <= value <= 120:
            return Reply("Trades per hour has to be between 1 and 120.")
        return Reply(f"Trade frequency cap is now {value} per hour.", {"max_trades_per_hour": value})

    m = re.search(r"(?:risk|위험\s*도?|appetite)\s*" + NUM, low)
    if m:
        value = _num(m)
        if 0 <= value <= 1:
            return Reply(f"Risk appetite is now {value:.2f}.", {"risk_appetite": value})
        return Reply("Risk appetite is a 0 to 1 scale, where 0 does nothing and 1 uses the full limit.")

    m = re.search(r"(?:assets?|자산)\s*(btc|eth|both|둘 다|전부|비트코인|비트|이더리움|이더)?", low)
    if m and re.search(r"(?:assets?|자산)", low):
        token = (m.group(1) or "").lower()
        if token in ("btc", "비트", "비트코인"):
            return Reply("Watching BTC only.", {"allowed_assets": ["BTC"]})
        if token in ("eth", "이더", "이더리움"):
            return Reply("Watching ETH only.", {"allowed_assets": ["ETH"]})
        return Reply("Watching BTC and ETH.", {"allowed_assets": ["BTC", "ETH"]})

    if re.search(r"\b(pause|stop|halt|kill)\b|멈춰|정지|중단", low):
        return Reply("Kill switch is on. No new entries will be approved until you say resume.",
                     {"killed": True})

    if re.search(r"\b(resume|start|go)\b|재개|다시|시작", low):
        return Reply("Kill switch is off and the halt is cleared.", {"killed": False, "_reset_halt": True})

    if re.search(r"\b(status|state|how are we|where are we)\b|상태|현황", low):
        return Reply(_status_text(limits, state or {}))

    if re.search(r"\b(pnl|profit and loss|performance)\b|손익|실적", low):
        return Reply(_pnl_text(state or {}))

    if re.search(r"\b(why|explain|reason)\b|왜|이유", low):
        return Reply(_why_text(state or {}))

    return Reply("I did not map that to a control. " + HELP, unknown=True)


def _status_text(limits, state: dict) -> str:
    cycle = state.get("last_cycle") or {}
    broker = state.get("broker") or {}
    risk = state.get("risk") or {}
    parts = [
        f"Equity {broker.get('equity_usd', 0):,.2f} USD, cash {broker.get('cash_usd', 0):,.2f}, "
        f"positions {broker.get('position_usd', 0):,.2f}.",
        f"Per trade {limits.max_trade_usd:g}, position cap {limits.max_position_usd:g}, "
        f"floor {limits.min_net_edge_bps:g}bps, risk {limits.risk_appetite:.2f}, "
        f"{limits.max_trades_per_hour}/hour.",
    ]
    if risk.get("halted_reason"):
        parts.append(f"Halted: {risk['halted_reason']}.")
    if limits.killed:
        parts.append("Kill switch is on.")
    snap = cycle.get("snapshot") or {}
    for symbol, book in (snap.get("assets") or {}).items():
        parts.append(f"{symbol}: gross {book['gross_basis_bps']:.1f}bps, "
                     f"depth {book['depth_usd']:,.0f} USD.")
    return " ".join(parts)


def _pnl_text(state: dict) -> str:
    broker = state.get("broker") or {}
    risk = state.get("risk") or {}
    lines = [f"Equity {broker.get('equity_usd', 0):,.2f} from "
             f"{broker.get('starting_cash_usd', 0):,.2f}, "
             f"realised today {risk.get('realized_today_usd', 0):+.2f} USD, "
             f"drawdown {risk.get('drawdown_pct', 0):.2f}%."]
    for row in broker.get("positions") or []:
        lines.append(f"{row['symbol']} {row['qty']:.6f} at {row['avg_cost_usd']:,.2f}, "
                     f"unrealised {row['unrealized_usd']:+.2f} USD ({row['unrealized_bps']:+.0f}bps).")
    return " ".join(lines)


def _why_text(state: dict) -> str:
    cycle = state.get("last_cycle") or {}
    decisions = cycle.get("decisions") or []
    if not decisions:
        return "No cycle has run yet."
    out = []
    for decision in decisions:
        reasons = decision.get("reasons") or []
        out.append(f"{decision['symbol']} {decision['action']}: " + (reasons[-1] if reasons else "no reason recorded"))
    return " ".join(out)
