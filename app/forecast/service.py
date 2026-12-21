"""From a monthly production history to a decline forecast: choose the fit window, fit the
three Arps models, forecast to the economic limit and say where the result is weak.

Everything here is plain Python on in-memory data; app/forecast/api.py handles the web side.
"""
from __future__ import annotations

import calendar
import math
from dataclasses import dataclass
from datetime import date

import numpy as np

from app.forecast.arps import (
    B_DEFAULT_MAX,
    B_EXTENDED_MAX,
    MODELS,
    ArpsCurve,
    FitResult,
    effective_from_nominal,
    fit_arps,
)

HORIZON_YEARS = 50  # the forecast stops here even if the rate is still above the limit
PEAK_SEARCH_MONTHS = 12  # the default fit starts at the highest month within the first year
MIN_FIT_MONTHS = 6
SHORT_HISTORY_MONTHS = 12
WEAK_R2 = 0.7
RECENT_MONTHS = 3
RECENT_GAP = 0.30
EXCLUDED_SHARE = 0.25  # warn harder when the user excluded more than this share of the fit window
PART_MONTH_SHARE = 0.10  # warn when more than this share of fit months were part months  # recent production this far off the curve gets a warning


@dataclass(frozen=True)
class Month:
    month: date  # first day of the month
    rate: float  # volume per day on the chosen basis
    volume: float  # volume produced in the month (for cumulatives)
    producing_days: float | None = None  # None when unknown (uploads)


def days_in_month(month: date) -> int:
    return calendar.monthrange(month.year, month.month)[1]


def months_between(start: date, end: date) -> int:
    return (end.year - start.year) * 12 + (end.month - start.month)


def month_time(start: date, month: date) -> float:
    """Years from the start of the fit to the middle of `month`: a month's average rate
    belongs to its midpoint."""
    return (months_between(start, month) + 0.5) / 12


def add_months(start: date, months: int) -> date:
    index = start.year * 12 + (start.month - 1) + months
    return date(index // 12, index % 12 + 1, 1)


def default_fit_start(history: list[Month]) -> date:
    """The highest-rate month in the first year of production. Months before the peak are
    clean-up and ramp-up, not decline; fitting through them drags qi down and b up."""
    producing = [m for m in history if m.rate > 0]
    if not producing:
        raise ValueError("the history has no production")
    first = producing[0].month
    window = [m for m in producing if months_between(first, m.month) < PEAK_SEARCH_MONTHS]
    return max(window, key=lambda m: m.rate).month


@dataclass(frozen=True)
class Forecast:
    fit: FitResult
    fits: dict[str, FitResult]  # all three models, for comparison
    fit_start: date
    curve: ArpsCurve
    history_cumulative: float
    remaining: float  # forecast volume from the end of history to the economic limit
    eur: float
    next_12_months: float
    next_24_months: float
    economic_limit: float
    limit_date: date | None  # when the rate reaches the limit; None if beyond the horizon
    # (month, rate, cumulative at mid-month) after the history, to the limit. The cumulative
    # continues from the actual volume produced, so rate-cumulative plots join up.
    forecast_months: list[tuple[date, float, float]]
    # (month, rate, cumulative) of the curve over the fit window; the cumulative is the curve's
    # own, added to the actual volume produced before the fit start.
    fitted_months: list[tuple[date, float, float]]
    warnings: tuple[str, ...]


def forecast(
    history: list[Month],
    *,
    model: str = "hyperbolic",
    b_max: float = B_DEFAULT_MAX,
    terminal_decline: float | None = 0.06,
    economic_limit: float,
    fit_start: date | None = None,
    compare: bool = True,
    exclude: frozenset[date] = frozenset(),
) -> Forecast:
    """compare=False fits only `model` (the field roll-up fits many wells and needs no
    side-by-side comparison); `fits` then holds that one model.

    `exclude` holds months (first of the month) the user took out of the fit while cleaning
    the data. They still count as produced volume; only the fit ignores them, and the default
    fit start is the peak of the months that remain."""
    if model not in MODELS:
        raise ValueError(f"model must be one of {', '.join(MODELS)}")
    if not 0 < b_max <= B_EXTENDED_MAX:
        raise ValueError(f"b limit must be above 0 and at most {B_EXTENDED_MAX:g}")
    if terminal_decline is not None and not 0 < terminal_decline < 1:
        raise ValueError("terminal decline must be between 0 and 100 %")
    if not economic_limit > 0:
        raise ValueError("the economic limit must be above zero")
    history = sorted(history, key=lambda m: m.month)
    if not history:
        raise ValueError("the history is empty")

    kept = [m for m in history if m.month not in exclude]
    start = fit_start or default_fit_start(kept or history)
    window = [m for m in history if m.month >= start]
    used = [m for m in window if m.rate > 0 and m.month not in exclude]
    excluded = sum(1 for m in window if m.month in exclude)
    if len(used) < MIN_FIT_MONTHS:
        raise ValueError(f"need at least {MIN_FIT_MONTHS} producing months after the fit start")
    t = np.array([month_time(start, m.month) for m in used])
    q = np.array([m.rate for m in used])

    fits = {name: fit_arps(t, q, name, b_max) for name in (MODELS if compare else (model,))}
    fit = fits[model]
    # The terminal decline caps a flattening curve; an exponential one never flattens.
    curve = fit.curve(terminal_decline if model != "exponential" else None)

    last = history[-1].month
    t_last = months_between(start, last) / 12 + 1 / 12  # end of the last history month
    t_limit = curve.time_to_rate(economic_limit)
    capped = t_limit > t_last + HORIZON_YEARS
    t_end = min(t_limit, t_last + HORIZON_YEARS)

    def volume_between(a: float, b: float) -> float:
        b = min(b, t_end)
        return float(curve.cumulative(b) - curve.cumulative(a)) if b > a else 0.0

    history_cumulative = float(sum(m.volume for m in history))
    remaining = volume_between(t_last, t_end)
    cum_at_last = float(curve.cumulative(t_last))
    forecast_months = []
    month_index = 1
    while True:
        t_mid = t_last + (month_index - 0.5) / 12
        if t_mid > t_end:
            break
        forecast_months.append((add_months(last, month_index), float(curve.rate(t_mid)),
                                history_cumulative + float(curve.cumulative(t_mid)) - cum_at_last))
        month_index += 1
    before_fit = float(sum(m.volume for m in history if m.month < start))
    fitted = []
    for m in window:
        t_mid = month_time(start, m.month)
        fitted.append((m.month, float(curve.rate(t_mid)), before_fit + float(curve.cumulative(t_mid))))

    limit_date = None
    if not capped and t_limit > t_last:
        limit_date = add_months(start, int(math.floor(t_limit * 12)))

    warnings = _warnings(fit, history, window, used, curve, start, t_last, t_end, remaining,
                         capped, t_limit, economic_limit, b_max, terminal_decline, model, excluded)
    return Forecast(
        fit=fit,
        fits=fits,
        fit_start=start,
        curve=curve,
        history_cumulative=history_cumulative,
        remaining=remaining,
        eur=history_cumulative + remaining,
        next_12_months=volume_between(t_last, t_last + 1),
        next_24_months=volume_between(t_last, t_last + 2),
        economic_limit=economic_limit,
        limit_date=limit_date,
        forecast_months=forecast_months,
        fitted_months=fitted,
        warnings=warnings,
    )


def _warnings(fit, history, window, used, curve, start, t_last, t_end, remaining, capped,
              t_limit, economic_limit, b_max, terminal_decline, model, excluded=0) -> tuple[str, ...]:
    notes: list[str] = []
    if len(used) < SHORT_HISTORY_MONTHS:
        notes.append(f"Short history: the fit uses {len(used)} months. Under a year of decline "
                     "rarely pins down b; treat the forecast as a rough guide.")
    if model == "hyperbolic" and fit.b > 1:
        notes.append(f"b = {fit.b:.2f} is above 1. That is common early in the life of "
                     "multi-stage fractured wells (transient flow), but it cannot last to "
                     "abandonment: without a terminal decline the EUR is too high.")
        if terminal_decline is None:
            notes.append("No terminal decline is set, so the b above 1 runs to the end of "
                         "the forecast. Add one (6 % a year is a common choice).")
    if fit.b_at_bound and b_max < B_EXTENDED_MAX:
        notes.append(f"The fit pushed b to its limit of {b_max:g}. The data alone would choose "
                     "a higher b; that usually means early transient flow, not a true b.")
    if fit.r2 < WEAK_R2:
        notes.append(f"Weak fit: R² = {fit.r2:.2f}. The production does not follow a single "
                     "decline; look for workovers, shut-ins or a change in operation.")
    if excluded:
        share = excluded / len(window)
        notes.append(f"You excluded {excluded} month{'s' if excluded != 1 else ''} in the fit window "
                     f"({share:.0%} of it). They still count in the volume produced to date."
                     + (" That is a large share: make sure the fit still describes the well, not "
                        "just the months you kept." if share > EXCLUDED_SHARE else ""))
    skipped = len(window) - len(used) - excluded
    if skipped:
        notes.append(f"{skipped} month{'s' if skipped != 1 else ''} with no production "
                     f"{'were' if skipped != 1 else 'was'} left out of the fit.")
    part_months = [m for m in used if m.producing_days is not None
                   and m.producing_days < 0.5 * days_in_month(m.month)]
    if len(part_months) > PART_MONTH_SHARE * len(used):
        notes.append(f"{len(part_months)} month{'s' if len(part_months) != 1 else ''} in the "
                     "fit had the well producing less than half the days. Calendar-day rates "
                     "in those months understate what the well can do.")
    recent = [m for m in used if m.month > add_months(history[-1].month, -RECENT_MONTHS)]
    if recent:
        actual = sum(m.rate for m in recent) / len(recent)
        fitted = sum(float(curve.rate(month_time(start, m.month))) for m in recent) / len(recent)
        if fitted > 0 and abs(actual / fitted - 1) > RECENT_GAP:
            direction = "above" if actual > fitted else "below"
            notes.append(f"The last {len(recent)} months are {abs(actual / fitted - 1):.0%} "
                         f"{direction} the curve: a workover, a choke change or new "
                         "interference may have changed the trend. Try a later fit start.")
    if t_limit <= t_last:
        notes.append("The fitted rate is already below the economic limit: no remaining volume.")
    if capped:
        notes.append(f"The rate stays above the economic limit for over {HORIZON_YEARS} years; "
                     f"the forecast stops at {HORIZON_YEARS} years.")
    fit_years = t_last
    if remaining > 0 and t_end > t_last + 2 * fit_years:
        beyond = float(curve.cumulative(t_end) - curve.cumulative(t_last + 2 * fit_years))
        if beyond / remaining > 0.5:
            notes.append(f"{beyond / remaining:.0%} of the remaining volume comes from more than "
                         "twice the fitted history into the future: it rests on extrapolation.")
    return tuple(notes)


def summary_numbers(result: Forecast) -> dict:
    """The fit parameters in the units a reserves report quotes them."""
    fit = result.fit
    return {
        "qi": fit.qi,
        "di_nominal": fit.di,
        "di_effective": effective_from_nominal(fit.di, fit.b),
        "b": fit.b,
        "r2": fit.r2,
        "rmse": fit.rmse,
        "points": fit.points,
    }
