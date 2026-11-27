"""Turning one observation into a judged signal.

Two things separate a signal from a number on a screen: whether the gap has been
there long enough to be a gap and not a print, and how much of it survives the
costs. Both are computed here and shown to the reader as separate numbers instead
of one confidence score with no explanation.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field


@dataclass
class Signal:
    symbol: str
    ts: float
    gross_bps: float
    net_bps: float
    confidence: float
    features: dict[str, float] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return dict(self.__dict__)


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _stdev(values: list[float]) -> float:
    if len(values) < 2:
        return 0.0
    m = _mean(values)
    return math.sqrt(sum((v - m) ** 2 for v in values) / (len(values) - 1))


class SignalEngine:
    """Rolling statistics per symbol, in memory, cheap enough to run every second."""

    def __init__(self, window: int = 60, persistence_window: int = 20, min_samples: int = 5):
        self.window = window
        self.persistence_window = persistence_window
        self.min_samples = min_samples
        self.history: dict[str, deque[tuple[float, float]]] = {}
        self.prices: dict[str, deque[float]] = {}

    def observe(self, symbol: str, gross_bps: float, ts: float, dex_mid_usd: float = 0.0) -> None:
        window = self.history.setdefault(symbol, deque(maxlen=self.window))
        window.append((ts, gross_bps))
        prices = self.prices.setdefault(symbol, deque(maxlen=self.window))
        prices.append(dex_mid_usd)

    def features(self, symbol: str, threshold_bps: float) -> dict[str, float]:
        window = self.history.get(symbol, deque())
        values = [v for _, v in window]
        if len(values) < self.min_samples:
            return {"samples": float(len(values)), "persistence": 0.0, "zscore": 0.0,
                    "mean_bps": _mean(values), "vol_bps": _stdev(values), "price_vol_bps": 0.0}

        recent = values[-self.persistence_window:]
        persistence = sum(1 for v in recent if v >= threshold_bps) / len(recent)
        vol = _stdev(values)
        z = (values[-1] - _mean(values)) / vol if vol > 0 else 0.0

        prices = [p for p in self.prices.get(symbol, deque()) if p > 0]
        price_vol = 0.0
        if len(prices) >= 3:
            returns = [(prices[i] / prices[i - 1] - 1) for i in range(1, len(prices)) if prices[i - 1] > 0]
            price_vol = _stdev(returns) * 10_000

        return {
            "samples": float(len(values)),
            "persistence": persistence,
            "zscore": z,
            "mean_bps": _mean(values),
            "vol_bps": vol,
            "price_vol_bps": price_vol,
        }

    def confidence(self, *, net_bps: float, min_net_bps: float, features: dict[str, float],
                   depth_usd: float, size_usd: float, quote_age_s: float, max_age_s: float,
                   regime_ok: bool = True) -> tuple[float, list[str]]:
        """Readable weighting: edge, persistence, depth headroom, freshness.

        Weights are fixed and visible on purpose. A model that cannot explain why
        it sized a trade is a liability in a market that moves while you sleep.
        """
        notes: list[str] = []
        edge = max(0.0, net_bps)
        edge_score = min(1.0, edge / max(1e-9, min_net_bps * 2))
        persistence = features.get("persistence", 0.0)
        depth_score = min(1.0, (depth_usd * 0.02) / size_usd) if size_usd > 0 else 0.0
        freshness = max(0.0, 1.0 - quote_age_s / max_age_s) if max_age_s > 0 else 0.0

        score = 0.40 * edge_score + 0.30 * persistence + 0.20 * depth_score + 0.10 * freshness
        if not regime_ok:
            score *= 0.0
            notes.append("regime filter blocked: Korean book below the on-chain bid")
        elif edge_score < 0.25:
            notes.append("edge thin against cost")
        if features.get("samples", 0) < self.min_samples:
            score *= 0.5
            notes.append("not enough samples for persistence yet")
        if features.get("price_vol_bps", 0.0) > 150:
            score *= 0.8
            notes.append("high short-term volatility, sizing down")
        return max(0.0, min(1.0, score)), notes
