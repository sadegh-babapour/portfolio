"""/forecast/field: a whole field at once. Pick one of the public gas fields; every well in it
is fitted, the forecasts add up to the field (the layer cake by vintage year), and the wells
lined up at their peak give the type curve.

Static HTML like /forecast (app/pages/forecast.py): the GET form works without JavaScript and
static/forecast-live.js only swaps the result in place. The numbers come from
app/forecast/api.py run_field.
"""
from __future__ import annotations

from collections import defaultdict
from html import escape

from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse
from nicegui import app as fastapi_app
from pydantic import Field, ValidationError

from app.forecast.api import DEFAULT_FIELD, FieldRequest, check_rate, run_field
from app.forecast.chart import rollup_plot, type_curve_plot, vintage_class_of
from app.forecast.data import load_catalogue
from app.forecast.plot import ZOOM_PATTERN, parse_zoom, render_both, zoomed
from app.pages.forecast import (
    BASIS_CHOICES,
    LIVE_CHART_HINT,
    MODEL_SHORT,
    SCALES_LINEAR_FIRST,
    SCALES_LOG_FIRST,
    _credit,
    _fmt,
    _options,
    _volume,
    chart_actions_row,
    chart_toolbar,
    page_tabs,
    segmented,
    zoom_fields,
)
from app.pages.static_site import STATIC_DIR, render_page, versioned_static

FORM_ID = "fc-field-form"
DESCRIPTION = (
    "Field forecasts for four public BC Montney gas fields: every well fitted with an Arps "
    "decline, rolled up by vintage year, and a type curve with P10-P90 range built from the "
    "time-shifted wells."
)


class FieldPageRequest(FieldRequest):
    years_ahead: int | None = 10
    # Each chart has its own view: what goes along the bottom, and linear or log scales.
    rollup_x: str = Field(default="time", pattern="^(time|cumulative)$")
    rollup_x_scale: str = Field(default="linear", pattern="^(linear|log)$")
    rollup_y: str = Field(default="linear", pattern="^(linear|log)$")
    type_x: str = Field(default="months", pattern="^(months|cumulative)$")
    type_x_scale: str = Field(default="linear", pattern="^(linear|log)$")
    type_y: str = Field(default="log", pattern="^(linear|log)$")
    zoom_rollup: str | None = Field(default=None, max_length=120, pattern=ZOOM_PATTERN)
    zoom_type: str | None = Field(default=None, max_length=120, pattern=ZOOM_PATTERN)


def _figure(plot, caption: str, zoom_name: str, zoom: str | None) -> str:
    if plot is None:
        return ""
    actions = chart_actions_row(zoom_name, zoomed=parse_zoom(zoom) is not None)
    return (f'{actions}<figure class="fc-figure">{render_both(zoomed(plot, zoom, zoom_name))}'
            f'<figcaption class="sp-muted">{caption}{LIVE_CHART_HINT}</figcaption></figure>')


def results_html(result: dict, payload: FieldPageRequest) -> str:
    field = result["field"]
    units = result["units"]
    volumes = result["volumes"]
    settings = result["settings"]
    tc = result["type_curve"]
    meta = (f'{escape(field["area"])} area · {escape(field["formation"])} · map sheet '
            f'{escape(field["map_sheet"])} · {field["wells"]} wells')

    tiles = (("Field EUR", volumes["eur"]), ("Remaining", volumes["remaining"]),
             ("Next 12 months", volumes["next_12_months"]), ("Next 24 months", volumes["next_24_months"]),
             ("Produced to date", volumes["history"]))
    tile_html = "".join(f'<div class="fc-tile"><span>{label}</span><b>{_volume(value, units["volume"])}</b></div>'
                        for label, value in tiles)

    stacked = payload.rollup_x == "time" and payload.rollup_y == "linear"
    rollup_caption = ("Calendar-day field rate, stacked by the year each well started: each band is "
                      "one vintage. Left of the line is history, right of it the wells' forecasts."
                      if stacked else
                      "Calendar-day field rate, the sum of every well. Switch to a linear rate axis "
                      "against time to see it stacked by vintage.")
    rollup_tools = chart_toolbar(
        FORM_ID,
        segmented("rollup_x", "Along the bottom", (("time", "Date"), ("cumulative", "Cumulative")),
                  payload.rollup_x, form=FORM_ID),
        segmented("rollup_x_scale", "Bottom scale", SCALES_LINEAR_FIRST, payload.rollup_x_scale, form=FORM_ID)
        if payload.rollup_x == "cumulative" else "",
        segmented("rollup_y", "Rate scale", SCALES_LINEAR_FIRST, payload.rollup_y, form=FORM_ID),
        segmented("years_ahead", "Forecast shown", (("10", "10 years"), ("all", "To the limit")),
                  "all" if payload.years_ahead is None else "10", form=FORM_ID))
    rollup = rollup_tools + _figure(
        rollup_plot(result, years_ahead=payload.years_ahead, x_axis=payload.rollup_x,
                    x_scale=payload.rollup_x_scale, y_scale=payload.rollup_y), rollup_caption,
        "zoom_rollup", payload.zoom_rollup)

    type_section = ""
    if tc is not None:
        stat = "Mean" if settings["stat"] == "mean" else "P50"
        type_caption = (f"Each faint line is one well, shifted so month 1 is its peak month. Dots: the "
                        f"{stat.lower()} rate of all {tc['wells']} wells in each month (a well's own "
                        "forecast fills in after its history ends). Shaded: P10 to P90. Dashed: the "
                        f"Arps curve fitted to the {stat.lower()} over the first {tc['fit_months']} months.")
        type_tools = chart_toolbar(
            FORM_ID,
            segmented("type_x", "Along the bottom", (("months", "Months from peak"), ("cumulative", "Cumulative")),
                      payload.type_x, form=FORM_ID),
            segmented("type_x_scale", "Bottom scale", SCALES_LINEAR_FIRST, payload.type_x_scale, form=FORM_ID),
            segmented("type_y", "Rate scale", SCALES_LOG_FIRST, payload.type_y, form=FORM_ID))
        figure = type_tools + _figure(
            type_curve_plot(result, years_ahead=payload.years_ahead, x_axis=payload.type_x,
                            x_scale=payload.type_x_scale, y_scale=payload.type_y), type_caption,
            "zoom_type", payload.zoom_type)
        fit = tc["fit"]
        rate_unit = "× peak" if settings["normalize"] else units["rate"]
        rows = []
        if fit:
            rows += [("q<sub>i</sub>", f'{_fmt(fit["qi"], 2 if settings["normalize"] else 1)} {escape(rate_unit)}'),
                     ("D<sub>i</sub>", f'{fit["di_effective"]:.1%}/yr effective · {fit["di_nominal"]:.3f}/yr nominal'),
                     ("b", f'{fit["b"]:.2f}'), ("R²", f'{fit["r2"]:.3f}')]
        if tc["eur"] is not None:
            rows += [("Type-well EUR", _volume(tc["eur"], units["volume"])),
                     ("First 12 / 24 months", f'{_fmt(tc["first_12_months"])} / {_volume(tc["first_24_months"], units["volume"])}')]
        elif settings["normalize"]:
            rows.append(("Volumes", "Turn off normalising to see the type well's EUR."))
        type_table = "".join(f"<tr><th>{k}</th><td>{v}</td></tr>" for k, v in rows)
        pct = result["eur_percentiles"]
        pct_rows = "".join(f'<tr><th>{k}</th><td>{_volume(pct[k], units["volume"])}</td></tr>'
                           for k in ("P90", "P50", "P10", "mean") if k in pct)
        type_section = f"""
  <h3 class="fc-subhead">Type curve: the expected well</h3>
  {figure}
  <div class="fc-split">
    <table class="fc-table"><caption>Type curve ({stat.lower()}, hyperbolic fit)</caption>{type_table}</table>
    <table class="fc-table"><caption>Spread of single-well EURs</caption>{pct_rows}
      <tr><td colspan="2" class="sp-muted fc-small">P90 is the low case (90 % of wells do better), P10 the high case.</td></tr></table>
  </div>"""

    # By vintage: does the newer development do better?
    by = defaultdict(list)
    for w in result["wells"]:
        by[w["vintage"]].append(w)
    vintage_rows = []
    colour = vintage_class_of(by)
    for year, wells in sorted(by.items()):
        fitted = [w for w in wells if "eur" in w]
        mean = lambda key: sum(w[key] for w in fitted if w.get(key) is not None) / len(fitted) if fitted else None  # noqa: E731
        vintage_rows.append(
            f'<tr><th><span class="fc-swatch {colour[str(year)]}"></span>{year}</th><td>{len(wells)}</td>'
            f'<td>{_fmt(mean("peak_rate"), 1)}</td><td>{_fmt(mean("b"), 2) if fitted else "–"}</td>'
            f'<td>{_fmt(mean("eur"))}</td></tr>')
    vintage_table = (f'<table class="fc-table fc-compare"><caption>By vintage (the year wells started)</caption>'
                     f'<tr><th>Year</th><th>Wells</th><th>Mean peak, {escape(units["rate"])}</th><th>Mean b</th>'
                     f'<th>Mean EUR, {escape(units["volume"])}</th></tr>{"".join(vintage_rows)}</table>')

    if result["warnings"]:
        warnings = ('<div class="fc-warnings" role="note"><h3>Check before you trust this</h3><ul>'
                    + "".join(f"<li>{escape(w)}</li>" for w in result["warnings"]) + "</ul></div>")
    else:
        warnings = '<p class="fc-ok">No field-level warnings.</p>'
    return f"""
<div class="fc-results">
  <div class="fc-head">
    <h2>{escape(field["name"])}</h2>
    <p class="sp-muted">{meta}</p>
    <p class="fc-note">{escape(field["note"])}</p>
  </div>
  <h3 class="fc-subhead">Field forecast</h3>
  {rollup}
  <div class="fc-tiles">{tile_html}</div>
  {type_section}
  {vintage_table}
  {warnings}
</div>"""


def _error_html(message: str) -> str:
    return f'<div class="fc-results"><p class="fc-error" role="alert">{escape(message)}</p></div>'


def _request_from_query(params) -> FieldPageRequest:
    values = {k: v for k, v in params.items() if v != ""}
    for flag in ("allow_high_b", "normalize"):
        if flag in values:
            values[flag] = values[flag] in {"on", "true", "1"}
    if values.get("years_ahead") == "all":
        values["years_ahead"] = None
    return FieldPageRequest(**values)


def _render(payload: FieldPageRequest) -> tuple[str, int]:
    try:
        return results_html(run_field(payload), payload), 200
    except HTTPException as exc:
        return _error_html(str(exc.detail)), exc.status_code


def _form(payload: FieldPageRequest) -> str:
    fields = load_catalogue()["fields"]
    selected = payload.field_id if payload.field_id in fields else DEFAULT_FIELD
    choices = [(f.id, f"{f.name} ({len(f.well_ids)} wells)") for f in fields.values()]
    limit = "" if payload.economic_limit is None else f"{payload.economic_limit:g}"
    return f"""
<form class="fc-form" id="{FORM_ID}" method="get" action="/forecast/field#results" data-results="/forecast/field/results">
  {zoom_fields(zoom_rollup=payload.zoom_rollup, zoom_type=payload.zoom_type)}
  <fieldset>
    <legend>Field</legend>
    <label class="fc-field"><span>Gas field (BC, public; every well in it)</span>
      <select name="field_id">{_options(selected, choices)}</select></label>
  </fieldset>
  <fieldset>
    <legend>Fit (every well)</legend>
    {segmented("model", "Model", MODEL_SHORT.items(), payload.model)}
    <label class="fc-check"><input type="checkbox" name="allow_high_b"{" checked" if payload.allow_high_b else ""}>
      <span>Allow b up to 2 (flagged)</span></label>
    <label class="fc-field"><span>Terminal decline, %/yr (0 = off)</span>
      <input type="number" name="terminal_decline_pct" min="0" max="99" step="0.5" value="{payload.terminal_decline_pct:g}"></label>
    <label class="fc-field"><span>Economic limit per well (blank = default)</span>
      <input type="number" name="economic_limit" id="fc-limit" min="0" step="any" value="{limit}" data-unit-bound></label>
    {segmented("units", "Units", (("metric", "Metric (e3m3)"), ("field", "Field (Mcf)")), payload.units)}
    {segmented("basis", "Rate per", BASIS_CHOICES, payload.basis)}
  </fieldset>
  <fieldset>
    <legend>Type curve</legend>
    {segmented("stat", "Statistic", (("mean", "Mean"), ("p50", "P50")), payload.stat)}
    <p class="fc-hint sp-muted">The mean adds up to the field; the P50 is the middle well.</p>
    <label class="fc-check"><input type="checkbox" name="normalize"{" checked" if payload.normalize else ""}>
      <span>Normalise: rate ÷ each well's peak</span></label>
  </fieldset>
  <button class="sp-button is-primary fc-submit" type="submit">Run the field forecast</button>
</form>"""


HOW_IT_WORKS = """
<section class="sp-section fc-how" id="how-it-works">
  <h2>How it works</h2>
  <div class="fc-how-grid">
    <div>
      <h3>The roll-up</h3>
      <p>Every well is fitted on its own, with the settings on the left, exactly as on the
        single-well page. The field rate in a month is the sum of the wells: actual rates to the
        end of the data, each well's forecast after it. Field EUR is the sum of the wells' EURs.</p>
      <p>A well that stopped reporting before the end of the data counts as shut in: its
        history stays, but it gets no forecast.</p>
    </div>
    <div>
      <h3>The type curve</h3>
      <p>Each well is shifted so that its peak month is month 1, whatever year it started. The
        mean (or P50) of all the wells in each month is the type curve; an Arps decline fitted
        to it describes the expected well for the next pad.</p>
      <p>Older wells have longer histories, so late months would otherwise rest on a few old
        wells. Instead each well's own forecast fills in after its data ends, and the curve is
        fitted only where at least half the wells have real data.</p>
    </div>
    <div>
      <h3>Reading it</h3>
      <p>The mean adds up to the field and suits planning a drilling programme; the P50 is the
        middle well. P10 to P90 shows the spread: P90 is the low case, P10 the high case.</p>
      <p>Normalising (rate ÷ peak rate) compares decline shapes regardless of well size. Like any
        decline analysis, this does not know about interference between new and old wells,
        facility limits or workovers.</p>
    </div>
  </div>
</section>"""


@fastapi_app.get("/forecast/field", include_in_schema=False)
def field_page(request: Request):
    try:
        payload = _request_from_query(request.query_params)
        panel, _ = _render(payload)
    except ValidationError:
        payload = FieldPageRequest()
        panel, _ = _render(payload)
        panel = _error_html("Some settings were not valid, so the defaults are shown.") + panel
    script = versioned_static(STATIC_DIR / "forecast-live.js")
    chart_script = versioned_static(STATIC_DIR / "forecast-chart.js")
    body = f"""
<div class="sp-wrap sp-page fc-page">
  <p class="sp-eyebrow">Production forecasting</p>
  {page_tabs("field")}
  <h1>Field forecast and type curve</h1>
  <p class="sp-lede">Four public Montney gas fields, each one operator's development drilled
    pad by pad since 2012. Pick a field: every well in it is fitted with a decline curve, the
    forecasts add up to the field, and the wells, lined up at their peak month, give the type
    curve for the next one.</p>
  <div class="fc-layout">
    {_form(payload)}
    <section class="fc-panel" id="results" aria-live="polite">{panel}</section>
  </div>
  {HOW_IT_WORKS}
  {_credit()}
</div>
<script src="{script}" defer></script>
<script src="{chart_script}" defer></script>"""
    return render_page(request, title="Field forecast", description=DESCRIPTION, body=body)


@fastapi_app.get("/forecast/field/results", include_in_schema=False)
def field_results(request: Request):
    """The result panel alone, for static/forecast-live.js."""
    check_rate(request)
    try:
        payload = _request_from_query(request.query_params)
    except ValidationError:
        return HTMLResponse(_error_html("Some settings are out of range. Check the numbers and try again."),
                            status_code=422)
    panel, status = _render(payload)
    return HTMLResponse(panel, status_code=status)
