"""
Position sizing and stop-loss calculation.

Two INDEPENDENT rules by design - this is exactly what you asked for, and
it mirrors how the reference dashboard behaves:

1. STOP  -> every trade gets a hard stop at exactly HARD_STOP_PCT (1%) away
   from entry, no exceptions, regardless of the instrument's volatility.
   This is the actual protective order sent to the broker.

2. SIZE  -> scaled by the instrument's current ATR (volatility-adjusted),
   so that a price move of one ATR costs you roughly RISK_PCT_PER_TRADE of
   equity on every symbol - a calm symbol (tight ATR, e.g. Gold) gets a
   bigger position than a wild one (wide ATR, e.g. Bitcoin) for the same
   dollar risk. The hard 1% stop and the ATR-sizing distance are usually
   NOT the same number - that's expected, not a bug.
"""

from dataclasses import dataclass
from config import RISK_PCT_PER_TRADE, HARD_STOP_PCT, BREAKEVEN_TRIGGER_R, TRAIL_START_R, TRAIL_DISTANCE_R


@dataclass
class TradePlan:
    side: str
    entry_price: float
    stop_price: float
    size: float          # lots / shares / contracts, instrument-dependent
    risk_amount: float    # $ risked at one-ATR distance (the sizing basis)


def hard_stop_price(entry_price: float, side: str, pct: float = HARD_STOP_PCT) -> float:
    """The fixed 1% protective stop. Always this distance, never ATR-scaled."""
    if side == "long":
        return entry_price * (1 - pct)
    return entry_price * (1 + pct)


def position_size(equity: float, atr_value: float, contract_value_per_unit: float = 1.0,
                   risk_pct: float = RISK_PCT_PER_TRADE) -> float:
    """
    Simplified, broker-agnostic sizing formula - used by backtest.py.
    For LIVE trading, use broker.calculate_lot_size() instead, which pulls
    the real tick value/step from MT5 (much more accurate across indices,
    FX, metals and crypto CFDs that all have different contract specs).

    equity                    current account equity, account currency
    atr_value                 ATR of the instrument, in price terms
    contract_value_per_unit   $ P/L per 1.0 price-unit move, per 1 unit/lot/share
    risk_pct                  fraction of equity to risk if price moves 1 ATR
    """
    if atr_value is None or atr_value <= 0:
        return 0.0
    risk_amount = equity * risk_pct
    size = risk_amount / (atr_value * contract_value_per_unit)
    return max(size, 0.0)


def compute_new_sl(
    side: str,
    entry: float,
    current_sl: float,
    best_price: float,   # highest high seen (long) or lowest low seen (short) since entry
    atr: float,
    be_trigger_r: float = BREAKEVEN_TRIGGER_R,
    trail_start_r: float | None = TRAIL_START_R,
    trail_distance_r: float | None = TRAIL_DISTANCE_R,
) -> float | None:
    """
    Returns a tighter SL value if break-even or trailing logic wants to move it,
    or None if no update is needed. Never moves SL *away* from entry.

    Stages (applied in order of priority):
      1. Trailing: if price reached trail_start_r × ATR in profit, SL trails at
         trail_distance_r × ATR behind the best price seen.
      2. Break-even: if price reached be_trigger_r × ATR in profit, SL moves to
         entry (only if not already at or past entry).
    """
    if atr <= 0:
        return None

    profit_dist = (best_price - entry) if side == "long" else (entry - best_price)

    # Stage 1: trailing stop (higher priority than BE)
    if trail_start_r is not None and trail_distance_r is not None:
        if profit_dist >= trail_start_r * atr:
            trail_sl = (best_price - trail_distance_r * atr if side == "long"
                        else best_price + trail_distance_r * atr)
            # only move SL in the profitable direction
            if side == "long" and trail_sl > current_sl:
                return round(trail_sl, 5)
            if side == "short" and trail_sl < current_sl:
                return round(trail_sl, 5)
            return None

    # Stage 2: break-even
    if be_trigger_r is not None:
        if profit_dist >= be_trigger_r * atr:
            be_sl = entry
            if side == "long" and be_sl > current_sl:
                return round(be_sl, 5)
            if side == "short" and be_sl < current_sl:
                return round(be_sl, 5)

    return None


def position_size_by_stop(equity: float, stop_distance: float,
                          contract_value_per_unit: float = 1.0,
                          risk_pct: float = RISK_PCT_PER_TRADE) -> float:
    """
    Size the position off the ACTUAL stop distance so every trade risks exactly
    risk_pct of equity if the stop is hit — regardless of instrument.

    This fixes the drawdown problem caused by position_size() (which sizes off
    ATR independently of the stop): when ATR and the real stop distance diverge,
    the dollar loss on a stop-out can be several times the intended risk_pct.
    Here loss-on-stop = size × stop_distance × cvpu = risk_pct × equity, by construction.

    stop_distance   |entry - stop| in price terms (must be > 0)
    """
    if stop_distance is None or stop_distance <= 0:
        return 0.0
    risk_amount = equity * risk_pct
    size = risk_amount / (stop_distance * contract_value_per_unit)
    return max(size, 0.0)


def build_trade_plan(side: str, entry_price: float, atr_value: float, equity: float,
                      contract_value_per_unit: float = 1.0) -> TradePlan:
    stop = hard_stop_price(entry_price, side)
    size = position_size(equity, atr_value, contract_value_per_unit)
    risk_amount = equity * RISK_PCT_PER_TRADE
    return TradePlan(side=side, entry_price=entry_price, stop_price=stop, size=size, risk_amount=risk_amount)
