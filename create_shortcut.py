"""
Erstellt das App-Icon und eine Desktop-Verknüpfung für den Multi-Asset Bot.
Einmalig ausführen: python create_shortcut.py
"""
import os
import struct
import zlib
import winreg
import subprocess
import sys

APP_DIR  = os.path.dirname(os.path.abspath(__file__))
ICON_OUT = os.path.join(APP_DIR, "icon.ico")
PYW_PATH = os.path.join(APP_DIR, "start.pyw")
PYTHONW  = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
DESKTOP  = os.path.join(os.path.expanduser("~"), "Desktop")
LNK_PATH = os.path.join(DESKTOP, "Multi-Asset Bot.lnk")


# ── Icon generieren (reines Python, kein Pillow nötig) ───────────────────────
def _png_chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

def _make_png(size: int) -> bytes:
    """Erzeugt ein minimales PNG mit dem Bot-Logo (dunkler Hintergrund + Chart-Symbol)."""
    w = h = size
    # Farben (RGBA)
    BG   = (8,  10, 15,  255)   # --bg
    SURF = (15, 17, 26,  255)   # --surface
    BLUE = (79, 142, 247, 255)  # --blue
    GRN  = (34, 212, 106, 255)  # --green
    RED  = (240, 84,  84,  255) # --red

    pixels = [list(BG) for _ in range(w * h)]

    def px(x, y, c):
        if 0 <= x < w and 0 <= y < h:
            pixels[y * w + x] = list(c)

    def fill_rect(x0, y0, x1, y1, c):
        for yy in range(y0, y1):
            for xx in range(x0, x1):
                px(xx, yy, c)

    def fill_circle(cx, cy, r, c):
        for yy in range(cy - r, cy + r + 1):
            for xx in range(cx - r, cx + r + 1):
                if (xx - cx)**2 + (yy - cy)**2 <= r**2:
                    px(xx, yy, c)

    s = size / 64  # scale factor

    # Hintergrund-Kreis (abgerundet)
    fill_circle(w//2, h//2, int(28*s), SURF)

    # Mini-Candlestick-Chart
    bars = [
        (int(12*s), int(40*s), int(20*s), int(22*s), False),  # red bar
        (int(20*s), int(36*s), int(28*s), int(26*s), True),   # green bar
        (int(28*s), int(30*s), int(36*s), int(20*s), True),   # green bar
        (int(36*s), int(24*s), int(44*s), int(14*s), True),   # green bar (tall)
        (int(44*s), int(20*s), int(52*s), int(28*s), False),  # red bar
    ]
    for x0, y_top, x1, y_bot_h, is_green in bars:
        col = GRN if is_green else RED
        body_top = min(y_top, y_bot_h)
        body_bot = max(y_top, y_bot_h)
        fill_rect(x0, body_top, x1, body_bot, col)
        # wick
        mid_x = (x0 + x1) // 2
        for yy in range(body_top - int(4*s), body_top):
            px(mid_x, yy, col)
        for yy in range(body_bot, body_bot + int(4*s)):
            px(mid_x, yy, col)

    # EMA-Linie (blau, diagonal)
    prev = None
    for x in range(int(10*s), int(54*s)):
        t = (x - int(10*s)) / (int(44*s))
        y = int((44 - 28*t) * s)
        if prev:
            for dy in range(-1, 2):
                px(x, y+dy, BLUE)
        prev = (x, y)

    # Raw image data (RGBA)
    raw = b""
    for row in pixels:
        raw += b"\x00"  # filter type None
        for px_val in row:
            raw += bytes(px_val)

    compressed = zlib.compress(raw, 9)

    png = b"\x89PNG\r\n\x1a\n"
    png += _png_chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
    png += _png_chunk(b"IDAT", compressed)
    png += _png_chunk(b"IEND", b"")
    return png


def _png_to_ico(sizes=(256, 64, 32, 16)) -> bytes:
    pngs = [(s, _make_png(s)) for s in sizes]

    # ICO header
    num = len(pngs)
    header = struct.pack("<HHH", 0, 1, num)  # reserved, type=1 (icon), count

    offset = 6 + num * 16
    entries = b""
    for size, data in pngs:
        w = size if size < 256 else 0
        h = size if size < 256 else 0
        entries += struct.pack("<BBBBHHII", w, h, 0, 0, 1, 32, len(data), offset)
        offset += len(data)

    body = b"".join(d for _, d in pngs)
    return header + entries + body


def create_icon():
    ico = _png_to_ico()
    with open(ICON_OUT, "wb") as f:
        f.write(ico)
    print(f"Icon erstellt: {ICON_OUT}")


# ── Windows-Verknüpfung erstellen ────────────────────────────────────────────
def create_shortcut():
    ps = f"""
$ws  = New-Object -ComObject WScript.Shell
$lnk = $ws.CreateShortcut('{LNK_PATH}')
$lnk.TargetPath      = '{PYTHONW}'
$lnk.Arguments       = '"{PYW_PATH}"'
$lnk.WorkingDirectory= '{APP_DIR}'
$lnk.IconLocation    = '{ICON_OUT},0'
$lnk.Description     = 'Multi-Asset Trading Bot'
$lnk.WindowStyle     = 1
$lnk.Save()
"""
    result = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
        capture_output=True, text=True,
    )
    if result.returncode == 0:
        print(f"Verknüpfung erstellt: {LNK_PATH}")
    else:
        print("Fehler:", result.stderr)


if __name__ == "__main__":
    create_icon()
    create_shortcut()
    print("\nFertig! 'Multi-Asset Bot' liegt jetzt auf dem Desktop.")
    print("Doppelklick darauf startet App + Bot in einem Fenster.")
