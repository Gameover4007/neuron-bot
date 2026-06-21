"""
Export historical OHLC bars from MT5 into CSV files backtest.py can read.
Fixes the "data/spx_m15.csv not found" error - this is what creates that file.

Usage:
    python export_history.py --symbol SPX --bars 5000
    python export_history.py --all --bars 5000

Output goes to data/<symbol>_<timeframe>.csv, e.g. data/spx_m15.csv,
data/btc_h1.csv, data/xau_h4.csv - exactly the filenames backtest.py expects
if you follow the README examples.

Note: MT5's copy_rates_from_pos() can only return what your terminal has
already cached locally. If you get far fewer bars than requested, open that
symbol's chart in MT5, scroll/zoom back to load more history, then re-run
this script.
"""

import argparse
import os

from dotenv import load_dotenv

import broker
from config import SYMBOLS

load_dotenv()

TF_SUFFIX = {"TIMEFRAME_M15": "m15", "TIMEFRAME_H1": "h1", "TIMEFRAME_H4": "h4"}


def export_one(key: str, n_bars: int, out_dir: str):
    cfg = SYMBOLS[key]
    df = broker.get_ohlc(cfg.mt5_symbol, cfg.timeframe, n_bars=n_bars)
    os.makedirs(out_dir, exist_ok=True)
    suffix = TF_SUFFIX.get(cfg.timeframe, cfg.timeframe.lower())
    path = os.path.join(out_dir, f"{key.lower()}_{suffix}.csv")
    df[["time", "open", "high", "low", "close"]].to_csv(path, index=False)
    print(f"{key}: {len(df)} bars -> {path}")
    if len(df) < n_bars * 0.5:
        print(f"  (got fewer bars than requested - your MT5 terminal may not have that "
              f"much {cfg.mt5_symbol} history cached yet; open its chart and scroll back, then re-run)")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbol", choices=list(SYMBOLS.keys()), help="export a single symbol")
    parser.add_argument("--all", action="store_true", help="export all configured symbols")
    parser.add_argument("--bars", type=int, default=5000, help="number of bars to request")
    parser.add_argument("--out", default="data", help="output folder")
    args = parser.parse_args()

    if not args.symbol and not args.all:
        parser.error("specify --symbol SPX or --all")

    login, password, server = broker.load_credentials_from_env()
    if not broker.connect(login, password, server):
        return

    try:
        keys = list(SYMBOLS.keys()) if args.all else [args.symbol]
        for key in keys:
            try:
                export_one(key, args.bars, args.out)
            except RuntimeError as e:
                print(f"{key}: FAILED - {e}")
    finally:
        broker.shutdown()


if __name__ == "__main__":
    main()
