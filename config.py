"""
Central configuration for the multi-asset trading bot.

>>> IMPORTANT - DO THIS FIRST <<<
The `mt5_symbol` values below are placeholders. Open MT5 -> Market Watch ->
right-click -> "Show All", search for Bitcoin and Oil, and copy the EXACT
symbol name your broker (OANDA, via MT5) uses. Common variants:
  Bitcoin: BTCUSD, BTCUSD.pro, BITCOIN
  Oil:     USOIL.pro, WTICOUSD, OIL.WTI, XTIUSD
SPX/NDX/Gold are filled in from your existing NexusQuant symbols as a
starting guess - confirm them too.
"""

from dataclasses import dataclass, field
from typing import Literal

Strategy = Literal["mean_reversion", "trend_pullback", "momentum_breakout", "trend_following"]


@dataclass
class SymbolConfig:
    name: str               # logical name used in logs
    mt5_symbol: str         # broker symbol name - CONFIRM IN MT5 MARKET WATCH
    timeframe: str          # MT5 timeframe constant name (see broker.py)
    strategy: Strategy
    params: dict = field(default_factory=dict)   # passed straight into the strategy class
    # Break-even / trailing — override globals per symbol; None = disabled for this symbol
    be_trigger_r: float | None = field(default=None)     # uses BREAKEVEN_TRIGGER_R if not set here
    trail_start_r: float | None = field(default=None)
    trail_distance_r: float | None = field(default=None)
    use_trailing: bool = True   # set False to disable both stages for this symbol


SYMBOLS: dict[str, SymbolConfig] = {
    # trend_pullback: Mean-Reversion zur EMA → kein Trailing (Stop würde Gewinner vorzeitig killen)
    "SPX": SymbolConfig(
        name="SPX",
        mt5_symbol="US500.pro",
        timeframe="TIMEFRAME_M15",
        strategy="trend_pullback",
        use_trailing=False,
        params={
            "ema_period": 50,
            "take_profit_r": 1.3,
            "atr_period": 14,
            "atr_stop_multiplier": 1.0,
            "htf_rule": "1h",
            "htf_ema_fast": 20,
            "htf_ema_slow": 50,
            "min_pullback_bars": 1,
        },
    ),
    "NDX": SymbolConfig(
        name="NDX",
        mt5_symbol="US100.pro",
        timeframe="TIMEFRAME_M15",
        strategy="trend_pullback",
        use_trailing=False,
        params={
            "ema_period": 50,
            "take_profit_r": 1.1,
            "atr_period": 14,
            "atr_stop_multiplier": 1.0,
            "htf_rule": "1h",
            "htf_ema_fast": 20,
            "htf_ema_slow": 50,
            "min_pullback_bars": 1,
        },
    ),
    # momentum_breakout: Breakouts laufen weit → Trailing lässt Gewinne laufen
    "BTC": SymbolConfig(
        name="BTC",
        mt5_symbol="BTCUSD",          # confirmed via diagnose.py (OANDATMS-MT5, full, 24/7)
        timeframe="TIMEFRAME_H1",
        strategy="momentum_breakout",
        use_trailing=False,
        params={
            "ema_fast": 20, "ema_slow": 50, "breakout_lookback": 20,
            "take_profit_r": 1.5,
            "htf_rule": "4h",
            "htf_ema_fast": 20, "htf_ema_slow": 50,
        },
    ),
    "XAU": SymbolConfig(
        name="XAU",
        mt5_symbol="GOLD.pro",
        timeframe="TIMEFRAME_M15",
        strategy="momentum_breakout",
        use_trailing=False,
        params={
            "ema_fast": 20, "ema_slow": 50,
            "breakout_lookback": 20,
            "take_profit_r": 1.3,
        },
    ),
    "WTI": SymbolConfig(
        name="WTI",
        mt5_symbol="OILWTI.pro",
        timeframe="TIMEFRAME_M15",
        strategy="momentum_breakout",
        use_trailing=False,
        params={
            "ema_fast": 20, "ema_slow": 50,
            "breakout_lookback": 20,
            "take_profit_r": 1.1,
        },
    ),
}

# ---- Risk management ----------------------------------------------------
# Two independent rules (see risk.py for why they're separate):
RISK_PCT_PER_TRADE = 0.01   # used to SIZE the position: 1% of equity risked per 1 ATR move
HARD_STOP_PCT = 0.01        # the actual protective stop sent to the broker: always 1% from entry
ATR_PERIOD = 14

MAX_CONCURRENT_POSITIONS = 5   # one per symbol in this simple version
POLL_INTERVAL_SECONDS = 5      # main loop tick rate

DAILY_LOSS_LIMIT_PCT = 0.05    # halt new trades for the rest of the day after a 5% equity drawdown

# ---- Break-even / Trailing Stop -----------------------------------------
# All thresholds are multiples of the entry-bar ATR value.
# Set to None to disable that stage (e.g. TRAIL_START_R = None disables trailing).
BREAKEVEN_TRIGGER_R = 1.0   # move SL to entry once price travels 1× ATR in profit direction
TRAIL_START_R       = 1.8   # begin trailing once price travels 1.8× ATR in profit direction
TRAIL_DISTANCE_R    = 0.9   # trailing SL sits 0.9× ATR behind the best price seen

# used only for the dashboard's "portfolio exposure" breakdown (by open-position count)
ASSET_CLASS = {
    "SPX": "Equities", "NDX": "Equities",
    "XAU": "Commodities", "WTI": "Commodities",
    "BTC": "Crypto",
}
