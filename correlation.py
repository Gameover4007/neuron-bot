"""
Correlation filter - the piece shown in the reference screenshots:
"When S&P and Nasdaq are both long, no new risk-on trade is allowed."

Approach: configurable risk-on group (SPX/NDX/BTC by default). Before a new
trade opens, if another member of the group already holds a position in the
SAME direction, compute the rolling correlation of recent returns between
the two symbols. If it's above the threshold, block the new trade.

Note on accuracy: correlation is computed on the last `period` *closed bars*
of each symbol's own timeframe, aligned by position (not by timestamp).
That's fine for two symbols on the same timeframe (SPX/NDX, both M15) but
only an approximation across different timeframes (vs. BTC on H1) - good
enough for a personal filter, not for anything that needs to be exact.
"""

from dataclasses import dataclass
from typing import Optional
import pandas as pd

RISK_ON_GROUP = ["SPX", "NDX", "BTC"]
CORRELATION_THRESHOLD = 0.7
CORRELATION_LOOKBACK = 50


@dataclass
class CorrelationBlock:
    blocked_symbol: str
    against_symbol: str
    side: str
    correlation: float


def rolling_correlation(close_a: pd.Series, close_b: pd.Series, period: int = CORRELATION_LOOKBACK) -> float:
    ret_a = close_a.pct_change().dropna()
    ret_b = close_b.pct_change().dropna()
    n = min(len(ret_a), len(ret_b), period)
    if n < 10:
        return 0.0
    corr = ret_a.iloc[-n:].reset_index(drop=True).corr(ret_b.iloc[-n:].reset_index(drop=True))
    return float(corr) if pd.notna(corr) else 0.0


def check_correlation_block(candidate_key: str, candidate_side: str,
                             open_positions: dict, history: dict,
                             group: list = RISK_ON_GROUP,
                             threshold: float = CORRELATION_THRESHOLD) -> Optional[CorrelationBlock]:
    """
    candidate_key, candidate_side : the symbol/direction trying to open
    open_positions                : dict[key] -> 'long' | 'short' (currently open only)
    history                       : dict[key] -> pd.Series of closes
    Returns a CorrelationBlock if the trade should be rejected, else None.
    """
    if candidate_key not in group:
        return None

    for other_key in group:
        if other_key == candidate_key:
            continue
        if open_positions.get(other_key) != candidate_side:
            continue
        if candidate_key not in history or other_key not in history:
            continue
        corr = rolling_correlation(history[candidate_key], history[other_key])
        if corr >= threshold:
            return CorrelationBlock(candidate_key, other_key, candidate_side, corr)
    return None


def group_status(open_positions: dict, history: dict, group: list = RISK_ON_GROUP,
                  threshold: float = CORRELATION_THRESHOLD) -> list:
    """All pairwise correlations within the risk-on group, for the dashboard."""
    rows = []
    for i, a in enumerate(group):
        for b in group[i + 1:]:
            if a not in history or b not in history:
                continue
            corr = rolling_correlation(history[a], history[b])
            both_same_dir = (
                open_positions.get(a) is not None and open_positions.get(a) == open_positions.get(b)
            )
            rows.append({
                "pair": f"{a}+{b}",
                "correlation": round(corr, 2),
                "blocking": bool(both_same_dir and corr >= threshold),
                "direction": open_positions.get(a) if both_same_dir else None,
            })
    return rows
