import json

from basis import config
from basis.executors import encode_approve, encode_exact_input_single, plan_swap, send_swap
from basis.store import Store


def test_calldata_is_a_full_exact_input_single_call():
    calldata = encode_exact_input_single(
        token_in=config.TOKENS["USDT"][0], token_out=config.ASSETS["BTC"].token_address,
        fee_bps=30, recipient="0x" + "11" * 20, amount_in=50_000_000, min_amount_out=840)
    assert calldata[:4].hex() == "04e45aaf"
    assert len(calldata) == 4 + 7 * 32


def test_approve_encoding():
    data = encode_approve(config.HSK_MAINNET["router"], 1_000_000)
    assert data[:4].hex() == "095ea7b3"
    assert len(data) == 4 + 64


def test_plan_is_dry_run_until_a_key_is_present(monkeypatch):
    monkeypatch.delenv("BASIS_LIVE_KEY", raising=False)
    plan = plan_swap(asset=config.ASSETS["BTC"], notional_usd=50.0, exec_price_usd=59_378.9,
                     slippage_bps=50)
    assert plan["armed"] is False
    assert plan["usdt_units"] == 50_000_000
    assert plan["min_base_units"] > 0
    assert plan["router"] == config.HSK_MAINNET["router"]
    sent = send_swap(plan)
    assert sent["sent"] is False
    assert "BASIS_LIVE_KEY" in sent["reason"]


def test_store_round_trip(tmp_path):
    store = Store(str(tmp_path / "s.sqlite3"))
    store.insert_decision({"ts": 1.0, "symbol": "BTC", "action": "BUY", "size_usd": 10.0,
                           "confidence": 0.5, "net_bps": 40.0, "price_usd": 59_000.0,
                           "approved": 1, "reasons": ["why", "because"]})
    rows = store.recent_decisions(5)
    assert rows[0]["reasons"] == ["why", "because"]
    store.set_state("limits", {"max_trade_usd": 55.0})
    assert store.get_state("limits")["max_trade_usd"] == 55.0
    store.insert_equity(1.0, 1000.0, 900.0, 100.0)
    assert store.equity_since(0.0)[0]["equity_usd"] == 1000.0
    store.close()


def test_settings_survive_a_restart(tmp_path):
    path = str(tmp_path / "s2.sqlite3")
    store = Store(path)
    store.set_state("limits", {"max_trade_usd": 33.0, "min_net_edge_bps": 30.0})
    store.close()
    again = Store(path)
    assert json.loads(json.dumps(again.get_state("limits")))["max_trade_usd"] == 33.0
    again.close()


def test_oracle_calldata_shape():
    from basis.oracle import SEL_PUBLISH, asset_id, encode_publish

    assert SEL_PUBLISH.hex() == __import__("basis.keccak", fromlist=["selector"]).selector(
        "publish(bytes32,int256,int256,uint256,uint256,uint256,uint64,uint64)").hex()
    data = encode_publish(asset=asset_id("BTC"), gross_bps=115.1, net_bps=41.0,
                          krw_price=81_264_000, fair_usd=60_062.08, dex_exec_usd=59_378.90,
                          observed_at=1_795_799_000, block=30_726_000)
    assert data.startswith("0x")
    assert len(data) == 2 + 8 + 8 * 64
    negative = encode_publish(asset=asset_id("BTC"), gross_bps=-56.0, net_bps=-90.0,
                              krw_price=1, fair_usd=1.0, dex_exec_usd=1.0,
                              observed_at=1, block=1)
    # int256 negative values are two's complement, never a shorter word
    assert len(negative) == len(data)
