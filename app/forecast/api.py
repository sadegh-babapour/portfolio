"""JSON routes for /forecast: the example wells, a fit of one well or an uploaded history, and
a field roll-up with its type curve (/forecast/field).

Nothing is stored. Fits take milliseconds; a small per-visitor limit keeps the endpoint from
being used as free compute.
"""
from __future__ import annotations

import math
import threading
import time
from collections import deque
from datetime import date
from functools import lru_cache

from fastapi import HTTPException, Request
from nicegui import app as fastapi_app
from pydantic import BaseModel, Field

from app.forecast.arps import B_DEFAULT_MAX, B_EXTENDED_MAX, MODELS
from app.forecast.data import (
    MAX_UPLOAD_BYTES,
    RATE_BASES,
    UNIT_SYSTEMS,
    load_catalogue,
    parse_upload,
    unit_label,
    well_history,
)
from app.forecast.field import SHUT_IN_MONTHS, WellRun, aligned_rates, field_forecast
from app.forecast.service import (
    HORIZON_YEARS,
    Month,
    add_months,
    days_in_month,
    forecast,
    months_between,
    summary_numbers,
)
from app.forecast.wor import DEFAULT_WOR_LIMIT, METHODS_DISAGREE, FluidMonth, wor_forecast

# Default economic limits, in metric rate units (e3m3/d gas, m3/d oil).
DEFAULT_LIMITS = {"gas": 3.0, "oil": 0.5}
DEFAULT_TERMINAL_DECLINE_PCT = 6.0
FITS_PER_MINUTE = 40


class _RateLimiter:
    def __init__(self, limit: int, window: float = 60.0):
        self.limit, self.window = limit, window
        self.hits: dict[str, deque] = {}
        self.lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        with self.lock:
            if len(self.hits) > 10_000:  # forget everyone rather than grow without bound
                self.hits.clear()
            hits = self.hits.setdefault(key, deque())
            while hits and now - hits[0] > self.window:
                hits.popleft()
            if len(hits) >= self.limit:
                return False
            hits.append(now)
            return True


limiter = _RateLimiter(FITS_PER_MINUTE)


def _visitor(request: Request) -> str:
    # Behind Cloudflare the visitor's own address is in CF-Connecting-IP (as in app/contact/api.py).
    return request.headers.get("cf-connecting-ip") or (request.client.host if request.client else "unknown")


class FitRequest(BaseModel):
    well_id: str | None = Field(default=None, max_length=40)
    csv: str | None = Field(default=None, max_length=MAX_UPLOAD_BYTES)
    product: str = Field(default="gas", pattern="^(gas|oil)$")  # for uploads
    model: str = Field(default="hyperbolic", pattern="^(exponential|hyperbolic|harmonic)$")
    allow_high_b: bool = False
    terminal_decline_pct: float = Field(default=DEFAULT_TERMINAL_DECLINE_PCT, ge=0, lt=100)
    economic_limit: float | None = Field(default=None, gt=0, le=1e9)  # in the display unit
    units: str = Field(default="metric", pattern="^(metric|field)$")
    basis: str = Field(default="calendar", pattern="^(calendar|producing)$")
    fit_start: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}$")


@fastapi_app.get("/api/forecast/wells", include_in_schema=False)
def wells():
    catalogue = load_catalogue()
    return {
        "source": catalogue["source"],
        "extracted_through": catalogue["extracted_through"],
        "wells": [w.summary() for w in catalogue["wells"].values()],
        "fields": [{"id": f.id, "name": f.name, "area": f.area, "formation": f.formation,
                    "product": f.product, "wells": list(f.well_ids)} for f in catalogue["fields"].values()],
        "defaults": {
            "economic_limit": DEFAULT_LIMITS,
            "terminal_decline_pct": DEFAULT_TERMINAL_DECLINE_PCT,
            "models": MODELS,
            "units": UNIT_SYSTEMS,
            "bases": RATE_BASES,
        },
    }


def _finite(value: float) -> float | None:
    return value if math.isfinite(value) else None


def _series(points) -> list:
    """[YYYY-MM, rate, cumulative at mid-month] rows for the charts."""
    return [[m.strftime("%Y-%m"), round(rate, 4), round(cum, 2)] for m, rate, cum in points]


def history_series(history) -> list:
    """The history as chart rows; a month's rate is plotted at its mid-month cumulative."""
    rows, cum = [], 0.0
    for m in history:
        rows.append([m.month.strftime("%Y-%m"), round(m.rate, 4), round(cum + m.volume / 2, 2)])
        cum += m.volume
    return rows


def check_rate(request: Request) -> None:
    if not limiter.allow(_visitor(request)):
        raise HTTPException(status_code=429, detail="Too many fits in a minute; wait a moment and try again.")


@fastapi_app.post("/api/forecast/fit", include_in_schema=False)
def fit(payload: FitRequest, request: Request):
    check_rate(request)
    return run_fit(payload)


def run_fit(payload: FitRequest) -> dict:
    """The fit as a plain dict; the JSON route returns it and the page renders it."""
    if (payload.well_id is None) == (payload.csv is None):
        raise HTTPException(status_code=400, detail="Choose a well or upload a file.")

    catalogue = load_catalogue()
    if payload.well_id is not None:
        well = catalogue["wells"].get(payload.well_id)
        if well is None:
            raise HTTPException(status_code=404, detail="Unknown well.")
        product, base_unit = well.product, well.unit
        unit, factor = unit_label(base_unit, payload.units)
        try:
            history = well_history(well, basis=payload.basis, factor=factor)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        about = well.summary()
    else:
        product = payload.product
        base_unit = "e3m3" if product == "gas" else "m3"
        unit, factor = unit_label(base_unit, payload.units)
        try:
            history = parse_upload(payload.csv)  # rates already in the chosen unit
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"Could not read the file: {exc}") from exc
        about = {"id": None, "name": "Your upload", "product": product, "unit": base_unit}

    limit = payload.economic_limit or DEFAULT_LIMITS[product] * factor
    fit_start = None
    if payload.fit_start:
        year, month = payload.fit_start.split("-")
        try:
            fit_start = date(int(year), int(month), 1)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="The fit start is not a valid month.") from exc
    try:
        result = forecast(
            history,
            model=payload.model,
            b_max=B_EXTENDED_MAX if payload.allow_high_b else B_DEFAULT_MAX,
            terminal_decline=payload.terminal_decline_pct / 100 or None,
            economic_limit=limit,
            fit_start=fit_start,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:  # scipy could not converge
        raise HTTPException(status_code=422, detail="The fit did not converge; try another start month or model.") from exc

    warnings = list(result.warnings)
    if payload.basis == "producing":
        warnings.append("Rates are per producing day, so the forecast assumes the well is on every "
                        "day from now on; volumes and EUR are optimistic if downtime continues.")
    switch = result.curve.switch_time  # years from the fit start; None for a plain curve
    switch_month = (add_months(result.fit_start, int(switch * 12)).strftime("%Y-%m")
                    if switch else None)
    rate_unit = f"{unit}/d"
    return {
        "well": about,
        "units": {"rate": rate_unit, "volume": unit, "system": payload.units},
        "settings": {
            "model": payload.model,
            "b_max": B_EXTENDED_MAX if payload.allow_high_b else B_DEFAULT_MAX,
            "terminal_decline_pct": payload.terminal_decline_pct,
            "economic_limit": limit,
            "basis": payload.basis,
            "fit_start": result.fit_start.strftime("%Y-%m"),
        },
        "fit": {k: _finite(v) for k, v in summary_numbers(result).items()},
        "comparison": {
            name: {"qi": f.qi, "b": f.b, "r2": f.r2, "rmse": f.rmse} for name, f in result.fits.items()
        },
        "volumes": {
            "history": result.history_cumulative,
            "next_12_months": result.next_12_months,
            "next_24_months": result.next_24_months,
            "remaining": result.remaining,
            "eur": result.eur,
        },
        "limit_month": result.limit_date.strftime("%Y-%m") if result.limit_date else None,
        "terminal_switch_month": switch_month,
        "warnings": warnings,
        # The fit window on a cumulative axis: produced before the fit start, and to date.
        "fit_window_cumulative": [sum(m.volume for m in history if m.month < result.fit_start),
                                  result.history_cumulative],
        "series": {
            "history": history_series(history),
            "fitted": _series(result.fitted_months),
            "forecast": _series(result.forecast_months),
        },
    }



# --- field roll-up and type curve (app/forecast/field.py) ---------------------------------------

DEFAULT_FIELD = "swan-lake"


class FieldRequest(BaseModel):
    field_id: str = Field(default=DEFAULT_FIELD, max_length=40)
    wells: list[str] | None = Field(default=None, max_length=200)  # None = every well in the field
    model: str = Field(default="hyperbolic", pattern="^(exponential|hyperbolic|harmonic)$")
    allow_high_b: bool = False
    terminal_decline_pct: float = Field(default=DEFAULT_TERMINAL_DECLINE_PCT, ge=0, lt=100)
    economic_limit: float | None = Field(default=None, gt=0, le=1e9)  # per well, display unit
    units: str = Field(default="metric", pattern="^(metric|field)$")
    basis: str = Field(default="calendar", pattern="^(calendar|producing)$")
    stat: str = Field(default="mean", pattern="^(mean|p50)$")
    normalize: bool = False  # type curve on rate / peak rate


@lru_cache(maxsize=2048)
def _well_run(well_id: str, model: str, b_max: float, terminal: float | None, limit: float,
              basis: str, factor: float, extracted_through: str) -> WellRun:
    """One well's fit for the field page. Cached: the field page refits every well whenever a
    setting changes, and most changes leave most wells' settings the same."""
    well = load_catalogue()["wells"][well_id]
    history = well_history(well, basis=basis, factor=factor)
    vintage = next((m.month.year for m in history if m.rate > 0), history[0].month.year)
    year, month = extracted_through.split("-")
    if months_between(history[-1].month, date(int(year), int(month), 1)) > SHUT_IN_MONTHS:
        return WellRun(well.id, well.name, vintage, history, None, "shut in")
    try:
        result = forecast(history, model=model, b_max=b_max, terminal_decline=terminal,
                          economic_limit=limit, compare=False)
    except (ValueError, RuntimeError) as exc:
        return WellRun(well.id, well.name, vintage, history, None, str(exc) or "no fit")
    return WellRun(well.id, well.name, vintage, history, result, "forecast")


@fastapi_app.post("/api/forecast/field", include_in_schema=False)
def field_api(payload: FieldRequest, request: Request):
    check_rate(request)
    return run_field(payload)


def run_field(payload: FieldRequest) -> dict:
    """Fit every chosen well, roll them up and build the type curve, as a plain dict."""
    catalogue = load_catalogue()
    group = catalogue["fields"].get(payload.field_id)
    if group is None:
        raise HTTPException(status_code=404, detail="Unknown field.")
    chosen = list(group.well_ids) if payload.wells is None else [w for w in group.well_ids if w in set(payload.wells)]
    if not chosen:
        raise HTTPException(status_code=400, detail="Choose at least one well.")
    unit, factor = unit_label("e3m3" if group.product == "gas" else "m3", payload.units)
    limit = payload.economic_limit or DEFAULT_LIMITS[group.product] * factor
    b_max = B_EXTENDED_MAX if payload.allow_high_b else B_DEFAULT_MAX
    terminal = payload.terminal_decline_pct / 100 or None
    runs = [_well_run(w, payload.model, b_max, terminal, limit, payload.basis, factor,
                      catalogue["extracted_through"]) for w in chosen]
    year, month = catalogue["extracted_through"].split("-")
    try:
        result = field_forecast(runs, last_history=date(int(year), int(month), 1), economic_limit=limit,
                                terminal_decline=terminal, b_max=b_max, stat=payload.stat,
                                normalize=payload.normalize)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=422, detail="The type curve fit did not converge.") from exc

    tc = result.type_curve
    type_curve = None
    if tc is not None:
        type_curve = {
            "months": tc.months, "stat": tc.stat, "p10": tc.p10, "p90": tc.p90,
            "with_data": tc.with_data, "wells": tc.wells, "fit_months": tc.fit_months,
            "cumulative": tc.cumulative, "eur": tc.eur,
            # Each fitted well's real months from its peak, for the faint lines on the chart.
            "wells_aligned": [[round(q, 4) for q in rates[:n_real]] for rates, n_real in
                              (aligned_rates(r, payload.normalize) for r in runs if r.result)],
            "first_12_months": tc.first_12_months, "first_24_months": tc.first_24_months,
            "fit": None if tc.fit is None else {
                "qi": tc.fit.qi, "di_nominal": tc.fit.di, "di_effective": tc.fit.effective_decline,
                "b": tc.fit.b, "r2": tc.fit.r2, "rmse": tc.fit.rmse,
            },
            # The fitted type curve month by month, to the limit or 50 years: [month, rate, cumulative].
            "curve": [] if tc.curve is None else _type_curve_line(tc.curve, limit, payload.normalize),
        }
    wells = []
    for r in runs:
        row = {"id": r.id, "name": r.name, "vintage": r.vintage, "status": r.status,
               "first_month": r.history[0].month.strftime("%Y-%m"),
               "produced": sum(m.volume for m in r.history)}
        if r.result:
            row.update({"b": r.result.fit.b, "di_effective": r.result.fit.effective_decline,
                        "r2": r.result.fit.r2, "eur": r.result.eur,
                        "peak_rate": next((m.rate for m in r.history if m.month == r.result.fit_start), None),
                        "warnings": len(r.result.warnings)})
        wells.append(row)
    return {
        "field": {"id": group.id, "name": group.name, "area": group.area, "formation": group.formation,
                  "map_sheet": group.map_sheet, "product": group.product, "note": group.note,
                  "wells_in_field": len(group.well_ids)},
        "units": {"rate": f"{unit}/d", "volume": unit, "system": payload.units},
        "settings": {"model": payload.model, "b_max": b_max, "terminal_decline_pct": payload.terminal_decline_pct,
                     "economic_limit": limit, "basis": payload.basis, "stat": payload.stat,
                     "normalize": payload.normalize, "wells": chosen},
        "volumes": {"history": result.history_cumulative, "remaining": result.remaining, "eur": result.eur,
                    "next_12_months": result.next_12_months, "next_24_months": result.next_24_months},
        "eur_percentiles": result.eur_percentiles,
        "last_history": result.last_history.strftime("%Y-%m"),
        "rollup": {
            "months": [m.strftime("%Y-%m") for m in result.months],
            "total": [round(v, 4) for v in result.total_rate],
            "by_vintage": {str(v): [round(x, 4) for x in rates] for v, rates in result.vintage_rate.items()},
            "producing_wells": result.producing_wells,
            "cumulative": [round(v, 2) for v in result.cumulative],
        },
        "type_curve": type_curve,
        "wells": wells,
        "warnings": list(result.warnings),
    }


def _type_curve_line(curve, limit: float, normalized: bool) -> list:
    """Month-by-month points of the fitted type curve, stopping at the economic limit (or at
    1 % of peak for a normalized curve, which has no volume limit)."""
    stop = 0.01 if normalized else limit
    t_end = min(curve.time_to_rate(stop), HORIZON_YEARS)
    rows, month = [], 1
    while (month - 0.5) / 12 <= t_end:
        t = (month - 0.5) / 12
        rows.append([month, round(float(curve.rate(t)), 5), round(float(curve.cumulative(t)), 2)])
        month += 1
    return rows



# --- water-oil ratio (app/forecast/wor.py) ------------------------------------------------------

DEFAULT_WOR_FIELD = "hay-river"
FIELD_TOTAL = "field"  # the target that sums every well in the group


class WorRequest(BaseModel):
    field_id: str = Field(default=DEFAULT_WOR_FIELD, max_length=40)
    target: str = Field(default=FIELD_TOTAL, max_length=40)  # "field" or a well id in the group
    wor_limit: float = Field(default=DEFAULT_WOR_LIMIT, gt=0, le=10_000)
    oil_limit: float | None = Field(default=None, gt=0, le=1e9)  # display unit per day
    liquid_rate: float | None = Field(default=None, gt=0, le=1e9)  # display unit per day; None = last 6 months
    fit_start: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}$")
    units: str = Field(default="metric", pattern="^(metric|field)$")


def _fluid_history(wells, factor: float) -> list[FluidMonth]:
    """Monthly oil and water, summed over `wells`, in the display unit."""
    totals: dict[str, list[float]] = {}
    for well in wells:
        for (month, oil, _), water in zip(well.months, well.water):
            row = totals.setdefault(month, [0.0, 0.0])
            row[0] += oil * factor
            row[1] += water * factor
    if not totals:
        return []
    keys = sorted(totals)
    first = date(int(keys[0][:4]), int(keys[0][5:7]), 1)
    last = date(int(keys[-1][:4]), int(keys[-1][5:7]), 1)
    out = []
    for i in range(months_between(first, last) + 1):  # months with no record produced nothing
        month = add_months(first, i)
        oil, water = totals.get(month.strftime("%Y-%m"), (0.0, 0.0))
        out.append(FluidMonth(month, oil, water))
    return out


@fastapi_app.post("/api/forecast/wor", include_in_schema=False)
def wor_api(payload: WorRequest, request: Request):
    check_rate(request)
    return run_wor(payload)


def run_wor(payload: WorRequest) -> dict:
    """WOR fit and forecast for one well or the field total, with a decline-curve forecast of
    the same oil history alongside for comparison."""
    catalogue = load_catalogue()
    group = catalogue["fields"].get(payload.field_id)
    if group is None or group.product != "oil":
        raise HTTPException(status_code=404, detail="Unknown oil field.")
    unit, factor = unit_label("m3", payload.units)
    if payload.target == FIELD_TOTAL:
        wells = [catalogue["wells"][w] for w in group.well_ids]
        name = f"{group.name}: all {len(wells)} wells"
        about = {"id": FIELD_TOTAL, "name": name}
    elif payload.target in group.well_ids:
        well = catalogue["wells"][payload.target]
        wells = [well]
        about = {"id": well.id, "name": well.name, "uwi": well.uwi}
    else:
        raise HTTPException(status_code=404, detail="Unknown well.")
    history = _fluid_history(wells, factor)

    # Default oil-rate limit: 0.5 m3/d per well still producing (field total) or for the well.
    recent = history[-6:]
    active = sum(1 for w in wells if w.months[-1][0] >= recent[0].month.strftime("%Y-%m")) if recent else 1
    oil_limit = payload.oil_limit or DEFAULT_LIMITS["oil"] * factor * max(active, 1)
    fit_start = None
    if payload.fit_start:
        try:
            fit_start = date(int(payload.fit_start[:4]), int(payload.fit_start[5:]), 1)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="The fit start is not a valid month.") from exc
    try:
        result = wor_forecast(history, wor_limit=payload.wor_limit, oil_limit=oil_limit,
                              fit_start=fit_start, liquid_rate=payload.liquid_rate)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    # The decline-curve view of the same oil, for comparison.
    arps = None
    try:
        oil_months = [Month(m.month, m.oil / days_in_month(m.month), m.oil, None) for m in history]
        decline = forecast(oil_months, economic_limit=oil_limit, compare=False)
        arps = {"eur": decline.eur, "remaining": decline.remaining, "b": decline.fit.b,
                "r2": decline.fit.r2, "fit_start": decline.fit_start.strftime("%Y-%m"),
                "forecast": _series(decline.forecast_months)}
    except (ValueError, RuntimeError):
        pass
    warnings = list(result.warnings)
    if arps and result.remaining_oil > 0 and arps["remaining"] > 0:
        gap = result.remaining_oil / arps["remaining"] - 1
        if abs(gap) > METHODS_DISAGREE:
            warnings.append(f"The two methods disagree: the WOR line leaves {abs(gap):.0%} "
                            f"{'less' if gap < 0 else 'more'} oil to produce than the decline curve. "
                            "Rising water says when the well dies; the "
                            "decline curve only extends the oil trend. Where they differ, the water "
                            "trend is usually the better guide for a water-drive well.")

    fit = result.fit
    return {
        "field": {"id": group.id, "name": group.name, "area": group.area, "formation": group.formation,
                  "map_sheet": group.map_sheet, "note": group.note, "wells": len(group.well_ids)},
        "target": about,
        "units": {"rate": f"{unit}/d", "volume": unit, "system": payload.units},
        "settings": {"wor_limit": payload.wor_limit, "oil_limit": oil_limit, "fit_start": result.fit_start.strftime("%Y-%m"),
                     "liquid_rate": result.liquid_rate, "liquid_from_history": payload.liquid_rate is None,
                     "effective_limit": result.effective_limit},
        "fit": None if fit is None else {"a": fit.a, "b": fit.b, "r2": fit.r2, "points": fit.points},
        "stop_reason": result.stop_reason,
        "limit_month": result.limit_month.strftime("%Y-%m") if result.limit_month else None,
        "volumes": {"history": result.history_oil, "remaining": result.remaining_oil, "eur": result.eur,
                    "next_12_months": result.next_12_months, "next_24_months": result.next_24_months,
                    "remaining_water": result.remaining_water},
        "arps": arps,
        "warnings": warnings,
        "series": {
            # [month, oil rate, water rate, cumulative oil at mid-month, WOR or None]
            "history": [[m.month.strftime("%Y-%m"), round(m.oil / days_in_month(m.month), 4),
                         round(m.water / days_in_month(m.month), 4), round(n, 2),
                         None if m.wor is None else round(m.wor, 5)]
                        for m, n in zip(result.history, result.history_np)],
            "forecast": [[m.strftime("%Y-%m"), round(qo, 4), round(qw, 4), round(n, 2), round(w, 5)]
                         for m, qo, qw, n, w in result.forecast],
        },
    }
