"""/forecast: decline-curve forecasts for public BC wells, served as static HTML
(app/pages/static_site.py).

The page works without JavaScript: the form submits with GET and the server renders the
result, chart included (app/forecast/chart.py). static/forecast.js only makes it quicker
(swaps the result in place) and reads uploaded CSV files, which a GET form cannot send.
"""
from __future__ import annotations

from html import escape

from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse
from nicegui import app as fastapi_app
from pydantic import Field, ValidationError

from app.forecast.api import (
    DEFAULT_TERMINAL_DECLINE_PCT,
    FitRequest,
    check_rate,
    run_fit,
)
from app.forecast.chart import X_AXES, decline_charts
from app.forecast.data import load_catalogue
from app.forecast.plot import ZOOM_PATTERN, parse_zoom
from app.pages.static_site import STATIC_DIR, render_page, versioned_static

DESCRIPTION = (
    "Production forecasting with Arps decline curves on public BC Montney wells: fit "
    "exponential, hyperbolic or harmonic declines, apply a terminal decline, and get EUR, "
    "12- and 24-month volumes, with warnings where the fit is weak."
)
DEFAULT_WELL = "32256-00"
MODEL_LABELS = {"exponential": "Exponential (b = 0)", "hyperbolic": "Hyperbolic (b fitted)",
                "harmonic": "Harmonic (b = 1)"}
MODEL_SHORT = {"exponential": "Exponential", "hyperbolic": "Hyperbolic", "harmonic": "Harmonic"}
UNIT_CHOICES = (("field", "Field"), ("metric", "Metric"))
BASIS_CHOICES = (("calendar", "Calendar day"), ("producing", "Producing day"))


class ResultsRequest(FitRequest):
    years_ahead: int | None = 10  # chart range; None = to the economic limit
    x_axis: str = Field(default="date", pattern="^(date|months|cumulative)$")
    x_scale: str = Field(default="linear", pattern="^(linear|log)$")
    y_scale: str = Field(default="log", pattern="^(linear|log)$")
    zoom: str | None = Field(default=None, max_length=120, pattern=ZOOM_PATTERN)  # "x0,x1,y0,y1"


def page_tabs(current: str) -> str:
    """Links between the forecast pages."""
    tabs = (("well", "/forecast", "Single well"), ("field", "/forecast/field", "Field roll-up and type curve"),
            ("water", "/forecast/water", "Water-oil ratio"))
    links = "".join(
        f'<a href="{href}"{" aria-current=\"page\" class=\"is-current\"" if key == current else ""}>{label}</a>'
        for key, href, label in tabs)
    return f'<nav class="fc-tabs" aria-label="Forecast pages">{links}</nav>'


def _fmt(value: float | None, digits: int = 0) -> str:
    if value is None:
        return "–"
    return f"{value:,.{digits}f}"


def _volume(value: float, unit: str) -> str:
    return f'{_fmt(value)} <span class="fc-unit-text">{escape(unit)}</span>'


def chart_caption(x_axis: str, x_scale: str, y_scale: str) -> str:
    """What the reader is looking at, and what a straight line means on it."""
    rate_scale = "log" if y_scale == "log" else "linear"
    if x_axis == "date" or x_scale == "linear":
        time_scale = ""
    else:
        time_scale = ", log"
    view = f"{rate_scale} rate against {X_AXES[x_axis].lower()}{time_scale}"
    hint = ""
    if x_axis in ("date", "months") and y_scale == "log" and x_scale == "linear":
        hint = " An exponential decline is a straight line here."
    elif x_axis == "cumulative" and y_scale == "linear" and x_scale == "linear":
        hint = " An exponential decline is a straight line here; it meets the limit at the EUR."
    elif x_axis == "months" and y_scale == "log" and x_scale == "log":
        hint = " Linear (transient) flow is a straight line of slope −½ here."
    return f"{view[0].upper()}{view[1:]}.{hint}"


def results_html(result: dict, years_ahead: int | None, *, x_axis: str = "date",
                 x_scale: str = "linear", y_scale: str = "log", zoom: str | None = None,
                 fit_chosen: bool = False) -> str:
    """The result panel: chart, volumes, fit parameters, model comparison, warnings."""
    well = result["well"]
    units = result["units"]
    fit = result["fit"]
    settings = result["settings"]
    volumes = result["volumes"]
    if well.get("id"):
        meta = (f'{escape(well["field"])} field · {escape(well["formation"])} · UWI {escape(well["uwi"])} · '
                f'{escape(well["product"])} well')
        note = f'<p class="fc-note">{escape(well["note"])}</p>'
    else:
        meta, note = f"Uploaded {escape(well['product'])} history (not stored)", ""

    tiles = (
        ("EUR", volumes["eur"]),
        ("Remaining", volumes["remaining"]),
        ("Next 12 months", volumes["next_12_months"]),
        ("Next 24 months", volumes["next_24_months"]),
        ("Produced to date", volumes["history"]),
    )
    tile_html = "".join(
        f'<div class="fc-tile"><span>{label}</span><b>{_volume(value, units["volume"])}</b></div>'
        for label, value in tiles
    )
    limit_month = result["limit_month"] or "beyond the 50-year horizon"
    terminal = (f'{settings["terminal_decline_pct"]:g} %/yr'
                + (f' from {escape(result["terminal_switch_month"])}' if result["terminal_switch_month"] else "")
                if settings["terminal_decline_pct"] and settings["model"] != "exponential" else "off")
    rows = (
        ("q<sub>i</sub> (initial rate)", f'{_fmt(fit["qi"], 1)} {escape(units["rate"])}'),
        ("D<sub>i</sub> (initial decline)", f'{fit["di_effective"]:.1%}/yr effective · {fit["di_nominal"]:.3f}/yr nominal'),
        ("b", f'{fit["b"]:.2f}' + (f' (limit {settings["b_max"]:g})' if settings["model"] == "hyperbolic" else "")),
        ("R² · RMSE", f'{fit["r2"]:.3f} · {_fmt(fit["rmse"], 2)} {escape(units["rate"])}'),
        ("Months in the fit", f'{fit["points"]} from {escape(settings["fit_start"])}'),
        ("Terminal decline", terminal),
        ("Economic limit", f'{_fmt(settings["economic_limit"], 2)} {escape(units["rate"])}, reached {escape(limit_month)}'),
    )
    fit_table = "".join(f"<tr><th>{k}</th><td>{v}</td></tr>" for k, v in rows)
    comparison = "".join(
        f'<tr class="{"is-selected" if name == settings["model"] else ""}"><th>{name.title()}</th>'
        f'<td>{c["b"]:.2f}</td><td>{c["r2"]:.3f}</td><td>{_fmt(c["rmse"], 2)}</td></tr>'
        for name, c in result["comparison"].items()
    )
    if result["warnings"]:
        warnings = ('<div class="fc-warnings" role="note"><h3>Check before you trust this</h3><ul>'
                    + "".join(f"<li>{escape(w)}</li>" for w in result["warnings"]) + "</ul></div>")
    else:
        warnings = '<p class="fc-ok">No warnings: the decline is consistent and the fit is tight.</p>'
    range_note = ("Chart shows 10 years ahead; the forecast runs to the economic limit."
                  if years_ahead and result["series"]["forecast"] else "")
    return f"""
<div class="fc-results" data-rate-unit="{escape(units['rate'], quote=True)}"
     data-limit="{settings['economic_limit']:.6g}" data-fit-start="{escape(settings['fit_start'], quote=True)}"
     data-exclude="{escape(settings['exclude'], quote=True)}">
  <div class="fc-head">
    <h2>{escape(well.get("name") or "Your upload")}</h2>
    <p class="sp-muted">{meta}</p>
    {note}
  </div>
  {chart_toolbar("fc-form",
                 segmented("x_axis", "Along the bottom", (("date", "Date"), ("months", "Months on"), ("cumulative", "Cumulative")), x_axis, form="fc-form"),
                 segmented("x_scale", "Bottom scale", SCALES_LINEAR_FIRST, x_scale, form="fc-form") if x_axis != "date" else "",
                 segmented("y_scale", "Rate scale", SCALES_LOG_FIRST, y_scale, form="fc-form"),
                 segmented("years_ahead", "Forecast shown", (("10", "10 years"), ("all", "To the limit")),
                           "all" if years_ahead is None else "10", form="fc-form"))}
  {chart_tools("zoom", zoomed=parse_zoom(zoom) is not None, fit_chosen=fit_chosen, clean=True,
               latest=settings.get("latest_fit_start"))}
  <figure class="fc-figure">{decline_charts(result, years_ahead=years_ahead, x_axis=x_axis, x_scale=x_scale, y_scale=y_scale, zoom=zoom)}
    <figcaption class="sp-muted">{"Producing-day" if settings["basis"] == "producing" else "Calendar-day"} rate. {chart_caption(x_axis, x_scale, y_scale)}
      Shaded: the months used in the fit. {range_note}</figcaption></figure>
  <div class="fc-tiles">{tile_html}</div>
  <div class="fc-split">
    <table class="fc-table"><caption>Fit: {escape(MODEL_LABELS[settings['model']])}</caption>{fit_table}</table>
    <table class="fc-table fc-compare"><caption>All three models on the same months</caption>
      <tr><th>Model</th><th>b</th><th>R²</th><th>RMSE</th></tr>{comparison}</table>
  </div>
  {warnings}
</div>"""


# Chart tools (static/forecast-chart.js). Each interactive chart has a small toolbar: pick
# what a drag on the chart does (move the fit start, zoom, or clean the data), and the actions
# for that tool. Only the chosen tool reacts, so the gestures never compete. The buttons that
# undo something are always there, greyed out until there is something to undo, so the row
# never changes size under the pointer. Needs JavaScript (CSS hides it otherwise); without it
# the form's fields ("Fit from", "Months left out") do the same jobs.
def _icon(paths: str) -> str:
    return ('<svg class="fc-icon" viewBox="0 0 16 16" aria-hidden="true" focusable="false">'
            f"{paths}</svg>")


ICONS = {
    "fit": _icon('<path d="M8 1.5v13" stroke-dasharray="2 1.6"/><path d="M4.5 5 1.5 8l3 3M11.5 5l3 3-3 3"/>'),
    "zoom": _icon('<circle cx="6.5" cy="6.5" r="4.5"/><path d="m10 10 4.5 4.5M4.5 6.5h4M6.5 4.5v4"/>'),
    "clean": _icon('<ellipse cx="8.5" cy="6" rx="5.5" ry="3.6"/><path d="M5 9c-1 1.2-.6 2.6.8 3 .6.2.6 1.2-.6 2.2"/>'),
    "zoom-out": _icon('<circle cx="6.5" cy="6.5" r="4.5"/><path d="m10 10 4.5 4.5M4.5 6.5h4"/>'),
    "undo": _icon('<path d="M5 2.5 2 5.5l3 3"/><path d="M2.5 5.5h7a4 4 0 0 1 0 8H6"/>'),
    "reset": _icon('<path d="M2.8 9.5A5.3 5.3 0 1 0 4 4"/><path d="M2.5 1.8V5.5h3.7"/>'),
    "done": _icon('<path d="M2.5 8.5 6.2 12 13.5 4.5"/>'),
    "cancel": _icon('<path d="m3.5 3.5 9 9M12.5 3.5l-9 9"/>'),
}
TOOL_NAMES = {"fit": "Fit start", "zoom": "Zoom", "clean": "Clean"}


def _act(label: str, icon: str, tools: str, attrs: str, *, enabled: bool = True, primary: bool = False,
         icon_only: str = "") -> str:
    """icon_only: "always" or "narrow" (phones) shows just the icon; the label stays as the
    button's accessible name and tooltip."""
    cls = "sp-button fc-act" + (" is-primary" if primary else "") + (f" is-icon-{icon_only}" if icon_only else "")
    name = f' aria-label="{label}" title="{label}"' if icon_only else ""
    return (f'<button type="button" class="{cls}" data-for="{tools}" {attrs}{name}'
            f'{"" if enabled else " disabled"}>{ICONS[icon]}<span>{label}</span></button>')


def chart_tools(chart: str, *, zoomed: bool, fit_chosen: bool | None = None, clean: bool = False,
                latest: str | None = None) -> str:
    """The toolbar above one chart. `chart` is the chart's zoom field; fit_chosen is None when
    the chart has no fit-start line, else whether the reader chose the start."""
    tools = (["fit"] if fit_chosen is not None else []) + ["zoom"] + (["clean"] if clean else [])
    pick = ""
    if len(tools) > 1:
        pick = ('<div class="fc-tool-pick" role="group" aria-label="What a drag on the chart does">' + "".join(
            f'<button type="button" class="fc-tool" data-tool="{t}" aria-pressed="{str(t == tools[0]).lower()}">'
            f"{ICONS[t]}<span>{TOOL_NAMES[t]}</span></button>" for t in tools) + "</div>")
    acts = []
    if fit_chosen is not None:
        acts.append(_act("Default start", "reset", "fit", 'data-clear="fit_start"', enabled=fit_chosen))
    acts.append(_act("Zoom out", "zoom-out", "fit zoom", f'data-clear="{escape(chart, quote=True)}"', enabled=zoomed))
    if clean:
        acts += [_act("Undo", "undo", "clean", 'id="fc-clean-undo"', enabled=False, icon_only="always"),
                 _act("Original data", "reset", "clean", 'id="fc-clean-reset"', icon_only="narrow"),
                 _act("Cancel", "cancel", "clean", 'id="fc-clean-cancel"', icon_only="narrow"),
                 _act("Done", "done", "clean", 'id="fc-clean-done"', primary=True)]
    hints = {
        "fit": ("<b>Fit start:</b> drag across the chart to move the dashed line; it refits when you let go."
                + (f" Latest start with enough months to fit: {escape(latest)}." if latest else "")),
        "zoom": ("<b>Zoom:</b> drag a box over the part to see (a flat box zooms the bottom axis only). "
                 "Double-click or “Zoom out” to go back."),
        "clean": ("<b>Clean:</b> loop round points to leave them out of the fit, or tap one. Loop round "
                  "left-out points to bring them back. “Done” refits; “Cancel” or Escape changes nothing."),
    }
    hint = "".join(f'<span data-for="{t}">{hints[t]}</span>' for t in tools)
    return (f'<div class="fc-tools" data-chart="{escape(chart, quote=True)}" data-tool="{tools[0]}" '
            f'data-tools="{" ".join(tools)}">{pick}<div class="fc-tool-actions">{"".join(acts)}</div>'
            f'<p class="fc-tool-hint sp-muted">{hint}</p></div>')


def recovery_buttons(**fields: bool) -> str:
    """After a failed fit: buttons that clear the setting that caused it (the side boxes are
    hidden while the script runs, so the chart's own controls must offer the way back)."""
    labels = {"fit_start": "Back to the default fit start", "exclude": "Bring every month back"}
    buttons = "".join(f'<button type="button" class="sp-button fc-live-button" data-clear="{name}">{labels[name]}</button>'
                      for name, on in fields.items() if on)
    return f'<p class="fc-recover">{buttons}</p>' if buttons else ""


def zoom_fields(**values) -> str:
    """Hidden form fields for the charts' zoom ranges."""
    return "".join(f'<input type="hidden" name="{name}" value="{escape(value or "", quote=True)}">'
                   for name, value in values.items())


def _error_html(message: str, recover: str = "") -> str:
    return f'<div class="fc-results"><p class="fc-error" role="alert">{escape(message)}</p>{recover}</div>'


def _request_from_query(params) -> ResultsRequest:
    """Build the request from GET form fields (empty fields mean "default")."""
    values = {k: v for k, v in params.items() if v != ""}
    if "allow_high_b" in values:
        values["allow_high_b"] = values["allow_high_b"] in {"on", "true", "1"}
    if values.get("years_ahead") == "all":
        values["years_ahead"] = None
    values.setdefault("well_id", DEFAULT_WELL)
    values.pop("csv", None)
    return ResultsRequest(**values)


def _render(payload: ResultsRequest) -> tuple[str, int]:
    try:
        return results_html(run_fit(payload), payload.years_ahead, x_axis=payload.x_axis,
                            x_scale=payload.x_scale, y_scale=payload.y_scale, zoom=payload.zoom,
                            fit_chosen=payload.fit_start is not None), 200
    except HTTPException as exc:
        recover = recovery_buttons(fit_start=bool(payload.fit_start), exclude=bool(payload.exclude))
        return _error_html(str(exc.detail), recover), exc.status_code


def _options(selected: str, choices) -> str:
    return "".join(
        f'<option value="{escape(value, quote=True)}"{" selected" if value == selected else ""}>{escape(label)}</option>'
        for value, label in choices
    )


def _form(payload: ResultsRequest) -> str:
    catalogue = load_catalogue()
    wells = [catalogue["wells"][i] for i in catalogue["examples"]]
    groups = ""
    for product, label in (("gas", "Gas wells"), ("oil", "Oil wells")):
        choices = [(w.id, f"{w.name} ({w.field})") for w in wells if w.product == product]
        groups += f'<optgroup label="{label}">{_options(payload.well_id or "", choices)}</optgroup>'
    limit = "" if payload.economic_limit is None else f"{payload.economic_limit:g}"
    return f"""
<form class="fc-form" id="fc-form" method="get" action="/forecast#results">
  <fieldset class="fc-source">
    <legend>Data</legend>
    <label class="fc-field"><span>Example well (BC, public)</span>
      <select name="well_id" id="fc-well">{groups}</select></label>
    <details class="fc-upload" id="fc-upload">
      <summary>Or upload your own CSV</summary>
      <p class="sp-muted">A .csv or .txt file in one format: the first line is <code>date,rate</code>,
        then one line per month (<code>2020-01,125.5</code>) or per day (<code>2020-01-15,125.5</code>),
        dates in order, rates per day in the units chosen below. Commas only, plain numbers, no
        Excel files. Up to 200 KB. The file is read in your browser, sent once for the fit, and
        never stored. Needs JavaScript.
        <a href="/static/forecast-template.csv" download="forecast-template.csv">Download a template</a>.</p>
      <label class="fc-field"><span>File</span><input type="file" id="fc-file" accept=".csv,.txt,text/csv,text/plain"></label>
      {segmented("product", "Product", (("gas", "Gas"), ("oil", "Oil")), payload.product)}
      <button type="button" class="sp-button" id="fc-clear-upload" hidden>Back to the example wells</button>
    </details>
  </fieldset>
  <fieldset>
    <legend>Fit</legend>
    {segmented("model", "Model", MODEL_SHORT.items(), payload.model)}
    <label class="fc-check"><input type="checkbox" name="allow_high_b"{" checked" if payload.allow_high_b else ""}>
      <span>Allow b up to 2 (flagged)</span></label>
    <label class="fc-field fc-nojs"><span>Fit from (blank = peak month)</span>
      <input type="month" name="fit_start" value="{escape(payload.fit_start or "", quote=True)}"></label>
    {zoom_fields(zoom=payload.zoom)}
    <label class="fc-field"><span>Months left out of the fit (e.g. 2015-03, 2016-01..2016-06; or use “Clean data” by the chart)</span>
      <input type="text" name="exclude" id="fc-exclude" autocomplete="off" spellcheck="false"
             value="{escape(payload.exclude or "", quote=True)}"></label>
  </fieldset>
  <fieldset>
    <legend>Forecast</legend>
    <label class="fc-field"><span>Terminal decline, %/yr (0 = off)</span>
      <input type="number" name="terminal_decline_pct" min="0" max="99" step="0.5"
             value="{payload.terminal_decline_pct:g}"></label>
    <label class="fc-field"><span>Economic limit, <span id="fc-limit-unit">rate per day</span> (blank = default)</span>
      <input type="number" name="economic_limit" id="fc-limit" min="0" step="any" value="{limit}"></label>
    {segmented("units", "Units", UNIT_CHOICES, payload.units)}
    {segmented("basis", "Rate per", BASIS_CHOICES, payload.basis)}
  </fieldset>
  <button class="sp-button is-primary fc-submit" type="submit">Run the forecast</button>
</form>"""


def segmented(name: str, legend: str, choices, selected: str, *, form: str | None = None) -> str:
    """A row of pill buttons (radio inputs) for a short choice. `form` ties the inputs to the
    settings form when they sit elsewhere on the page, as the chart toolbars do."""
    owner = f' form="{form}"' if form else ""
    options = "".join(
        f'<label><input type="radio" name="{name}" value="{escape(value, quote=True)}"{owner}'
        f'{" checked" if value == selected else ""}><span>{escape(label)}</span></label>'
        for value, label in choices)
    return (f'<fieldset class="fc-seg"><legend>{escape(legend)}</legend>'
            f'<div class="fc-seg-options">{options}</div></fieldset>')


def chart_toolbar(form: str, *groups: str) -> str:
    """The view controls that sit right above a chart. Without JavaScript, Apply submits them."""
    return (f'<div class="fc-toolbar">{"".join(g for g in groups if g)}'
            f'<button class="sp-button fc-apply" type="submit" form="{form}">Apply</button></div>')


SCALES_LOG_FIRST = (("log", "Log"), ("linear", "Linear"))
SCALES_LINEAR_FIRST = (("linear", "Linear"), ("log", "Log"))


HOW_IT_WORKS = f"""
<section class="sp-section fc-how" id="how-it-works">
  <h2>How it works</h2>
  <div class="fc-how-grid">
    <div>
      <h3>The fit</h3>
      <p>Monthly volumes become calendar-day rates (volume ÷ days in the month). The fit starts at
        the highest month in the first year, because the months before the peak are clean-up, not
        decline. Months with no production are left out.</p>
      <p>Each Arps model, q(t) = q<sub>i</sub> / (1 + b·D<sub>i</sub>·t)<sup>1/b</sup>, is fitted by
        least squares on log(rate), so late months count as much as early ones. R² and RMSE are
        reported on the rates themselves. b is held between 0 and 1 unless you allow up to 2.</p>
      <p>Bad months (a choke-back, a flush after a workover, a reporting error) can be left out:
        press “Clean data” by the chart and draw a loop round them, or list them in the form. They
        drop out of the fit only; what they produced still counts.</p>
    </div>
    <div>
      <h3>The forecast</h3>
      <p>A hyperbolic curve keeps flattening, and with b near or above 1 its EUR grows without
        limit. So once the decline falls to the terminal decline ({DEFAULT_TERMINAL_DECLINE_PCT:g} %/yr
        by default) the curve turns exponential, as reserves evaluations do.</p>
      <p>The forecast runs from the end of the history until the rate reaches the economic limit
        (default 3 e3m3/d for gas, 0.5 m3/d for oil), for at most 50 years. EUR is the volume
        produced to date plus that remaining volume.</p>
    </div>
    <div>
      <h3>What it flags</h3>
      <p>Short histories, b above 1, b stuck at its limit, a weak R², months with little
        uptime, recent production that has left the curve, and remaining volume that depends
        mostly on the far future. Each warning says what to check.</p>
      <p>Decline curves describe a well under steady operation. They do not know about workovers,
        new offset wells or pressure support, and they are not a reserves evaluation.</p>
    </div>
  </div>
</section>"""


def _credit() -> str:
    catalogue = load_catalogue()
    source = catalogue["source"]
    return (
        '<p class="fc-credit sp-muted">'
        f'Data: <a href="{escape(source["url"], quote=True)}">{escape(source["name"])}</a>, monthly '
        f'volumes through {escape(catalogue["extracted_through"])}. {escape(source["credit"])} '
        f'<a href="{escape(source["licence_url"], quote=True)}">Licence</a>. '
        "Well names are the regulator's records; no operator endorses this page.</p>"
    )


@fastapi_app.get("/forecast", include_in_schema=False)
def forecast_page(request: Request):
    try:
        payload = _request_from_query(request.query_params)
        panel, _ = _render(payload)
    except ValidationError:
        payload = ResultsRequest(well_id=DEFAULT_WELL)
        panel, _ = _render(payload)
        panel = _error_html("Some settings were not valid, so the defaults are shown.") + panel
    script = versioned_static(STATIC_DIR / "forecast.js")
    chart_script = versioned_static(STATIC_DIR / "forecast-chart.js")
    body = f"""
<div class="sp-wrap sp-page fc-page">
  <p class="sp-eyebrow"><a href="/engineering">Engineering</a> · Production forecasting</p>
  {page_tabs("well")}
  <h1>Decline curves for BC Montney wells</h1>
  <p class="sp-lede">Pick a public well or upload your own history. The fit, the EUR to an
    economic limit and the next 12 and 24 months update as you change the settings, with a
    plain warning wherever the numbers deserve less trust.</p>
  <div class="fc-layout">
    {_form(payload)}
    <section class="fc-panel" id="results" aria-live="polite">{panel}</section>
  </div>
  {HOW_IT_WORKS}
  {_credit()}
</div>
<script src="{script}" defer></script>
<script src="{chart_script}" defer></script>"""
    # Always 200: a bad setting shows as a message in the panel, not as a broken page.
    return render_page(request, title="Production forecast", description=DESCRIPTION, body=body)


@fastapi_app.post("/forecast/results", include_in_schema=False)
def forecast_results(payload: ResultsRequest, request: Request):
    """The result panel alone, for static/forecast.js."""
    check_rate(request)
    panel, status = _render(payload)
    return HTMLResponse(panel, status_code=status)
