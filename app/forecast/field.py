"""Many wells at once: fit each well, add the wells up into a field forecast, and build a type
curve (the expected well) from their time-shifted histories.

Plain Python on in-memory data, like app/forecast/service.py; app/forecast/api.py run_field
does the web side.

Choices a reviewer would ask about:
- Each well is fitted on its own (service.forecast), with the same settings for all.
- A well that stopped reporting before the end of the data is treated as shut in: its history
  counts, but it gets no forecast. Forecasting it from its last month would invent volume.
- The roll-up adds calendar-day rates month by month: actual rates to the end of the data,
  each well's forecast after it. Volumes in forecast months are rate x days in the month.
- The type curve aligns every well at its own fit start (the peak month): month 1 is each
  well's peak. Where a well's history ends, its own forecast fills in, so the curve does not
  jump when the oldest wells run out of data (survivor bias). The curve is fitted only over
  months where at least half the wells still have real data.
- P10 / P50 / P90 follow reserves usage: P10 is the high case (10 % chance of more).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date

import numpy as np

from app.forecast.arps import ArpsCurve, FitResult, fit_arps
from app.forecast.service import (
    HORIZON_YEARS,
    Forecast,
    Month,
    add_months,
    days_in_month,
    months_between,
)

STATS = ("mean", "p50")
MIN_SHARE_WITH_DATA = 0.5  # fit the type curve where at least this share of wells has data
SHUT_IN_MONTHS = 2  # a well whose last month is more than this before the data's end is shut in


@dataclass(frozen=True)
class WellRun:
    """One well inside the field: its history and, if it could be fitted, its forecast."""
    id: str
    name: str
    vintage: int  # year of first production
    history: list[Month]
    result: Forecast | None
    status: str  # "forecast", "shut in", or why the fit failed


@dataclass(frozen=True)
class TypeCurve:
    months: list[int]  # months on production from the peak, 1-based
    stat: list[float]  # mean or P50 rate per month
    p10: list[float]  # high case
    p90: list[float]  # low case
    with_data: list[int]  # wells with real (not forecast) data in each month
    wells: int
    fit_months: int  # months the Arps fit used
    fit: FitResult | None
    curve: ArpsCurve | None
    eur: float | None  # the type well's EUR to the limit (from its peak month on)
    first_12_months: float | None
    first_24_months: float | None
    cumulative: list[float]  # the statistic curve's cumulative, per month (mid-month)


@dataclass(frozen=True)
class FieldResult:
    wells: list[WellRun]
    months: list[date]  # the roll-up grid, first production to the last forecast month
    last_history: date  # the end of the data
    total_rate: list[float]  # calendar-day field rate per month
    vintage_rate: dict[int, list[float]]  # the same, split by vintage year
    producing_wells: list[int]
    cumulative: list[float]  # field cumulative at the end of each month
    history_cumulative: float
    remaining: float
    eur: float
    next_12_months: float
    next_24_months: float
    eur_percentiles: dict[str, float]  # P90, P50, P10 and mean of the single-well EURs
    type_curve: TypeCurve | None
    warnings: tuple[str, ...]


def percentile_high(values, p: float) -> float:
    """Reserves-style P-value: P10 is exceeded by 10 % of wells, so it is the 90th percentile."""
    return float(np.percentile(np.asarray(values, dtype=float), 100 - p))


def field_forecast(runs: list[WellRun], *, last_history: date, economic_limit: float,
                   terminal_decline: float | None, b_max: float = 1.0, stat: str = "mean",
                   normalize: bool = False) -> FieldResult:
    if stat not in STATS:
        raise ValueError(f"the type curve statistic must be one of {', '.join(STATS)}")
    if not runs:
        raise ValueError("choose at least one well")

    first = min(r.history[0].month for r in runs)
    end = last_history
    for r in runs:
        if r.result and r.result.forecast_months:
            end = max(end, r.result.forecast_months[-1][0])
    end = min(end, add_months(last_history, 12 * HORIZON_YEARS))
    size = months_between(first, end) + 1
    months = [add_months(first, i) for i in range(size)]
    vintages = sorted({r.vintage for r in runs})
    vintage_rate = {v: [0.0] * size for v in vintages}
    total = [0.0] * size
    producing = [0] * size
    volume = [0.0] * size
    for r in runs:
        for m in r.history:
            i = months_between(first, m.month)
            total[i] += m.rate
            vintage_rate[r.vintage][i] += m.rate
            volume[i] += m.volume
            producing[i] += m.rate > 0
        if r.result:
            for when, rate, _ in r.result.forecast_months:
                i = months_between(first, when)
                if i >= size:
                    break
                total[i] += rate
                vintage_rate[r.vintage][i] += rate
                volume[i] += rate * days_in_month(when)
                producing[i] += rate > 0
    cumulative = list(np.cumsum(volume))

    fitted = [r for r in runs if r.result]
    history_cum = float(sum(m.volume for r in runs for m in r.history))
    remaining = float(sum(r.result.remaining for r in fitted))
    eurs = [r.result.eur for r in fitted]
    percentiles = {}
    if eurs:
        percentiles = {"P90": percentile_high(eurs, 90), "P50": percentile_high(eurs, 50),
                       "P10": percentile_high(eurs, 10), "mean": float(np.mean(eurs))}

    type_curve = build_type_curve(fitted, stat=stat, economic_limit=economic_limit,
                                  terminal_decline=terminal_decline, b_max=b_max, normalize=normalize)
    warnings = _warnings(runs, fitted, type_curve)
    return FieldResult(
        wells=runs, months=months, last_history=last_history, total_rate=total,
        vintage_rate=vintage_rate, producing_wells=producing, cumulative=cumulative,
        history_cumulative=history_cum, remaining=remaining, eur=history_cum + remaining,
        next_12_months=float(sum(r.result.next_12_months for r in fitted)),
        next_24_months=float(sum(r.result.next_24_months for r in fitted)),
        eur_percentiles=percentiles, type_curve=type_curve, warnings=warnings,
    )


def aligned_rates(run: WellRun, normalize: bool = False) -> tuple[list[float], int]:
    """The well's calendar-day rates from its fit start (the peak) on: real months first, then
    its forecast. Returns (rates, number of real months). normalize divides by the peak rate."""
    result = run.result
    real = [m.rate for m in run.history if m.month >= result.fit_start]
    rates = real + [rate for _, rate, _ in result.forecast_months]
    if normalize and real and real[0] > 0:
        rates = [q / real[0] for q in rates]
    return rates, len(real)


def build_type_curve(runs: list[WellRun], *, stat: str, economic_limit: float,
                     terminal_decline: float | None, b_max: float = 1.0,
                     normalize: bool = False) -> TypeCurve | None:
    if len(runs) < 2:
        return None
    series = [aligned_rates(r, normalize) for r in runs]
    longest_real = max(n for _, n in series)
    length = max(longest_real, 12)
    matrix = np.full((len(series), length), np.nan)
    real_mask = np.zeros((len(series), length), dtype=bool)
    for row, (rates, n_real) in enumerate(series):
        values = rates[:length]
        matrix[row, :len(values)] = values
        real_mask[row, :min(n_real, length)] = True
    # A well past its own economic limit produces nothing: count it as zero, not as missing.
    matrix = np.nan_to_num(matrix, nan=0.0)
    centre = matrix.mean(axis=0) if stat == "mean" else np.percentile(matrix, 50, axis=0)
    p10 = np.percentile(matrix, 90, axis=0)
    p90 = np.percentile(matrix, 10, axis=0)
    with_data = real_mask.sum(axis=0)

    enough = with_data >= max(2, math.ceil(MIN_SHARE_WITH_DATA * len(series)))
    fit_months = int(np.argmin(enough)) if not enough.all() else length  # first month that lacks data
    fit = curve = None
    eur = first_12 = first_24 = None
    t = (np.arange(fit_months) + 0.5) / 12
    q = centre[:fit_months]
    if fit_months >= 6 and np.count_nonzero(q > 0) >= 3:
        fit = fit_arps(t, q, "hyperbolic", b_max)
        curve = fit.curve(terminal_decline)
        if not normalize:
            t_end = min(curve.time_to_rate(economic_limit), HORIZON_YEARS)
            eur = float(curve.cumulative(t_end))
            first_12 = float(curve.cumulative(1.0))
            first_24 = float(curve.cumulative(2.0))
    month_numbers = list(range(1, length + 1))
    cumulative, cum = [], 0.0
    days = 365.25 / 12  # an average month
    for rate in centre:
        cumulative.append(float(cum + rate * days / 2))
        cum += rate * days
    return TypeCurve(months=month_numbers, stat=[float(v) for v in centre], p10=[float(v) for v in p10],
                     p90=[float(v) for v in p90], with_data=[int(v) for v in with_data], wells=len(series),
                     fit_months=fit_months, fit=fit, curve=curve, eur=eur, first_12_months=first_12,
                     first_24_months=first_24, cumulative=cumulative)


def _warnings(runs, fitted, type_curve) -> tuple[str, ...]:
    notes = []
    shut = [r for r in runs if r.status == "shut in"]
    if shut:
        notes.append(f"{len(shut)} well{'s' if len(shut) != 1 else ''} stopped reporting before the end "
                     "of the data and get no forecast; their history still counts.")
    failed = [r for r in runs if r.result is None and r.status != "shut in"]
    if failed:
        notes.append(f"{len(failed)} well{'s' if len(failed) != 1 else ''} could not be fitted "
                     f"({failed[0].status}) and are left out of the forecast.")
    flagged = [r for r in fitted if r.result.warnings]
    if flagged and len(flagged) * 2 >= len(fitted):
        notes.append(f"{len(flagged)} of {len(fitted)} well fits carry warnings (mostly b at its cap "
                     "of 1, or months shut in), so treat the total as a screening estimate.")
    if fitted and len(fitted) < 5:
        notes.append("Fewer than five wells: the percentiles and the type curve rest on very little.")
    if type_curve and type_curve.fit and type_curve.fit_months < 24:
        notes.append(f"The type curve is fitted on {type_curve.fit_months} months, because fewer than "
                     "half the wells have more history. Its long-term shape is a guess.")
    return tuple(notes)
