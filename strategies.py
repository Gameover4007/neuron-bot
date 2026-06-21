"""
Strategy implementations.

Each strategy consumes an OHLC DataFrame (columns: time, open, high, low,
close) for ONE symbol on its configured timeframe, and returns a Signal
based on the most recently CLOSED bar (the last row of the DataFrame you
pass in - callers are responsible for not including a still-forming bar).

main.py and backtest.py call generate_signal() and hand the result to
risk.py for sizing + the hard 1% stop loss.
"""

from dataclasses import dataclass
from typing import Optional, Literal
import pandas as pd

from indicators import ema, zscore, rsi, donchian_high, donchian_low, htf_trend_direction, atr
from config import HARD_STOP_PCT

Side = Literal["long", "short"]


@dataclass
class Signal:
    side: Side
    reason: str
    reference_price: float                 # close price that triggered the signal
    target_price: Optional[float] = None    # take-profit reference; None = no fixed TP (let it run)
    stop_distance_pct: Optional[float] = None  # fraction of entry price; None = use the global hard 1% stop


def _fixed_rr_target(entry: float, side: str, take_profit_r: Optional[float]) -> Optional[float]:
    """A fixed reward:risk target, expressed as a multiple of the hard 1% stop -
    e.g. take_profit_r=1.5 means the target sits 1.5x as far from entry as the
    stop. Phase-1 ('static SL/TP, no trailing') uses this for every strategy
    that doesn't otherwise have a natural target (momentum breakout, trend
    following) so all 5 symbols are directly comparable."""
    if not take_profit_r:
        return None
    dist = entry * HARD_STOP_PCT * take_profit_r
    return entry + dist if side == "long" else entry - dist


class MeanReversionStrategy:
    """SPX & NDX, M15. Bets on price snapping back to its N-period mean
    after an extreme deviation, measured as a z-score. Target = the mean
    itself. Stop = stop_target_ratio x the target distance (symmetric 1:1
    reward:risk by default), but never wider than the global hard 1%.

    Two entry modes:
    - require_confirmation=False (default): enter immediately the bar the
      z-score crosses entry_z. Simple, but back-tested with a fair (symmetric)
      stop/target this came out close to a coin flip - it can mean entering
      right as the adverse move is strongest, before any reversion starts.
    - require_confirmation=True: wait for the z-score to have been beyond
      entry_z within the last confirmation_lookback bars, AND for the CURRENT
      bar to show it moving back toward zero (the reversal actually starting)
      before entering. Enters later/closer to the turn, at the cost of fewer
      signals and sometimes a worse price if the move keeps going initially.
    """

    def __init__(self, ma_period: int = 20, entry_z: float = 1.8, stop_target_ratio: float = 1.0,
                 require_confirmation: bool = False, confirmation_lookback: int = 3,
                 only_side: Optional[Side] = None,
                 htf_rule: Optional[str] = None, htf_ema_fast: int = 20, htf_ema_slow: int = 50,
                 rsi_period: int = 14, rsi_oversold: float = 40.0, rsi_overbought: float = 60.0):
        self.ma_period = ma_period
        self.entry_z = entry_z
        self.stop_target_ratio = stop_target_ratio
        self.require_confirmation = require_confirmation
        self.confirmation_lookback = max(1, confirmation_lookback)
        self.only_side = only_side
        self.htf_rule = htf_rule
        self.htf_ema_fast = htf_ema_fast
        self.htf_ema_slow = htf_ema_slow
        self.rsi_period = rsi_period
        self.rsi_oversold = rsi_oversold    # long only when RSI < this level
        self.rsi_overbought = rsi_overbought  # short only when RSI > this level

    def generate_signal(self, df: pd.DataFrame) -> Optional[Signal]:
        min_len = self.ma_period + max(self.rsi_period,
                                       self.confirmation_lookback + 2 if self.require_confirmation else 1)
        if len(df) < min_len:
            return None
        close = df["close"]
        z = zscore(close, self.ma_period)
        ma = close.rolling(self.ma_period).mean()
        z_now, price_now, ma_now = z.iloc[-1], close.iloc[-1], ma.iloc[-1]
        rsi_now = rsi(close, self.rsi_period).iloc[-1]
        if pd.isna(z_now) or pd.isna(rsi_now):
            return None

        side, reason = None, None
        if not self.require_confirmation:
            if z_now <= -self.entry_z:
                side, reason = "long", f"{abs(z_now):.2f}sigma below {self.ma_period}-period MA"
            elif z_now >= self.entry_z:
                side, reason = "short", f"{z_now:.2f}sigma above {self.ma_period}-period MA"
        else:
            z_prev = z.iloc[-2]
            if pd.isna(z_prev):
                return None
            window = z.iloc[-(self.confirmation_lookback + 1):-1]
            reached_long_extreme = (window <= -self.entry_z).any()
            reached_short_extreme = (window >= self.entry_z).any()
            # require the reversal to have started (z moving back toward 0) but not have
            # already fully crossed back past the mean - we want to catch the turn, not chase it
            if reached_long_extreme and z_now > z_prev and z_now < 0:
                side = "long"
                reason = f"reversal confirmed after {self.entry_z}sigma+ extreme (z now {z_now:.2f}, rising)"
            elif reached_short_extreme and z_now < z_prev and z_now > 0:
                side = "short"
                reason = f"reversal confirmed after {self.entry_z}sigma+ extreme (z now {z_now:.2f}, falling)"

        if side is None:
            return None
        if self.only_side is not None and side != self.only_side:
            return None

        # RSI confirmation: for longs require RSI to be in oversold territory,
        # for shorts require overbought — avoids entering counter-trend moves that
        # have not yet exhausted momentum.
        if side == "long" and rsi_now >= self.rsi_oversold:
            return None
        if side == "short" and rsi_now <= self.rsi_overbought:
            return None

        # HTF filter: only trade when the higher-timeframe trend agrees with the reversion side.
        # For a long (buying a dip), the HTF should be in an uptrend — we're buying WITH the
        # bigger trend, not trying to catch every reversion regardless of context.
        if self.htf_rule:
            htf_dir = htf_trend_direction(df, self.htf_rule, self.htf_ema_fast, self.htf_ema_slow).iloc[-1]
            if htf_dir != side:
                return None

        target_distance = abs(price_now - ma_now)
        stop_distance = min(target_distance * self.stop_target_ratio, price_now * HARD_STOP_PCT)
        stop_distance_pct = stop_distance / price_now if price_now else HARD_STOP_PCT
        return Signal(side, reason, price_now, ma_now, stop_distance_pct)

    def watch_status(self, df: pd.DataFrame) -> Optional[dict]:
        """Dashboard-only: a 'no signal yet, but watching' indicator, shown
        once price is at least 30% of the way toward the entry threshold."""
        if len(df) < self.ma_period + 1:
            return None
        z_now = zscore(df["close"], self.ma_period).iloc[-1]
        if pd.isna(z_now) or abs(z_now) >= self.entry_z:
            return None
        confidence = round(100 * abs(z_now) / self.entry_z)
        if confidence < 30:
            return None
        return {"z": round(float(z_now), 2), "confidence": confidence}


class TrendPullbackStrategy:
    """SPX & NDX, M15. Buys pullbacks to the M15 EMA in an H1 uptrend.

    Setup: H1 EMA fast > EMA slow (trend confirmed on higher timeframe) AND
    M15 price pulls below the M15 EMA, then the current bar closes back above it.
    That crossback signals the pullback is over and the trend is resuming.

    Stop is ATR-based (not MA-distance), so it adapts to current volatility.
    Target is a fixed R-multiple of the stop distance.
    """

    def __init__(self, ema_period: int = 20, take_profit_r: float = 2.0,
                 atr_period: int = 14, atr_stop_multiplier: float = 1.0,
                 htf_rule: str = "1h", htf_ema_fast: int = 20, htf_ema_slow: int = 50,
                 min_pullback_bars: int = 2):
        self.ema_period = ema_period
        self.take_profit_r = take_profit_r
        self.atr_period = atr_period
        self.atr_stop_multiplier = atr_stop_multiplier
        self.htf_rule = htf_rule
        self.htf_ema_fast = htf_ema_fast
        self.htf_ema_slow = htf_ema_slow
        self.min_pullback_bars = min_pullback_bars  # price must stay below EMA for this many bars

    def generate_signal(self, df: pd.DataFrame) -> Optional[Signal]:
        needed = max(self.ema_period, self.atr_period) + self.min_pullback_bars + 2
        if len(df) < needed:
            return None

        close = df["close"]
        ema_m15 = ema(close, self.ema_period)
        atr_val = atr(df, self.atr_period).iloc[-1]
        price_now = close.iloc[-1]
        ema_now = ema_m15.iloc[-1]

        if pd.isna(ema_now) or pd.isna(atr_val) or atr_val <= 0:
            return None

        # Current bar must close back above the EMA (crossback = trend resuming)
        if price_now <= ema_now:
            return None

        # The previous min_pullback_bars bars must ALL have closed below the EMA —
        # this rules out random 1-bar dips and requires a genuine multi-bar pullback
        lookback = close.iloc[-(self.min_pullback_bars + 1):-1]
        ema_lookback = ema_m15.iloc[-(self.min_pullback_bars + 1):-1]
        if not (lookback < ema_lookback).all():
            return None

        # Higher-timeframe must confirm the uptrend
        htf_dir = htf_trend_direction(df, self.htf_rule, self.htf_ema_fast, self.htf_ema_slow).iloc[-1]
        if htf_dir != "long":
            return None

        stop_distance = self.atr_stop_multiplier * atr_val
        target = price_now + self.take_profit_r * stop_distance
        return Signal("long",
                      f"M15 EMA{self.ema_period} crossback after {self.min_pullback_bars}+ bar pullback in H1 uptrend",
                      price_now, target,
                      stop_distance_pct=stop_distance / price_now)


class MomentumBreakoutStrategy:
    """BTC, H1. Trend filter (EMA fast vs EMA slow) + N-bar Donchian
    breakout. Only takes breakouts that agree with the prevailing trend
    ('ride the trend'). Phase 1: fixed take_profit_r target instead of
    letting it run, so it's directly comparable to the other strategies.
    Optional htf_rule adds a higher-timeframe trend filter (e.g. '4h')."""

    def __init__(self, ema_fast: int = 20, ema_slow: int = 50, breakout_lookback: int = 20,
                 take_profit_r: Optional[float] = 1.5, htf_rule: Optional[str] = None,
                 htf_ema_fast: int = 20, htf_ema_slow: int = 50):
        self.ema_fast = ema_fast
        self.ema_slow = ema_slow
        self.lookback = breakout_lookback
        self.take_profit_r = take_profit_r
        self.htf_rule = htf_rule
        self.htf_ema_fast = htf_ema_fast
        self.htf_ema_slow = htf_ema_slow

    def generate_signal(self, df: pd.DataFrame) -> Optional[Signal]:
        needed = max(self.ema_slow, self.lookback) + 1
        if len(df) < needed:
            return None
        close = df["close"]
        ema_f = ema(close, self.ema_fast)
        ema_s = ema(close, self.ema_slow)
        # breakout level computed on bars BEFORE the current one (no lookahead)
        hh = donchian_high(close.shift(1), self.lookback)
        ll = donchian_low(close.shift(1), self.lookback)

        price_now = close.iloc[-1]
        ema_f_now, ema_s_now = ema_f.iloc[-1], ema_s.iloc[-1]
        hh_now, ll_now = hh.iloc[-1], ll.iloc[-1]
        if pd.isna(hh_now) or pd.isna(ema_s_now):
            return None

        side, reason = None, None
        if price_now > hh_now and ema_f_now > ema_s_now:
            side = "long"
            reason = f"breakout above {self.lookback}-bar high, EMA{self.ema_fast}>EMA{self.ema_slow}"
        elif price_now < ll_now and ema_f_now < ema_s_now:
            side = "short"
            reason = f"breakdown below {self.lookback}-bar low, EMA{self.ema_fast}<EMA{self.ema_slow}"
        if side is None:
            return None

        if self.htf_rule:
            htf_dir = htf_trend_direction(df, self.htf_rule, self.htf_ema_fast, self.htf_ema_slow).iloc[-1]
            if htf_dir != side:
                return None   # higher-timeframe trend disagrees (or not enough HTF history yet)
            reason += f", HTF({self.htf_rule}) agrees"

        target = _fixed_rr_target(price_now, side, self.take_profit_r)
        return Signal(side, reason, price_now, target)


class TrendFollowingStrategy:
    """Gold & Oil. Classic EMA fast/slow crossover, fires once on the bar
    where the cross happens. Phase 1: fixed take_profit_r target instead of
    an open-ended ride, so it's directly comparable to the other strategies.
    Optional htf_rule adds a higher-timeframe trend filter (e.g. '4h') -
    this is what turns it from "trade the crossover on whatever timeframe
    it's given" into a day-trading setup: entry trigger on a fast timeframe
    (e.g. M15), only taken when it agrees with the slower timeframe's trend."""

    def __init__(self, ema_fast: int = 20, ema_slow: int = 50,
                 take_profit_r: Optional[float] = 1.5, htf_rule: Optional[str] = None,
                 htf_ema_fast: int = 20, htf_ema_slow: int = 50):
        self.ema_fast = ema_fast
        self.ema_slow = ema_slow
        self.take_profit_r = take_profit_r
        self.htf_rule = htf_rule
        self.htf_ema_fast = htf_ema_fast
        self.htf_ema_slow = htf_ema_slow

    def generate_signal(self, df: pd.DataFrame) -> Optional[Signal]:
        if len(df) < self.ema_slow + 2:
            return None
        close = df["close"]
        ema_f = ema(close, self.ema_fast)
        ema_s = ema(close, self.ema_slow)

        f_now, s_now = ema_f.iloc[-1], ema_s.iloc[-1]
        f_prev, s_prev = ema_f.iloc[-2], ema_s.iloc[-2]
        price_now = close.iloc[-1]
        if pd.isna(s_prev):
            return None

        crossed_up = f_prev <= s_prev and f_now > s_now
        crossed_down = f_prev >= s_prev and f_now < s_now

        side, reason = None, None
        if crossed_up:
            side, reason = "long", f"EMA{self.ema_fast} crossed above EMA{self.ema_slow}"
        elif crossed_down:
            side, reason = "short", f"EMA{self.ema_fast} crossed below EMA{self.ema_slow}"
        if side is None:
            return None

        if self.htf_rule:
            htf_dir = htf_trend_direction(df, self.htf_rule, self.htf_ema_fast, self.htf_ema_slow).iloc[-1]
            if htf_dir != side:
                return None   # higher-timeframe trend disagrees (or not enough HTF history yet)
            reason += f", HTF({self.htf_rule}) agrees"

        target = _fixed_rr_target(price_now, side, self.take_profit_r)
        return Signal(side, reason, price_now, target)


def build_strategy(strategy_name: str, params: dict):
    if strategy_name == "mean_reversion":
        return MeanReversionStrategy(**params)
    if strategy_name == "trend_pullback":
        return TrendPullbackStrategy(**params)
    if strategy_name == "momentum_breakout":
        return MomentumBreakoutStrategy(**params)
    if strategy_name == "trend_following":
        return TrendFollowingStrategy(**params)
    raise ValueError(f"unknown strategy: {strategy_name}")
