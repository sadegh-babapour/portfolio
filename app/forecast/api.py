"""JSON routes for /forecast: the example wells, and a fit of one well or an uploaded history.

Nothing is stored. Fits take milliseconds; a small per-visitor limit keeps the endpoint from
being used as free compute.
"""
from __future__ import annotations

import math
import threading
import time
from collections import deque
from datetime import date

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
from app.forecast.service import add_months, forecast, summary_numbers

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
    return [[m.strftime("%Y-%m"), round(rate, 4)] for m, rate in points]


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
        "series": {
            "history": [[m.month.strftime("%Y-%m"), round(m.rate, 4)] for m in history],
            "fitted": _series(result.fitted_months),
            "forecast": _series(result.forecast_months),
        },
    }

