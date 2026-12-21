"""/forecast/water: water-oil ratio (WOR) forecasting on whole oil fields. Pick one of the
public BC oil fields; its total monthly oil and water carry the fit and the forecast.

Static HTML like the other forecast pages: the GET form works without JavaScript, and
static/forecast-live.js swaps the result in place. The numbers come from app/forecast/api.py
run_wor (the method is described in app/forecast/wor.py).
"""
from __future__ import annotations

from html import escape

from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse
from nicegui import app as fastapi_app
from pydantic import Field, ValidationError

from app.forecast.api import DEFAULT_WOR_FIELD, WorRequest, check_rate, run_wor
from app.forecast.chart import wor_plot, wor_rate_plot
from app.forecast.data import load_catalogue
from app.forecast.plot import ZOOM_PATTERN, parse_zoom, render_both, zoomed
from app.forecast.wor import DEFAULT_WOR_LIMIT
from app.pages.forecast import (
    SCALES_LOG_FIRST,
    UNIT_CHOICES,
    _credit,
    _fmt,
    _options,
    _volume,
    chart_toolbar,
    chart_tools,
    page_tabs,
    recovery_buttons,
    segmented,
    zoom_fields,
)
from app.pages.static_site import STATIC_DIR, render_page, versioned_static

FORM_ID = "fc-water-form"
DESCRIPTION = (
    "Water-oil ratio forecasting on three public BC oil fields: fit log WOR against cumulative "
    "oil, extrapolate to a water-cut limit, derive the oil forecast at constant fluid rate, and "
    "compare it with a decline curve."
)


class WaterPageRequest(WorRequest):
    wor_x: str = Field(default="cumulative", pattern="^(cumulative|date)$")
    wor_y: str = Field(default="wor", pattern="^(wor|cut)$")
    rate_x: str = Field(default="date", pattern="^(date|cumulative)$")
    rate_y: str = Field(default="log", pattern="^(log|linear)$")
    zoom_wor: str | None = Field(default=None, max_length=120, pattern=ZOOM_PATTERN)
    zoom_rate: str | None = Field(default=None, max_length=120, pattern=ZOOM_PATTERN)


def _figure(plot, caption: str, zoom_name: str, zoom: str | None, *, fit_chosen: bool | None = None,
            latest: str | None = None) -> str:
    tools = chart_tools(zoom_name, zoomed=parse_zoom(zoom) is not None, fit_chosen=fit_chosen, latest=latest)
    return (f'{tools}<figure class="fc-figure">{render_both(zoomed(plot, zoom, zoom_name))}'
            f'<figcaption class="sp-muted">{caption}</figcaption></figure>')


def _cut(wor: float) -> str:
    return f"{100 * wor / (1 + wor):.1f} %"


def results_html(result: dict, payload: WaterPageRequest) -> str:
    field = result["field"]
    units = result["units"]
    settings = result["settings"]
    volumes = result["volumes"]
    fit = result["fit"]
    arps = result["arps"]
    meta = (f'{escape(field["area"])} area · {escape(field["formation"])} · {escape(field["rule"])} · '
            f'{field["wells_producing"]} producing now · monthly oil and water summed')

    tiles = (("Oil EUR", volumes["eur"]), ("Remaining oil", volumes["remaining"]),
             ("Next 12 months", volumes["next_12_months"]), ("Next 24 months", volumes["next_24_months"]),
             ("Produced to date", volumes["history"]))
    tile_html = "".join(f'<div class="fc-tile"><span>{label}</span><b>{_volume(value, units["volume"])}</b></div>'
                        for label, value in tiles)

    wor_tools = chart_toolbar(
        FORM_ID,
        segmented("wor_x", "Along the bottom", (("cumulative", "Cumulative oil"), ("date", "Date")),
                  payload.wor_x, form=FORM_ID),
        segmented("wor_y", "Up the side", (("wor", "WOR (log)"), ("cut", "Water cut %")), payload.wor_y, form=FORM_ID))
    wor_caption = ("Each dot is a month's water ÷ oil. On log WOR against cumulative oil a water drive is a "
                   "straight line; the shaded months carry the fit, and the dashed line runs it to the limit."
                   if payload.wor_y == "wor" and payload.wor_x == "cumulative" else
                   "The same months and line in another view. Log WOR against cumulative oil is where the "
                   "straight line shows.")
    wor_figure = wor_tools + _figure(wor_plot(result, x_axis=payload.wor_x, y_axis=payload.wor_y),
                                     wor_caption, "zoom_wor", payload.zoom_wor,
                                     fit_chosen=payload.fit_start is not None,
                                     latest=result["settings"].get("latest_fit_start"))

    rate_tools = chart_toolbar(
        FORM_ID,
        segmented("rate_x", "Along the bottom", (("date", "Date"), ("cumulative", "Cumulative oil")),
                  payload.rate_x, form=FORM_ID),
        segmented("rate_y", "Rate scale", SCALES_LOG_FIRST, payload.rate_y, form=FORM_ID))
    rate_caption = (f"Calendar-day oil rate. Dashed: oil from the WOR line at a constant fluid rate of "
                    f"{_fmt(settings['liquid_rate'], 1)} {escape(units['rate'])}. Dotted: a hyperbolic "
                    "decline curve fitted to the last ten years of the same oil, for comparison.")
    rate_figure = rate_tools + _figure(wor_rate_plot(result, x_axis=payload.rate_x, y_scale=payload.rate_y),
                                       rate_caption, "zoom_rate", payload.zoom_rate)

    rows = []
    if fit:
        now_wor = 10 ** (fit["a"] + fit["b"] * volumes["history"])
        per = 1000 if units["volume"] == "m3" else 10000
        rows += [("WOR line", f'log₁₀ WOR = {fit["a"]:.3f} + {fit["b"] * per:.4f} × N<sub>p</sub>/{per:,}'),
                 ("R² (on log WOR)", f'{fit["r2"]:.3f} over {fit["points"]} months from {escape(settings["fit_start"])}'),
                 ("WOR now (line)", f"{now_wor:.1f} · {_cut(now_wor)} water")]
    limit = settings["effective_limit"]
    stop = result["stop_reason"]
    if result["limit_month"]:
        stops = f"WOR {limit:.1f} · {_cut(limit)} water ({escape(stop)}), {escape(result['limit_month'])}"
    elif stop == "50 years":
        stops = f"Not within 50 years; the line would stop at WOR {limit:.1f} · {_cut(limit)} water"
    elif stop == "already past the limit":
        stops = f"Already past WOR {limit:.1f} · {_cut(limit)} water"
    else:
        stops = "No forecast: the WOR is not rising"
    if not settings["fit_from_you"] and field["default_fit_start"]:
        rows.append(("Why this fit start", "The field-wide trend settles from here; earlier months "
                     "are before the water drive took hold."))
    rows += [("Stops at", stops),
             ("Fluid rate held", f'{_fmt(settings["liquid_rate"], 1)} {escape(units["rate"])}'
              + (" (last six months)" if settings["liquid_from_history"] else " (set by you)")),
             ("Water still to handle", _volume(volumes["remaining_water"], units["volume"]))]
    fit_table = "".join(f"<tr><th>{k}</th><td>{v}</td></tr>" for k, v in rows)

    if arps:
        compare = (f'<tr><th>WOR line</th><td>{_fmt(volumes["remaining"])}</td><td>{_fmt(volumes["eur"])}</td><td>–</td></tr>'
                   f'<tr><th>Decline curve</th><td>{_fmt(arps["remaining"])}</td><td>{_fmt(arps["eur"])}</td>'
                   f'<td>b {arps["b"]:.2f}, R² {arps["r2"]:.2f}</td></tr>')
        compare_table = (f'<table class="fc-table fc-compare"><caption>Two methods, same oil</caption>'
                         f'<tr><th>Method</th><th>Remaining, {escape(units["volume"])}</th><th>EUR</th><th>Fit</th></tr>'
                         f'{compare}</table>')
    else:
        compare_table = '<p class="sp-muted">No decline curve could be fitted to this oil history.</p>'

    if result["warnings"]:
        warnings = ('<div class="fc-warnings" role="note"><h3>Check before you trust this</h3><ul>'
                    + "".join(f"<li>{escape(w)}</li>" for w in result["warnings"]) + "</ul></div>")
    else:
        warnings = '<p class="fc-ok">No warnings: the water trend is a clean straight line.</p>'
    return f"""
<div class="fc-results">
  <div class="fc-head">
    <h2>{escape(field["name"])}</h2>
    <p class="sp-muted">{meta}</p>
    <p class="fc-note">{escape(field["note"])}</p>
  </div>
  <h3 class="fc-subhead">Water-oil ratio against cumulative oil</h3>
  {wor_figure}
  <div class="fc-tiles">{tile_html}</div>
  <h3 class="fc-subhead">Oil rate</h3>
  {rate_figure}
  <div class="fc-split">
    <table class="fc-table"><caption>The WOR forecast</caption>{fit_table}</table>
    {compare_table}
  </div>
  {warnings}
</div>"""


def _error_html(message: str, recover: str = "") -> str:
    return f'<div class="fc-results"><p class="fc-error" role="alert">{escape(message)}</p>{recover}</div>'


def _request_from_query(params) -> WaterPageRequest:
    return WaterPageRequest(**{k: v for k, v in params.items() if v != ""})


def _render(payload: WaterPageRequest) -> tuple[str, int]:
    try:
        return results_html(run_wor(payload), payload), 200
    except HTTPException as exc:
        return _error_html(str(exc.detail), recovery_buttons(fit_start=bool(payload.fit_start))), exc.status_code


def _form(payload: WaterPageRequest) -> str:
    fields = load_catalogue()["oil_fields"]
    selected = payload.field_id if payload.field_id in fields else DEFAULT_WOR_FIELD
    choices = [(f.id, f"{f.name} (since {f.months[0][0][:4]})") for f in fields.values()]
    unit = "bbl/d" if payload.units == "field" else "m3/d"

    def number(name: str, value) -> str:
        return "" if value is None else f"{value:g}"

    return f"""
<form class="fc-form" id="{FORM_ID}" method="get" action="/forecast/water#results" data-results="/forecast/water/results">
  <fieldset>
    <legend>Field</legend>
    <label class="fc-field"><span>Oil field (BC, public; the field total)</span>
      <select name="field_id">{_options(selected, choices)}</select></label>
  </fieldset>
  <fieldset>
    <legend>WOR line</legend>
    {zoom_fields(zoom_wor=payload.zoom_wor, zoom_rate=payload.zoom_rate)}
    <label class="fc-field fc-nojs"><span>Fit from (blank = the field's default)</span>
      <input type="month" name="fit_start" value="{escape(payload.fit_start or "", quote=True)}" data-field-bound></label>
    <label class="fc-field"><span>WOR limit ({DEFAULT_WOR_LIMIT:g} = 98 % water)</span>
      <input type="number" name="wor_limit" min="0.1" max="10000" step="any" value="{payload.wor_limit:g}"></label>
  </fieldset>
  <fieldset>
    <legend>Forecast</legend>
    <label class="fc-field"><span>Oil-rate limit, {unit} (blank = 0.5 m3/d per producing well)</span>
      <input type="number" name="oil_limit" min="0" step="any" value="{number("oil_limit", payload.oil_limit)}" data-unit-bound data-field-bound></label>
    <label class="fc-field"><span>Fluid rate held, {unit} (blank = last six months)</span>
      <input type="number" name="liquid_rate" min="0" step="any" value="{number("liquid_rate", payload.liquid_rate)}" data-unit-bound data-field-bound></label>
    {segmented("units", "Units", UNIT_CHOICES, payload.units)}
  </fieldset>
  <button class="sp-button is-primary fc-submit" type="submit">Run the WOR forecast</button>
</form>"""


HOW_IT_WORKS = f"""
<section class="sp-section fc-how" id="how-it-works">
  <h2>How it works</h2>
  <div class="fc-how-grid">
    <div>
      <h3>The straight line</h3>
      <p>When water pushes oil to a well, the water-oil ratio (WOR, water ÷ oil) climbs as oil is
        produced. Plotted on a log scale against cumulative oil, it falls on a straight line:
        log₁₀ WOR = a + b·N<sub>p</sub>. The line is fitted by least squares to the field's monthly
        totals, from a year after first oil or, for an old pool, from where the trend settles; or
        from the month you choose.</p>
    </div>
    <div>
      <h3>The forecast</h3>
      <p>The well stops at a WOR limit ({DEFAULT_WOR_LIMIT:g} by default, 98 % water) or when oil falls to
        the oil-rate limit, whichever comes first. The EUR is simply the cumulative oil where the
        line meets that limit. For the timing, the total fluid rate stays at its recent level (pumps
        usually run at capacity), so oil = fluid ÷ (1 + WOR); each month is solved exactly.</p>
    </div>
    <div>
      <h3>Why compare with a decline curve</h3>
      <p>A decline curve only extends the oil trend. The WOR line says when water will make the well
        uneconomic, which is what actually ends a water-drive well. When they disagree, the WOR
        line is usually the better guide, unless the fluid rate itself is falling (wells shut in,
        pumps downsized); when the WOR is flat, it has nothing to say and the decline curve is the
        tool. Water still to handle matters too: it is a disposal cost.</p>
    </div>
  </div>
</section>"""


@fastapi_app.get("/forecast/water", include_in_schema=False)
def water_page(request: Request):
    try:
        payload = _request_from_query(request.query_params)
        panel, _ = _render(payload)
    except ValidationError:
        payload = WaterPageRequest()
        panel, _ = _render(payload)
        panel = _error_html("Some settings were not valid, so the defaults are shown.") + panel
    script = versioned_static(STATIC_DIR / "forecast-live.js")
    chart_script = versioned_static(STATIC_DIR / "forecast-chart.js")
    body = f"""
<div class="sp-wrap sp-page fc-page">
  <p class="sp-eyebrow"><a href="/engineering">Engineering</a> · Production forecasting</p>
  {page_tabs("water")}
  <h1>Water-oil ratio forecast</h1>
  <p class="sp-lede">Three public BC oil fields, each taken as a whole: a young heavy-oil
    development at Hay River, the Boundary Lake pool on production since 1955, and the small Birch
    pool. Where water drives the oil, the rising water, not the oil decline, decides when the
    field is done: fit the trend, run it to the limit, and see what oil is left.</p>
  <div class="fc-layout">
    {_form(payload)}
    <section class="fc-panel" id="results" aria-live="polite">{panel}</section>
  </div>
  {HOW_IT_WORKS}
  {_credit()}
</div>
<script src="{script}" defer></script>
<script src="{chart_script}" defer></script>"""
    return render_page(request, title="Water-oil ratio forecast", description=DESCRIPTION, body=body)


@fastapi_app.get("/forecast/water/results", include_in_schema=False)
def water_results(request: Request):
    """The result panel alone, for static/forecast-live.js."""
    check_rate(request)
    try:
        payload = _request_from_query(request.query_params)
    except ValidationError:
        return HTMLResponse(_error_html("Some settings are out of range. Check the numbers and try again."),
                            status_code=422)
    panel, status = _render(payload)
    return HTMLResponse(panel, status_code=status)
