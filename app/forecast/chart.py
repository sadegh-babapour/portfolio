"""The decline chart as inline SVG, drawn on the server from a fit result (app/forecast/api.py
run_fit). A semi-log plot, as decline curves are read: rate on a log scale against time.

Drawn in Python so the chart appears without JavaScript (link previews, LLM readers) and the
page script only swaps in new HTML. Colours come from CSS classes (static/forecast.css), so
the light and dark themes apply.
"""
from __future__ import annotations

import math
from html import escape

# (width, height, left, right, top, bottom) in SVG units. The compact chart is drawn for
# phones, so its labels stay readable instead of shrinking with a wide drawing.
WIDE = (760, 380, 58, 18, 34, 34)
COMPACT = (400, 330, 44, 10, 34, 30)
MIN_LABEL_GAP = 44  # pixels between year labels


def _month_index(text: str) -> int:
    year, month = text.split("-")
    return int(year) * 12 + int(month) - 1


def _fmt_rate(value: float) -> str:
    if value >= 100:
        return f"{value:,.0f}"
    if value >= 1:
        return f"{value:.1f}"
    return f"{value:.2g}"


def _tick(value: float) -> str:
    """Axis labels stay short: 10k, 100k, 1M."""
    if value >= 1e6:
        return f"{value / 1e6:g}M"
    if value >= 1e4:
        return f"{value / 1e3:g}k"
    return _fmt_rate(value)


def decline_charts(result: dict, *, years_ahead: int | None = 10) -> str:
    """Both sizes; CSS shows one (static/pages.css)."""
    return (decline_chart(result, years_ahead=years_ahead, size=WIDE, cls="is-wide")
            + decline_chart(result, years_ahead=years_ahead, size=COMPACT, cls="is-compact"))


def decline_chart(result: dict, *, years_ahead: int | None = 10, size=WIDE, cls: str = "") -> str:
    WIDTH, HEIGHT, LEFT, RIGHT, TOP, BOTTOM = size
    unit = result["units"]["rate"]
    history = [(m, r) for m, r in result["series"]["history"]]
    fitted = result["series"]["fitted"]
    forecast = result["series"]["forecast"]
    limit = result["settings"]["economic_limit"]

    start = _month_index(history[0][0])
    last_history = _month_index(history[-1][0])
    end = last_history
    if forecast:
        end = _month_index(forecast[-1][0])
        if years_ahead is not None:
            end = min(end, last_history + 12 * years_ahead)
    end = max(end, start + 12)
    forecast = [(m, r) for m, r in forecast if _month_index(m) <= end]

    rates = [r for _, r in history if r > 0] + [r for _, r in fitted if r > 0] + [r for _, r in forecast if r > 0]
    rates.append(limit)
    top_rate = max(rates)
    low_rate = max(min(rates), top_rate / 1e4)
    y_lo = math.floor(math.log10(low_rate))
    y_hi = math.ceil(math.log10(top_rate))
    if y_hi == y_lo:
        y_hi += 1

    plot_w = WIDTH - LEFT - RIGHT
    plot_h = HEIGHT - TOP - BOTTOM

    def x(month_index: float) -> float:
        return LEFT + (month_index - start) / (end - start) * plot_w

    def y(rate: float) -> float:
        rate = max(rate, 10 ** y_lo)
        return TOP + (y_hi - math.log10(rate)) / (y_hi - y_lo) * plot_h

    parts = [
        f'<svg class="fc-chart {cls}" viewBox="0 0 {WIDTH} {HEIGHT}" role="img" '
        f'aria-label="{escape(_summary(result), quote=True)}" xmlns="http://www.w3.org/2000/svg">'
    ]

    # Fit window: from the fit start to the end of the history.
    fit_start = _month_index(result["settings"]["fit_start"])
    parts.append(f'<rect class="fc-window" x="{x(fit_start):.1f}" y="{TOP}" '
                 f'width="{x(last_history + 1) - x(fit_start):.1f}" height="{plot_h}"/>')

    # Grid and y labels: every decade, plus 2 and 5 when there are few decades.
    minors = (1, 2, 5) if y_hi - y_lo <= 3 else (1,)
    for decade in range(y_lo, y_hi + 1):
        for step in minors:
            value = step * 10 ** decade
            if not 10 ** y_lo <= value <= 10 ** y_hi:
                continue
            cls = "fc-grid" if step == 1 else "fc-grid is-minor"
            parts.append(f'<line class="{cls}" x1="{LEFT}" x2="{WIDTH - RIGHT}" y1="{y(value):.1f}" y2="{y(value):.1f}"/>')
            parts.append(f'<text class="fc-tick" x="{LEFT - 6}" y="{y(value) + 4:.1f}" text-anchor="end">{_tick(value)}</text>')

    # X labels: years, thinned so they never crowd.
    years = range(start // 12 + 1, end // 12 + 1)
    year_px = 12 * plot_w / (end - start)
    every = next(step for step in (1, 2, 5, 10, 20) if step * year_px >= MIN_LABEL_GAP or step == 20)
    for year in years:
        if year % every:
            continue
        xi = x(year * 12)
        parts.append(f'<line class="fc-grid is-minor" x1="{xi:.1f}" x2="{xi:.1f}" y1="{TOP}" y2="{TOP + plot_h}"/>')
        parts.append(f'<text class="fc-tick" x="{xi:.1f}" y="{HEIGHT - BOTTOM + 18}" text-anchor="middle">{year}</text>')
    parts.append(f'<text class="fc-tick fc-unit" x="4" y="{TOP - 12}">{escape(unit)}</text>')

    # Economic limit.
    parts.append(f'<line class="fc-limit" x1="{LEFT}" x2="{WIDTH - RIGHT}" y1="{y(limit):.1f}" y2="{y(limit):.1f}"/>')
    parts.append(f'<text class="fc-tick fc-limit-label" x="{WIDTH - RIGHT - 4}" y="{y(limit) - 6:.1f}" '
                 f'text-anchor="end">economic limit {_fmt_rate(limit)}</text>')

    # Terminal-decline switch, when it falls inside the chart.
    switch = result.get("terminal_switch_month")
    if switch and start <= _month_index(switch) <= end:
        xs = x(_month_index(switch))
        parts.append(f'<line class="fc-switch" x1="{xs:.1f}" x2="{xs:.1f}" y1="{TOP}" y2="{TOP + plot_h}"/>')
        # Label on whichever side of the line has room.
        near_right = xs > WIDTH - RIGHT - 110
        anchor, dx = ("end", -4) if near_right else ("start", 4)
        parts.append(f'<text class="fc-tick" x="{xs + dx:.1f}" y="{TOP + 12}" text-anchor="{anchor}">terminal decline</text>')

    # History points (zero months cannot sit on a log scale and are left off).
    for month, rate in history:
        if rate <= 0:
            continue
        cls = "fc-point" if _month_index(month) >= fit_start else "fc-point is-outside"
        parts.append(f'<circle class="{cls}" cx="{x(_month_index(month) + 0.5):.1f}" cy="{y(rate):.1f}" r="2.6">'
                     f'<title>{escape(month)}: {_fmt_rate(rate)} {escape(unit)}</title></circle>')

    def path(points, cls):
        coords = [f"{x(_month_index(m) + 0.5):.1f},{y(r):.1f}" for m, r in points if r > 0]
        if len(coords) >= 2:
            parts.append(f'<polyline class="{cls}" points="{" ".join(coords)}"/>')

    path(fitted, "fc-fit")
    path(([fitted[-1]] if fitted else []) + list(forecast), "fc-forecast")

    # Legend.
    legend = (("fc-point", "history"), ("fc-fit", "fit"), ("fc-forecast", "forecast"))
    lx = max(LEFT, 4 + 7 * len(unit) + 14)  # after the unit label (about 7 units a character)
    for cls, label in legend:
        if cls == "fc-point":
            parts.append(f'<circle class="{cls}" cx="{lx + 5}" cy="{TOP - 16}" r="3"/>')
        else:
            parts.append(f'<line class="{cls}" x1="{lx}" x2="{lx + 16}" y1="{TOP - 16}" y2="{TOP - 16}"/>')
        parts.append(f'<text class="fc-tick" x="{lx + 22}" y="{TOP - 12}">{label}</text>')
        lx += 92 if WIDTH > 500 else 76
    parts.append("</svg>")
    return "".join(parts)


def _summary(result: dict) -> str:
    fit = result["fit"]
    name = result["well"].get("name") or "Well"
    return (f"{name}: {result['settings']['model']} decline, b = {fit['b']:.2f}, "
            f"EUR {result['volumes']['eur']:,.0f} {result['units']['volume']}.")
