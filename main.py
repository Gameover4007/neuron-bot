"""
Main polling loop: for each configured symbol, on its own timeframe, check
for a newly closed bar -> compute the strategy signal -> run it through the
correlation filter -> size & place the trade with the hard 1% stop.

Also starts the local dashboard API (api.py) in the background and keeps
state.py updated, so frontend/index.html shows live data while this runs.

Setup:
    1. pip install -r requirements.txt
    2. copy .env.example to .env and fill in your MT5 login/password/server
    3. confirm every mt5_symbol in config.py against your MT5 Market Watch
    4. python main.py
    5. open frontend/index.html in a browser (separately) to watch it live

Stop with Ctrl+C.
"""

import time
import logging

from dotenv import load_dotenv

import broker
import state
import api
from config import SYMBOLS, POLL_INTERVAL_SECONDS, DAILY_LOSS_LIMIT_PCT
from engine import run_once   # shared trading logic (also used by app.py)

load_dotenv()
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("main")


def main():
    login, password, server = broker.load_credentials_from_env()

    if not broker.connect(login, password, server):
        return

    equity = broker.get_equity()
    state.init(equity, daily_loss_limit_pct=DAILY_LOSS_LIMIT_PCT)
    for key in SYMBOLS:
        state.set_symbol_enabled(key, True)
    api.start_in_background()
    logger.info("Dashboard: http://localhost:%s/dashboard", api.PORT)

    logger.info("Multi-asset bot started. Symbols: %s", ", ".join(SYMBOLS.keys()))
    try:
        while True:
            run_once()
            time.sleep(POLL_INTERVAL_SECONDS)
    except KeyboardInterrupt:
        logger.info("Stopping...")
    finally:
        broker.shutdown()


if __name__ == "__main__":
    main()
