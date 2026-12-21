"""A small SVG plotter for the forecast pages: points, lines and filled bands on linear or
log axes, drawn on the server so the charts appear without JavaScript.

app/forecast/chart.py describes *what* to draw (which series, which axes); this module only
knows *how*: scales, ticks, grid, legend. Colours come from CSS classes (static/pages.css), so
the light and dark themes apply.

Three kinds of x axis:
- "month": x is a month index (year * 12 + month - 1, plus 0.5 for mid-month); ticks are years.
- "number": any positive or zero number (months on production, cumulative volume), linear or log.
Log axes leave out points at or below zero, which have no place on them.

Zoom and the fit-start handle (static/forecast-chart.js): a chart that names a zoom field gets
its frame and axis ranges as data attributes, so the browser can turn a dragged box into data
values; the server then redraws with those exact ranges (Axis.fixed) and clips to the frame.
A handle is a vertical line the reader drags to pick a month (the fit start).
"""
from __future__ import annotations

import math
import itertools
from dataclasses import dataclass, field
from html import escape

# (width, height, left, right, top, bottom) in SVG units. The compact size is drawn for
# phones, so its labels stay readable instead of shrinking with a wide drawing.
WIDE = (760, 380, 58, 18, 34, 40)
COMPACT = (400, 330, 46, 10, 34, 36)
MIN_LABEL_GAP = 46  # pixels between x labels
LOG_SPAN = 1e4  # a log axis shows at most four decades below its top


@dataclass
class Axis:
    kind: str = "number"  # "month" or "number"
    log: bool = False
    label: str = ""  # unit or name, written at the end of the axis
    lo: float | None = None  # fixed range; None = from the data
    hi: float | None = None
    fixed: bool = False  # use lo/hi exactly (a zoom), without rounding to nice steps or decades


@dataclass
class Series:
    style: str  # "points", "line" or "band"
    cls: str  # CSS class
    points: list  # (x, y) for points and lines; (x, y_low, y_high) for bands
    label: str | None = None  # legend entry; None = not in the legend
    titles: list[str] | None = None  # hover text per point ("points" only)
    keys: list[str] | None = None  # per point, written as data-key (the month, for data cleaning)


@dataclass
class Mark:
    """A reference line across the plot: horizontal at y, or vertical at x."""
    cls: str
    y: float | None = None
    x: float | None = None
    label: str = ""


@dataclass
class Handle:
    """A vertical line the reader drags to pick a month; the script writes the month into the
    form field `name`. It snaps to the chart's points (their data-key months) up to `latest`."""
    x: float
    label: str
    name: str
    latest: str | None = None  # the last month it may reach (YYYY-MM); None = any


@dataclass
class Plot:
    x: Axis
    y: Axis
    series: list[Series] = field(default_factory=list)
    marks: list[Mark] = field(default_factory=list)
    shade: tuple[float, float] | None = None  # an x range to shade (the fit window)
    aria: str = ""
    zoom_name: str | None = None  # the form field holding this chart's zoom; None = no zoom
    handle: Handle | None = None  # a draggable month line (the fit start)


_clip_ids = itertools.count(1)
ZOOM_PATTERN = r"^-?[0-9.eE+-]{1,24}(,-?[0-9.eE+-]{1,24}){3}$"


def parse_zoom(text: str | None) -> tuple[float, float, float, float] | None:
    """'x0,x1,y0,y1' in data units (log axes in plain values) -> the four numbers, or None when
    missing or unusable (then the chart simply is not zoomed)."""
    if not text:
        return None
    try:
        x0, x1, y0, y1 = (float(v) for v in text.split(","))
    except ValueError:
        return None
    if not all(math.isfinite(v) for v in (x0, x1, y0, y1)) or x1 <= x0 or y1 <= y0:
        return None
    return x0, x1, y0, y1


def zoomed(plot: Plot, text: str | None, name: str) -> Plot:
    """Name the chart's zoom field and, when a zoom is set, fix both axes to it. A zoom that
    makes no sense on the current axes (a log range below zero) is ignored."""
    plot.zoom_name = name
    zoom = parse_zoom(text)
    if zoom is None:
        return plot
    x0, x1, y0, y1 = zoom
    if (plot.x.log and x0 <= 0) or (plot.y.log and y0 <= 0):
        return plot
    plot.x.lo, plot.x.hi, plot.x.fixed = x0, x1, True
    plot.y.lo, plot.y.hi, plot.y.fixed = y0, y1, True
    return plot


def fmt_number(value: float) -> str:
    if value == 0:
        return "0"
    if abs(value) >= 100:
        return f"{value:,.0f}"
    if abs(value) >= 1:
        return f"{value:.1f}"
    return f"{value:.2g}"


def tick_label(value: float) -> str:
    """Short axis labels: 10k, 2.5M."""
    if abs(value) >= 1e6:
        return f"{value / 1e6:g}M"
    if abs(value) >= 1e4:
        return f"{value / 1e3:g}k"
    if value == int(value):
        return f"{value:,.0f}"
    return fmt_number(value) if abs(value) >= 1 else f"{value:g}"


def _nice_step(span: float, target: int) -> float:
    raw = span / max(target, 1)
    power = 10 ** math.floor(math.log10(raw))
    for step in (1, 2, 2.5, 5, 10):
        if step * power >= raw:
            return step * power
    return 10 * power


class _Scale:
    """Maps data values to pixels along one axis."""

    def __init__(self, axis: Axis, values: list[float], start_px: float, end_px: float):
        self.axis, self.start_px, self.end_px = axis, start_px, end_px
        if axis.fixed and axis.lo is not None and axis.hi is not None:
            # A zoom: exactly the range asked for (log scales in decades, as below).
            self.lo = math.log10(axis.lo) if axis.log else axis.lo
            self.hi = math.log10(axis.hi) if axis.log else axis.hi
        elif axis.log:
            positive = [v for v in values if v > 0]
            top = axis.hi or (max(positive) if positive else 10.0)
            bottom = axis.lo or (min(positive) if positive else top / 10)
            bottom = max(bottom, top / LOG_SPAN)
            self.lo = math.floor(math.log10(bottom))
            self.hi = math.ceil(math.log10(top))
            if self.hi == self.lo:
                self.hi += 1
        else:
            finite = [v for v in values if math.isfinite(v)]
            lo = axis.lo if axis.lo is not None else min(finite + [0.0] if axis.kind == "number" else finite or [0.0])
            hi = axis.hi if axis.hi is not None else max(finite or [1.0])
            if hi <= lo:
                hi = lo + 1
            if axis.kind == "number":
                step = _nice_step(hi - lo, 5)
                lo = math.floor(lo / step) * step
                hi = math.ceil(hi / step) * step
            self.lo, self.hi = lo, hi

    def __call__(self, value: float) -> float:
        if self.axis.log:
            value = math.log10(max(value, 10 ** self.lo))
        share = (value - self.lo) / (self.hi - self.lo)
        return self.start_px + share * (self.end_px - self.start_px)

    def visible(self, value: float) -> bool:
        return value > 0 if self.axis.log else math.isfinite(value)

    def ticks(self, length_px: float) -> list[tuple[float, str, str]]:
        """(value, label, grid) triples; grid is "major", "minor" or "log-minor". A label may be
        empty: log axes draw a faint line at every 2-9 of a decade, like log paper, but label
        only the decades (and 2 and 5 when there are few decades and room)."""
        if self.axis.kind == "month":
            first, last = int(self.lo // 12) + 1, int(self.hi // 12)
            year_px = 12 * length_px / (self.hi - self.lo)
            if 4 * year_px >= 4 * MIN_LABEL_GAP * 1.6 and self.hi - self.lo <= 48:
                # Zoomed in to a few years: label months (every 1, 2, 3 or 6) as 2024-04.
                month_px = year_px / 12
                every = next(s for s in (1, 2, 3, 6) if s * month_px >= MIN_LABEL_GAP * 1.4 or s == 6)
                start = int(math.ceil(self.lo))
                return [(m, f"{m // 12}-{m % 12 + 1:02d}", "minor")
                        for m in range(start, int(self.hi) + 1) if m % every == 0]
            every = next(s for s in (1, 2, 5, 10, 20) if s * year_px >= MIN_LABEL_GAP or s == 20)
            return [(year * 12, str(year), "minor") for year in range(first, last + 1) if year % every == 0]
        if self.axis.log:
            decades = self.hi - self.lo
            labelled = (1, 2, 5) if decades * 3 * MIN_LABEL_GAP <= length_px * 1.6 else (1,)
            if decades < 0.7:  # zoomed into part of a decade: label every step
                labelled = tuple(range(1, 10))
            out = []
            for decade in range(math.floor(self.lo), math.ceil(self.hi) + 1):
                for step in range(1, 10):
                    value = step * 10 ** decade
                    if not 10 ** self.lo * (1 - 1e-9) <= value <= 10 ** self.hi * (1 + 1e-9):
                        continue
                    label = tick_label(value) if step in labelled else ""
                    out.append((value, label, "major" if step == 1 else "log-minor"))
            return out
        count = max(2, int(length_px // (MIN_LABEL_GAP * 1.4)))
        step = _nice_step(self.hi - self.lo, count)
        value = math.ceil(self.lo / step) * step
        out = []
        while value <= self.hi + step * 1e-9:
            out.append((value, tick_label(round(value, 10)), "minor"))
            value += step
        return out


LEGEND_ROW = 18  # px per extra legend row


def _legend_layout(plot: Plot, width: int, left: int, right: int) -> list[tuple[Series, float, int]]:
    """(series, x, row) for each legend entry, wrapping onto more rows when the width runs out."""
    start = max(left, 4 + 7 * len(plot.y.label) + 14)
    step = 92 if width > 500 else 74
    out, lx, row = [], start, 0
    for s in plot.series:
        if not s.label:
            continue
        item = max(step, 30 + 7 * len(s.label))
        if lx + 22 + 7 * len(s.label) > width - right and lx > start:
            lx, row = start, row + 1
        out.append((s, lx, row))
        lx += item
    return out


def _label_width(text: str) -> float:
    return 6.5 * len(text)  # about 6.5 units a character at the 12px tick size


def render(plot: Plot, *, size=WIDE, cls: str = "") -> str:
    width, height, left, right, top, bottom = size
    legend = _legend_layout(plot, width, left, right)
    rows = max((row for _, _, row in legend), default=0)
    top += rows * LEGEND_ROW  # room for a wrapped legend; the drawing grows to keep the plot size
    height += rows * LEGEND_ROW
    plot_w, plot_h = width - left - right, height - top - bottom

    xs, ys = [], []
    for s in plot.series:
        for p in s.points:
            xs.append(p[0])
            ys.extend(p[1:])
    for m in plot.marks:
        if m.y is not None:
            ys.append(m.y)
    if plot.shade:
        xs.extend(plot.shade)
    if not xs:
        xs, ys = [0.0, 1.0], [1.0, 10.0]
    sx = _Scale(plot.x, xs, left, left + plot_w)
    sy = _Scale(plot.y, ys, top + plot_h, top)  # y grows upwards

    data = ""
    if plot.zoom_name or plot.handle:
        # What static/forecast-chart.js needs to turn a position into a data value.
        data = (f' data-frame="{left} {top} {plot_w} {plot_h}"'
                f' data-x="{plot.x.kind} {int(plot.x.log)} {sx.lo:.10g} {sx.hi:.10g}"'
                f' data-y="{plot.y.kind} {int(plot.y.log)} {sy.lo:.10g} {sy.hi:.10g}"')
        if plot.handle:  # the script can draw the line even when a zoom has hidden it
            data += f' data-handle="{escape(plot.handle.name, quote=True)}"'
            if plot.handle.latest:
                data += f' data-latest="{escape(plot.handle.latest, quote=True)}"'
        if plot.zoom_name:
            data += f' data-zoom="{escape(plot.zoom_name, quote=True)}"'
            if plot.x.fixed:
                data += ' data-zoomed="1"'
    clip = f"fc-clip-{next(_clip_ids)}"
    parts = [f'<svg class="fc-chart {cls}" viewBox="0 0 {width} {height}" role="img" '
             f'aria-label="{escape(plot.aria, quote=True)}" xmlns="http://www.w3.org/2000/svg"{data}>'
             f'<defs><clipPath id="{clip}"><rect x="{left}" y="{top}" width="{plot_w}" height="{plot_h}"/>'
             '</clipPath></defs>']
    if plot.shade:
        x0, x1 = sx(plot.shade[0]), sx(plot.shade[1])
        parts.append(f'<rect class="fc-window" x="{x0:.1f}" y="{top}" width="{max(x1 - x0, 0):.1f}" height="{plot_h}"/>')

    # Grid. Linear axes get even, light lines; log axes look like log paper: a firm line at each
    # decade and faint lines at 2-9 between, so the two kinds of axis never look alike.
    grid_class = {"major": "fc-grid is-decade", "minor": "fc-grid", "log-minor": "fc-grid is-log-minor"}
    for value, label, grid in sy.ticks(plot_h):
        yy = sy(value)
        parts.append(f'<line class="{grid_class[grid]}" x1="{left}" x2="{left + plot_w}" y1="{yy:.1f}" y2="{yy:.1f}"/>')
        if label:
            parts.append(f'<text class="fc-tick" x="{left - 6}" y="{yy + 4:.1f}" text-anchor="end">{label}</text>')
    for value, label, grid in sx.ticks(plot_w):
        xx = sx(value)
        if not left - 0.5 <= xx <= left + plot_w + 0.5:
            continue
        line = grid_class[grid] if plot.x.log else "fc-grid is-minor"
        parts.append(f'<line class="{line}" x1="{xx:.1f}" x2="{xx:.1f}" y1="{top}" y2="{top + plot_h}"/>')
        if label:
            parts.append(f'<text class="fc-tick" x="{xx:.1f}" y="{top + plot_h + 18}" text-anchor="middle">{label}</text>')
    if plot.y.label:
        parts.append(f'<text class="fc-tick fc-unit" x="4" y="22">{escape(plot.y.label)}</text>')
    if plot.x.label:
        parts.append(f'<text class="fc-tick fc-unit" x="{left + plot_w}" y="{height - 4}" '
                     f'text-anchor="end">{escape(plot.x.label)}</text>')

    parts.append(f'<g clip-path="url(#{clip})">')  # a zoom leaves data outside the frame
    for mark in plot.marks:
        if mark.y is not None and sy.visible(mark.y):
            yy = sy(mark.y)
            parts.append(f'<line class="{mark.cls}" x1="{left}" x2="{left + plot_w}" y1="{yy:.1f}" y2="{yy:.1f}"/>')
            if mark.label:
                parts.append(f'<text class="fc-tick {mark.cls}-label" x="{left + plot_w - 4}" y="{yy - 6:.1f}" '
                             f'text-anchor="end">{escape(mark.label)}</text>')
        elif mark.x is not None and sx.visible(mark.x) and sx.lo <= _axis_value(plot.x, mark.x) <= sx.hi:
            xx = sx(mark.x)
            parts.append(f'<line class="{mark.cls}" x1="{xx:.1f}" x2="{xx:.1f}" y1="{top}" y2="{top + plot_h}"/>')
            if mark.label:
                # Right of the line when it fits, else left of it, but never over the y labels.
                text_w = _label_width(mark.label)
                if xx + 4 + text_w <= left + plot_w:
                    tx, anchor = xx + 4, "start"
                else:
                    tx, anchor = max(xx - 4, left + 4 + text_w), "end"
                parts.append(f'<text class="fc-tick" x="{tx:.1f}" y="{top + 12}" text-anchor="{anchor}">{escape(mark.label)}</text>')

    for s in plot.series:
        if s.style == "band":
            upper = [(sx(x), sy(hi)) for x, lo, hi in s.points if sx.visible(x) and sy.visible(hi)]
            lower = [(sx(x), sy(lo if sy.visible(lo) else 10 ** sy.lo if plot.y.log else lo))
                     for x, lo, hi in s.points if sx.visible(x) and sy.visible(hi)]
            if len(upper) >= 2:
                coords = " ".join(f"{a:.1f},{b:.1f}" for a, b in upper + lower[::-1])
                parts.append(f'<polygon class="{s.cls}" points="{coords}"/>')
        elif s.style == "line":
            # Break the line where a point cannot be drawn (zero on a log axis).
            run: list[str] = []
            for x, y in s.points:
                if sx.visible(x) and sy.visible(y):
                    run.append(f"{sx(x):.1f},{sy(y):.1f}")
                    continue
                if len(run) >= 2:
                    parts.append(f'<polyline class="{s.cls}" points="{" ".join(run)}"/>')
                run = []
            if len(run) >= 2:
                parts.append(f'<polyline class="{s.cls}" points="{" ".join(run)}"/>')
        else:
            for i, (x, y) in enumerate(s.points):
                if not (sx.visible(x) and sy.visible(y)):
                    continue
                title = f"<title>{escape(s.titles[i])}</title>" if s.titles else ""
                key = f' data-key="{escape(s.keys[i], quote=True)}"' if s.keys else ""
                parts.append(f'<circle class="{s.cls}" cx="{sx(x):.1f}" cy="{sy(y):.1f}" r="2.6"{key}>{title}</circle>')

    parts.append("</g>")
    if plot.handle and sx.visible(plot.handle.x) and sx.lo <= _axis_value(plot.x, plot.handle.x) <= sx.hi:
        hx, label, name = plot.handle.x, plot.handle.label, plot.handle.name
        xx = sx(hx)
        text_w = _label_width(label)
        tx, anchor = (xx + 6, "start") if xx + 6 + text_w <= left + plot_w else (xx - 6, "end")
        parts.append(f'<g class="fc-handle" data-input="{escape(name, quote=True)}">'
                     f'<line class="fc-handle-line" x1="{xx:.1f}" x2="{xx:.1f}" y1="{top}" y2="{top + plot_h}"/>'
                     f'<text class="fc-tick fc-handle-label" x="{tx:.1f}" y="{top + plot_h - 8}" '
                     f'text-anchor="{anchor}">{escape(label)}</text></g>')

    # Legend, above the plot, after the y-axis label (wrapped onto rows when needed).
    for s, lx, row in legend:
        ly = 18 + row * LEGEND_ROW
        if s.style == "points":
            parts.append(f'<circle class="{s.cls}" cx="{lx + 5}" cy="{ly}" r="3"/>')
        elif s.style == "band":
            parts.append(f'<rect class="{s.cls}" x="{lx}" y="{ly - 5}" width="16" height="10"/>')
        else:
            parts.append(f'<line class="{s.cls}" x1="{lx}" x2="{lx + 16}" y1="{ly}" y2="{ly}"/>')
        parts.append(f'<text class="fc-tick" x="{lx + 22}" y="{ly + 4}">{escape(s.label)}</text>')
    parts.append("</svg>")
    return "".join(parts)


def _axis_value(axis: Axis, value: float) -> float:
    return math.log10(value) if axis.log else value


def render_both(plot: Plot) -> str:
    """The wide and the phone drawing; CSS shows one (static/pages.css)."""
    return render(plot, size=WIDE, cls="is-wide") + render(plot, size=COMPACT, cls="is-compact")
