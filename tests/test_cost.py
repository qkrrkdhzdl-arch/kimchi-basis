import pytest

from basis.cost import position_size, round_trip


def test_round_trip_charges_gas_and_margin_once():
    costs = round_trip(entry_exec_usd=60_000.0, exit_value_usd=60_060.0, size_usd=50.0,
                       entry_impact_bps=30.0, exit_impact_bps=30.0, gas_usd=0.01,
                       safety_margin_bps=15.0)
    assert costs.components["gross_bps"] == pytest.approx(10.0, abs=1e-9)
    # 0.02 USD of gas on 50 USD is 4 bps
    assert costs.gas_bps == pytest.approx(4.0)
    assert costs.net_bps == pytest.approx(10.0 - 4.0 - 15.0)
    assert costs.total_bps == pytest.approx(19.0)


def test_round_trip_refuses_zero_size():
    costs = round_trip(entry_exec_usd=60_000.0, exit_value_usd=60_000.0, size_usd=0.0,
                       entry_impact_bps=0.0, exit_impact_bps=0.0, gas_usd=0.0,
                       safety_margin_bps=15.0)
    assert costs.net_bps == float("-inf")


def test_gas_bites_harder_on_small_orders():
    small = round_trip(entry_exec_usd=100.0, exit_value_usd=100.1, size_usd=10.0,
                       entry_impact_bps=0.0, exit_impact_bps=0.0, gas_usd=0.05,
                       safety_margin_bps=0.0)
    large = round_trip(entry_exec_usd=100.0, exit_value_usd=100.1, size_usd=1000.0,
                       entry_impact_bps=0.0, exit_impact_bps=0.0, gas_usd=0.05,
                       safety_margin_bps=0.0)
    assert small.gas_bps > large.gas_bps * 90


def test_position_size_respects_every_ceiling():
    common = dict(equity_usd=1000.0, risk_appetite=1.0, net_bps=100.0,
                  min_net_edge_bps=25.0, max_position_usd=500.0,
                  current_position_usd=0.0, depth_usd=1000.0, max_pool_share_pct=20.0)
    assert position_size(max_trade_usd=60.0, **common) <= 60.0
    assert position_size(max_trade_usd=500.0, **common) <= 100.0  # 10% of equity at full appetite
    assert position_size(max_trade_usd=500.0, **{**common, "depth_usd": 100.0}) <= 20.0
    assert position_size(max_trade_usd=500.0, **{**common, "current_position_usd": 480.0}) <= 20.0


def test_position_size_zero_below_floor():
    size = position_size(equity_usd=1000.0, risk_appetite=1.0, net_bps=20.0,
                         min_net_edge_bps=25.0, max_trade_usd=60.0, max_position_usd=200.0,
                         current_position_usd=0.0, depth_usd=1000.0, max_pool_share_pct=20.0)
    assert size == 0.0


def test_position_size_grows_with_edge():
    def size(edge):
        return position_size(equity_usd=5000.0, risk_appetite=1.0, net_bps=edge,
                             min_net_edge_bps=25.0, max_trade_usd=1000.0,
                             max_position_usd=5000.0, current_position_usd=0.0,
                             depth_usd=100_000.0, max_pool_share_pct=20.0)
    assert size(30) < size(60) < size(120)
