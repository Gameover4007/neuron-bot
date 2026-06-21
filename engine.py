"""
Shared trading engine — the single source of truth for one bot iteration.

Both entry points use this so they can never drift apart again:
  - main.py  (run from a terminal, logs visible)
  - app.py   (desktop window via pywebview)

run_once() does everything for one tick: refresh equity, manage open
positions (break-even / trailing), push live chart bars to the dashboard,
look for new signals, filter them, and place orders with the adjustable
risk settings.
"""

import logging
from datetime import datetime

import pandas as pd

import broker
import risk
import state
import correlation
from config import (
    SYMBOLS, ATR_PERIOD, MAX_CONCURRENT_POSITIONS, DAILY_LOSS_LIMIT_PCT, ASSET_CLASS,
)
from strategies import build_strategy
from indicators import atr as atr_indicator

logger = logging.getLogger("engine")

# ── Engine state (persists across ticks within one process) ──────────────────
_last_seen_bar: dict[str, datetime] = {}
_price_history: dict[str, pd.Series] = {}          # key -> recent closes (correlation filter)
_mt5_to_key = {cfg.mt5_symbol: key for key, cfg in SYMBOLS.items()}
_best_price: dict[str, float] = {}                 # best price seen since entry (trailing)
_entry_atr: dict[str, float] = {}                  # ATR at entry bar (BE/trail anchor)


def _exposure_breakdown(open_dir_by_key: dict) -> dict:
    totals = {"Equities": 0, "Commodities": 0, "Crypto": 0}
    for key in open_dir_by_key:
        cls = ASSET_CLASS.get(key)
        if cls:
            totals[cls] += 1
    n = sum(totals.values())
    if n == 0:
        return {k: 0.0 for k in totals}
    return {k: round(100 * v / n, 1) for k, v in totals.items()}


def run_once():
    equity = broker.get_equity()
    state.update_equity(equity)

    snap = state.snapshot()
    if snap["equity_start_of_day"] and DAILY_LOSS_LIMIT_PCT:
        drawdown_pct = (snap["equity_start_of_day"] - equity) / snap["equity_start_of_day"]
        if drawdown_pct >= DAILY_LOSS_LIMIT_PCT:
            logger.warning("Daily loss limit hit (%.1f%%) – no new trades until restart", drawdown_pct * 100)
            return

    raw_positions = broker.get_open_positions()
    open_positions = {p.symbol: p for p in raw_positions}
    open_dir_by_key = {}
    for p in raw_positions:
        key = _mt5_to_key.get(p.symbol)
        if not key:
            continue
        side = broker.position_side(p)
        open_dir_by_key[key] = side

        # ── Break-even / trailing stop management ──────────────────────────
        atr_s = atr_indicator(
            broker.get_ohlc(p.symbol, SYMBOLS[key].timeframe, n_bars=50), ATR_PERIOD
        )
        atr_val = float(atr_s.iloc[-1]) if not atr_s.empty else 0.0
        if atr_val > 0:
            best = _best_price.get(key, p.price_current)
            best = max(best, p.price_current) if side == "long" else min(best, p.price_current)
            _best_price[key] = best

            if SYMBOLS[key].use_trailing:
                entry_atr = _entry_atr.get(key, atr_val)
                new_sl = risk.compute_new_sl(
                    side=side, entry=p.price_open, current_sl=p.sl,
                    best_price=best, atr=entry_atr,
                    be_trigger_r=SYMBOLS[key].be_trigger_r,
                    trail_start_r=SYMBOLS[key].trail_start_r,
                    trail_distance_r=SYMBOLS[key].trail_distance_r,
                )
                if new_sl is not None:
                    broker.modify_sl(p.ticket, p.symbol, new_sl)

    if len(open_positions) >= MAX_CONCURRENT_POSITIONS:
        return

    for key, cfg in SYMBOLS.items():
        if not state.is_symbol_enabled(key):
            continue
        try:
            df = broker.get_ohlc(cfg.mt5_symbol, cfg.timeframe, n_bars=1500)
        except RuntimeError as e:
            logger.warning("%s: %s", key, e)
            continue

        # Live chart bars for the dashboard (incl. the still-forming last bar)
        state.set_chart_bars(key, [
            {"t": str(r.time), "o": round(r.open, 4), "h": round(r.high, 4),
             "l": round(r.low, 4), "c": round(r.close, 4)}
            for r in df.tail(400).itertuples()
        ])

        closed_df = df.iloc[:-1]
        latest_bar_time = closed_df["time"].iloc[-1]
        _price_history[key] = closed_df["close"]

        atr_value = atr_indicator(closed_df, ATR_PERIOD).iloc[-1]
        last_price = closed_df["close"].iloc[-1]
        if pd.notna(atr_value) and atr_value > 0:
            state.set_symbol_metrics(key, last_price, atr_value, cfg.timeframe)

        if cfg.mt5_symbol in open_positions:
            pos = open_positions[cfg.mt5_symbol]
            side = broker.position_side(pos)
            state.set_position(key, side, pos.price_open, pos.sl, last_price, pos.profit, cfg.strategy)
        else:
            # position closed externally (TP/SL hit by broker) – reset tracking
            _best_price.pop(key, None)
            _entry_atr.pop(key, None)

        if _last_seen_bar.get(key) == latest_bar_time:
            continue
        _last_seen_bar[key] = latest_bar_time

        if cfg.mt5_symbol in open_positions:
            continue

        strategy = build_strategy(cfg.strategy, cfg.params)
        signal = strategy.generate_signal(closed_df)

        if signal is None:
            if hasattr(strategy, "watch_status"):
                w = strategy.watch_status(closed_df)
                state.set_watch(key, f"z={w['z']} - {w['confidence']}% to threshold") if w else state.clear_watch(key)
            continue

        if pd.isna(atr_value) or atr_value <= 0:
            logger.warning("%s: invalid ATR – signal skipped", key)
            continue

        block = correlation.check_correlation_block(key, signal.side, open_dir_by_key, _price_history)
        if block:
            msg = (f"{key} {signal.side} blocked – corr {block.correlation:.2f} "
                   f"with {block.against_symbol} ({block.side})")
            logger.info(msg)
            state.log_event(msg, kind="blocked")
            continue

        if not broker.is_market_open(cfg.mt5_symbol):
            logger.info("%s SIGNAL %s skipped – market closed", key, signal.side)
            state.log_event(f"{key} signal skipped – market closed", kind="blocked")
            continue

        rs = state.get_risk_settings()
        risk_amount = equity * rs["risk_pct_per_trade"]
        size = broker.calculate_lot_size(cfg.mt5_symbol, risk_amount, atr_value)
        stop = risk.hard_stop_price(signal.reference_price, signal.side,
                                    pct=signal.stop_distance_pct or rs["hard_stop_pct"])

        logger.info("%s SIGNAL %s (%s) | ref %.2f stop %.2f lot %.2f",
                    key, signal.side, signal.reason, signal.reference_price, stop, size)
        state.log_event(f"{key} {signal.side} opened – {signal.reason}", kind="entry")

        _entry_atr[key] = atr_value
        _best_price[key] = signal.reference_price
        broker.place_market_order(
            symbol=cfg.mt5_symbol, side=signal.side, size=size, stop_price=stop,
            take_profit=signal.target_price, comment=f"{key}-{cfg.strategy}",
        )

    state.set_correlation_status(correlation.group_status(open_dir_by_key, _price_history))
    state.set_exposure_breakdown(_exposure_breakdown(open_dir_by_key))
