"""/engineering (the section hub) and /engineering/esp (ESP sizing with a start-up rotation check).

The ESP page works without JavaScript: the GET form re-renders the sizing on the server. With
JavaScript, static/esp.js swaps the results panel as you type and drives the well picture: run in
hole, power on, the rotation check and producing. The picture is a Rive animation
(static/rive/esp.riv; its contract is bizqlab-rive/contracts/esp.md, local only), drawn by the
self-hosted runtime in static/rive/. The SVG drawing stays for no-JS, reduced motion and load failures.
"""

from __future__ import annotations

import hashlib
import json
import mimetypes
from functools import lru_cache
from html import escape

from fastapi import Request
from fastapi.responses import HTMLResponse
from nicegui import app as fastapi_app
from pydantic import BaseModel, Field, ValidationError

from app.engineering.esp import (MIN_INTAKE_PSI, PROBLEMS, REVERSE_HEAD_SHARE, TUBING, Sizing, Well, problem,
                                  size)
from app.forecast.api import check_rate
from app.pages.static_site import STATIC_DIR, render_page, versioned_static

RIVE_DIR = STATIC_DIR / "rive"
mimetypes.add_type("application/octet-stream", ".riv")  # served as a download-safe binary, not text/plain


@lru_cache(maxsize=None)
def rive_url(name: str) -> str:
    """/static/rive/<name> with a content hash, so a new export or runtime is never served stale."""
    digest = hashlib.sha256((RIVE_DIR / name).read_bytes()).hexdigest()[:12]
    return f"/static/rive/{name}?v={digest}"


HUB_DESCRIPTION = ("Petroleum engineering tools on public data: decline-curve and water-oil-ratio "
                   "forecasts, and an ESP sizing page with a start-up rotation check.")
ESP_DESCRIPTION = ("Size an electric submersible pump in field units: total dynamic head, stages, "
                   "motor horsepower, and a start-up check that the pump turns the right way.")


class EspRequest(BaseModel):
    perf_depth: float = Field(default=7000, ge=500, le=15000)
    pump_depth: float = Field(default=6500, ge=500, le=15000)
    fluid_level: float = Field(default=4500, ge=0, le=15000)
    static_level: float = Field(default=1500, ge=0, le=15000)
    rate: float = Field(default=1200, ge=50, le=5000)
    water_cut: float = Field(default=70, ge=0, le=100)
    api: float = Field(default=32, ge=10, le=60)
    tubing: str = Field(default="2.875", pattern=r"^(2\.375|2\.875|3\.5)$")
    wellhead_psi: float = Field(default=150, ge=0, le=2000)

    def well(self) -> Well:
        return Well(**self.model_dump())


FIELDS = (  # (name, label, unit, step)
    ("perf_depth", "Top of perforations", "ft", 50),
    ("pump_depth", "Pump setting depth", "ft", 50),
    ("fluid_level", "Producing fluid level (from surface)", "ft", 50),
    ("static_level", "Static fluid level, shut in", "ft", 50),
    ("rate", "Target rate, total fluid", "bbl/d", 50),
    ("water_cut", "Water cut", "%", 1),
    ("api", "Oil gravity", "°API", 1),
    ("wellhead_psi", "Wellhead pressure", "psi", 10),
)

STEPS = (("well", "Well"), ("sizing", "Sizing"), ("run-in", "Run in hole"),
         ("check", "Start-up check"), ("produce", "Producing"))


def _n(value: float, digits: int = 0) -> str:
    return f"{value:,.{digits}f}"


def _mix_colour(water_cut: float) -> str:
    """Oil brown to brine blue by water cut, for the fluid in the picture."""
    oil, water = (122, 74, 29), (59, 130, 196)
    t = water_cut / 100
    return "#" + "".join(f"{round(o + (w - o) * t):02x}" for o, w in zip(oil, water))


# --- the well picture (SVG stand-in for the Rive animation) ---------------------------------------

def well_svg(s: Sizing) -> str:
    """A cut-away of the well, roughly to depth. Classes and ids are what static/esp.js drives."""
    w = s.well
    top, bottom = 48, 500
    deepest = max(w.perf_depth, w.pump_depth) * 1.08

    def y(depth: float) -> float:
        return round(top + depth / deepest * (bottom - top), 1)

    pump_y = y(w.pump_depth)
    lift = pump_y - top - 40  # how far the string sits above its setting depth before it is run in
    fluid = _mix_colour(w.water_cut)
    perfs = "".join(f'<line x1="78" x2="92" y1="{y(w.perf_depth) + 6 * i}" y2="{y(w.perf_depth) + 6 * i}"/>'
                    f'<line x1="148" x2="162" y1="{y(w.perf_depth) + 6 * i}" y2="{y(w.perf_depth) + 6 * i}"/>'
                    for i in range(4))
    stripes = "".join(f'<line x1="111" x2="129" y1="{pump_y + 78 + 6 * i}" y2="{pump_y + 78 + 6 * i}"/>'
                      for i in range(8))
    stages = "".join(f'<line x1="111" x2="129" y1="{pump_y + 6 * i}" y2="{pump_y + 6 * i}"/>' for i in range(1, 9))
    return f"""
<svg class="esp-well" viewBox="0 0 280 520" role="img" style="--esp-fluid:{fluid}; --esp-lift:{-lift}px"
     aria-label="Cut-away of the well: pump at {_n(w.pump_depth)} ft, producing fluid level {_n(w.fluid_level)} ft, static level {_n(w.static_level)} ft, perforations at {_n(w.perf_depth)} ft.">
  <defs><clipPath id="esp-below-surface"><rect x="0" y="{top}" width="280" height="{bottom}"/></clipPath></defs>
  <rect class="esp-ground" x="0" y="{top}" width="280" height="{520 - top}"/>
  <rect class="esp-hole" x="92" y="{top}" width="56" height="{bottom - top + 12}"/>
  <rect class="esp-fluid esp-level-static" x="92" y="{y(w.static_level)}" width="56" height="{bottom + 12 - y(w.static_level)}"/>
  <rect class="esp-fluid esp-level-producing" x="92" y="{y(w.fluid_level)}" width="56" height="{bottom + 12 - y(w.fluid_level)}"/>
  <g class="esp-perfs">{perfs}</g>
  <line class="esp-casing" x1="92" x2="92" y1="{top}" y2="{bottom + 12}"/>
  <line class="esp-casing" x1="148" x2="148" y1="{top}" y2="{bottom + 12}"/>
  <g clip-path="url(#esp-below-surface)">
    <g class="esp-string" id="esp-string">
      <rect class="esp-tubing" x="114" y="{top - 600}" width="12" height="{pump_y - top + 600}"/>
      <line class="esp-flow" x1="120" x2="120" y1="{pump_y}" y2="{top - 600}"/>
      <line class="esp-cable" x1="133" x2="133" y1="{top - 600}" y2="{pump_y + 128}"/>
      <rect class="esp-pump" x="110" y="{pump_y}" width="20" height="52" rx="3"/>
      <g class="esp-stages">{stages}</g>
      <rect class="esp-intake" x="109" y="{pump_y + 52}" width="22" height="8"/>
      <rect class="esp-seal" x="110" y="{pump_y + 60}" width="20" height="16" rx="2"/>
      <rect class="esp-motor" x="110" y="{pump_y + 76}" width="20" height="52" rx="3"/>
      <g class="esp-spin">{stripes}</g>
    </g>
  </g>
  <rect class="esp-surface" x="0" y="{top - 2}" width="280" height="3"/>
  <rect class="esp-vsd" x="14" y="{top - 34}" width="34" height="28" rx="3"/><text x="31" y="{top - 16}" text-anchor="middle">VSD</text>
  <path class="esp-surface-cable" d="M48 {top - 20} H133 V{top}"/>
  <rect class="esp-wellhead" x="104" y="{top - 26}" width="32" height="24" rx="2"/>
  <g class="esp-labels">
    <text x="156" y="{y(w.static_level) - 3}" class="esp-level-static">static {_n(w.static_level)} ft</text>
    <text x="156" y="{y(w.fluid_level) - 3}" class="esp-level-producing">producing {_n(w.fluid_level)} ft</text>
    <text x="156" y="{pump_y + 14}">pump {_n(w.pump_depth)} ft</text>
    <text x="166" y="{y(w.perf_depth) + 14}">perfs {_n(w.perf_depth)} ft</text>
  </g>
</svg>"""


# --- the results panel ----------------------------------------------------------------------------

def _card(title: str, formula: str, rows) -> str:
    lines = "".join(f"<tr><th>{escape(k)}</th><td>{v}</td></tr>" for k, v in rows)
    return (f'<article class="esp-card"><h3>{escape(title)}</h3><p class="esp-formula">{formula}</p>'
            f'<table class="fc-table">{lines}</table></article>')


def _run_cells(run, flow_known: bool = True) -> str:
    flow = f"{_n(run.flow)} bbl/d" if flow_known else "—"
    return f"<td>{_n(run.shut_in_psi)} psi</td><td>{flow}</td><td>{_n(run.amps, 1)} A</td>"


def results_html(s: Sizing) -> str:
    w = s.well
    tiles = (("Total dynamic head", f"{_n(s.tdh)} ft"), ("Pump stages", f"{s.stages}"),
             ("Motor", f"{s.motor_hp} hp"), ("Intake pressure", f"{_n(s.intake_psi)} psi"),
             ("Running current", f"{_n(s.amps, 1)} A"))
    tile_html = "".join(f'<div class="fc-tile"><span>{k}</span><b>{v}</b></div>' for k, v in tiles)
    warnings = "".join(f"<li>{escape(x)}</li>" for x in s.warnings)
    warning_html = f'<div class="fc-warnings"><ul>{warnings}</ul></div>' if warnings else ""
    cards = "".join((
        _card("Fluid", "SG<sub>oil</sub> = 141.5 ÷ (131.5 + API); SG = water cut × 1.03 + (1 − water cut) × SG<sub>oil</sub>; "
              "gradient = 0.433 × SG",
              (("Water cut", f"{_n(w.water_cut)} %"), ("Oil", f"{_n(w.api)} °API"),
               ("Mixture SG", f"{s.sg:.3f}"), ("Gradient", f"{s.gradient:.3f} psi/ft"))),
        _card("Total dynamic head", "TDH = net lift + tubing friction + wellhead pressure ÷ gradient",
              (("Net lift (producing level)", f"{_n(s.net_lift)} ft"),
               (f"Friction, {TUBING[w.tubing][0]} tubing (Hazen-Williams, C = 120)", f"{_n(s.friction)} ft"),
               (f"Wellhead {_n(w.wellhead_psi)} psi as head", f"{_n(s.wellhead_head)} ft"),
               ("TDH", f"<b>{_n(s.tdh)} ft</b>"))),
        _card("Pump", "stages = TDH ÷ head per stage at the target rate (rounded up)",
              (("Series", escape(s.pump.name)), (f"Head per stage at {_n(w.rate)} bbl/d", f"{s.head_per_stage:.1f} ft"),
               ("Stages", f"<b>{s.stages}</b>"), ("Stage efficiency", f"{s.efficiency * 100:.0f} %"))),
        _card("Power", "hydraulic hp = rate × TDH × SG × 7.36×10⁻⁶; brake hp = hydraulic ÷ efficiency; "
              "motor = next size up from brake hp × 1.15",
              (("Hydraulic", f"{s.hydraulic_hp:.1f} hp"), ("Brake", f"{s.brake_hp:.1f} hp"),
               ("Motor", f"<b>{s.motor_hp} hp</b>, {s.voltage:,} V"), ("Running current", f"{_n(s.amps, 1)} A"))),
    ))
    data = {"forward": {"shut_in": round(s.forward.shut_in_psi), "flow": round(s.forward.flow), "amps": round(s.forward.amps, 1)},
            "reverse": {"shut_in": round(s.reverse.shut_in_psi), "flow": round(s.reverse.flow), "amps": round(s.reverse.amps, 1)},
            "rate": round(w.rate), "water_cut": w.water_cut,
            # For the animation's depth scale (contracts/esp.md): the same scale as well_svg.
            "depths": {"perf": w.perf_depth, "pump": w.pump_depth, "producing": w.fluid_level,
                       "static": w.static_level}}
    return f"""
<div class="esp-results" data-esp="{escape(json.dumps(data), quote=True)}">
  <div class="esp-stage">
    <figure class="esp-figure">{well_svg(s)}
      <figcaption class="sp-muted">Cut-away of the well, roughly to depth.</figcaption></figure>
    <div class="esp-side">
      <div class="fc-tiles esp-tiles">{tile_html}</div>
      {warning_html}
      <section class="esp-check" id="check" aria-labelledby="esp-check-title">
        <h3 id="esp-check-title">Start-up rotation check</h3>
        <p class="sp-muted">A three-phase motor turns whichever way its phases are wired, and a pump turning
          backwards still lifts, at about {REVERSE_HEAD_SHARE:.0%} of its head. So after start-up: run it, note
          the gauges, swap two phases, run again. The right way gives the higher shut-in pressure (valve
          closed) and more flow. Amps are close either way, so they settle nothing alone.</p>
        <table class="fc-table esp-runs">
          <thead><tr><th>Run</th><th>Shut-in pressure</th><th>Flow</th><th>Amps</th></tr></thead>
          <tbody class="esp-nojs-runs">
            <tr><th>Turning the right way</th>{_run_cells(s.forward)}</tr>
            <tr><th>Two phases swapped (backwards)</th>{_run_cells(s.reverse)}</tr>
          </tbody>
        </table>
        <p class="sp-muted esp-nojs-runs">Readings at start-up, with the fluid at its static level
          ({_n(w.static_level)} ft). With JavaScript you can run the check yourself, wiring unknown.</p>
      </section>
    </div>
  </div>
  <div class="esp-cards" id="sizing">{cards}</div>
</div>"""


def _error_html(message: str) -> str:
    return f'<div class="esp-results"><p class="fc-error" role="alert">{escape(message)}</p></div>'


def render_results(payload: EspRequest) -> tuple[str, int]:
    """The panel, or a fixed message. An exception's own text never reaches the visitor."""
    well = payload.well()
    key = problem(well)
    if key:
        return _error_html(PROBLEMS[key]), 400
    try:
        return results_html(size(well)), 200
    except (ValueError, ArithmeticError):
        return _error_html("These numbers could not be sized. Check the well settings."), 400


# --- the pages -------------------------------------------------------------------------------------

def _form(payload: EspRequest) -> str:
    values = payload.model_dump()
    fields = "".join(
        f'<label class="fc-field"><span>{escape(label)}, {unit}</span>'
        f'<input type="number" name="{name}" value="{values[name]:g}" step="{step}" inputmode="decimal"></label>'
        for name, label, unit, step in FIELDS)
    tubing = "".join(f'<option value="{k}"{" selected" if k == payload.tubing else ""}>{escape(v[0])}</option>'
                     for k, v in TUBING.items())
    return f"""
<form class="fc-form" id="esp-form" method="get" action="/engineering/esp#results">
  <fieldset id="well">
    <legend>Well, field units</legend>
    {fields}
    <label class="fc-field"><span>Tubing</span><select name="tubing">{tubing}</select></label>
  </fieldset>
  <button class="sp-button fc-submit" type="submit">Size the pump</button>
</form>"""


def _steps() -> str:
    items = "".join(f'<li><button type="button" data-step="{key}"><b>{i}</b> {escape(label)}</button></li>'
                    for i, (key, label) in enumerate(STEPS, start=1))
    return f'<ol class="esp-steps" aria-label="Steps" hidden>{items}</ol>'


def _controls() -> str:
    return """
<div class="esp-controls" hidden>
  <div class="esp-buttons">
    <button type="button" class="sp-button" data-action="run-in">Run in hole</button>
    <button type="button" class="sp-button" data-action="power">Power on</button>
    <button type="button" class="sp-button" data-action="test">Test run</button>
    <button type="button" class="sp-button" data-action="swap">Swap two phases</button>
    <button type="button" class="sp-button" data-action="produce">Produce</button>
    <button type="button" class="sp-button esp-quiet" data-action="reset">Start over</button>
  </div>
  <label class="fc-check"><input type="checkbox" id="esp-meter-broken"><span>Flow meter broken (judge by pressure)</span></label>
  <p class="esp-status" role="status" aria-live="polite"></p>
</div>"""


ESP_NOTES = f"""
<section class="sp-section fc-how">
  <h2>How this works</h2>
  <ul>
    <li>The sizing is the hand method, in field units, worked in Python on the server: fluid gradient, total
      dynamic head, stages from a pump curve, horsepower and current. Each card shows its formula.</li>
    <li>The pump curves are generic shapes (three series by rate), not any maker's catalogue, and casing
      pressure, gas and viscosity are left out. It's for learning the method, not for ordering a pump.</li>
    <li>The rotation check: two runs are enough when the gauges disagree clearly. If the flow meter is broken
      or the readings are close, swap back for a third run to confirm (right, wrong, right).</li>
    <li>Pump intake pressure under {MIN_INTAKE_PSI} psi, a motor below the perforations, or a rate outside the
      pump's range each raise a warning.</li>
  </ul>
</section>"""


def _request_from_query(params) -> EspRequest:
    return EspRequest(**{k: v for k, v in params.items() if v != "" and k in EspRequest.model_fields})


@fastapi_app.get("/engineering/esp", include_in_schema=False)
def esp_page(request: Request):
    try:
        payload = _request_from_query(request.query_params)
        panel, _ = render_results(payload)
    except ValidationError:
        payload = EspRequest()
        panel = (_error_html("Some numbers were out of range, so the defaults are shown.")
                 + render_results(payload)[0])
    script = versioned_static(STATIC_DIR / "esp.js")
    body = f"""
<div class="sp-wrap sp-page fc-page esp-page" data-state=""
     data-rive-js="{rive_url("rive.js")}" data-rive-wasm="{rive_url("rive.wasm")}" data-rive-file="{rive_url("esp.riv")}">
  <p class="sp-eyebrow"><a href="/engineering">Engineering</a> · Artificial lift</p>
  <h1>Size an ESP, then check it turns the right way</h1>
  <p class="sp-lede">An electric submersible pump lifts fluid from deep in the well. Set the well up, see the
    head, stages and motor it needs, run it in, and do the start-up check every field crew does.</p>
  {_steps()}
  <div class="fc-layout">
    {_form(payload)}
    <section class="fc-panel" id="results" aria-live="polite">{_controls()}<div id="esp-panel">{panel}</div></section>
  </div>
  {ESP_NOTES}
</div>
<script src="{script}" defer></script>"""
    return render_page(request, title="ESP sizing", description=ESP_DESCRIPTION, body=body)


@fastapi_app.post("/engineering/esp/results", include_in_schema=False)
def esp_results(payload: EspRequest, request: Request):
    """The results panel alone, for static/esp.js."""
    check_rate(request)
    panel, status = render_results(payload)
    return HTMLResponse(panel, status_code=status)


HUB_CARDS = (
    ("Production forecast", "Arps decline curves on public BC Montney wells: fit, EUR, warnings, and a lasso to "
     "clean bad months.", (("Single well", "/forecast"), ("Field roll-up and type curve", "/forecast/field"),
                           ("Water-oil ratio", "/forecast/water"))),
    ("ESP sizing", "Total dynamic head, stages and motor for an electric submersible pump, and the start-up "
     "rotation check.", (("Size a pump", "/engineering/esp"),)),
)


@fastapi_app.get("/engineering", include_in_schema=False)
def engineering_hub(request: Request):
    cards = "".join(
        f'<article class="sp-card"><h3>{escape(title)}</h3><p>{escape(text)}</p>'
        + "".join(f'<a class="sp-card-link" href="{href}">{escape(label)} →</a>' for label, href in links)
        + "</article>"
        for title, text, links in HUB_CARDS)
    body = f"""
<div class="sp-wrap sp-page">
  <p class="sp-eyebrow">Engineering</p>
  <h1>Petroleum engineering, worked in the open</h1>
  <p class="sp-lede">Tools from reserves and production work, on public data, with the method shown next to
    every number.</p>
  <div class="sp-cards esp-hub">{cards}</div>
</div>"""
    return render_page(request, title="Engineering", description=HUB_DESCRIPTION, body=body)
