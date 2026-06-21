"""
In-process state store for the live dashboard. main.py updates this as it
runs; api.py reads it and serves it to frontend/index.html as JSON. Kept
deliberately simple (module-level dict + helper functions, thread lock) -
swap for SQLite if you ever want it to survive a restart.
"""

import copy
import json
import os
import threading
from datetime import datetime, timezone

_lock = threading.Lock()

# ── Adjustable risk settings (persisted so they survive a restart) ──────────
_RISK_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "risk_settings.json")
_RISK_DEFAULTS = {"risk_pct_per_trade": 0.01, "hard_stop_pct": 0.01}
# sane bounds to reject fat-finger inputs from the UI
_RISK_BOUNDS = {"risk_pct_per_trade": (0.001, 0.10), "hard_stop_pct": (0.001, 0.10)}


def _load_risk_settings() -> dict:
    try:
        with open(_RISK_PATH, encoding="utf-8") as f:
            d = json.load(f)
        return {
            "risk_pct_per_trade": float(d["risk_pct_per_trade"]),
            "hard_stop_pct": float(d["hard_stop_pct"]),
        }
    except Exception:
        return dict(_RISK_DEFAULTS)


def _persist_risk_settings(d: dict):
    try:
        with open(_RISK_PATH, "w", encoding="utf-8") as f:
            json.dump(d, f, indent=2)
    except Exception:
        pass

_state = {
    "started_at": None,
    "equity_start_of_day": None,
    "equity_current": None,
    "risk_usage_pct": 0.0,
    "daily_loss_limit_pct": None,
    "stops_triggered_today": 0,
    "positions": {},          # key -> {side, entry, stop, current, pnl, strategy, entry_time, updated_at}
    "watch_signals": {},      # key -> {note, metric, updated_at}
    "symbol_metrics": {},     # key -> {price, atr, atr_pct_of_price, timeframe}
    "opportunity_log": [],    # [{time, symbol, desc, pnl}]
    "audit_log": [],          # [{time, message, kind}]  kind: info | blocked | stop_hit | entry
    "trade_history": [],      # [{symbol, side, entry_price, exit_price, entry_time, exit_time, pnl, reason}]
    "correlation_status": [],
    "exposure_breakdown": {},
    "symbol_enabled": {},     # key -> bool  (True = bot trades this symbol)
    "risk_settings": _load_risk_settings(),   # {risk_pct_per_trade, hard_stop_pct} – live-adjustable
}


def _now_hm() -> str:
    return datetime.now(timezone.utc).strftime("%H:%M")


def init(equity: float, daily_loss_limit_pct: float | None = None):
    with _lock:
        _state["started_at"] = datetime.now(timezone.utc).isoformat()
        _state["equity_start_of_day"] = equity
        _state["equity_current"] = equity
        _state["daily_loss_limit_pct"] = daily_loss_limit_pct
        _state["stops_triggered_today"] = 0


def update_equity(equity: float):
    with _lock:
        _state["equity_current"] = equity
        start = _state["equity_start_of_day"] or equity
        _state["risk_usage_pct"] = round(max(0.0, (start - equity) / start * 100), 2) if start else 0.0


def set_position(key, side, entry, stop, current, pnl, strategy):
    with _lock:
        existing = _state["positions"].get(key)
        entry_time = existing["entry_time"] if existing else datetime.now(timezone.utc).isoformat()
        _state["positions"][key] = {
            "side": side, "entry": round(entry, 4), "stop": round(stop, 4),
            "current": round(current, 4), "pnl": round(pnl, 2), "strategy": strategy,
            "entry_time": entry_time,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        _state["watch_signals"].pop(key, None)


def close_position(key, exit_price, pnl, reason="closed"):
    with _lock:
        pos = _state["positions"].pop(key, None)
        if "stop" in reason:
            _state["stops_triggered_today"] += 1
        _state["opportunity_log"].insert(0, {"time": _now_hm(), "symbol": key, "desc": reason, "pnl": round(pnl, 2)})
        _state["opportunity_log"] = _state["opportunity_log"][:20]
        if pos:
            _state["trade_history"].insert(0, {
                "symbol": key,
                "side": pos.get("side"),
                "entry_price": pos.get("entry"),
                "exit_price": round(exit_price, 4),
                "entry_time": pos.get("entry_time"),
                "exit_time": datetime.now(timezone.utc).isoformat(),
                "pnl": round(pnl, 2),
                "reason": reason,
            })
            _state["trade_history"] = _state["trade_history"][:100]
    log_event(f"{key}: position closed ({reason}), P&L {pnl:+.2f}",
              kind="stop_hit" if "stop" in reason else "info")


def set_watch(key, note):
    with _lock:
        _state["watch_signals"][key] = {"note": note, "updated_at": datetime.now(timezone.utc).isoformat()}


def clear_watch(key):
    with _lock:
        _state["watch_signals"].pop(key, None)


def set_symbol_metrics(key, price, atr, timeframe):
    with _lock:
        _state["symbol_metrics"][key] = {
            "price": round(price, 4), "atr": round(atr, 4),
            "atr_pct_of_price": round(100 * atr / price, 2) if price else 0.0,
            "timeframe": timeframe,
        }


def set_correlation_status(rows: list):
    with _lock:
        _state["correlation_status"] = rows


def set_exposure_breakdown(breakdown: dict):
    with _lock:
        _state["exposure_breakdown"] = breakdown


def log_event(message: str, kind: str = "info"):
    with _lock:
        _state["audit_log"].insert(0, {"time": _now_hm(), "message": message, "kind": kind})
        _state["audit_log"] = _state["audit_log"][:50]


def set_symbol_enabled(key: str, enabled: bool):
    with _lock:
        _state["symbol_enabled"][key] = bool(enabled)


def is_symbol_enabled(key: str) -> bool:
    with _lock:
        return _state["symbol_enabled"].get(key, True)


# ── Live chart bars (kept OUT of snapshot() to keep /api/state lightweight) ──
_chart_lock = threading.Lock()
_chart_bars: dict[str, list] = {}   # key -> [{t, o, h, l, c}, ...] recent window


def set_chart_bars(key: str, bars: list):
    """Store the most recent OHLC bars (incl. the still-forming bar) for a symbol,
    so the dashboard can render a live-updating chart. Capped to keep memory small."""
    with _chart_lock:
        _chart_bars[key] = bars[-400:]


def get_chart_bars(key: str) -> list:
    with _chart_lock:
        return list(_chart_bars.get(key, []))


def get_risk_settings() -> dict:
    with _lock:
        return dict(_state["risk_settings"])


def set_risk_settings(risk_pct_per_trade: float | None = None,
                      hard_stop_pct: float | None = None) -> dict:
    """Update one or both risk values (as fractions, e.g. 0.01 = 1%). Values are
    clamped to safe bounds and persisted to disk. Returns the applied settings."""
    with _lock:
        cur = dict(_state["risk_settings"])
        for key, val in (("risk_pct_per_trade", risk_pct_per_trade),
                         ("hard_stop_pct", hard_stop_pct)):
            if val is None:
                continue
            lo, hi = _RISK_BOUNDS[key]
            cur[key] = round(max(lo, min(hi, float(val))), 5)
        _state["risk_settings"] = cur
        _persist_risk_settings(cur)
        applied = dict(cur)
    log_event(f"Risiko aktualisiert: Risiko/Trade {applied['risk_pct_per_trade']*100:.2f}%, "
              f"harter Stop {applied['hard_stop_pct']*100:.2f}%", kind="info")
    return applied


def snapshot() -> dict:
    with _lock:
        return copy.deepcopy(_state)
