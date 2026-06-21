"""
Tiny local JSON API for the dashboard - stdlib only (http.server), so it
needs no extra dependency beyond what's already in requirements.txt. Runs
in a background thread inside main.py and serves frontend/index.html at:

    GET http://localhost:8765/api/state
    GET http://localhost:8765/api/chart/<SYMBOL>?bars=96
    GET http://localhost:8765/api/news

Open frontend/dashboard.html directly in a browser while main.py is running.
"""

import json
import os
import threading
import urllib.request
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs
from datetime import datetime, timezone

import pandas as pd

import state

HOST, PORT = "localhost", 8765
_BASE_DIR = os.path.dirname(os.path.abspath(__file__))

CSV_MAP = {
    "SPX": "data/spx_m15.csv",
    "NDX": "data/ndx_m15.csv",
    "BTC": "data/btc_h1.csv",
    "XAU": "data/xau_m15.csv",
    "WTI": "data/wti_m15.csv",
}

# Yahoo Finance RSS tickers mapped to our symbols
NEWS_TICKERS = "SPY,QQQ,GC=F,CL=F,BTC-USD"
_news_cache = {"data": [], "fetched_at": None}
_news_lock = threading.Lock()
NEWS_TTL_SECONDS = 300  # refresh every 5 minutes


def _fetch_news() -> list:
    url = (f"https://feeds.finance.yahoo.com/rss/2.0/headline"
           f"?s={NEWS_TICKERS}&region=US&lang=en-US")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            xml_data = resp.read()
        root = ET.fromstring(xml_data)
        items = []
        for item in root.iter("item"):
            title   = (item.findtext("title") or "").strip()
            link    = (item.findtext("link")  or "").strip()
            pubdate = (item.findtext("pubDate") or "").strip()
            source  = (item.findtext("{http://purl.org/dc/elements/1.1/}creator") or "Yahoo Finance").strip()
            if title:
                items.append({"title": title, "link": link,
                               "pubdate": pubdate, "source": source})
        return items[:30]
    except Exception:
        return []


def _get_news_cached() -> list:
    with _news_lock:
        now = datetime.now(timezone.utc).timestamp()
        if _news_cache["fetched_at"] is None or (now - _news_cache["fetched_at"]) > NEWS_TTL_SECONDS:
            _news_cache["data"] = _fetch_news()
            _news_cache["fetched_at"] = now
        return _news_cache["data"]


def _get_chart(symbol: str, bars: int) -> list:
    # Prefer live bars pushed by the bot loop; fall back to the static CSV when
    # the bot isn't running (e.g. dashboard opened standalone).
    live = state.get_chart_bars(symbol.upper())
    if live:
        return live[-bars:]
    path = CSV_MAP.get(symbol.upper())
    if not path:
        return []
    try:
        df = pd.read_csv(path, parse_dates=["time"])
        df = df.sort_values("time").tail(bars)
        return [
            {"t": str(row["time"]), "o": round(row["open"], 4),
             "h": round(row["high"], 4), "l": round(row["low"], 4),
             "c": round(row["close"], 4)}
            for _, row in df.iterrows()
        ]
    except Exception:
        return []


_ENV_PATH = os.path.join(_BASE_DIR, ".env")


def _parse_env() -> dict:
    result = {}
    if not os.path.exists(_ENV_PATH):
        return result
    with open(_ENV_PATH, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, _, v = line.partition("=")
                result[k.strip()] = v.strip()
    return result


def _get_settings() -> dict:
    env = _parse_env()
    return {
        "login":  env.get("MT5_LOGIN", ""),
        "server": env.get("MT5_SERVER", ""),
        "password_set": bool(env.get("MT5_PASSWORD")),  # never send password
    }


def _save_settings(data: dict):
    env = _parse_env()
    if data.get("login"):
        env["MT5_LOGIN"] = str(data["login"])
    if data.get("server"):
        env["MT5_SERVER"] = str(data["server"])
    if data.get("password"):
        env["MT5_PASSWORD"] = str(data["password"])
    lines = [f"{k}={v}" for k, v in env.items()]
    with open(_ENV_PATH, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


class Handler(BaseHTTPRequestHandler):
    def _send_file(self, filepath: str, content_type: str):
        try:
            with open(filepath, "rb") as f:
                body = f.read()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
                pass
        except FileNotFoundError:
            self._send_json({"error": "file not found"}, status=404)

    def _send_json(self, payload, status=200):
        body = json.dumps(payload, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            pass

    def do_GET(self):
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)
        path = parsed.path.rstrip("/")

        if path in ("", "/", "/dashboard"):
            self._send_file(os.path.join(_BASE_DIR, "frontend", "dashboard.html"), "text/html; charset=utf-8")

        elif path == "/api/state":
            self._send_json(state.snapshot())

        elif path.startswith("/api/chart/"):
            symbol = path.split("/api/chart/")[-1].upper()
            bars = int(qs.get("bars", ["96"])[0])
            self._send_json(_get_chart(symbol, bars))

        elif path == "/api/news":
            self._send_json(_get_news_cached())

        elif path == "/api/settings":
            self._send_json(_get_settings())

        elif path == "/api/risk":
            self._send_json(state.get_risk_settings())

        else:
            self._send_json({"error": "not found"}, status=404)

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/")
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length) or b"{}")

        if path == "/api/control":
            sym = body.get("symbol", "").upper()
            enabled = bool(body.get("enabled", True))
            state.set_symbol_enabled(sym, enabled)
            self._send_json({"ok": True, "symbol": sym, "enabled": enabled})

        elif path == "/api/settings":
            _save_settings(body)
            self._send_json({"ok": True})

        elif path == "/api/risk":
            # values arrive as percentages (e.g. 1.0 = 1%); convert to fractions
            def _pct(v):
                try:
                    return float(v) / 100.0
                except (TypeError, ValueError):
                    return None
            applied = state.set_risk_settings(
                risk_pct_per_trade=_pct(body.get("risk_pct_per_trade")),
                hard_stop_pct=_pct(body.get("hard_stop_pct")),
            )
            self._send_json({"ok": True, **applied})

        else:
            self._send_json({"error": "not found"}, status=404)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def log_message(self, format, *args):
        pass


def start_in_background() -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


if __name__ == "__main__":
    print(f"API listening on http://{HOST}:{PORT}  (Ctrl+C to stop)")
    start_in_background().serve_forever()
