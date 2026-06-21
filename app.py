"""
Multi-Asset Bot — Desktop App Entry Point
==========================================
Starte diese Datei um alles in einem einzigen Prozess zu öffnen:
  - Trading Bot (MT5-Verbindung, Strategien, Order-Placement)
  - Dashboard API (localhost:8765)
  - Desktop-Fenster (pywebview, kein Browser nötig)

Starten:
    python app.py          (mit Terminal / Logs sichtbar)
    pythonw app.pyw        (kein Terminal-Fenster, stilles Starten)

Beenden: Fenster schließen oder Strg+C im Terminal.
"""

import sys
import os
import time
import threading
import logging
import urllib.request

from dotenv import load_dotenv
import webview

# ── Projekt-Imports ─────────────────────────────────────────────────────────
import broker
import state
import api
from config import SYMBOLS, POLL_INTERVAL_SECONDS, DAILY_LOSS_LIMIT_PCT
from engine import run_once   # shared trading logic (also used by main.py)

# ── Logging ──────────────────────────────────────────────────────────────────
_LOG_FILE = os.path.join(os.path.dirname(__file__), "bot.log")
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(_LOG_FILE, encoding="utf-8"),
    ],
)
logger = logging.getLogger("app")

# ── Bot-State ────────────────────────────────────────────────────────────────
_stop_event = threading.Event()


def _bot_loop():
    """Läuft in einem Daemon-Thread – stoppt wenn _stop_event gesetzt wird."""
    logger.info("Bot-Loop gestartet. Symbole: %s", ", ".join(SYMBOLS.keys()))
    while not _stop_event.is_set():
        try:
            run_once()
        except Exception as e:
            logger.error("Fehler in run_once: %s", e, exc_info=True)
        _stop_event.wait(POLL_INTERVAL_SECONDS)
    logger.info("Bot-Loop beendet.")


def _wait_for_api(timeout: float = 12.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            urllib.request.urlopen("http://localhost:8765/api/state", timeout=1)
            return True
        except Exception:
            time.sleep(0.3)
    return False


# ── Haupt-Einstiegspunkt ─────────────────────────────────────────────────────
def main():
    load_dotenv()

    # 1. MT5 verbinden (falls Credentials vorhanden)
    connected = False
    try:
        login, password, server = broker.load_credentials_from_env()
        connected = broker.connect(login, password, server)
    except Exception as e:
        logger.warning("MT5-Verbindung fehlgeschlagen: %s", e)
        logger.warning("Dashboard startet im Demo-Modus. Zugangsdaten unter ⚙ Einstellungen eingeben.")

    # 2. State initialisieren
    if connected:
        equity = broker.get_equity()
        state.init(equity, daily_loss_limit_pct=DAILY_LOSS_LIMIT_PCT)
        for key in SYMBOLS:
            state.set_symbol_enabled(key, True)
    else:
        state.init(0.0, daily_loss_limit_pct=DAILY_LOSS_LIMIT_PCT)
        state.log_event("MT5 nicht verbunden – starte im Demo-Modus", kind="info")

    # 3. API-Server starten
    api.start_in_background()
    logger.info("Dashboard API gestartet: http://localhost:8765/dashboard")

    # 4. Bot-Loop in Hintergrund-Thread starten (nur wenn verbunden)
    if connected:
        bot_thread = threading.Thread(target=_bot_loop, daemon=True, name="BotLoop")
        bot_thread.start()

    # 5. Warten bis API antwortet
    logger.info("Warte auf API…")
    _wait_for_api(timeout=12)

    # 6. Desktop-Fenster öffnen (blockiert bis Fenster geschlossen)
    logger.info("Öffne Dashboard-Fenster…")
    window = webview.create_window(
        title="NEURON",
        url="http://localhost:8765/dashboard",
        width=1600,
        height=950,
        min_size=(1200, 700),
        resizable=True,
        background_color="#080a0f",
    )

    def on_closing():
        logger.info("Fenster geschlossen – fahre Bot herunter…")
        _stop_event.set()
        if connected:
            broker.shutdown()

    window.events.closing += on_closing
    webview.start(debug=False)

    logger.info("App beendet.")


if __name__ == "__main__":
    main()
