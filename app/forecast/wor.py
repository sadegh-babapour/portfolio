"""Water-oil ratio (WOR) forecasting: the reserves method for oil wells whose water cut climbs
steadily, as in a water drive or behind a waterflood.

The method, as reserves evaluators use it:
- On a plot of log10(WOR) against cumulative oil Np, a well under steady water influx falls on a
  straight line: log10(WOR) = a + b * Np, with b > 0.
- The well is abandoned at a WOR limit (49 = 98 % water cut by default), or when the oil rate
  falls to the economic limit, whichever comes first. With a constant total fluid rate qL, the
  oil rate is qL / (1 + WOR), so an oil-rate limit is the same as a WOR limit of qL / q_lim - 1.
- So the EUR is simply the Np where the line reaches the limit: no rate assumption needed.
- Timing needs a fluid rate. Holding qL constant (pumps usually run at capacity), time to go
  from Np1 to Np2 is the integral of (1 + WOR) / qL dNp, which has a closed form:
      t = [ (Np2 - Np1) + (WOR(Np2) - WOR(Np1)) / (b ln 10) ] / qL
  Each forecast month is solved exactly from it, not stepped approximately.

Plain Python on in-memory data, like app/forecast/service.py; app/forecast/api.py run_wor does
the web side.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date

import numpy as np
from scipy.optimize import brentq

from app.forecast.service import HORIZON_YEARS, add_months, days_in_month, months_between

DEFAULT_WOR_LIMIT = 49.0  # 98 % water cut
SKIP_FIRST_MONTHS = 12  # the default fit starts a year after first production (clean-up first)
LIQUID_MONTHS = 6  # the fluid rate going forward is the average of the last six months
MIN_FIT_POINTS = 12
SHORT_FIT_POINTS = 24
WEAK_R2 = 0.6
LIQUID_CHANGE = 0.25  # warn when the recent fluid rate moved this much
RECENT_MONTHS = 12
RECENT_GAP = 0.3  # warn when the last year's WOR sits this far off the line
METHODS_DISAGREE = 0.25


@dataclass(frozen=True)
class FluidMonth:
    month: date
    oil: float  # volume in the month
    water: float

    @property
    def wor(self) -> float | None:
        return self.water / self.oil if self.oil > 0 and self.water > 0 else None


@dataclass(frozen=True)
class WorFit:
    a: float  # log10(WOR) at Np = 0
    b: float  # per unit of cumulative oil
    r2: float  # on log10(WOR)
    points: int

    def wor(self, np_) -> np.ndarray | float:
        return np.power(10.0, self.a + self.b * np.asarray(np_, dtype=float))

    def np_at(self, wor: float) -> float:
        """Cumulative oil at which the line reaches `wor` (b must be positive)."""
        return (math.log10(wor) - self.a) / self.b


def fit_wor(np_values, wor_values) -> WorFit:
    """Least squares of log10(WOR) on cumulative oil."""
    x = np.asarray(np_values, dtype=float)
    y = np.log10(np.asarray(wor_values, dtype=float))
    if len(x) < 3 or np.ptp(x) <= 0:
        raise ValueError("need at least three months with both oil and water to fit a WOR line")
    b, a = np.polyfit(x, y, 1)
    residual = y - (a + b * x)
    ss_tot = float(np.sum((y - y.mean()) ** 2))
    r2 = 1 - float(np.sum(residual ** 2)) / ss_tot if ss_tot > 0 else 0.0
    return WorFit(float(a), float(b), r2, len(x))


@dataclass(frozen=True)
class WorForecast:
    history: list[FluidMonth]
    history_np: list[float]  # cumulative oil at each history mid-month
    fit_start: date
    fit: WorFit | None  # None when there was nothing to fit
    liquid_rate: float  # oil + water per calendar day, held constant in the forecast
    wor_limit: float
    oil_limit: float
    effective_limit: float  # the WOR at which the well stops (the tighter of the two limits)
    stop_reason: str  # "WOR limit", "oil limit", "50 years", or why there is no forecast
    history_oil: float
    remaining_oil: float
    eur: float
    next_12_months: float
    next_24_months: float
    remaining_water: float
    limit_month: date | None
    # (month, oil rate, water rate, cumulative oil at mid-month, WOR) after the history.
    forecast: list[tuple[date, float, float, float, float]]
    warnings: tuple[str, ...]


def wor_forecast(history: list[FluidMonth], *, wor_limit: float = DEFAULT_WOR_LIMIT,
                 oil_limit: float, fit_start: date | None = None,
                 liquid_rate: float | None = None) -> WorForecast:
    if not wor_limit > 0:
        raise ValueError("the WOR limit must be above zero")
    if not oil_limit > 0:
        raise ValueError("the oil-rate limit must be above zero")
    history = sorted(history, key=lambda m: m.month)
    if not history or not any(m.oil > 0 for m in history):
        raise ValueError("the history has no oil")

    # The default line runs over the whole established trend: from a year after first oil (the
    # first months are clean-up, when the water cut is still settling) to date. Recent months
    # alone are too noisy to carry a slope; move the start to fit a later trend.
    last = history[-1].month
    first_oil = next(m.month for m in history if m.oil > 0)
    start = fit_start or add_months(first_oil, SKIP_FIRST_MONTHS)
    start = max(start, history[0].month)

    cum, mids = 0.0, []
    for m in history:
        mids.append(cum + m.oil / 2)
        cum += m.oil
    history_oil = cum

    window = [(n, m) for n, m in zip(mids, history) if m.month >= start]
    points = [(n, m.wor, m.month) for n, m in window if m.wor is not None]
    if len(points) < MIN_FIT_POINTS:
        raise ValueError(f"need at least {MIN_FIT_POINTS} months with oil and water after the fit start")
    fit = fit_wor([p[0] for p in points], [p[1] for p in points])

    recent = history[-LIQUID_MONTHS:]
    recent_days = sum(days_in_month(m.month) for m in recent)
    measured_liquid = sum(m.oil + m.water for m in recent) / recent_days
    q_liquid = liquid_rate if liquid_rate is not None else measured_liquid
    if not q_liquid > 0:
        raise ValueError("the well has produced no fluid in the last six months")

    oil_limit_as_wor = q_liquid / oil_limit - 1
    effective = min(wor_limit, oil_limit_as_wor) if oil_limit_as_wor > 0 else 0.0
    reason = "WOR limit" if wor_limit <= oil_limit_as_wor else "oil limit"

    def result(forecast_rows, remaining, remaining_water, limit_month, stop, monthly_oil=(),
               warnings_extra=()):
        next_12 = float(sum(monthly_oil[:12]))
        next_24 = float(sum(monthly_oil[:24]))
        warnings = _warnings(history, window, points, fit, q_liquid, measured_liquid, liquid_rate,
                             effective, reason, stop) + tuple(warnings_extra)
        return WorForecast(history, mids, start, fit, q_liquid, wor_limit, oil_limit, effective, stop,
                           history_oil, remaining, history_oil + remaining, next_12, next_24,
                           remaining_water, limit_month, forecast_rows, warnings)

    if fit.b <= 0:
        return result([], 0.0, 0.0, None, "WOR not rising")
    if effective <= 0 or fit.wor(history_oil) >= effective:
        return result([], 0.0, 0.0, None, "already past the limit")

    np_end = fit.np_at(effective)
    ln10 = math.log(10)

    def days_between(n1: float, n2: float) -> float:
        """Calendar days to produce from n1 to n2 at the constant fluid rate."""
        return ((n2 - n1) + (float(fit.wor(n2)) - float(fit.wor(n1))) / (fit.b * ln10)) / q_liquid

    rows, monthly_oil = [], []
    n_now = history_oil
    remaining_water = 0.0
    limit_month = None
    stop = reason
    for i in range(1, 12 * HORIZON_YEARS + 1):
        month = add_months(last, i)
        days = days_in_month(month)
        if days_between(n_now, np_end) <= days:  # the limit falls inside this month
            n_next = np_end
            limit_month = month
        else:
            n_next = brentq(lambda n: days_between(n_now, n) - days, n_now, np_end, xtol=1e-9 * max(1.0, np_end))
        oil = n_next - n_now
        produced_days = days if limit_month is None else days_between(n_now, n_next)
        water = q_liquid * produced_days - oil
        remaining_water += water
        n_mid = n_now + oil / 2
        # Rates are per producing day, so the last (part) month does not show a false cliff.
        rows.append((month, oil / produced_days, water / produced_days, n_mid, float(fit.wor(n_mid))))
        monthly_oil.append(oil)
        n_now = n_next
        if limit_month is not None:
            break
    else:
        stop = f"{HORIZON_YEARS} years"
    return result(rows, n_now - history_oil, remaining_water, limit_month, stop, monthly_oil)


def _warnings(history, window, points, fit, q_liquid, measured_liquid, liquid_override, effective,
              reason, stop) -> tuple[str, ...]:
    notes: list[str] = []
    if fit.b <= 0:
        notes.append("The WOR is flat or falling over the fit window, so there is no water trend to "
                     "extrapolate: this method does not apply. Use the decline curve instead, or "
                     "move the fit start.")
        return tuple(notes)
    if len(points) < SHORT_FIT_POINTS:
        notes.append(f"The line rests on {len(points)} months; two years or more pins the slope down "
                     "much better.")
    if fit.r2 < WEAK_R2:
        notes.append(f"Weak straight line: R² = {fit.r2:.2f} on log WOR. A changing water source "
                     "(a new injector, a workover, a coning well) breaks the trend; try a later fit "
                     "start.")
    skipped = len(window) - len(points)
    if skipped:
        notes.append(f"{skipped} month{'s' if skipped != 1 else ''} in the fit window had no oil or "
                     f"no water and {'were' if skipped != 1 else 'was'} left out of the line.")
    earlier = history[-(LIQUID_MONTHS + 12):-LIQUID_MONTHS]
    if earlier and liquid_override is None:
        days = sum(days_in_month(m.month) for m in earlier)
        before = sum(m.oil + m.water for m in earlier) / days if days else 0
        if before > 0 and abs(measured_liquid / before - 1) > LIQUID_CHANGE:
            notes.append(f"The total fluid rate moved {measured_liquid / before - 1:+.0%} against the "
                         "year before. The forecast holds the last six months' rate; if the pumps "
                         "change again, the timing (not the EUR) changes with them.")
    recent = [(n, w) for n, w, month in points if months_between(month, history[-1].month) < RECENT_MONTHS]
    if len(recent) >= 6:
        actual = float(np.mean([math.log10(w) for _, w in recent]))
        line = float(np.mean([fit.a + fit.b * n for n, _ in recent]))
        gap = 10 ** (actual - line) - 1
        if abs(gap) > RECENT_GAP:
            direction = "below" if gap < 0 else "above"
            effect = ("so the line forecasts too much water and too little oil"
                      if gap < 0 else "so the line forecasts too little water and too much oil")
            notes.append(f"The last year's WOR sits {abs(gap):.0%} {direction} the line, {effect}. "
                         "The trend may have changed: try a later fit start.")
    if reason == "oil limit" and stop not in ("WOR not rising", "already past the limit"):
        notes.append(f"The oil-rate limit stops the well first, at a WOR of {effective:.1f} "
                     f"({effective / (1 + effective):.1%} water cut), before the WOR limit.")
    if stop == "already past the limit":
        notes.append("The fitted WOR is already past the limit: no remaining oil by this method.")
    if stop.endswith("years"):
        notes.append("The limit is more than 50 years away at this fluid rate; the forecast stops there.")
    return tuple(notes)


def water_cut(wor: float) -> float:
    return wor / (1 + wor)
