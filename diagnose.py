"""
MT5 Diagnose — prüft für jedes konfigurierte Symbol, ob es handelbar ist,
und hilft, den exakten Krypto-Symbolnamen deines Brokers zu finden.

Starten (im Projektordner, MT5-Terminal offen & eingeloggt):
    python diagnose.py

Zeigt pro Symbol: aufgelöster Name, trade_mode, Alter des letzten Ticks,
bid/ask und das Urteil von broker.is_market_open(). Außerdem listet es alle
Broker-Symbole, deren Name nach Bitcoin/Krypto aussieht.
"""

import time
from datetime import datetime, timezone

from dotenv import load_dotenv

import broker
from config import SYMBOLS

try:
    import MetaTrader5 as mt5
except ImportError:
    mt5 = None


def _fmt_age(seconds: float) -> str:
    if seconds < 90:
        return f"{seconds:.0f}s"
    if seconds < 5400:
        return f"{seconds/60:.1f}min"
    return f"{seconds/3600:.1f}h"


def main():
    if mt5 is None:
        print("MetaTrader5-Paket nicht installiert (pip install MetaTrader5).")
        return

    load_dotenv()
    login, password, server = broker.load_credentials_from_env()
    if not broker.connect(login, password, server):
        print("MT5-Verbindung fehlgeschlagen.")
        return

    now = time.time()
    print("\n" + "=" * 78)
    print(f"DIAGNOSE  ({datetime.now(timezone.utc):%Y-%m-%d %H:%M:%S} UTC, "
          f"{datetime.now():%A})")
    print("=" * 78)

    # ── 1. Konfigurierte Symbole prüfen ──────────────────────────────────────
    mode_names = {0: "disabled", 1: "long-only", 2: "short-only",
                  3: "close-only", 4: "full"}
    print(f"\n{'Key':5} {'MT5-Symbol':16} {'trade_mode':12} {'Tick-Alter':11} "
          f"{'bid/ask':18} {'is_market_open'}")
    print("-" * 78)
    for key, cfg in SYMBOLS.items():
        sym = cfg.mt5_symbol
        mt5.symbol_select(sym, True)  # in Market Watch holen, falls nicht sichtbar
        info = mt5.symbol_info(sym)
        if info is None:
            print(f"{key:5} {sym:16} {'— Symbol nicht gefunden (Name falsch?) —'}")
            continue
        tick = mt5.symbol_info_tick(sym)
        mode = mode_names.get(info.trade_mode, str(info.trade_mode))
        if tick is None or tick.time == 0:
            age_s, quote = "—", "kein Tick"
        else:
            age_s = _fmt_age(now - tick.time)
            quote = f"{tick.bid:.2f}/{tick.ask:.2f}"
        verdict = "JA" if broker.is_market_open(sym) else "nein"
        print(f"{key:5} {sym:16} {mode:12} {str(age_s):11} {quote:18} {verdict}")

    # ── 2. Krypto-Symbole des Brokers auflisten ──────────────────────────────
    print("\n" + "-" * 78)
    print("Mögliche Bitcoin-/Krypto-Symbole bei deinem Broker:")
    print("-" * 78)
    found = []
    for s in (mt5.symbols_get() or ()):
        name = s.name
        low = name.lower()
        if any(tok in low for tok in ("btc", "bitcoin", "xbt", "eth", "crypto")):
            found.append(name)
    if found:
        for name in sorted(found):
            info = mt5.symbol_info(name)
            tick = mt5.symbol_info_tick(name)
            age = _fmt_age(now - tick.time) if tick and tick.time else "—"
            mode = mode_names.get(info.trade_mode, "?") if info else "?"
            print(f"  {name:20} trade_mode={mode:11} letzter Tick: {age}")
    else:
        print("  (keine gefunden — evtl. nicht im Kontotyp verfügbar)")

    print("\nHinweis: Wenn die BTC-Zeile oben 'Symbol nicht gefunden' zeigt oder")
    print("der Tick Stunden alt ist, trage den richtigen Namen aus der Liste in")
    print("config.py bei SYMBOLS['BTC'].mt5_symbol ein.\n")

    broker.shutdown()


if __name__ == "__main__":
    main()
