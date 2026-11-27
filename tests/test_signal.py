import pytest

from basis.signal import SignalEngine


def engine_with(values, threshold=25.0, symbol="BTC"):
    signals = SignalEngine()
    for i, value in enumerate(values):
        signals.observe(symbol, value, ts=1_000.0 + i, dex_mid_usd=60_000 + i)
    return signals, signals.features(symbol, threshold)


def test_persistence_counts_time_above_the_floor():
    signals, features = engine_with([40, 45, 50, 10, 20, 30, 35, 60])
    assert features["samples"] == 8
    assert features["persistence"] == pytest.approx(6 / 8)


def test_short_history_reports_no_persistence():
    signals, features = engine_with([40, 45])
    assert features["persistence"] == 0.0
    assert features["samples"] == 2


def test_zscore_is_positive_when_the_gap_widens():
    signals, features = engine_with([10, 10, 10, 10, 10, 60])
    assert features["zscore"] > 1.5


def test_confidence_rewards_edge_persistence_and_depth():
    signals, features = engine_with([80] * 12)
    high, _ = signals.confidence(net_bps=80, min_net_bps=25, features=features,
                                 depth_usd=1000, size_usd=60, quote_age_s=1, max_age_s=20)
    low, _ = signals.confidence(net_bps=26, min_net_bps=25, features=features,
                                depth_usd=1000, size_usd=60, quote_age_s=1, max_age_s=20)
    assert high > low
    assert 0.0 <= low <= 1.0 and 0.0 <= high <= 1.0


def test_stale_quote_and_regime_kill_confidence():
    signals, features = engine_with([80] * 12)
    stale, notes = signals.confidence(net_bps=80, min_net_bps=25, features=features,
                                      depth_usd=1000, size_usd=60, quote_age_s=40, max_age_s=20)
    fresh, _ = signals.confidence(net_bps=80, min_net_bps=25, features=features,
                                  depth_usd=1000, size_usd=60, quote_age_s=1, max_age_s=20)
    assert stale < fresh
    blocked, blocked_notes = signals.confidence(net_bps=80, min_net_bps=25, features=features,
                                                depth_usd=1000, size_usd=60, quote_age_s=1,
                                                max_age_s=20, regime_ok=False)
    assert blocked == 0.0
    assert blocked_notes and "regime" in blocked_notes[0]


def test_thin_depth_lowers_confidence():
    signals, features = engine_with([80] * 12)
    rich, _ = signals.confidence(net_bps=80, min_net_bps=25, features=features,
                                 depth_usd=5000, size_usd=60, quote_age_s=1, max_age_s=20)
    thin, _ = signals.confidence(net_bps=80, min_net_bps=25, features=features,
                                 depth_usd=300, size_usd=60, quote_age_s=1, max_age_s=20)
    assert thin < rich
