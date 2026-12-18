"""Arps decline curves: rate, cumulative, fitting, EUR.

Conventions used throughout (the page's "How it works" note repeats them):
- Time t is in years from the first month of the fit. Monthly data sits at t = month / 12.
- Rates are calendar-day rates (volume per day), in whatever unit the caller uses.
- Di is the *nominal* initial decline per year (the instantaneous decline -dq/dt / q at t=0).
  The page shows it as an effective annual decline too, because that is how reserves reports
  quote it: effective = 1 - (1 + b * Di) ** (-1 / b) for b > 0, 1 - exp(-Di) for b = 0.
- b = 0 is exponential, b = 1 harmonic, anything in between (or above) hyperbolic.
- Cumulative volumes come back in rate-unit x days (e.g. m3/d -> m3), using 365.25 days a year.

Terminal decline (modified hyperbolic): a hyperbolic decline keeps flattening, and with b near
or above 1 its EUR grows without limit. Reserves practice switches to an exponential decline
once the instantaneous decline falls to a minimum (e.g. 6 %/yr effective). `ArpsCurve` does that
when `terminal_decline` is set.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from scipy.optimize import curve_fit

DAYS_PER_YEAR = 365.25
MODELS = ("exponential", "hyperbolic", "harmonic")
B_DEFAULT_MAX = 1.0
B_EXTENDED_MAX = 2.0
_B_EPS = 1e-6  # below this b is treated as exponential, to avoid dividing by ~0


# --- conversions between nominal and effective annual decline ---------------------------------

def effective_from_nominal(di: float, b: float) -> float:
    """Effective annual decline (fraction of the rate lost over the first year)."""
    if b < _B_EPS:
        return 1.0 - math.exp(-di)
    return 1.0 - (1.0 + b * di) ** (-1.0 / b)


def nominal_from_effective_exponential(de: float) -> float:
    """Nominal decline of an exponential curve with effective annual decline `de` (0 < de < 1)."""
    if not 0.0 < de < 1.0:
        raise ValueError("effective decline must be between 0 and 1")
    return -math.log(1.0 - de)


# --- the plain Arps equations ------------------------------------------------------------------

def arps_rate(t, qi: float, di: float, b: float):
    """q(t). Works on scalars and numpy arrays."""
    t = np.asarray(t, dtype=float)
    with np.errstate(over="ignore"):  # far-future rates underflow to 0, which is right
        if b < _B_EPS:
            return qi * np.exp(-di * t)
        return qi / np.power(1.0 + b * di * t, 1.0 / b)


def arps_cumulative(t, qi: float, di: float, b: float):
    """Volume produced from 0 to t (rate unit x days)."""
    t = np.asarray(t, dtype=float)
    if b < _B_EPS:
        years = (qi / di) * (1.0 - np.exp(-di * t))
    elif abs(b - 1.0) < _B_EPS:
        years = (qi / di) * np.log1p(di * t)
    else:
        years = qi / ((1.0 - b) * di) * (1.0 - np.power(1.0 + b * di * t, (b - 1.0) / b))
    return years * DAYS_PER_YEAR


def time_to_rate(q: float, qi: float, di: float, b: float) -> float:
    """Years until the rate falls to q (0 if it already starts at or below q)."""
    if q >= qi:
        return 0.0
    if b < _B_EPS:
        return math.log(qi / q) / di
    return ((qi / q) ** b - 1.0) / (b * di)


# --- a curve with an optional terminal (exponential) decline -----------------------------------

@dataclass(frozen=True)
class ArpsCurve:
    qi: float
    di: float  # nominal, per year
    b: float
    terminal_decline: float | None = None  # effective annual, e.g. 0.06; None = pure Arps

    @property
    def d_min(self) -> float | None:
        if self.terminal_decline is None:
            return None
        return nominal_from_effective_exponential(self.terminal_decline)

    def _switch(self) -> tuple[float, float, float, float] | None:
        """(t_switch, q_switch, cum_switch, exponential decline after the switch), or None
        for a plain Arps curve. An exponential fit declines at the steeper of its own
        decline and the minimum; a curve that starts below the minimum is exponential
        at the minimum from the start (t_switch = 0)."""
        d_min = self.d_min
        if d_min is None:
            return None
        if self.b < _B_EPS:
            return 0.0, self.qi, 0.0, max(self.di, d_min)
        if self.di <= d_min:
            return 0.0, self.qi, 0.0, d_min
        t_sw = (self.di / d_min - 1.0) / (self.b * self.di)
        q_sw = float(arps_rate(t_sw, self.qi, self.di, self.b))
        cum_sw = float(arps_cumulative(t_sw, self.qi, self.di, self.b))
        return t_sw, q_sw, cum_sw, d_min

    @property
    def switch_time(self) -> float | None:
        """Years at which the curve turns exponential, or None for a plain Arps curve."""
        sw = self._switch()
        return None if sw is None else sw[0]

    def rate(self, t):
        t = np.asarray(t, dtype=float)
        sw = self._switch()
        if sw is None:
            return arps_rate(t, self.qi, self.di, self.b)
        t_sw, q_sw, _, d = sw
        return np.where(t <= t_sw, arps_rate(np.minimum(t, t_sw), self.qi, self.di, self.b),
                        q_sw * np.exp(-d * np.maximum(t - t_sw, 0.0)))

    def cumulative(self, t):
        t = np.asarray(t, dtype=float)
        sw = self._switch()
        if sw is None:
            return arps_cumulative(t, self.qi, self.di, self.b)
        t_sw, q_sw, cum_sw, d = sw
        tail = arps_cumulative(np.maximum(t - t_sw, 0.0), q_sw, d, 0.0)
        return np.where(t <= t_sw, arps_cumulative(np.minimum(t, t_sw), self.qi, self.di, self.b),
                        cum_sw + tail)

    def time_to_rate(self, q: float) -> float:
        """Years until the rate falls to q; math.inf if a plain curve never gets there."""
        sw = self._switch()
        if sw is None:
            return time_to_rate(q, self.qi, self.di, self.b)
        t_sw, q_sw, _, d = sw
        if q >= q_sw:
            return time_to_rate(q, self.qi, self.di, self.b)
        return t_sw + math.log(q_sw / q) / d


# --- fitting -----------------------------------------------------------------------------------

@dataclass(frozen=True)
class FitResult:
    model: str
    qi: float
    di: float
    b: float
    r2: float
    rmse: float
    points: int
    b_at_bound: bool = False
    warnings: tuple[str, ...] = field(default_factory=tuple)

    def curve(self, terminal_decline: float | None = None) -> ArpsCurve:
        return ArpsCurve(self.qi, self.di, self.b, terminal_decline)

    @property
    def effective_decline(self) -> float:
        return effective_from_nominal(self.di, self.b)


def _goodness(q, q_hat) -> tuple[float, float]:
    residual = q - q_hat
    ss_res = float(np.sum(residual ** 2))
    ss_tot = float(np.sum((q - np.mean(q)) ** 2))
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else 0.0
    return r2, math.sqrt(ss_res / len(q))


def fit_arps(t, q, model: str = "hyperbolic", b_max: float = B_DEFAULT_MAX) -> FitResult:
    """Least-squares fit of one Arps model to (t years, q rate) points.

    The fit minimises the error in log(rate), not in rate: production spans orders of
    magnitude, and a fit on raw rates is dominated by the first few months and ignores
    the late-time trend that matters most for reserves. R² and RMSE are reported on the
    rates themselves, so they mean what a reader expects.
    """
    if model not in MODELS:
        raise ValueError(f"model must be one of {MODELS}")
    if not 0.0 < b_max <= B_EXTENDED_MAX:
        raise ValueError(f"b_max must be in (0, {B_EXTENDED_MAX}]")
    t = np.asarray(t, dtype=float)
    q = np.asarray(q, dtype=float)
    keep = np.isfinite(t) & np.isfinite(q) & (q > 0)
    t, q = t[keep], q[keep]
    if len(t) < 3:
        raise ValueError("need at least three months with production to fit a decline")

    log_q = np.log(q)
    # Starting guess from a straight line through log(q): an exponential decline.
    slope, intercept = np.polyfit(t, log_q, 1) if np.ptp(t) > 0 else (0.0, log_q[0])
    qi0 = float(math.exp(intercept))
    di0 = float(min(max(-slope, 0.05), 5.0))
    q_max = float(np.max(q))
    qi_bounds = (q_max * 0.2, q_max * 5.0)
    qi0 = min(max(qi0, qi_bounds[0] * 1.01), qi_bounds[1] * 0.99)
    di_bounds = (1e-4, 50.0)

    if model == "exponential":
        def f(tt, qi, di):
            return np.log(arps_rate(tt, qi, di, 0.0))
        p0, bounds, fixed_b = [qi0, di0], ([qi_bounds[0], di_bounds[0]], [qi_bounds[1], di_bounds[1]]), 0.0
    elif model == "harmonic":
        def f(tt, qi, di):
            return np.log(arps_rate(tt, qi, di, 1.0))
        p0, bounds, fixed_b = [qi0, di0], ([qi_bounds[0], di_bounds[0]], [qi_bounds[1], di_bounds[1]]), 1.0
    else:
        def f(tt, qi, di, b):
            return np.log(arps_rate(tt, qi, di, b))
        b0 = min(0.5, b_max * 0.5)
        p0 = [qi0, di0, b0]
        bounds = ([qi_bounds[0], di_bounds[0], 0.0], [qi_bounds[1], di_bounds[1], b_max])
        fixed_b = None

    params, _ = curve_fit(f, t, log_q, p0=p0, bounds=bounds, maxfev=20000)
    qi, di = float(params[0]), float(params[1])
    b = fixed_b if fixed_b is not None else float(params[2])
    r2, rmse = _goodness(q, arps_rate(t, qi, di, b))
    at_bound = fixed_b is None and b >= b_max - 1e-3
    return FitResult(model=model, qi=qi, di=di, b=b, r2=r2, rmse=rmse, points=len(t),
                     b_at_bound=at_bound)
