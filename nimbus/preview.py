"""Static SVG preview of station data: three stacked panels sharing one time axis.

Temperature, pressure and the rain plate have different units, so they get
separate panels (small multiples) instead of one dual-axis chart. Rainy periods
are shaded across all three panels so the "pressure falls, then it rains"
pattern is visible at a glance. Dependency-free (no numpy/matplotlib).
"""

from __future__ import annotations

from datetime import UTC, datetime
from html import escape

INK, INK_2, GRID, SURFACE = "#191919", "#666666", "#e6e6e6", "#ffffff"
SERIES, RAIN_BAND = "#257de0", "#cce3fd"  # categorical slot 1 + its light ramp step


def _nice_ticks(lo: float, hi: float, n: int = 4) -> list[float]:
    span = hi - lo or 1.0
    raw = span / n
    mag = 10 ** len(str(int(raw))) / 10 if raw >= 1 else 0.1
    step = min((s * mag for s in (1, 2, 2.5, 5, 10) if s * mag >= raw), default=raw)
    start = (lo // step) * step
    ticks, v = [], start
    while v <= hi + 1e-9:
        if v >= lo - 1e-9:
            ticks.append(round(v, 6))
        v += step
    return ticks


def render_svg(rows: list[dict], title: str = "Simulated station: 3 days") -> str:
    W, left, right, top = 880, 64, 24, 56
    panel_h, gap = 130, 34
    panels = [
        ("t", "Temperature", "°C", None),
        ("p", "Station pressure", "hPa", None),
        ("rain_a", "Rain plate", "0–1", (0.0, 1.0)),
    ]
    H = top + len(panels) * (panel_h + gap) + 24
    ts0, ts1 = rows[0]["ts"], rows[-1]["ts"]
    plot_w = W - left - right
    X = lambda ts: left + (ts - ts0) / (ts1 - ts0) * plot_w  # noqa: E731

    # contiguous wet spans -> shaded bands
    bands, start = [], None
    for r in rows:
        if r["rain_wet"] and start is None:
            start = r["ts"]
        if not r["rain_wet"] and start is not None:
            bands.append((start, r["ts"]))
            start = None
    if start is not None:
        bands.append((start, ts1))

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" '
        f'font-family="system-ui,-apple-system,Segoe UI,sans-serif">',
        f'<rect width="100%" height="100%" fill="{SURFACE}"/>',
        f'<text x="{left}" y="26" font-size="16" font-weight="600" fill="{INK}">{escape(title)}</text>',
        f'<text x="{left}" y="44" font-size="12" fill="{INK_2}">SIMULATED data from nimbus.simulator. '
        f"Shaded = rain plate wet. Pressure drops before rain.</text>",
    ]
    for i, (key, name, unit, fixed) in enumerate(panels):
        y0 = top + i * (panel_h + gap) + 18
        vals = [r[key] for r in rows]
        lo, hi = fixed or (min(vals), max(vals))
        if not fixed:
            pad = (hi - lo) * 0.08 or 1
            lo, hi = lo - pad, hi + pad
        Y = lambda v, lo=lo, hi=hi, y0=y0: y0 + panel_h - (v - lo) / (hi - lo) * panel_h  # noqa: E731
        out.append(
            f'<text x="{left}" y="{y0 - 6}" font-size="12" font-weight="600" fill="{INK}">'
            f'{escape(name)} <tspan fill="{INK_2}" font-weight="400">({escape(unit)})</tspan></text>'
        )
        for a, b in bands:
            out.append(
                f'<rect x="{X(a):.1f}" y="{y0}" width="{max(1.0, X(b) - X(a)):.1f}" '
                f'height="{panel_h}" fill="{RAIN_BAND}" opacity="0.55"/>'
            )
        for tv in _nice_ticks(lo, hi):
            yy = Y(tv)
            out.append(f'<line x1="{left}" x2="{W - right}" y1="{yy:.1f}" y2="{yy:.1f}" stroke="{GRID}"/>')
            label = f"{tv:g}"
            out.append(
                f'<text x="{left - 8}" y="{yy + 4:.1f}" font-size="11" fill="{INK_2}" '
                f'text-anchor="end">{label}</text>'
            )
        pts = " ".join(f"{X(r['ts']):.1f},{Y(r[key]):.1f}" for r in rows)
        out.append(
            f'<polyline points="{pts}" fill="none" stroke="{SERIES}" stroke-width="2" '
            f'stroke-linejoin="round" stroke-linecap="round"/>'
        )
    # shared time axis: one tick per day at 00:00 UTC
    axis_y = top + len(panels) * (panel_h + gap) - gap + 18 + 16
    day = (ts0 // 86400 + 1) * 86400
    while day <= ts1:
        x = X(day)
        out.append(
            f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{top + 18}" y2="{axis_y - 14}" '
            f'stroke="{GRID}" stroke-dasharray="2 4"/>'
        )
        lab = datetime.fromtimestamp(day, UTC).strftime("%a %d %b")
        out.append(
            f'<text x="{x:.1f}" y="{axis_y}" font-size="11" fill="{INK_2}" text-anchor="middle">{lab}</text>'
        )
        day += 86400
    out.append("</svg>")
    return "\n".join(out)
