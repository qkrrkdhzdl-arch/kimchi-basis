import pytest

from basis.broker import PaperBroker
from basis.store import Store


@pytest.fixture()
def store(tmp_path):
    store = Store(str(tmp_path / "test.sqlite3"))
    yield store
    store.close()


def test_buy_charges_gas_and_moves_cash(store):
    broker = PaperBroker(store, starting_cash_usd=100.0)
    fill = broker.buy("BTC", 50.0, price=50_000.0, gas_usd=0.01, ts=1.0)
    assert fill["qty"] == pytest.approx(50.0 / 50_000.0)
    assert broker.cash_usd == pytest.approx(100.0 - 50.0 - 0.01)
    assert broker.positions["BTC"].qty == pytest.approx(50.0 / 50_000.0)
    assert broker.positions["BTC"].avg_cost_usd == pytest.approx(50_000.0)


def test_sell_realises_the_difference(store):
    broker = PaperBroker(store, starting_cash_usd=100.0)
    broker.buy("BTC", 50.0, price=50_000.0, gas_usd=0.0, ts=1.0)
    fill = broker.sell("BTC", broker.positions["BTC"].qty, price=55_000.0, gas_usd=0.01, ts=2.0)
    assert fill["realized_usd"] == pytest.approx(5.0 - 0.01)
    assert broker.positions["BTC"].qty == 0.0
    assert broker.cash_usd == pytest.approx(100.0 + 5.0 - 0.01)


def test_average_cost_across_two_buys(store):
    broker = PaperBroker(store, starting_cash_usd=200.0)
    broker.buy("ETH", 50.0, price=2_000.0, ts=1.0)
    broker.buy("ETH", 50.0, price=2_100.0, ts=2.0)
    qty = 50 / 2_000 + 50 / 2_100
    assert broker.positions["ETH"].qty == pytest.approx(qty)
    assert broker.positions["ETH"].avg_cost_usd == pytest.approx(100.0 / qty)


def test_restart_replays_the_ledger(store):
    broker = PaperBroker(store, starting_cash_usd=100.0)
    broker.buy("BTC", 40.0, price=50_000.0, gas_usd=0.01, ts=1.0)
    broker.sell("BTC", 0.0004, price=51_000.0, gas_usd=0.01, ts=2.0)
    replayed = PaperBroker(store, starting_cash_usd=100.0)
    assert replayed.cash_usd == pytest.approx(broker.cash_usd)
    assert replayed.positions["BTC"].qty == pytest.approx(broker.positions["BTC"].qty)


def test_cannot_sell_what_is_not_held(store):
    broker = PaperBroker(store, starting_cash_usd=100.0)
    with pytest.raises(ValueError):
        broker.sell("BTC", 1.0, price=50_000.0)


def test_equity_is_cash_plus_positions(store):
    broker = PaperBroker(store, starting_cash_usd=100.0)
    broker.buy("BTC", 50.0, price=50_000.0, gas_usd=0.0, ts=1.0)
    marks = {"BTC": 52_000.0}
    assert broker.equity_usd(marks) == pytest.approx(50.0 + 52.0)
    assert broker.unrealized(marks)["BTC"] == pytest.approx(2.0)
