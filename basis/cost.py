"""Cost model: what the visible gap has to clear before the agent is allowed to act.

A screen that shows a 1.8% premium is not showing a 1.8% trade. The agent pays
the pool fee on both legs, pays twice for gas, walks the book to its own size,
and leaves a margin for the quote going stale between decision and fill. Only the
remainder is an edge.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class CostBreakdown:
    size_usd: float
    entry_exec_usd: float
    exit_exec_usd: float
    entry_impact_bps: float
    exit_impact_bps: float
    gas_bps: float
    safety_bps: float
    bridge_bps: float
    total_bps: float
    net_bps: float
    components: dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return dict(self.__dict__)


def round_trip(
    *,
    entry_exec_usd: float,
    exit_value_usd: float,
    size_usd: float,
    entry_impact_bps: float,
    exit_impact_bps: float,
    gas_usd: float,
    safety_margin_bps: float,
    bridge_bps: float = 0.0,
) -> CostBreakdown:
    """Cost of buying at `entry_exec_usd` and getting out at `exit_value_usd`.

    `exit_value_usd` is the price the agent expects to realise per unit, already
    net of the pool fee and impact of the exit trade, so it is quoted the same
    way the entry price is: as an executable price, not a mid.
    """
    if entry_exec_usd <= 0 or size_usd <= 0:
        return CostBreakdown(size_usd, entry_exec_usd, exit_value_usd, entry_impact_bps,
                             exit_impact_bps, 0.0, safety_margin_bps, bridge_bps,
                             float("inf"), float("-inf"),
                             {"entry_impact_bps": entry_impact_bps, "exit_impact_bps": exit_impact_bps})

    gas_bps = (gas_usd * 2 / size_usd) * 10_000
    gross_bps = (exit_value_usd / entry_exec_usd - 1) * 10_000
    # Entry impact is already inside entry_exec_usd and exit impact is already
    # inside exit_value_usd, so each is counted once through those two prices.
    # What is charged on top is gas for both legs, the staleness margin and any
    # bridge leg. total_bps is the full drag, reported so the screen can show
    # "1,8% visible, 0,46% kept".
    net_bps = gross_bps - gas_bps - safety_margin_bps - bridge_bps
    total_bps = gross_bps - net_bps
    return CostBreakdown(
        size_usd=size_usd,
        entry_exec_usd=entry_exec_usd,
        exit_exec_usd=exit_value_usd,
        entry_impact_bps=entry_impact_bps,
        exit_impact_bps=exit_impact_bps,
        gas_bps=gas_bps,
        safety_bps=safety_margin_bps,
        bridge_bps=bridge_bps,
        total_bps=total_bps,
        net_bps=net_bps,
        components={
            "gross_bps": gross_bps,
            "entry_impact_bps": entry_impact_bps,
            "exit_impact_bps": exit_impact_bps,
            "gas_bps": gas_bps,
            "safety_margin_bps": safety_margin_bps,
            "bridge_bps": bridge_bps,
        },
    )


def position_size(
    *,
    equity_usd: float,
    risk_appetite: float,
    net_bps: float,
    min_net_edge_bps: float,
    max_trade_usd: float,
    max_position_usd: float,
    current_position_usd: float,
    depth_usd: float,
    max_pool_share_pct: float,
) -> float:
    """Three ceilings, whichever binds first: edge conviction, the limits, the pool."""
    if net_bps <= min_net_edge_bps:
        return 0.0
    conviction = min(1.0, (net_bps - min_net_edge_bps) / (min_net_edge_bps * 3))
    risk_budget = max(0.0, equity_usd) * 0.10 * max(0.0, min(1.0, risk_appetite))
    headroom = max(0.0, max_position_usd - current_position_usd)
    pool_ceiling = max(0.0, depth_usd) * max(0.0, max_pool_share_pct) / 100.0
    ceiling = min(max_trade_usd, headroom, pool_ceiling, risk_budget if risk_budget else max_trade_usd)
    return round(max(0.0, ceiling * conviction), 2)
