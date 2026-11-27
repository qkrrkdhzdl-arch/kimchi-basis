"""Draw the recorded session as a PNG for the docs.

Development helper only: needs Pillow. The agent itself has no dependencies.

    python scripts/plot_session.py basis.sqlite3 docs/figures/session.png
"""

from __future__ import annotations

import sys
from datetime import datetime

from basis.store import Store


def main(argv: list[str]) -> int:
    db = argv[1] if len(argv) > 1 else "basis.sqlite3"
    out = argv[2] if len(argv) > 2 else "docs/figures/session.png"
    from PIL import Image, ImageDraw

    store = Store(db)
    rows = store.observations_since(0.0, symbol="BTC")
    store.close()
    if len(rows) < 2:
        print("not enough observations to plot")
        return 1

    W, H = 1200, 460
    pad_l, pad_r, pad_t, pad_b = 70, 24, 30, 52
    img = Image.new("RGB", (W, H), (10, 13, 18))
    d = ImageDraw.Draw(img)

    gross = [r["gross_bps"] for r in rows]
    net = [r["net_bps"] for r in rows]
    lo = min(min(gross), min(net), 0) - 10
    hi = max(max(gross), max(net), 40) + 10
    times = [r["ts"] for r in rows]

    def x(i: int) -> float:
        return pad_l + (W - pad_l - pad_r) * i / (len(rows) - 1)

    def y(v: float) -> float:
        return pad_t + (H - pad_t - pad_b) * (1 - (v - lo) / (hi - lo))

    for frac in range(5):
        value = lo + (hi - lo) * frac / 4
        d.line([(pad_l, y(value)), (W - pad_r, y(value))], fill=(27, 36, 48))
        d.text((8, y(value) - 6), f"{value:,.0f}", fill=(110, 124, 140))

    floor = 25
    d.rectangle([pad_l, y(floor), W - pad_r, H - pad_b], fill=(22, 14, 16))
    d.line([(pad_l, y(floor)), (W - pad_r, y(floor))], fill=(150, 60, 60))
    d.text((pad_l + 6, y(floor) - 16), "net edge floor, 25 bps", fill=(190, 110, 110))
    d.line([(pad_l, y(0)), (W - pad_r, y(0))], fill=(60, 72, 86))

    for series, colour in ((gross, (126, 224, 255)), (net, (49, 208, 170))):
        points = [(x(i), y(v)) for i, v in enumerate(series)]
        d.line(points, fill=colour, width=2)

    d.text((pad_l, 12), "BTC basis, gross (cyan) and net after cost (green), bps",
           fill=(219, 228, 238))
    first = datetime.fromtimestamp(times[0]).strftime("%H:%M")
    last = datetime.fromtimestamp(times[-1]).strftime("%H:%M")
    d.text((W - pad_r - 330, H - 30), f"recorded {first} to {last} KST, {len(rows)} cycles, "
                                      f"HSK Chain mainnet", fill=(120, 134, 150))
    img.save(out)
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
