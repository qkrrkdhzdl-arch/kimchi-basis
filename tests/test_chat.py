import pytest

from basis import chat
from basis.config import Limits


@pytest.mark.parametrize("text,patch", [
    ("size 80", {"max_trade_usd": 80.0}),
    ("trade size 45.5", {"max_trade_usd": 45.5}),
    ("크기 70", {"max_trade_usd": 70.0}),
    ("position 500", {"max_position_usd": 500.0}),
    ("보유 한도 300", {"max_position_usd": 300.0}),
    ("edge 40", {"min_net_edge_bps": 40.0}),
    ("최소 수익 30", {"min_net_edge_bps": 30.0}),
    ("slippage 80", {"max_slippage_bps": 80.0}),
    ("frequency 3", {"max_trades_per_hour": 3}),
    ("빈도 2", {"max_trades_per_hour": 2}),
    ("risk 0.5", {"risk_appetite": 0.5}),
    ("위험도 0.2", {"risk_appetite": 0.2}),
    ("assets BTC", {"allowed_assets": ["BTC"]}),
    ("자산 이더", {"allowed_assets": ["ETH"]}),
    ("pause", {"killed": True}),
    ("멈춰", {"killed": True}),
    ("resume", {"killed": False, "_reset_halt": True}),
])
def test_commands_map_to_limits(text, patch):
    reply = chat.parse(text, Limits())
    assert reply.patch == patch, reply.text


@pytest.mark.parametrize("text", ["size 2", "size 9000", "risk 2.5", "frequency 0", "slippage 0"])
def test_out_of_range_values_are_refused(text):
    reply = chat.parse(text, Limits())
    assert reply.patch == {}
    assert reply.text


def test_status_and_why_use_the_state_passed_in():
    state = {
        "broker": {"equity_usd": 1012.5, "cash_usd": 980.0, "position_usd": 32.5,
                   "starting_cash_usd": 1000.0, "positions": []},
        "risk": {"realized_today_usd": 3.1, "drawdown_pct": 0.4, "halted_reason": "",
                 "trades_today": 2},
        "last_cycle": {
            "snapshot": {"assets": {"BTC": {"gross_basis_bps": 96.4, "depth_usd": 292.0}}},
            "decisions": [{"symbol": "BTC", "action": "BUY", "net_bps": 41.0,
                           "reasons": ["buy 12.00 USD of BTC: net 41.0bps over a 25bps floor"]}],
        },
    }
    reply = chat.parse("status", Limits(), state)
    assert "Equity 1,012.50" in reply.text
    assert "BTC" in reply.text
    why = chat.parse("why", Limits(), state)
    assert "BTC BUY" in why.text


def test_unknown_text_lists_what_it_understands():
    reply = chat.parse("make me a sandwich", Limits())
    assert reply.unknown
    assert "size" in reply.text
