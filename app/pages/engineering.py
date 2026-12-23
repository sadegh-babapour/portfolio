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

from app.engineering.esp import (DESIGN_HZ, HZ_STEPS, MIN_INTAKE_PSI, PROBLEMS, REVERSE_HEAD_SHARE, TUBING, Sizing,
                                  Well, problem, size, speed_table)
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


FIELDS = (  # (name, label, unit, step): the ones that change the answer most
    ("pump_depth", "Pump depth", "ft", 50),
    ("rate", "Target rate", "bbl/d", 50),
    ("static_level", "Static level", "ft", 50),
    ("fluid_level", "Producing level", "ft", 50),
    ("water_cut", "Water cut", "%", 1),
)
MORE_FIELDS = (  # folded away: typical defaults are fine to start
    ("perf_depth", "Perforations", "ft", 50),
    ("api", "Oil gravity", "°API", 1),
    ("wellhead_psi", "Wellhead", "psi", 10),
)

# The start-up sequence, in order (static/esp.js enables one at a time).
STEPS = (("run-in", "Run in hole"), ("power", "Power on"), ("test1", "Test 1"),
         ("swap", "Swap two phases"), ("test2", "Test 2"), ("test3", "Test 3, optional"),
         ("speed", "Set the speed"))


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


def _speed_rows(points) -> str:
    rows = []
    for pt in points:
        flag = (f' <span class="esp-flag" title="{escape(" ".join(pt.warnings), quote=True)}">⚠</span>'
                if pt.warnings else "")
        rows.append(f'<tr data-hz="{pt.hz}"{" class=\"is-design\"" if pt.hz == DESIGN_HZ else ""}>'
                    f"<th>{pt.hz} Hz{flag}</th><td>{_n(pt.rate)}</td><td>{_n(pt.level)}</td>"
                    f"<td>{_n(pt.intake_psi)}</td><td>{_n(pt.amps, 1)}</td><td>{pt.motor_load:.0%}</td></tr>")
    return "".join(rows)


def results_html(s: Sizing) -> str:
    w = s.well
    points = speed_table(s)
    design = next(pt for pt in points if pt.hz == DESIGN_HZ)
    tiles = (("rate", "Rate", f"{_n(design.rate)} bbl/d"), ("tdh", "Total dynamic head", f"{_n(design.tdh)} ft"),
             ("intake", "Intake pressure", f"{_n(design.intake_psi)} psi"),
             ("amps", "Running current", f"{_n(design.amps, 1)} A"),
             ("stages", "Pump stages", f"{s.stages}"), ("motor", "Motor", f"{s.motor_hp} hp"))
    tile_html = "".join(f'<div class="fc-tile" data-tile="{k}"><span>{label}</span><b>{v}</b></div>'
                        for k, label, v in tiles)
    warnings = "".join(f"<li>{escape(x)}</li>" for x in s.warnings)
    warning_html = f'<div class="fc-warnings"><ul>{warnings}</ul></div>' if warnings else ""
    cards = "".join((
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
        _card("Speed", "rate ∝ Hz, head ∝ Hz², power ∝ Hz³ (the pump laws); inflow is a straight line "
              "through the static level (no flow) and the producing level (target rate)",
              (("Design speed", f"{DESIGN_HZ} Hz"), ("Steps", f"{HZ_STEPS[0]}–{HZ_STEPS[-1]} Hz, every 5"),
               ("Productivity index", f"{w.rate / max(w.fluid_level - w.static_level, 1) / s.gradient:.2f} bbl/d per psi"))),
        _card("Fluid", "SG<sub>oil</sub> = 141.5 ÷ (131.5 + API); SG = water cut × 1.03 + (1 − water cut) × SG<sub>oil</sub>; "
              "gradient = 0.433 × SG",
              (("Water cut", f"{_n(w.water_cut)} %"), ("Oil", f"{_n(w.api)} °API"),
               ("Mixture SG", f"{s.sg:.3f}"), ("Gradient", f"{s.gradient:.3f} psi/ft"))),
    ))
    data = {"forward": {"shut_in": round(s.forward.shut_in_psi), "flow": round(s.forward.flow), "amps": round(s.forward.amps, 1)},
            "reverse": {"shut_in": round(s.reverse.shut_in_psi), "flow": round(s.reverse.flow), "amps": round(s.reverse.amps, 1)},
            "rate": round(w.rate), "water_cut": w.water_cut,
            # For the animation's depth scale (contracts/esp.md): the same scale as well_svg.
            "depths": {"perf": w.perf_depth, "pump": w.pump_depth, "producing": w.fluid_level,
                       "static": w.static_level},
            "points": [{"hz": pt.hz, "rate": round(pt.rate), "level": round(pt.level), "intake": round(pt.intake_psi),
                        "tdh": round(pt.tdh), "amps": round(pt.amps, 1), "load": round(pt.motor_load, 3),
                        "warnings": pt.warnings} for pt in points]}
    return f"""
<div class="esp-results" data-esp="{escape(json.dumps(data), quote=True)}">
  <div class="esp-stage">
    <figure class="esp-figure">{well_svg(s)}
      <figcaption class="sp-muted">Cut-away of the well, roughly to depth.</figcaption></figure>
    <div class="esp-side">
      <div class="fc-tiles esp-tiles">{tile_html}</div>
      <p class="sp-muted esp-tiles-note">At {DESIGN_HZ} Hz, the design speed.</p>
      {warning_html}
      <section class="esp-check" id="check" aria-labelledby="esp-check-title">
        <h3 id="esp-check-title">Start-up rotation check</h3>
        <p class="sp-muted">A three-phase motor turns whichever way its phases are wired, and a pump turning
          backwards still lifts, only weakly. So after start-up: test, swap two phases, test again. The right way
          gives the higher shut-in pressure (valve closed) and more flow. Amps are close either way.</p>
        <table class="fc-table esp-runs">
          <thead><tr><th>Test</th><th>Shut-in pressure</th><th>Flow</th><th>Amps</th></tr></thead>
          <tbody class="esp-nojs-runs">
            <tr><th>Turning the right way</th>{_run_cells(s.forward)}</tr>
            <tr><th>Two phases swapped (backwards)</th>{_run_cells(s.reverse)}</tr>
          </tbody>
        </table>
        <p class="sp-muted esp-nojs-runs">Readings at start-up, with the fluid at its static level
          ({_n(w.static_level)} ft). With JavaScript you can run the check yourself, step by step.</p>
        <p class="esp-note">About rotation: downhole nobody can see the shaft, so in the field the gauges are all
          you have; the picture shows the direction here for learning. The model is simplified: a pump turning
          backwards is taken as about {REVERSE_HEAD_SHARE:.0%} of its head. Real pumps, and field procedures,
          vary.</p>
      </section>
      <section class="esp-speed" id="speed" aria-labelledby="esp-speed-title">
        <h3 id="esp-speed-title">Speed: the drive's frequency</h3>
        <p class="sp-muted">The drive changes the motor's frequency. The pump laws scale the pump curve, and
          the well settles where it meets the inflow: faster means more rate, a lower fluid level, less
          intake pressure and more load.</p>
        <label class="esp-slider" hidden><span>Frequency <b class="esp-hz">{DESIGN_HZ} Hz</b></span>
          <input type="range" min="{HZ_STEPS[0]}" max="{HZ_STEPS[-1]}" step="5" value="{DESIGN_HZ}" name="hz" form="esp-none"></label>
        <p class="esp-point-warn" role="status"></p>
        <table class="fc-table esp-speeds">
          <thead><tr><th>Speed</th><th>Rate, bbl/d</th><th>Level, ft</th><th>Intake, psi</th><th>Amps</th><th>Motor load</th></tr></thead>
          <tbody>{_speed_rows(points)}</tbody>
        </table>
      </section>
    </div>
  </div>
  <h2 class="esp-cards-title" id="sizing">How the numbers are worked out</h2>
  <div class="esp-cards">{cards}</div>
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

def _inputs(fields, values) -> str:
    return "".join(
        f'<label class="fc-field"><span>{escape(label)}, {unit}</span>'
        f'<input type="number" name="{name}" value="{values[name]:g}" step="{step}" inputmode="decimal"></label>'
        for name, label, unit, step in fields)


def _form(payload: EspRequest) -> str:
    values = payload.model_dump()
    tubing = "".join(f'<option value="{k}"{" selected" if k == payload.tubing else ""}>{escape(v[0])}</option>'
                     for k, v in TUBING.items())
    return f"""
<form class="fc-form" id="esp-form" method="get" action="/engineering/esp#results">
  <fieldset id="well">
    <legend>Well, field units</legend>
    <p class="esp-form-note">Depths and levels from surface. The producing level is where the fluid stands at
      the target rate; the static level, with the well shut in.</p>
    <div class="esp-fields">{_inputs(FIELDS, values)}</div>
  </fieldset>
  <details class="esp-more">
    <summary>More settings (typical defaults)</summary>
    <div class="esp-fields">{_inputs(MORE_FIELDS, values)}
    <label class="fc-field"><span>Tubing</span><select name="tubing">{tubing}</select></label></div>
  </details>
  <button class="sp-button fc-submit" type="submit">Size the pump</button>
</form>"""


def _controls() -> str:
    buttons = "".join(
        f'<button type="button" class="esp-step" data-step="{key}" disabled><b>{i}</b><span>{escape(label)}</span>'
        + ('<i class="esp-phase" aria-label="phase order">A-B-C ↻</i>' if key == "swap" else "")
        + "</button>"
        for i, (key, label) in enumerate(STEPS, start=1))
    return f"""
<div class="esp-controls" hidden>
  <div class="esp-buttons" role="group" aria-label="Start-up, step by step">{buttons}</div>
  <p class="esp-next" role="status" aria-live="polite"></p>
  <div class="esp-controls-row">
    <label class="fc-check"><input type="checkbox" id="esp-meter-broken"><span>Flow meter broken (judge by pressure)</span></label>
    <button type="button" class="esp-reset" data-step="reset" disabled>Start over</button>
  </div>
</div>"""


ESP_NOTES = f"""
<section class="sp-section fc-how esp-how">
  <h2>How this works</h2>
  <div class="fc-how-grid">
    <div>
      <h3>Sizing</h3>
      <p>The hand method, in field units, worked in Python on the server. The fluid's gradient comes from
        the oil's API gravity and the water cut. Total dynamic head (TDH) is the lift from the producing
        level, plus friction in the tubing, plus the wellhead pressure. The pump curve gives the head per
        stage at the target rate, so the stages are TDH divided by that. Horsepower and current follow,
        and the motor is the next size up. The cards under the readings show each formula with its numbers.</p>
    </div>
    <div>
      <h3>Start-up rotation check</h3>
      <p>A three-phase motor turns whichever way its phases are wired, and nobody can see the shaft
        downhole. A pump turning backwards still lifts, only weakly, so the crew compares two tests: valve
        closed (shut-in pressure), then valve open (flow and amps), swapping two phases in between. The
        higher pressure and flow mark the right way. When the flow meter is broken or the readings are
        close, a third test after swapping back confirms it (right, wrong, right).</p>
    </div>
    <div>
      <h3>Speed</h3>
      <p>A variable-speed drive sets the motor's frequency. The pump laws scale the pump curve (rate with
        Hz, head with Hz², power with Hz³). The well's inflow is a straight line through your two levels:
        the static level at no flow and the producing level at the target rate. Each step of the slider
        finds where the pump and the well agree: rate, fluid level, intake pressure and load.</p>
    </div>
    <div>
      <h3>Limits</h3>
      <p>The pump curves are generic shapes (three series by rate), not a maker's catalogue. Casing pressure,
        gas and viscosity are left out, and a pump turning backwards is taken as about
        {REVERSE_HEAD_SHARE:.0%} of its head. It's for learning the method, not for ordering a pump. Warnings
        flag intake pressure under {MIN_INTAKE_PSI} psi, a motor below the perforations, an overloaded motor
        and a rate outside the pump's range.</p>
    </div>
  </div>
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
  <div class="esp-layout">
    <div class="esp-left">
      <p class="sp-eyebrow"><a href="/engineering">Engineering</a> · Artificial lift</p>
      <h1>Size an ESP, check its rotation, set its speed</h1>
      <p class="sp-lede">An electric submersible pump lifts fluid from deep in the well. Set the well up, see the
        head, stages and motor it needs, then follow the numbered steps.</p>
      {_form(payload)}
    </div>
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
