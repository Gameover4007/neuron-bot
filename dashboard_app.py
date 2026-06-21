"""
Standalone desktop window for the live dashboard.
Run this instead of (or alongside) main.py:

    python dashboard_app.py

Opens a native desktop window showing frontend/dashboard.html.
The bot (main.py) must also be running so the API at localhost:8765 has live data.
If main.py is not running, the dashboard shows demo data automatically.

To run both at once (recommended):
    Start main.py in one terminal, then run this in another.
    Or use the combined launcher below.
"""

import sys
import threading
import time
import webview


API_URL = "http://localhost:8765"
POLL_INTERVAL = 0.5   # seconds to wait for API before giving up and opening anyway


def _wait_for_api(timeout: float = 8.0):
    """Block until the API is reachable or timeout expires."""
    import urllib.request
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            urllib.request.urlopen(f"{API_URL}/api/state", timeout=1)
            return True
        except Exception:
            time.sleep(POLL_INTERVAL)
    return False


def main():
    print("Waiting for API server at", API_URL, "...")
    reachable = _wait_for_api(timeout=10)
    if not reachable:
        print("API not reachable — dashboard will show demo data (start main.py for live data)")

    window = webview.create_window(
        title="Multi-Asset Bot · Dashboard",
        url=f"{API_URL}/dashboard",
        width=1600,
        height=900,
        min_size=(1200, 700),
        resizable=True,
        background_color="#080a0f",
    )
    webview.start(debug=False)


if __name__ == "__main__":
    main()
