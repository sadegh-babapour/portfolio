"""/forecast/field: many wells at once. Fit every well in a public field group, add them up
into a field forecast (the layer cake by vintage year) and build a type curve.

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
from app.forecast.chart import rollup_plot, type_curve_plot, vintage_class
from app.forecast.data import load_catalogue
from app.forecast.plot import render_both
from app.pages.forecast import (
    BASIS_CHOICES,
    MODEL_SHORT,
    SCALES_LINEAR_FIRST,
    SCALES_LOG_FIRST,
    _credit,
    _fmt,
    _volume,
    chart_toolbar,
    page_tabs,
    segmented,
)
from app.pages.static_site import STATIC_DIR, render_page, versioned_static

FORM_ID = "fc-field-form"
DESCRIPTION = (
    "A field forecast from public BC Montney gas wells: every well fitted with an Arps decline, "
    "rolled up by vintage year, and a type curve with P10-P90 range built from the "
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


def _figure(plot, caption: str) -> str:
    if plot is None:
        return ""
    return f'<figure class="fc-figure">{render_both(plot)}<figcaption class="sp-muted">{caption}</figcaption></figure>'


def results_html(result: dict, payload: FieldPageRequest) -> str:
    field = result["field"]
    units = result["units"]
    volumes = result["volumes"]
    settings = result["settings"]
    tc = result["type_curve"]
    chosen = len(settings["wells"])
    meta = (f'{escape(field["area"])} area · {escape(field["formation"])} · map sheet '
            f'{escape(field["map_sheet"])} · {chosen} of {field["wells_in_field"]} wells')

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
                    x_scale=payload.rollup_x_scale, y_scale=payload.rollup_y), rollup_caption)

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
                            x_scale=payload.type_x_scale, y_scale=payload.type_y), type_caption)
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
    for n, (year, wells) in enumerate(sorted(by.items())):
        fitted = [w for w in wells if "eur" in w]
        mean = lambda key: sum(w[key] for w in fitted if w.get(key) is not None) / len(fitted) if fitted else None  # noqa: E731
        vintage_rows.append(
            f'<tr><th><span class="fc-swatch {vintage_class(n)}"></span>{year}</th><td>{len(wells)}</td>'
            f'<td>{_fmt(mean("peak_rate"), 1)}</td><td>{_fmt(mean("b"), 2) if fitted else "–"}</td>'
            f'<td>{_fmt(mean("eur"))}</td></tr>')
    vintage_table = (f'<table class="fc-table fc-compare"><caption>By vintage (the year wells started)</caption>'
                     f'<tr><th>Year</th><th>Wells</th><th>Mean peak, {escape(units["rate"])}</th><th>Mean b</th>'
                     f'<th>Mean EUR, {escape(units["volume"])}</th></tr>{"".join(vintage_rows)}</table>')

    well_rows = "".join(
        f'<tr><th><a href="/forecast?well_id={escape(w["id"], quote=True)}">{escape(w["name"])}</a></th>'
        f'<td>{escape(w["first_month"])}</td>'
        + (f'<td>{w["b"]:.2f}</td><td>{w["r2"]:.2f}</td><td>{_fmt(w["eur"])}</td>'
           f'<td>{w["warnings"] or ""}</td>' if "eur" in w else f'<td colspan="4">{escape(w["status"])}</td>')
        + "</tr>"
        for w in result["wells"])
    well_table = (f'<details class="fc-wells-table"><summary>Every well ({chosen})</summary>'
                  '<div class="fc-scroll"><table class="fc-table fc-compare"><tr><th>Well (opens its own fit)</th>'
                  f'<th>Start</th><th>b</th><th>R²</th><th>EUR, {escape(units["volume"])}</th><th>Warnings</th></tr>'
                  f'{well_rows}</table></div></details>')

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
  {well_table}
</div>"""


def _error_html(message: str) -> str:
    return f'<div class="fc-results"><p class="fc-error" role="alert">{escape(message)}</p></div>'


def _request_from_query(params) -> FieldPageRequest:
    values = {k: v for k, v in params.items() if v != "" and k != "well"}
    for flag in ("allow_high_b", "normalize"):
        if flag in values:
            values[flag] = values[flag] in {"on", "true", "1"}
    if values.get("years_ahead") == "all":
        values["years_ahead"] = None
    wells = params.getlist("well")
    if wells:
        values["wells"] = wells
    return FieldPageRequest(**values)


def _render(payload: FieldPageRequest) -> tuple[str, int]:
    try:
        return results_html(run_field(payload), payload), 200
    except HTTPException as exc:
        return _error_html(str(exc.detail)), exc.status_code


def _form(payload: FieldPageRequest) -> str:
    catalogue = load_catalogue()
    group = catalogue["fields"].get(payload.field_id) or catalogue["fields"][DEFAULT_FIELD]
    chosen = set(group.well_ids if payload.wells is None else payload.wells)
    by_year = defaultdict(list)
    for well_id in group.well_ids:
        well = catalogue["wells"][well_id]
        start = next((m for m, volume, _ in well.months if volume > 0), well.months[0][0])
        by_year[start[:4]].append(well)
    boxes = ""
    for year, wells in sorted(by_year.items()):
        items = "".join(
            f'<label class="fc-check"><input type="checkbox" name="well" value="{escape(w.id, quote=True)}"'
            f'{" checked" if w.id in chosen else ""}><span>{escape(w.name.split("/")[0].split()[-1])}</span></label>'
            for w in wells)
        boxes += f'<div class="fc-year"><b>{year}</b>{items}</div>'
    limit = "" if payload.economic_limit is None else f"{payload.economic_limit:g}"
    return f"""
<form class="fc-form" id="{FORM_ID}" method="get" action="/forecast/field#results" data-results="/forecast/field/results">
  <input type="hidden" name="field_id" value="{escape(group.id, quote=True)}">
  <fieldset>
    <legend>Wells</legend>
    <details class="fc-upload" id="fc-wells">
      <summary><span id="fc-well-count">{len(chosen & set(group.well_ids))} of {len(group.well_ids)}</span> wells, by start year</summary>
      <p class="sp-muted">Untick wells to leave them out. Labels are the bottom-hole locations.</p>
      <div class="fc-actions"><button type="button" class="sp-button" data-wells="all">All</button>
        <button type="button" class="sp-button" data-wells="none">None</button></div>
      {boxes}
    </details>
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
    body = f"""
<div class="sp-wrap sp-page fc-page">
  <p class="sp-eyebrow">Production forecasting</p>
  {page_tabs("field")}
  <h1>Field forecast and type curve</h1>
  <p class="sp-lede">Thirty-five public Montney gas wells, drilled pad by pad from 2012 to 2019.
    Each is fitted with a decline curve, the forecasts add up to the field, and the wells,
    lined up at their peak month, give the type curve for the next one.</p>
  <div class="fc-layout">
    {_form(payload)}
    <section class="fc-panel" id="results" aria-live="polite">{panel}</section>
  </div>
  {HOW_IT_WORKS}
  {_credit()}
</div>
<script src="{script}" defer></script>"""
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
