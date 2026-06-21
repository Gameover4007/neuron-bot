"""
MetaTrader5 broker wrapper.

Requires the `MetaTrader5` package and a running MT5 terminal logged into
your OANDA account (demo or live) - same setup as the rest of NexusQuant.
This module will NOT run inside a sandboxed/non-Windows environment; it's
meant to run on the machine where your MT5 terminal lives. Importing it
elsewhere (e.g. for backtest.py) is safe - the MT5 import is optional and
only actually needed when you call a function that talks to the terminal.
"""

import logging
import os
import time
from typing import Optional
import pandas as pd

# A live market quotes within seconds; the broker's server-time offset from UTC
# is only a few hours, so a tick older than this is a weekend/holiday freeze.
_STALE_TICK_SECONDS = 6 * 3600

try:
    import MetaTrader5 as mt5
except ImportError:
    mt5 = None   # lets strategies/indicators/risk/backtest be used without MT5 installed

logger = logging.getLogger("broker")


def _require_mt5():
    if mt5 is None:
        raise RuntimeError("MetaTrader5 package not installed - `pip install MetaTrader5` (Windows only)")


def load_credentials_from_env():
    """Reads MT5_LOGIN/MT5_PASSWORD/MT5_SERVER from the environment (.env)
    and fails with a clear, actionable message instead of a raw KeyError."""
    missing = [k for k in ("MT5_LOGIN", "MT5_PASSWORD", "MT5_SERVER") if not os.environ.get(k)]
    if missing:
        raise RuntimeError(
            f"Missing environment variable(s): {', '.join(missing)}.\n"
            "  1. In the project folder, copy .env.example to .env\n"
            "  2. Open .env and fill in your real MT5 login/password/server\n"
            "  3. Run PowerShell's `Get-ChildItem -Force` to confirm the file is named exactly "
            "'.env' (Windows sometimes saves it as '.env.txt' when extensions are hidden)\n"
            "  4. Run the script again from that same folder"
        )
    return int(os.environ["MT5_LOGIN"]), os.environ["MT5_PASSWORD"], os.environ["MT5_SERVER"]


def connect(login: int, password: str, server: str) -> bool:
    _require_mt5()
    if not mt5.initialize(login=login, password=password, server=server):
        logger.error("MT5 initialize() failed: %s", mt5.last_error())
        return False
    logger.info("Connected to MT5 as %s @ %s", login, server)
    return True


def shutdown():
    if mt5:
        mt5.shutdown()


def get_ohlc(symbol: str, timeframe_name: str, n_bars: int = 300) -> pd.DataFrame:
    """timeframe_name: one of 'TIMEFRAME_M15', 'TIMEFRAME_H1', 'TIMEFRAME_H4'."""
    _require_mt5()
    tf = getattr(mt5, timeframe_name)
    rates = mt5.copy_rates_from_pos(symbol, tf, 0, n_bars)
    if rates is None or len(rates) == 0:
        raise RuntimeError(f"no rates returned for {symbol} ({timeframe_name}) - check the symbol name in MT5")
    df = pd.DataFrame(rates)
    df["time"] = pd.to_datetime(df["time"], unit="s")
    df = df.rename(columns={"tick_volume": "volume"})
    return df[["time", "open", "high", "low", "close", "volume"]]


def get_equity() -> float:
    _require_mt5()
    info = mt5.account_info()
    if info is None:
        raise RuntimeError("account_info() failed - is MT5 connected?")
    return float(info.equity)


def get_open_positions(symbol: Optional[str] = None):
    _require_mt5()
    positions = mt5.positions_get(symbol=symbol) if symbol else mt5.positions_get()
    return positions or ()


def position_side(position) -> str:
    _require_mt5()
    return "long" if position.type == mt5.POSITION_TYPE_BUY else "short"


def calculate_lot_size(symbol: str, risk_amount: float, atr_value: float) -> float:
    """
    Translate a $ risk amount + ATR distance into a broker-valid lot size,
    using the symbol's REAL tick value/step from MT5. This is what makes
    sizing accurate across indices, FX, metals and crypto CFDs, which all
    have different contract specs (unlike risk.position_size(), which
    assumes contract_value_per_unit=1 for backtesting simplicity).
    """
    _require_mt5()
    info = mt5.symbol_info(symbol)
    if info is None:
        raise RuntimeError(f"symbol_info({symbol}) returned None - check the symbol name in MT5 Market Watch")

    tick_value = info.trade_tick_value or 0
    tick_size = info.trade_tick_size or info.point
    if tick_size == 0 or tick_value == 0:
        raise RuntimeError(f"{symbol}: missing tick_value/tick_size from broker - cannot size position")

    value_per_unit_move = tick_value / tick_size   # $ P/L per 1.0 price move, per 1.0 lot
    raw_size = risk_amount / (atr_value * value_per_unit_move)

    step = info.volume_step or 0.01
    size = max(info.volume_min, min(info.volume_max, round(raw_size / step) * step))
    return round(size, 2)


def _supported_filling(symbol: str):
    """Return the first filling mode the broker accepts for this symbol.
    OANDA typically rejects IOC (1) and requires FOK (0) or RETURN (2)."""
    info = mt5.symbol_info(symbol)
    if info is None:
        return mt5.ORDER_FILLING_FOK
    filling_flags = info.filling_mode   # bitmask: bit0=FOK, bit1=IOC, bit2=RETURN
    if filling_flags & 1:   # FOK supported
        return mt5.ORDER_FILLING_FOK
    if filling_flags & 4:   # RETURN supported
        return mt5.ORDER_FILLING_RETURN
    return mt5.ORDER_FILLING_IOC        # fallback


def is_market_open(symbol: str) -> bool:
    """Return True only if the broker is currently accepting market orders for this symbol."""
    _require_mt5()
    info = mt5.symbol_info(symbol)
    if info is None:
        return False
    # trade_mode: 0=disabled, 1=long-only, 2=short-only, 3=close-only, 4=full
    # 3 (close-only) means no new positions allowed → treat as closed
    if info.trade_mode not in (1, 2, 4):
        return False
    tick = mt5.symbol_info_tick(symbol)
    if tick is None:
        return False
    # A stale tick (ask=0 or bid=0) means no live quote → market closed
    if not (tick.ask > 0 and tick.bid > 0):
        return False
    # Weekend/holiday guard: trade_mode and quotes can stay "valid" while the
    # market is actually closed (OANDA keeps Friday's last tick). A genuinely
    # open market re-quotes constantly, so a tick this old means it's closed.
    # tick.time is server time (epoch); the offset from real UTC is only a few
    # hours, so the >6h threshold reliably catches a 1–2 day weekend freeze
    # without tripping on normal intraday session breaks.
    if tick.time and (time.time() - tick.time) > _STALE_TICK_SECONDS:
        logger.info("%s: market treated as closed (last quote %.1f h ago)",
                    symbol, (time.time() - tick.time) / 3600)
        return False
    return True


def place_market_order(symbol: str, side: str, size: float, stop_price: float,
                        take_profit: Optional[float] = None, comment: str = "multi-asset-bot"):
    _require_mt5()
    order_type = mt5.ORDER_TYPE_BUY if side == "long" else mt5.ORDER_TYPE_SELL
    tick = mt5.symbol_info_tick(symbol)
    price = tick.ask if side == "long" else tick.bid

    request = {
        "action": mt5.TRADE_ACTION_DEAL,
        "symbol": symbol,
        "volume": size,
        "type": order_type,
        "price": price,
        "sl": stop_price,
        "deviation": 20,
        "magic": 990001,
        "comment": comment,
        "type_time": mt5.ORDER_TIME_GTC,
        "type_filling": _supported_filling(symbol),
    }
    if take_profit:
        request["tp"] = take_profit

    result = mt5.order_send(request)
    if result is None or result.retcode != mt5.TRADE_RETCODE_DONE:
        logger.error("order_send failed for %s: %s", symbol, result)
    else:
        logger.info("Order placed: %s %s %.2f @ %.2f, SL=%.2f", side, symbol, size, price, stop_price)
    return result


def modify_sl(ticket: int, symbol: str, new_sl: float) -> bool:
    """Move the stop-loss of an existing position without touching anything else."""
    _require_mt5()
    request = {
        "action": mt5.TRADE_ACTION_SLTP,
        "position": ticket,
        "symbol": symbol,
        "sl": new_sl,
    }
    result = mt5.order_send(request)
    if result is None or result.retcode != mt5.TRADE_RETCODE_DONE:
        logger.warning("modify_sl(%s ticket=%s → %.5f) failed: %s", symbol, ticket, new_sl, result)
        return False
    logger.info("SL moved: %s ticket=%s → %.5f", symbol, ticket, new_sl)
    return True


def close_position(position) -> None:
    _require_mt5()
    tick = mt5.symbol_info_tick(position.symbol)
    price = tick.bid if position.type == mt5.POSITION_TYPE_BUY else tick.ask
    request = {
        "action": mt5.TRADE_ACTION_DEAL,
        "symbol": position.symbol,
        "volume": position.volume,
        "type": mt5.ORDER_TYPE_SELL if position.type == mt5.POSITION_TYPE_BUY else mt5.ORDER_TYPE_BUY,
        "position": position.ticket,
        "price": price,
        "deviation": 20,
        "magic": 990001,
        "comment": "close",
        "type_time": mt5.ORDER_TIME_GTC,
        "type_filling": _supported_filling(position.symbol),
    }
    result = mt5.order_send(request)
    logger.info("Close position %s: %s", position.ticket, result)
