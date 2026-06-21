"""
Technical indicators used by the strategies.

Pure pandas/numpy - no MT5 dependency, so these (and everything built on top
of them: strategies.py, backtest.py) can run and be unit-tested without a
live MT5 terminal connection.
"""

import pandas as pd
import numpy as np


def ema(series: pd.Series, period: int) -> pd.Series:
    return series.ewm(span=period, adjust=False).mean()


def atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """Average True Range. df needs columns: high, low, close."""
    high, low, close = df["high"], df["low"], df["close"]
    prev_close = close.shift(1)
    tr = pd.concat([
        high - low,
        (high - prev_close).abs(),
        (low - prev_close).abs(),
    ], axis=1).max(axis=1)
    return tr.ewm(span=period, adjust=False).mean()


def zscore(series: pd.Series, period: int = 20) -> pd.Series:
    """Rolling z-score of price relative to its own moving average -
    the core signal for the mean reversion strategy."""
    ma = series.rolling(period).mean()
    std = series.rolling(period).std(ddof=0)
    return (series - ma) / std.replace(0, np.nan)


def rolling_ma(series: pd.Series, period: int = 20) -> pd.Series:
    return series.rolling(period).mean()


def rsi(series: pd.Series, period: int = 14) -> pd.Series:
    delta = series.diff()
    gain = delta.clip(lower=0).ewm(com=period - 1, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(com=period - 1, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    return 100 - (100 / (1 + rs))


def donchian_high(series: pd.Series, period: int) -> pd.Series:
    return series.rolling(period).max()


def donchian_low(series: pd.Series, period: int) -> pd.Series:
    return series.rolling(period).min()


def resample_ohlc(df: pd.DataFrame, rule: str) -> pd.DataFrame:
    """Resample a finer-timeframe OHLC dataframe (needs a 'time' column) up to a
    higher timeframe. rule: pandas offset alias, e.g. '4h', '1D'. Bars are labeled
    by their CLOSE time, matching how MT5 timestamps its bars."""
    d = df.set_index("time")
    out = d.resample(rule, label="right", closed="right").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last"}
    ).dropna()
    return out.reset_index()


def htf_trend_direction(df: pd.DataFrame, rule: str, ema_fast: int = 20, ema_slow: int = 50) -> pd.Series:
    """Higher-timeframe trend direction ('long' / 'short' / None) for a multi-
    timeframe filter, aligned back onto df's own finer timeline. Uses only HTF
    bars that have ALREADY CLOSED as of each row's time (pd.merge_asof, backward) -
    no lookahead, even though the resample is recomputed on every call."""
    htf = resample_ohlc(df, rule)
    if len(htf) < ema_slow + 1:
        return pd.Series([None] * len(df), index=df.index)
    htf = htf.copy()
    htf["ema_f"] = ema(htf["close"], ema_fast)
    htf["ema_s"] = ema(htf["close"], ema_slow)
    htf["direction"] = None
    htf.loc[htf["ema_f"] > htf["ema_s"], "direction"] = "long"
    htf.loc[htf["ema_f"] < htf["ema_s"], "direction"] = "short"
    merged = pd.merge_asof(
        df[["time"]].sort_values("time"),
        htf[["time", "direction"]].sort_values("time"),
        on="time", direction="backward",
    )
    return merged["direction"]
