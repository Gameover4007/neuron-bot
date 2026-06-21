"""
Parameter sweep for mean_reversion: tries a grid of parameter combinations,
splits the data into train/test, and only calls a combination "ROBUST" if
it's profitable in BOTH periods - same principle as the OOS-verdict logic
from NexusQuant (a config that only works on one half is overfit, not edge).

Usage:
    python sweep.py --symbol SPX --csv data/spx_m15.csv --equity 1000
    python sweep.py --symbol NDX --csv data/ndx_m15.csv --equity 1000 --train-frac 0.7

Writes the full results table (every combination, not just the robust ones)
to <csv>_sweep_results.csv so you can dig in beyond what's printed.
"""

import argparse
import itertools
import pandas as pd

from backtest import backtest_symbol, load_data
from config import SYMBOLS

GRID = {
    "ma_period": [10, 20, 30, 50],
    "entry_z": [1.5, 1.8, 2.2, 2.6],
    "stop_target_ratio": [0.7, 1.0, 1.3],
    "require_confirmation": [False, True],
}

MIN_TRADES_PER_PERIOD = 15   # below this, "profitable" is just small-sample luck, not signal


def split_train_test(df: pd.DataFrame, train_frac: float):
    cut = int(len(df) * train_frac)
    return df.iloc[:cut].reset_index(drop=True), df.iloc[cut:].reset_index(drop=True)


def run_sweep(df: pd.DataFrame, strategy_name: str, equity: float, train_frac: float) -> pd.DataFrame:
    train_df, test_df = split_train_test(df, train_frac)
    print(f"{len(train_df)} train bars, {len(test_df)} test bars\n")

    keys = list(GRID.keys())
    rows = []
    for combo in itertools.product(*GRID.values()):
        params = dict(zip(keys, combo))
        params["confirmation_lookback"] = 3 if params["require_confirmation"] else 1

        train_res = backtest_symbol(train_df, strategy_name, params, equity)
        test_res = backtest_symbol(test_df, strategy_name, params, equity)

        enough_trades = train_res["trades"] >= MIN_TRADES_PER_PERIOD and test_res["trades"] >= MIN_TRADES_PER_PERIOD
        train_ok = (train_res["profit_factor"] or 0) > 1
        test_ok = (test_res["profit_factor"] or 0) > 1
        if not enough_trades:
            verdict = "too few trades"
        elif train_ok and test_ok:
            verdict = "ROBUST"
        elif train_ok:
            verdict = "train-only"
        elif test_ok:
            verdict = "test-only"
        else:
            verdict = "no edge"

        rows.append({
            "ma_period": params["ma_period"], "entry_z": params["entry_z"],
            "stop_target_ratio": params["stop_target_ratio"],
            "confirmation": params["require_confirmation"],
            "train_trades": train_res["trades"], "train_pf": train_res["profit_factor"],
            "train_ret_pct": train_res["total_return_pct"],
            "test_trades": test_res["trades"], "test_pf": test_res["profit_factor"],
            "test_ret_pct": test_res["total_return_pct"],
            "verdict": verdict,
        })

    return pd.DataFrame(rows)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbol", required=True, choices=list(SYMBOLS.keys()))
    parser.add_argument("--csv", required=True)
    parser.add_argument("--equity", type=float, default=1000.0)
    parser.add_argument("--train-frac", type=float, default=0.65,
                         help="fraction of bars used for training; the rest is the out-of-sample test")
    args = parser.parse_args()

    cfg = SYMBOLS[args.symbol]
    df = load_data(args.csv)
    result_df = run_sweep(df, cfg.strategy, args.equity, args.train_frac)

    robust = result_df[result_df["verdict"] == "ROBUST"].sort_values("test_ret_pct", ascending=False)
    print(f"Tested {len(result_df)} combinations. ROBUST (profitable in train AND test): {len(robust)}\n")
    if len(robust):
        print(robust.to_string(index=False))
    else:
        print("None were robust across both periods with this grid. Either widen the grid in "
              "sweep.py's GRID dict, or this entry concept may not have edge on this symbol/timeframe.")

    out_path = args.csv.rsplit(".", 1)[0] + "_sweep_results.csv"
    result_df.sort_values("test_ret_pct", ascending=False).to_csv(out_path, index=False)
    print(f"\nFull results ({len(result_df)} combos, including non-robust ones) saved to {out_path}")


if __name__ == "__main__":
    main()
