"""
Runs all configured backtests and plots their equity curves —
individual subplots, combined portfolio, and a "live last 3 months" simulation.

Usage:
    python plot_backtest.py --equity 1000
"""

import argparse
from datetime import timedelta

import pandas as pd
import numpy as np
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
import matplotlib.dates as mdates
from matplotlib.gridspec import GridSpec

from config import SYMBOLS
from strategies import build_strategy
from indicators import atr as atr_indicator
import risk


CSV_MAP = {
    "SPX": "data/spx_m15.csv",
    "NDX": "data/ndx_m15.csv",
    "BTC": "data/btc_h1.csv",
    "XAU": "data/xau_m15.csv",
    "WTI": "data/wti_m15.csv",
}

COLORS = {
    "SPX": "#4C72B0",
    "NDX": "#DD8452",
    "BTC": "#F4C542",
    "XAU": "#C9A227",
    "WTI": "#55A868",
    "Portfolio": "#C44E52",
    "Live": "#7FD1AE",
}


def load_data(path: str) -> pd.DataFrame:
    df = pd.read_csv(path, parse_dates=["time"])
    return df.sort_values("time").reset_index(drop=True)


def _run_loop(df: pd.DataFrame, cfg, starting_equity: float,
              live_start_idx: int = 0) -> tuple[list, list, list]:
    """
    Core backtest loop. Returns:
      equity_curve  — one value per bar from min_bars onward
      timestamps    — matching bar times
      live_curve    — (equity, time) pairs for bars >= live_start_idx
    """
    strategy = build_strategy(cfg.strategy, cfg.params)
    atr_series = atr_indicator(df, 14)

    params = cfg.params
    base_needed = max(14,
                      params.get("ma_period", 0),
                      params.get("ema_slow", 0),
                      params.get("ema_period", 0),
                      params.get("breakout_lookback", 0)) + 60
    min_bars = max(base_needed, 900) if params.get("htf_rule") else base_needed

    equity = starting_equity
    equity_curve, timestamps = [equity], [df["time"].iloc[min_bars]]
    position = None
    trades = []

    for i in range(min_bars, len(df)):
        bar = df.iloc[i]

        if position is not None:
            if position["side"] == "long":
                hit_stop   = bar["low"]  <= position["stop"]
                hit_target = position["target"] is not None and bar["high"] >= position["target"]
            else:
                hit_stop   = bar["high"] >= position["stop"]
                hit_target = position["target"] is not None and bar["low"]  <= position["target"]

            exit_price = None
            if hit_stop:
                exit_price = position["stop"]
            elif hit_target:
                exit_price = position["target"]

            if exit_price is not None:
                pnl = (exit_price - position["entry_price"]) * position["size"]
                if position["side"] == "short":
                    pnl = -pnl
                equity += pnl
                trades.append({"pnl": pnl})
                position = None

        if position is None:
            signal = strategy.generate_signal(df.iloc[:i])
            if signal is not None:
                atr_val = atr_series.iloc[i - 1]
                if pd.notna(atr_val) and atr_val > 0:
                    entry_price = bar["open"]
                    stop_pct = (signal.stop_distance_pct
                                if signal.stop_distance_pct is not None
                                else risk.HARD_STOP_PCT)
                    stop = risk.hard_stop_price(entry_price, signal.side, pct=stop_pct)
                    size = risk.position_size(equity, atr_val, 1.0)
                    position = {
                        "side": signal.side, "entry_price": entry_price,
                        "stop": stop, "target": signal.target_price, "size": size,
                    }

        equity_curve.append(equity)
        timestamps.append(bar["time"])

    if position is not None:
        last_close = df["close"].iloc[-1]
        pnl = (last_close - position["entry_price"]) * position["size"]
        if position["side"] == "short":
            pnl = -pnl
        equity += pnl
        equity_curve.append(equity)
        timestamps.append(df["time"].iloc[-1])

    # Extract the live window (bars >= live_start_idx)
    live_curve = [
        (equity_curve[k], timestamps[k])
        for k in range(len(timestamps))
        if timestamps[k] >= df["time"].iloc[live_start_idx]
    ]

    wins = [t for t in trades if t["pnl"] > 0]
    stats = {
        "trades": len(trades),
        "win_rate": round(100 * len(wins) / len(trades), 1) if trades else 0,
        "return_pct": round((equity_curve[-1] / starting_equity - 1) * 100, 2),
        "final_equity": round(equity_curve[-1], 2),
    }
    return equity_curve, timestamps, live_curve, stats


def run_backtest(symbol: str, starting_equity: float, live_months: int = 3):
    cfg = SYMBOLS[symbol]
    df = load_data(CSV_MAP[symbol])

    # Find the bar index that is ~live_months months before the last bar
    last_date = df["time"].iloc[-1]
    live_start_date = last_date - timedelta(days=live_months * 30)
    live_start_idx = df[df["time"] >= live_start_date].index[0]

    curve, timestamps, live_curve, stats = _run_loop(
        df, cfg, starting_equity, live_start_idx)
    return curve, timestamps, live_curve, stats


def normalise(curve, start: float = 100.0):
    vals = [v if isinstance(v, float) else v[0] for v in curve]
    base = vals[0]
    return [v / base * start for v in vals]


def max_drawdown(curve) -> float:
    vals = np.array([v if isinstance(v, (int, float)) else v[0] for v in curve])
    running_max = np.maximum.accumulate(vals)
    dd = (vals - running_max) / running_max
    return round(dd.min() * 100, 2)


def resample_curve(curve, target_len: int) -> np.ndarray:
    src = np.array([v if isinstance(v, (int, float)) else v[0] for v in curve])
    x_old = np.linspace(0, 1, len(src))
    x_new = np.linspace(0, 1, target_len)
    return np.interp(x_new, x_old, src)


def style_ax(ax):
    ax.set_facecolor("#1a1d24")
    ax.tick_params(colors="gray", labelsize=7)
    for spine in ax.spines.values():
        spine.set_edgecolor("#333")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--equity", type=float, default=1000.0)
    parser.add_argument("--live-months", type=int, default=3)
    args = parser.parse_args()

    print("Running backtests…")
    results = {}
    for sym in SYMBOLS:
        print(f"  {sym}…", end=" ", flush=True)
        curve, timestamps, live_curve, stats = run_backtest(
            sym, args.equity, args.live_months)
        results[sym] = {
            "curve": curve, "timestamps": timestamps,
            "live": live_curve, "stats": stats,
        }
        print(f"done  ({stats['return_pct']:+.1f}%  WR {stats['win_rate']}%)")

    symbols = list(SYMBOLS.keys())
    n = len(symbols)
    per_symbol = args.equity / n

    # --- combined full-history portfolio ---
    min_len = min(len(r["curve"]) for r in results.values())
    combined = np.zeros(min_len)
    for sym, r in results.items():
        scaled = resample_curve(r["curve"], min_len) * (per_symbol / r["curve"][0])
        combined += scaled

    # --- combined live portfolio (last 3 months, date-aligned) ---
    # Build a common date index spanning the live window across all symbols
    all_live_times = sorted({pt[1] for r in results.values() for pt in r["live"]})
    # For each symbol interpolate equity onto the common timeline
    live_combined = np.zeros(len(all_live_times))
    for sym, r in results.items():
        if not r["live"]:
            continue
        live_times = [pt[1] for pt in r["live"]]
        live_vals  = np.array([pt[0] for pt in r["live"]])
        # Convert to float (seconds since epoch) for interpolation
        t_src = np.array([t.timestamp() for t in live_times], dtype=float)
        t_dst = np.array([t.timestamp() for t in all_live_times], dtype=float)
        interp_vals = np.interp(t_dst, t_src, live_vals)
        # Scale so each symbol starts at per_symbol at the live window start
        interp_vals = interp_vals * (per_symbol / interp_vals[0])
        live_combined += interp_vals

    # ------------------------------------------------------------------ plot
    fig = plt.figure(figsize=(16, 20), facecolor="#0e1117")
    fig.suptitle("Multi-Asset Bot — Backtest Performance", color="white",
                 fontsize=16, fontweight="bold", y=0.99)

    # Layout: 2 rows of symbol subplots + portfolio row + live row
    gs = GridSpec(4, 3, figure=fig, hspace=0.5, wspace=0.35,
                  top=0.96, bottom=0.05, left=0.07, right=0.97,
                  height_ratios=[1, 1, 1.1, 1.3])

    sym_axes = [fig.add_subplot(gs[i // 3, i % 3]) for i in range(n)]
    ax_portfolio = fig.add_subplot(gs[2, :])
    ax_live      = fig.add_subplot(gs[3, :])

    # ---- individual symbol panels ----------------------------------------
    for ax, sym in zip(sym_axes, symbols):
        norm = normalise(results[sym]["curve"])
        color = COLORS[sym]
        x = np.linspace(0, 100, len(norm))
        ax.plot(x, norm, color=color, linewidth=1.4)
        ax.axhline(100, color="gray", linewidth=0.6, linestyle="--", alpha=0.5)
        ax.fill_between(x, 100, norm, where=np.array(norm) >= 100,
                        alpha=0.15, color=color)
        ax.fill_between(x, 100, norm, where=np.array(norm) < 100,
                        alpha=0.15, color="#ff4444")
        stats = results[sym]["stats"]
        dd = max_drawdown(results[sym]["curve"])
        ax.set_title(
            f"{sym}  |  WR {stats['win_rate']}%  |  "
            f"{stats['return_pct']:+.1f}%  |  DD {dd:.1f}%",
            color="white", fontsize=8.5, pad=4)
        style_ax(ax)
        ax.yaxis.set_major_formatter(mticker.FormatStrFormatter("%.0f"))
        ax.set_xlabel("Verlauf (%)", color="gray", fontsize=7)
        ax.set_ylabel("Index", color="gray", fontsize=7)

    # ---- combined portfolio panel ----------------------------------------
    px = np.linspace(0, 100, min_len)
    for sym, r in results.items():
        scaled = resample_curve(r["curve"], min_len) * (per_symbol / r["curve"][0])
        ax_portfolio.plot(px, scaled, color=COLORS[sym], linewidth=1,
                          alpha=0.4, linestyle="--", label=sym)

    port_arr = combined
    ax_portfolio.plot(px, port_arr, color=COLORS["Portfolio"],
                      linewidth=2.5, label="Portfolio gesamt", zorder=5)
    ax_portfolio.axhline(args.equity, color="gray", linewidth=0.8,
                          linestyle=":", alpha=0.6)
    ax_portfolio.fill_between(px, args.equity, port_arr,
                               where=port_arr >= args.equity,
                               alpha=0.15, color=COLORS["Portfolio"])
    ax_portfolio.fill_between(px, args.equity, port_arr,
                               where=port_arr < args.equity,
                               alpha=0.15, color="#ff4444")
    port_dd  = max_drawdown(port_arr.tolist())
    port_ret = round((port_arr[-1] / args.equity - 1) * 100, 2)
    ax_portfolio.set_title(
        f"Portfolio gesamt (alle Symbole)  |  Start: {args.equity:.0f}€  →  "
        f"Final: {port_arr[-1]:,.0f}€  |  Return: {port_ret:+.1f}%  |  Max DD: {port_dd:.1f}%",
        color="white", fontsize=10, fontweight="bold", pad=6)
    style_ax(ax_portfolio)
    ax_portfolio.tick_params(colors="gray", labelsize=8)
    ax_portfolio.set_xlabel("Backtest Verlauf (%)", color="gray", fontsize=8)
    ax_portfolio.set_ylabel("Equity (€)", color="gray", fontsize=8)
    ax_portfolio.yaxis.set_major_formatter(
        mticker.FuncFormatter(lambda v, _: f"{v:,.0f}€"))
    ax_portfolio.legend(loc="upper left", framealpha=0.2, labelcolor="white",
                        fontsize=8, facecolor="#1a1d24", edgecolor="#444", ncol=3)

    # ---- LIVE SIMULATION panel (last 3 months, date axis) ----------------
    live_dates = [pd.Timestamp(t) for t in all_live_times]

    # individual symbol lines in live window
    for sym, r in results.items():
        if not r["live"]:
            continue
        live_times = [pt[1] for pt in r["live"]]
        live_vals  = np.array([pt[0] for pt in r["live"]])
        t_src = np.array([t.timestamp() for t in live_times], dtype=float)
        t_dst = np.array([t.timestamp() for t in all_live_times], dtype=float)
        interp_vals = np.interp(t_dst, t_src, live_vals) * (per_symbol / live_vals[0])
        ax_live.plot(live_dates, interp_vals, color=COLORS[sym],
                     linewidth=1, alpha=0.4, linestyle="--", label=sym)

    # combined live line
    live_start_eq = args.equity
    ax_live.plot(live_dates, live_combined, color=COLORS["Live"],
                 linewidth=2.5, label="Portfolio live", zorder=5)
    ax_live.axhline(live_start_eq, color="gray", linewidth=0.8,
                     linestyle=":", alpha=0.6)
    ax_live.fill_between(live_dates, live_start_eq, live_combined,
                          where=live_combined >= live_start_eq,
                          alpha=0.2, color=COLORS["Live"])
    ax_live.fill_between(live_dates, live_start_eq, live_combined,
                          where=live_combined < live_start_eq,
                          alpha=0.2, color="#ff4444")

    live_dd  = max_drawdown(live_combined.tolist())
    live_ret = round((live_combined[-1] / live_start_eq - 1) * 100, 2)
    live_start_label = live_dates[0].strftime("%d.%m.%Y")
    live_end_label   = live_dates[-1].strftime("%d.%m.%Y")
    ax_live.set_title(
        f"Simulation: Bot live — letzte {args.live_months} Monate  "
        f"({live_start_label} – {live_end_label})  |  "
        f"Start: {live_start_eq:.0f}€  →  Final: {live_combined[-1]:,.0f}€  "
        f"|  Return: {live_ret:+.1f}%  |  Max DD: {live_dd:.1f}%",
        color="white", fontsize=10, fontweight="bold", pad=6)
    style_ax(ax_live)
    ax_live.tick_params(colors="gray", labelsize=8)
    ax_live.xaxis.set_major_formatter(mdates.DateFormatter("%d.%m"))
    ax_live.xaxis.set_major_locator(mdates.WeekdayLocator(interval=2))
    plt.setp(ax_live.xaxis.get_majorticklabels(), rotation=30, ha="right")
    ax_live.set_xlabel("Datum", color="gray", fontsize=8)
    ax_live.set_ylabel("Equity (€)", color="gray", fontsize=8)
    ax_live.yaxis.set_major_formatter(
        mticker.FuncFormatter(lambda v, _: f"{v:,.0f}€"))
    ax_live.legend(loc="upper left", framealpha=0.2, labelcolor="white",
                   fontsize=8, facecolor="#1a1d24", edgecolor="#444", ncol=3)

    plt.savefig("backtest_results.png", dpi=150, bbox_inches="tight",
                facecolor=fig.get_facecolor())
    print("\nGespeichert als backtest_results.png")
    plt.show()


if __name__ == "__main__":
    main()
