"""The single-well decline chart, drawn on the server from a fit result (app/forecast/api.py
run_fit) with the plotter in app/forecast/plot.py.

Decline curves are read on several views, and each shows something different:
- rate against date, log rate (the default): an exponential decline is a straight line;
- rate against cumulative: an exponential decline is straight on a *linear* rate axis, and
  where the curve meets the economic limit is the EUR;
- log rate against log months on production: transient (linear) flow in a fractured well
  shows as a straight line of slope -1/2, the reason fitted b often comes out above 1.
"""
from __future__ import annotations

from app.forecast.plot import Axis, Handle, Mark, Plot, Series, fmt_number, render_both, zoomed

X_AXES = {"date": "Date", "months": "Months on production", "cumulative": "Cumulative production"}
SCALES = ("log", "linear")


def month_index(text: str) -> int:
    year, month = text.split("-")
    return int(year) * 12 + int(month) - 1


def decline_charts(result: dict, *, years_ahead: int | None = 10, x_axis: str = "date",
                   x_scale: str = "linear", y_scale: str = "log", zoom: str | None = None) -> str:
    return render_both(zoomed(decline_plot(result, years_ahead=years_ahead, x_axis=x_axis,
                                           x_scale=x_scale, y_scale=y_scale), zoom, "zoom"))


def decline_plot(result: dict, *, years_ahead: int | None = 10, x_axis: str = "date",
                 x_scale: str = "linear", y_scale: str = "log") -> Plot:
    unit = result["units"]["rate"]
    volume_unit = result["units"]["volume"]
    history = result["series"]["history"]
    fitted = result["series"]["fitted"]
    forecast = result["series"]["forecast"]
    limit = result["settings"]["economic_limit"]

    first = month_index(history[0][0])
    last_history = month_index(history[-1][0])
    if forecast and years_ahead is not None:
        forecast = [p for p in forecast if month_index(p[0]) <= last_history + 12 * years_ahead]

    def x_of(point) -> float:
        if x_axis == "cumulative":
            return point[2]
        offset = month_index(point[0]) + 0.5
        return offset - first if x_axis == "months" else offset

    fit_start = month_index(result["settings"]["fit_start"])
    if x_axis == "cumulative":
        shade = tuple(result["fit_window_cumulative"])
        x = Axis("number", log=x_scale == "log", label=f"cumulative, {volume_unit}")
    elif x_axis == "months":
        shade = (fit_start - first, last_history + 1 - first)
        x = Axis("number", log=x_scale == "log", label="months on production")
    else:
        shade = (fit_start, last_history + 1)
        end = month_index(forecast[-1][0]) + 1 if forecast else last_history + 1
        x = Axis("month", lo=first, hi=max(end, first + 12))
    if x.log and shade[0] <= 0:  # the fit window cannot start at zero on a log axis
        shade = (min(x_of(p) for p in history), shade[1])

    excluded = _months(result["settings"].get("exclude") or "")
    inside = [p for p in history if month_index(p[0]) >= fit_start and p[0] not in excluded]
    outside = [p for p in history if month_index(p[0]) < fit_start and p[0] not in excluded]
    left_out = [p for p in history if p[0] in excluded]

    def points(cls: str, rows, label=None, note="") -> Series:
        # Every history point carries its month (data-key), so the data-cleaning lasso in
        # static/forecast.js can name the months it selects.
        return Series("points", cls, [(x_of(p), p[1]) for p in rows], label=label,
                      titles=[f"{p[0]}: {fmt_number(p[1])} {unit}{note}" for p in rows],
                      keys=[p[0] for p in rows])

    series = [points("fc-point is-outside", outside), points("fc-point", inside, "history")]
    if left_out:
        series.append(points("fc-point is-excluded", left_out, "excluded", " (excluded)"))
    series.append(Series("line", "fc-fit", [(x_of(p), p[1]) for p in fitted], label="fit"))
    # The forecast starts where the fit ends on a time axis. On a cumulative axis the fit runs on
    # its own cumulative and the forecast on the actual one, so they are drawn apart.
    joined = ([fitted[-1]] if fitted and x_axis != "cumulative" else []) + list(forecast)
    series.append(Series("line", "fc-forecast", [(x_of(p), p[1]) for p in joined], label="forecast"))

    marks = [Mark("fc-limit", y=limit, label=f"economic limit {fmt_number(limit)}")]
    switch = result.get("terminal_switch_month")
    if switch:
        at = next((p for p in fitted + list(forecast) if p[0] == switch), None)
        if at is not None:
            marks.append(Mark("fc-switch", x=x_of(at), label="terminal decline"))
    # The fit start as a line the reader can drag (static/forecast-chart.js snaps it to a month).
    handle = Handle(shade[0], f"fit from {result['settings']['fit_start']}", "fit_start",
                    latest=result["settings"].get("latest_fit_start"))
    return Plot(x=x, y=Axis("number", log=y_scale == "log", label=unit), series=series,
                marks=marks, shade=shade, aria=_summary(result), handle=handle)


def _months(text: str) -> set[str]:
    """The months named by settings["exclude"] ("2015-03,2016-01..2016-06") as YYYY-MM."""
    out = set()
    for item in filter(None, text.split(",")):
        first, _, last = item.partition("..")
        a, b = month_index(first), month_index(last or first)
        out.update(f"{i // 12}-{i % 12 + 1:02d}" for i in range(a, b + 1))
    return out


def _summary(result: dict) -> str:
    fit = result["fit"]
    name = result["well"].get("name") or "Well"
    return (f"{name}: {result['settings']['model']} decline, b = {fit['b']:.2f}, "
            f"EUR {result['volumes']['eur']:,.0f} {result['units']['volume']}.")


# --- field page (app/pages/forecast_field.py) ----------------------------------------------------

FIELD_X_AXES = {"time": "Time", "cumulative": "Cumulative production"}
VINTAGE_SLOTS = 8  # CSS classes fc-v1 .. fc-v8, in fixed year order (static/pages.css)


def vintage_class(index: int) -> str:
    """Colour slot for the index-th vintage band (oldest first); see vintage_bands."""
    return f"fc-v{min(index, VINTAGE_SLOTS - 1) + 1}"


def vintage_bands(years) -> list[tuple[str, list[str]]]:
    """Vintage years grouped into at most VINTAGE_SLOTS bands, oldest first: [(label, years)].
    The palette has eight colours and a colour is never reused, so with more years the oldest
    ones (usually the fewest wells) share the first band, labelled e.g. "2012-14"."""
    years = sorted(str(y) for y in years)
    extra = len(years) - VINTAGE_SLOTS
    if extra <= 0:
        return [(y, [y]) for y in years]
    oldest = years[:extra + 1]
    return [(f"{oldest[0]}-{oldest[-1][2:]}", oldest)] + [(y, [y]) for y in years[extra + 1:]]


def vintage_class_of(years) -> dict[str, str]:
    """{year: colour class}, with the oldest years folded as in vintage_bands."""
    return {y: vintage_class(n) for n, (_, group) in enumerate(vintage_bands(years)) for y in group}


def rollup_plot(result: dict, *, years_ahead: int | None = 10, x_axis: str = "time",
                x_scale: str = "linear", y_scale: str = "linear") -> Plot:
    """The field rate. On a linear rate-against-date view it is the classic layer cake: one
    band per vintage year, stacked, so you see what each year's wells add. Stacking has no
    meaning on a log axis, so other views show the total."""
    roll = result["rollup"]
    unit, volume_unit = result["units"]["rate"], result["units"]["volume"]
    months = roll["months"]
    last = month_index(result["last_history"])
    keep = [i for i, m in enumerate(months)
            if years_ahead is None or month_index(m) <= last + 12 * years_ahead]
    first = month_index(months[0])

    if x_axis == "cumulative":
        x = Axis("number", log=x_scale == "log", label=f"field cumulative, {volume_unit}")
        xs = {i: roll["cumulative"][i] for i in keep}
    else:
        x = Axis("month", lo=first, hi=month_index(months[keep[-1]]) + 1)
        xs = {i: month_index(months[i]) + 0.5 for i in keep}
    history_i = [i for i in keep if month_index(months[i]) <= last]
    forecast_i = [i for i in keep if month_index(months[i]) >= last]

    series: list[Series] = []
    marks: list[Mark] = []
    stacked = x_axis == "time" and y_scale == "linear"
    if stacked:
        base = [0.0] * len(months)
        by_vintage = result["rollup"]["by_vintage"]
        for n, (label, years) in enumerate(vintage_bands(by_vintage)):
            rates = [sum(by_vintage[y][i] for y in years) for i in range(len(months))]
            top = [b + r for b, r in zip(base, rates)]
            series.append(Series("band", f"fc-layer {vintage_class(n)}",
                                 [(xs[i], base[i], top[i]) for i in keep], label=label))
            base = top
        series.append(Series("line", "fc-total", [(xs[i], roll["total"][i]) for i in keep]))
    else:
        series.append(Series("line", "fc-fit", [(xs[i], roll["total"][i]) for i in history_i], label="history"))
        series.append(Series("line", "fc-forecast", [(xs[i], roll["total"][i]) for i in forecast_i], label="forecast"))
    if x_axis == "time":
        marks.append(Mark("fc-switch", x=last + 1, label="forecast →"))
    aria = (f"{result['field']['name']}: field rate of {result['field']['wells']} wells, "
            f"EUR {result['volumes']['eur']:,.0f} {volume_unit}.")
    return Plot(x=x, y=Axis("number", log=y_scale == "log", label=unit), series=series, marks=marks, aria=aria)


def type_curve_plot(result: dict, *, years_ahead: int | None = 10, x_axis: str = "time",
                    x_scale: str = "linear", y_scale: str = "log") -> Plot | None:
    """The type curve: every well shifted to start at its peak month (faint lines), the P10-P90
    range, the mean or P50, and the Arps curve fitted to it."""
    tc = result["type_curve"]
    if tc is None:
        return None
    normalized = result["settings"]["normalize"]
    unit = "rate ÷ peak rate" if normalized else result["units"]["rate"]
    stat_label = "mean" if result["settings"]["stat"] == "mean" else "P50"
    days = 365.25 / 12
    n = len(tc["months"])
    curve = tc["curve"]
    if years_ahead is not None:
        curve = [p for p in curve if p[0] <= n + 12 * years_ahead]

    def cum_of(rates):
        out, total = [], 0.0
        for r in rates:
            out.append(total + r * days / 2)
            total += r * days
        return out

    if x_axis == "cumulative":
        x = Axis("number", log=x_scale == "log", label=f"cumulative per well, {result['units']['volume']}"
                 if not normalized else "cumulative, peak-rate months")
        stat_x = tc["cumulative"]
    else:
        x = Axis("number", log=x_scale == "log", label="months from peak")
        stat_x = [m - 0.5 for m in tc["months"]]

    series = []
    for rates in tc["wells_aligned"]:
        xs = cum_of(rates) if x_axis == "cumulative" else [i + 0.5 for i in range(len(rates))]
        series.append(Series("line", "fc-well-line", list(zip(xs, rates))))
    series.append(Series("band", "fc-band", [(stat_x[i], tc["p90"][i], tc["p10"][i]) for i in range(n)],
                         label="P10–P90"))
    series.append(Series("points", "fc-point", list(zip(stat_x, tc["stat"])), label=stat_label,
                         titles=[f"month {m}: {fmt_number(q)} ({w} wells with data)"
                                 for m, q, w in zip(tc["months"], tc["stat"], tc["with_data"])]))
    if curve:
        cx = [p[2] for p in curve] if x_axis == "cumulative" else [p[0] - 0.5 for p in curve]
        series.append(Series("line", "fc-forecast", list(zip(cx, [p[1] for p in curve])), label="type curve"))
    marks = []
    if not normalized:
        limit = result["settings"]["economic_limit"]
        marks.append(Mark("fc-limit", y=limit, label=f"economic limit {fmt_number(limit)}"))
    if tc["fit_months"] < n:
        at = stat_x[tc["fit_months"]] if tc["fit_months"] < len(stat_x) else stat_x[-1]
        marks.append(Mark("fc-switch", x=at, label="< half the wells have data →"))
    # Shut-in months pull single wells towards zero; on a log axis that would stretch the scale
    # over decades of nothing. The axis stops a little below the lowest of the summary lines.
    floor = None
    if y_scale == "log":
        lows = [v for v in tc["stat"] + tc["p90"] if v > 0]
        if not normalized:
            lows.append(result["settings"]["economic_limit"])
        floor = min(lows) / 2 if lows else None
    fit = tc["fit"]
    aria = (f"Type curve of {tc['wells']} wells aligned at peak: {stat_label} rate"
            + (f", Arps b = {fit['b']:.2f}" if fit else "") + ".")
    return Plot(x=x, y=Axis("number", log=y_scale == "log", label=unit, lo=floor), series=series,
                marks=marks, aria=aria)


# --- water-oil ratio page (app/pages/forecast_water.py) -----------------------------------------

def wor_plot(result: dict, *, x_axis: str = "cumulative", y_axis: str = "wor") -> Plot:
    """The diagnostic: log WOR against cumulative oil, where a water drive is a straight line.
    y_axis "cut" shows water cut (%) on a linear axis instead, the way field staff talk about it."""
    history = result["series"]["history"]
    forecast = result["series"]["forecast"]
    fit = result["fit"]
    volume = result["units"]["volume"]
    fit_start = month_index(result["settings"]["fit_start"])
    limit = result["settings"]["effective_limit"]
    cut = y_axis == "cut"

    def y_of(wor: float) -> float:
        return 100 * wor / (1 + wor) if cut else wor

    def x_of(row) -> float:
        return row[3] if x_axis == "cumulative" else month_index(row[0]) + 0.5

    shown = [r for r in history if r[4] is not None]
    inside = [r for r in shown if month_index(r[0]) >= fit_start]
    outside = [r for r in shown if month_index(r[0]) < fit_start]
    series = [
        Series("points", "fc-point is-outside", [(x_of(r), y_of(r[4])) for r in outside],
               titles=[f"{r[0]}: WOR {r[4]:.2f}" for r in outside], keys=[r[0] for r in outside]),
        Series("points", "fc-point", [(x_of(r), y_of(r[4])) for r in inside], label="history",
               titles=[f"{r[0]}: WOR {r[4]:.2f} ({100 * r[4] / (1 + r[4]):.1f} % water)" for r in inside],
               keys=[r[0] for r in inside]),
    ]
    if fit and fit["b"] > 0:
        line = [(x_of(r), y_of(10 ** (fit["a"] + fit["b"] * r[3]))) for r in history if month_index(r[0]) >= fit_start]
        series.append(Series("line", "fc-fit", line, label="WOR line"))
        if forecast:
            series.append(Series("line", "fc-forecast", [line[-1]] + [(x_of(r), y_of(r[4])) for r in forecast],
                                 label="forecast"))
    marks = []
    if limit > 0:
        label = f"limit: {100 * limit / (1 + limit):.1f} % water" if cut else f"limit: WOR {limit:.3g}"
        marks.append(Mark("fc-limit", y=y_of(limit), label=label))
    if x_axis == "cumulative":
        x = Axis("number", label=f"cumulative oil, {volume}")
        shade = (next((r[3] for r in history if month_index(r[0]) >= fit_start), 0.0), history[-1][3])
    else:
        end = month_index(forecast[-1][0]) + 1 if forecast else month_index(history[-1][0]) + 1
        x = Axis("month", lo=month_index(history[0][0]), hi=end)
        shade = (fit_start, month_index(history[-1][0]) + 1)
    y = Axis("number", label="water cut, %", lo=0, hi=100) if cut else Axis("number", log=True, label="WOR")
    return Plot(x=x, y=y, series=series, marks=marks, shade=shade,
                aria=f"{result['field']['name']}: water-oil ratio against "
                     f"{'cumulative oil' if x_axis == 'cumulative' else 'date'}.",
                handle=Handle(shade[0], f"fit from {result['settings']['fit_start']}", "fit_start",
                              latest=result["settings"].get("latest_fit_start")))


def wor_rate_plot(result: dict, *, x_axis: str = "date", y_scale: str = "log") -> Plot:
    """Oil rate: history, the WOR-based forecast at constant fluid rate, and the decline curve
    of the same oil for comparison."""
    history = result["series"]["history"]
    forecast = result["series"]["forecast"]
    arps = result.get("arps")
    unit = result["units"]["rate"]
    volume = result["units"]["volume"]

    # Both forecasts run to their limits; the chart stops 30 years past the data.
    cap = month_index(history[-1][0]) + 12 * 30
    forecast = [r for r in forecast if month_index(r[0]) <= cap]
    arps_rows = [r for r in (arps["forecast"] if arps else []) if month_index(r[0]) <= cap]

    def x_of(month: str, cum: float) -> float:
        return cum if x_axis == "cumulative" else month_index(month) + 0.5

    series = [Series("points", "fc-point", [(x_of(r[0], r[3]), r[1]) for r in history], label="oil",
                     titles=[f"{r[0]}: {fmt_number(r[1])} {unit}" for r in history])]
    if forecast:
        last = history[-1]
        series.append(Series("line", "fc-forecast", [(x_of(last[0], last[3]), last[1])] +
                             [(x_of(r[0], r[3]), r[1]) for r in forecast], label="from WOR"))
    if arps_rows:
        series.append(Series("line", "fc-arps", [(x_of(r[0], r[2]), r[1]) for r in arps_rows],
                             label="decline curve"))
    marks = [Mark("fc-limit", y=result["settings"]["oil_limit"],
                  label=f"oil limit {fmt_number(result['settings']['oil_limit'])}")]
    if x_axis == "cumulative":
        x = Axis("number", label=f"cumulative oil, {volume}")
    else:
        ends = [month_index(history[-1][0]) + 1]
        ends += [month_index(rows[-1][0]) + 1 for rows in (forecast, arps_rows) if rows]
        x = Axis("month", lo=month_index(history[0][0]), hi=max(ends))
        marks.append(Mark("fc-switch", x=ends[0], label="forecast →"))
    return Plot(x=x, y=Axis("number", log=y_scale == "log", label=unit), series=series, marks=marks,
                aria=f"{result['field']['name']}: oil rate with WOR and decline-curve forecasts.")
