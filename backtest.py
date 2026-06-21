"""
Lightweight single-symbol backtester for the three strategies. No MT5
dependency - reads historical OHLC from a CSV, so it runs anywhere.

Usage:
    python backtest.py --symbol SPX --csv data/spx_m15.csv --equity 10000

CSV must have columns: time, open, high, low, close  (volume is ignored).
Export this from MT5 (chart -> right-click -> "Save as" / your existing
NexusQuant data pipeline works too, just point --csv at the file).

Notes on realism:
  - Signals are computed strictly on bars BEFORE the entry bar (no lookahead).
  - Entry happens at the OPEN of the bar after the signal bar closes.
  - Exit checks the stop (and target, for mean reversion) against each
    subsequent bar's high/low - if both could have been hit in the same
    bar, the stop is assumed to hit first (conservative).
  - contract_value_per_unit defaults to 1.0 (1 "unit" = 1 point of P&L per
    1.0 price move). Override it per instrument with --contract-value if
    you want $-accurate results (check your broker's contract specs).
"""

import argparse
import pandas as pd
import numpy as np

from config import SYMBOLS
from strategies import build_strategy
from indicators import atr as atr_indicator
import risk


def load_data(csv_path: str) -> pd.DataFrame:
    df = pd.read_csv(csv_path, parse_dates=["time"])
    df = df.sort_values("time").reset_index(drop=True)
    required = {"time", "open", "high", "low", "close"}
    missing = required - set(df.columns)
    if missing:
        raise ValueError(f"CSV missing columns: {missing}")
    return df


_DISABLED = object()   # sentinel: explicitly disable BE/trailing (distinct from "use default")

def backtest_symbol(df: pd.DataFrame, strategy_name: str, params: dict,
                     starting_equity: float = 10_000.0, atr_period: int = 14,
                     contract_value_per_unit: float = 1.0,
                     be_trigger_r=_DISABLED,
                     trail_start_r=_DISABLED,
                     trail_distance_r=_DISABLED,
                     stop_based_sizing: bool = True) -> dict:
    from config import BREAKEVEN_TRIGGER_R, TRAIL_START_R, TRAIL_DISTANCE_R
    # _DISABLED sentinel → use config default; None → feature disabled; float → custom value
    _be_r = BREAKEVEN_TRIGGER_R if be_trigger_r   is _DISABLED else be_trigger_r
    _tr_s = TRAIL_START_R       if trail_start_r  is _DISABLED else trail_start_r
    _tr_d = TRAIL_DISTANCE_R    if trail_distance_r is _DISABLED else trail_distance_r

    strategy = build_strategy(strategy_name, params)
    atr_series = atr_indicator(df, atr_period)

    equity = starting_equity
    equity_curve = [equity]
    trades = []
    position = None  # dict: side, entry_price, stop, target, size, entry_idx, atr_at_entry, best_price
    ambiguous_exits = 0   # both stop AND target reachable within the same bar - OHLC data can't
                           # tell us which hit first, so we conservatively assume the stop won;
                           # this counter shows how often that assumption is actually doing work

    # warm-up: strategies with an htf_rule resample this data up to a slower
    # timeframe and need ~ema_slow bars of THAT timeframe before they're valid -
    # e.g. a '4h' filter from M15 data needs ~50*16=800 M15 bars. Strategies
    # without an htf_rule (mean reversion, or htf disabled) don't pay that cost -
    # matters for sweep.py, where smaller train/test splits need every bar.
    base_needed = max(atr_period, params.get("ma_period", 0), params.get("ema_slow", 0),
                       params.get("breakout_lookback", 0)) + 60
    min_bars = max(base_needed, 900) if params.get("htf_rule") else base_needed

    for i in range(min_bars, len(df)):
        bar = df.iloc[i]

        # 1) manage an open position using this bar's range
        if position is not None:
            # update best price seen and apply break-even / trailing
            if position["side"] == "long":
                position["best_price"] = max(position["best_price"], bar["high"])
            else:
                position["best_price"] = min(position["best_price"], bar["low"])

            new_sl = risk.compute_new_sl(
                side=position["side"],
                entry=position["entry_price"],
                current_sl=position["stop"],
                best_price=position["best_price"],
                atr=position["atr_at_entry"],
                be_trigger_r=_be_r,
                trail_start_r=_tr_s,
                trail_distance_r=_tr_d,
            )
            if new_sl is not None:
                position["stop"] = new_sl

            if position["side"] == "long":
                hit_stop = bar["low"] <= position["stop"]
                hit_target = position["target"] is not None and bar["high"] >= position["target"]
            else:
                hit_stop = bar["high"] >= position["stop"]
                hit_target = position["target"] is not None and bar["low"] <= position["target"]

            ambiguous = hit_stop and hit_target
            if ambiguous:
                ambiguous_exits += 1

            exit_price = None
            if hit_stop:
                exit_price = position["stop"]          # stop assumed to hit first if both trigger
            elif hit_target:
                exit_price = position["target"]

            if exit_price is not None:
                pnl = (exit_price - position["entry_price"]) * position["size"] * contract_value_per_unit
                if position["side"] == "short":
                    pnl = -pnl
                equity += pnl
                trades.append({**position, "exit_price": exit_price, "exit_idx": i, "pnl": pnl,
                                "ambiguous_exit": ambiguous})
                position = None

        # 2) look for a new signal, strictly on historical bars up to i-1
        if position is None:
            window = df.iloc[:i]
            signal = strategy.generate_signal(window)
            if signal is not None:
                atr_val = atr_series.iloc[i - 1]
                if pd.notna(atr_val) and atr_val > 0:
                    entry_price = bar["open"]   # enter on the open of the bar after the signal
                    stop_pct = signal.stop_distance_pct if signal.stop_distance_pct is not None else risk.HARD_STOP_PCT
                    stop = risk.hard_stop_price(entry_price, signal.side, pct=stop_pct)
                    if stop_based_sizing:
                        # size off the real stop distance → every trade risks exactly risk_pct
                        size = risk.position_size_by_stop(equity, abs(entry_price - stop), contract_value_per_unit)
                    else:
                        size = risk.position_size(equity, atr_val, contract_value_per_unit)
                    position = {
                        "side": signal.side, "entry_price": entry_price, "stop": stop,
                        "target": signal.target_price, "size": size, "entry_idx": i,
                        "atr_at_entry": atr_val,
                        "best_price": entry_price,
                    }

        equity_curve.append(equity)

    if position is not None:  # mark-to-market any still-open position at the end
        last_close = df["close"].iloc[-1]
        pnl = (last_close - position["entry_price"]) * position["size"] * contract_value_per_unit
        if position["side"] == "short":
            pnl = -pnl
        equity += pnl
        trades.append({**position, "exit_price": last_close, "exit_idx": len(df) - 1,
                        "pnl": pnl, "note": "open-at-end"})
        equity_curve.append(equity)   # BUGFIX: without this, final_equity (and total_return)
                                       # missed the still-open position's P&L while profit_factor
                                       # already included it - the two stats could contradict
                                       # each other (e.g. a strongly positive profit_factor next
                                       # to a negative total_return).

    return summarize(trades, equity_curve, starting_equity, ambiguous_exits)


def summarize(trades: list, equity_curve: list, starting_equity: float, ambiguous_exits: int = 0) -> dict:
    n = len(trades)
    if n == 0:
        return {"trades": 0, "win_rate": None, "total_return_pct": 0.0,
                 "max_drawdown_pct": 0.0, "profit_factor": None, "final_equity": starting_equity,
                 "avg_win": None, "avg_loss": None, "ambiguous_exits_pct": None}

    wins = [t for t in trades if t["pnl"] > 0]
    losses = [t for t in trades if t["pnl"] <= 0]
    gross_win = sum(t["pnl"] for t in wins)
    gross_loss = -sum(t["pnl"] for t in losses)

    eq = np.array(equity_curve)
    running_max = np.maximum.accumulate(eq)
    drawdown = (eq - running_max) / running_max
    max_dd = drawdown.min() * 100

    final_equity = equity_curve[-1]
    total_return = (final_equity / starting_equity - 1) * 100

    avg_win = round(gross_win / len(wins), 2) if wins else None
    avg_loss = round(-gross_loss / len(losses), 2) if losses else None

    return {
        "trades": n,
        "win_rate": round(100 * len(wins) / n, 1),
        "total_return_pct": round(total_return, 2),
        "max_drawdown_pct": round(max_dd, 2),
        "profit_factor": round(gross_win / gross_loss, 2) if gross_loss > 0 else None,
        "avg_win": avg_win,
        "avg_loss": avg_loss,
        # both stop AND target were reachable in the same bar for this fraction of trades -
        # we conservatively resolve those as a stop hit, since OHLC data can't tell us which
        # was actually touched first. High % here means the win_rate above may be understating
        # the strategy's real performance (and vice versa - it's a worst-case assumption).
        "ambiguous_exits_pct": round(100 * ambiguous_exits / n, 1),
        "final_equity": round(final_equity, 2),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbol", required=True, choices=list(SYMBOLS.keys()))
    parser.add_argument("--csv", required=True, help="path to historical OHLC CSV")
    parser.add_argument("--equity", type=float, default=10_000.0)
    parser.add_argument("--contract-value", type=float, default=1.0,
                         help="$ P/L per 1.0 price move per 1 unit - check your broker's contract specs")
    parser.add_argument("--no-trailing", action="store_true",
                         help="disable break-even and trailing stop (fixed SL only)")
    parser.add_argument("--be-trigger", type=float, default=None,
                         help="break-even trigger in ATR multiples (default: config.BREAKEVEN_TRIGGER_R)")
    parser.add_argument("--trail-start", type=float, default=None,
                         help="trailing start in ATR multiples (default: config.TRAIL_START_R)")
    parser.add_argument("--trail-dist", type=float, default=None,
                         help="trailing distance in ATR multiples (default: config.TRAIL_DISTANCE_R)")
    parser.add_argument("--compare", action="store_true",
                         help="run both fixed-SL and trailing versions and print side-by-side")
    parser.add_argument("--sizing-compare", action="store_true",
                         help="compare ATR-based sizing vs stop-based sizing side-by-side")
    parser.add_argument("--legacy-sizing", action="store_true",
                         help="use old ATR-based sizing instead of stop-based sizing")
    args = parser.parse_args()

    cfg = SYMBOLS[args.symbol]
    df = load_data(args.csv)

    be_r  = None if args.no_trailing else args.be_trigger
    tr_s  = None if args.no_trailing else args.trail_start
    tr_d  = None if args.no_trailing else args.trail_dist

    def _trail_args(cfg, disabled=False):
        """Returns kwargs for trailing: None=disabled, _DISABLED=use global default, float=override."""
        if disabled or not cfg.use_trailing:
            return dict(be_trigger_r=None, trail_start_r=None, trail_distance_r=None)
        return dict(
            be_trigger_r=cfg.be_trigger_r if cfg.be_trigger_r is not None else _DISABLED,
            trail_start_r=cfg.trail_start_r if cfg.trail_start_r is not None else _DISABLED,
            trail_distance_r=cfg.trail_distance_r if cfg.trail_distance_r is not None else _DISABLED,
        )

    def _print_compare(title, left_label, right_label, left, right):
        print(f"\n--- {title} ---")
        print(f"{'Metric':<22} {left_label:>14} {right_label:>14}")
        print("-" * 52)
        for k in left:
            lv = left[k]; rv = right[k]
            diff = ""
            if isinstance(lv, (int, float)) and isinstance(rv, (int, float)) and lv != 0:
                pct = (rv - lv) / abs(lv) * 100
                diff = f"  ({'+' if pct>=0 else ''}{pct:.1f}%)"
            print(f"{k:<22} {str(lv):>14} {str(rv):>14}{diff}")

    if args.sizing_compare:
        atr_sz = backtest_symbol(df, cfg.strategy, cfg.params, args.equity,
                                  contract_value_per_unit=args.contract_value,
                                  stop_based_sizing=False, **_trail_args(cfg, disabled=args.no_trailing))
        stop_sz = backtest_symbol(df, cfg.strategy, cfg.params, args.equity,
                                  contract_value_per_unit=args.contract_value,
                                  stop_based_sizing=True, **_trail_args(cfg, disabled=args.no_trailing))
        _print_compare(f"{args.symbol} ({cfg.strategy}, {cfg.timeframe})",
                       "ATR sizing", "Stop sizing", atr_sz, stop_sz)
    elif args.compare:
        fixed = backtest_symbol(df, cfg.strategy, cfg.params, args.equity,
                                 contract_value_per_unit=args.contract_value,
                                 stop_based_sizing=not args.legacy_sizing,
                                 be_trigger_r=None, trail_start_r=None, trail_distance_r=None)
        trail = backtest_symbol(df, cfg.strategy, cfg.params, args.equity,
                                 contract_value_per_unit=args.contract_value,
                                 stop_based_sizing=not args.legacy_sizing,
                                 **_trail_args(cfg, disabled=args.no_trailing))
        _print_compare(f"{args.symbol} ({cfg.strategy}, {cfg.timeframe})",
                       "Fixed SL", "BE+Trailing", fixed, trail)
    else:
        result = backtest_symbol(df, cfg.strategy, cfg.params, args.equity,
                                  contract_value_per_unit=args.contract_value,
                                  stop_based_sizing=not args.legacy_sizing,
                                  **_trail_args(cfg, disabled=args.no_trailing))
        szmode = "ATR sizing" if args.legacy_sizing else "Stop sizing"
        mode = "Fixed SL (trailing disabled)" if not cfg.use_trailing or args.no_trailing else "BE + Trailing"
        print(f"\n--- {args.symbol} ({cfg.strategy}, {cfg.timeframe}) [{mode}, {szmode}] ---")
        for k, v in result.items():
            print(f"{k:20s}: {v}")


if __name__ == "__main__":
    main()
