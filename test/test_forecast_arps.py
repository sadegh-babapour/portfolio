"""The decline-curve math (app/forecast/arps.py) and the forecast built on it
(app/forecast/service.py): synthetic curves with known parameters must come back out.
"""
import math
import unittest
from datetime import date

import numpy as np

from app.forecast.arps import (
    ArpsCurve,
    arps_cumulative,
    arps_rate,
    effective_from_nominal,
    fit_arps,
    nominal_from_effective_exponential,
    time_to_rate,
)
from app.forecast.service import (
    Month,
    add_months,
    days_in_month,
    default_fit_start,
    forecast,
    month_time,
)

MONTHS = np.arange(60) / 12 + 1 / 24  # five years of mid-month times


def numeric_cumulative(curve, t_end, steps=200_000):
    t = np.linspace(0, t_end, steps)
    return float(np.trapezoid(curve(t), t)) * 365.25


class EquationTests(unittest.TestCase):
    def test_rate_at_zero_is_qi_for_every_b(self):
        for b in (0.0, 0.3, 1.0, 1.6):
            self.assertAlmostEqual(float(arps_rate(0.0, 500.0, 0.8, b)), 500.0)

    def test_harmonic_and_exponential_special_cases(self):
        self.assertAlmostEqual(float(arps_rate(2.0, 100.0, 0.5, 1.0)), 100.0 / (1 + 0.5 * 2.0))
        self.assertAlmostEqual(float(arps_rate(2.0, 100.0, 0.5, 0.0)), 100.0 * math.exp(-1.0))

    def test_closed_form_cumulative_matches_numeric_integral(self):
        for b in (0.0, 0.5, 1.0, 1.5):
            closed = float(arps_cumulative(7.0, 300.0, 1.2, b))
            numeric = numeric_cumulative(lambda t: arps_rate(t, 300.0, 1.2, b), 7.0)
            self.assertAlmostEqual(closed / numeric, 1.0, places=5, msg=f"b={b}")

    def test_time_to_rate_inverts_the_rate(self):
        for b in (0.0, 0.4, 1.0, 1.8):
            t = time_to_rate(25.0, 400.0, 0.9, b)
            self.assertAlmostEqual(float(arps_rate(t, 400.0, 0.9, b)), 25.0, places=6)
        self.assertEqual(time_to_rate(500.0, 400.0, 0.9, 0.5), 0.0)

    def test_effective_and_nominal_declines(self):
        self.assertAlmostEqual(effective_from_nominal(nominal_from_effective_exponential(0.06), 0.0), 0.06)
        # A hyperbolic curve loses exactly the effective decline over its first year.
        de = effective_from_nominal(0.9, 0.7)
        self.assertAlmostEqual(float(arps_rate(1.0, 1.0, 0.9, 0.7)), 1.0 - de)
        with self.assertRaises(ValueError):
            nominal_from_effective_exponential(1.0)


class TerminalDeclineTests(unittest.TestCase):
    def setUp(self):
        self.curve = ArpsCurve(qi=1000.0, di=1.5, b=1.4, terminal_decline=0.06)
        self.d_min = nominal_from_effective_exponential(0.06)

    def test_switches_where_the_decline_reaches_the_minimum(self):
        t_sw = self.curve.switch_time
        instantaneous = 1.5 / (1 + 1.4 * 1.5 * t_sw)
        self.assertAlmostEqual(instantaneous, self.d_min)

    def test_rate_and_cumulative_are_continuous_at_the_switch(self):
        t_sw = self.curve.switch_time
        before, after = self.curve.rate([t_sw - 1e-9, t_sw + 1e-9])
        self.assertAlmostEqual(before / after, 1.0, places=6)
        plain = ArpsCurve(1000.0, 1.5, 1.4)
        self.assertAlmostEqual(float(self.curve.cumulative(t_sw)), float(plain.cumulative(t_sw)), places=3)

    def test_after_the_switch_the_decline_is_exponential_at_the_minimum(self):
        t_sw = self.curve.switch_time
        q1, q2 = self.curve.rate([t_sw + 3.0, t_sw + 4.0])
        self.assertAlmostEqual(q2 / q1, math.exp(-self.d_min))

    def test_terminal_decline_cuts_the_eur_of_a_high_b_curve(self):
        plain = ArpsCurve(1000.0, 1.5, 1.4)
        limit = 5.0
        capped_eur = float(self.curve.cumulative(self.curve.time_to_rate(limit)))
        plain_eur = float(plain.cumulative(plain.time_to_rate(limit)))
        self.assertLess(capped_eur, plain_eur)
        numeric = numeric_cumulative(self.curve.rate, self.curve.time_to_rate(limit), steps=400_000)
        self.assertAlmostEqual(capped_eur / numeric, 1.0, places=4)

    def test_time_to_rate_inverts_the_modified_curve(self):
        for q in (800.0, 50.0, 2.0):
            t = self.curve.time_to_rate(q)
            self.assertAlmostEqual(float(self.curve.rate(t)), q, places=6)

    def test_a_curve_already_below_the_minimum_is_exponential_from_the_start(self):
        slow = ArpsCurve(100.0, 0.03, 0.5, terminal_decline=0.06)
        self.assertEqual(slow.switch_time, 0.0)
        self.assertAlmostEqual(float(slow.rate(1.0)), 100.0 * 0.94)


class FitTests(unittest.TestCase):
    def assert_recovers(self, qi, di, b, model, b_max=1.0, noise=0.0):
        rng = np.random.default_rng(7)
        q = arps_rate(MONTHS, qi, di, b) * np.exp(rng.normal(0, noise, MONTHS.size))
        fit = fit_arps(MONTHS, q, model, b_max)
        self.assertAlmostEqual(fit.qi / qi, 1.0, delta=0.02 + 3 * noise)
        self.assertAlmostEqual(fit.di / di, 1.0, delta=0.03 + 10 * noise)
        self.assertAlmostEqual(fit.b, b, delta=0.02 + 10 * noise)
        return fit

    def test_exponential(self):
        fit = self.assert_recovers(800.0, 0.35, 0.0, "exponential")
        self.assertGreater(fit.r2, 0.999)
        self.assertLess(fit.rmse, 1e-3)

    def test_harmonic(self):
        self.assert_recovers(500.0, 1.1, 1.0, "harmonic")

    def test_hyperbolic(self):
        for b in (0.3, 0.6, 0.9):
            self.assert_recovers(1200.0, 1.4, b, "hyperbolic")

    def test_hyperbolic_above_one_with_the_extended_bound(self):
        fit = self.assert_recovers(2000.0, 2.5, 1.5, "hyperbolic", b_max=2.0)
        self.assertFalse(fit.b_at_bound)

    def test_b_above_one_is_held_at_the_default_bound_and_flagged(self):
        q = arps_rate(MONTHS, 2000.0, 2.5, 1.5)
        fit = fit_arps(MONTHS, q, "hyperbolic")
        self.assertAlmostEqual(fit.b, 1.0, places=3)
        self.assertTrue(fit.b_at_bound)

    def test_noisy_data_still_close(self):
        self.assert_recovers(900.0, 0.8, 0.5, "hyperbolic", noise=0.02)

    def test_zero_and_negative_months_are_ignored(self):
        q = arps_rate(MONTHS, 600.0, 0.7, 0.4)
        q[[5, 6, 20]] = 0.0
        fit = fit_arps(MONTHS, q, "hyperbolic")
        self.assertEqual(fit.points, MONTHS.size - 3)
        self.assertAlmostEqual(fit.b, 0.4, delta=0.02)

    def test_rejects_bad_input(self):
        with self.assertRaises(ValueError):
            fit_arps([0.0, 0.1], [10.0, 9.0])
        with self.assertRaises(ValueError):
            fit_arps(MONTHS, arps_rate(MONTHS, 1, 1, 0), "cubic")
        with self.assertRaises(ValueError):
            fit_arps(MONTHS, arps_rate(MONTHS, 1, 1, 0), "hyperbolic", b_max=3.0)


def synthetic_history(qi, di, b, months, ramp=(), start=date(2018, 1, 1), producing_days=None):
    """Monthly history: optional ramp-up rates, then an Arps decline sampled mid-month."""
    history = []
    for i, rate in enumerate(ramp):
        m = add_months(start, i)
        history.append(Month(m, rate, rate * days_in_month(m), producing_days))
    decline_start = add_months(start, len(ramp))
    for i in range(months):
        m = add_months(decline_start, i)
        rate = float(arps_rate(month_time(decline_start, m), qi, di, b))
        history.append(Month(m, rate, rate * days_in_month(m), producing_days))
    return history


class ForecastTests(unittest.TestCase):
    def test_left_out_months_are_ignored_by_the_fit_not_the_volumes(self):
        # A clean decline with four bad months (a choke-back and a flush): fitted with them, the
        # curve is pulled off; with them left out, it comes back exactly.
        clean = synthetic_history(800.0, 0.8, 0.5, 60)
        bad = {add_months(date(2018, 1, 1), i) for i in (20, 21, 35, 44)}
        noisy = [Month(m.month, m.rate * (0.2 if i < 40 else 3.0), m.volume * (0.2 if i < 40 else 3.0), None)
                 if m.month in bad else m for i, m in enumerate(clean)]
        raw = forecast(noisy, economic_limit=5.0, terminal_decline=None)
        cleaned = forecast(noisy, economic_limit=5.0, terminal_decline=None, exclude=frozenset(bad))
        self.assertGreater(abs(raw.fit.b - 0.5), 0.05)
        self.assertAlmostEqual(cleaned.fit.b, 0.5, delta=0.01)
        self.assertAlmostEqual(cleaned.fit.qi / 800.0, 1.0, delta=0.01)
        self.assertEqual(cleaned.fit.points, raw.fit.points - 4)
        # The left-out months were still produced.
        self.assertAlmostEqual(cleaned.history_cumulative, sum(m.volume for m in noisy))
        self.assertTrue(any("You excluded 4 months" in w for w in cleaned.warnings))
        self.assertFalse(any("with no production" in w for w in cleaned.warnings))

    def test_leaving_out_the_peak_moves_the_default_start(self):
        history = synthetic_history(1000.0, 1.0, 0.5, 48, ramp=(200.0, 1500.0))  # a one-month spike
        self.assertEqual(forecast(history, economic_limit=5.0).fit_start, date(2018, 2, 1))
        result = forecast(history, economic_limit=5.0, exclude=frozenset({date(2018, 2, 1)}))
        self.assertEqual(result.fit_start, date(2018, 3, 1))

    def test_a_large_share_left_out_gets_a_stronger_warning(self):
        history = synthetic_history(500.0, 0.6, 0.4, 40)
        out = frozenset(m.month for m in history[10:25])
        warning = next(w for w in forecast(history, economic_limit=5.0, exclude=out).warnings
                       if "You excluded" in w)
        self.assertIn("large share", warning)

    def test_fit_starts_at_the_peak_not_the_ramp_up(self):
        history = synthetic_history(1000.0, 1.0, 0.5, 48, ramp=(200.0, 600.0))
        self.assertEqual(default_fit_start(history), date(2018, 3, 1))
        result = forecast(history, economic_limit=5.0)
        self.assertEqual(result.fit_start, date(2018, 3, 1))
        self.assertAlmostEqual(result.fit.b, 0.5, delta=0.02)
        self.assertAlmostEqual(result.fit.qi / 1000.0, 1.0, delta=0.02)

    def test_eur_is_history_plus_remaining_and_cumulatives_are_ordered(self):
        history = synthetic_history(500.0, 0.6, 0.4, 60)
        result = forecast(history, economic_limit=10.0, terminal_decline=None)
        self.assertAlmostEqual(result.eur, result.history_cumulative + result.remaining)
        self.assertGreater(result.next_24_months, result.next_12_months)
        self.assertGreater(result.remaining, result.next_24_months)
        # The remaining volume matches the closed-form cumulative of the true curve.
        t_last, t_limit = 5.0, time_to_rate(10.0, 500.0, 0.6, 0.4)
        expected = float(arps_cumulative(t_limit, 500.0, 0.6, 0.4) - arps_cumulative(t_last, 500.0, 0.6, 0.4))
        self.assertAlmostEqual(result.remaining / expected, 1.0, delta=0.01)
        self.assertEqual(result.warnings, ())

    def test_twelve_month_volume_matches_the_curve(self):
        history = synthetic_history(300.0, 0.5, 0.0, 36)
        result = forecast(history, model="exponential", economic_limit=1.0)
        expected = float(arps_cumulative(4.0, 300.0, 0.5, 0.0) - arps_cumulative(3.0, 300.0, 0.5, 0.0))
        self.assertAlmostEqual(result.next_12_months / expected, 1.0, delta=0.01)

    def test_forecast_stops_at_the_economic_limit(self):
        history = synthetic_history(500.0, 0.6, 0.4, 60)
        result = forecast(history, economic_limit=10.0)
        self.assertGreater(result.forecast_months[-1][1], 10.0 * 0.95)
        self.assertIsNotNone(result.limit_date)
        self.assertEqual(result.forecast_months[0][0], date(2023, 1, 1))

    def test_short_history_is_flagged(self):
        result = forecast(synthetic_history(500.0, 0.6, 0.4, 8), economic_limit=10.0)
        self.assertTrue(any("Short history" in w for w in result.warnings))

    def test_b_above_one_is_flagged(self):
        history = synthetic_history(2000.0, 2.5, 1.5, 48)
        result = forecast(history, b_max=2.0, economic_limit=5.0)
        self.assertGreater(result.fit.b, 1.0)
        self.assertTrue(any("above 1" in w for w in result.warnings))
        capped = forecast(history, b_max=1.0, economic_limit=5.0)
        self.assertTrue(any("pushed b to its limit" in w for w in capped.warnings))

    def test_terminal_decline_lowers_the_eur(self):
        history = synthetic_history(2000.0, 2.5, 1.5, 48)
        plain = forecast(history, b_max=2.0, terminal_decline=None, economic_limit=5.0)
        capped = forecast(history, b_max=2.0, terminal_decline=0.06, economic_limit=5.0)
        self.assertLess(capped.eur, plain.eur)
        self.assertTrue(any("No terminal decline" in w for w in plain.warnings))

    def test_recent_change_and_part_months_are_flagged(self):
        history = synthetic_history(500.0, 0.6, 0.4, 48, producing_days=10)
        bumped = [Month(m.month, m.rate * 2, m.volume * 2, m.producing_days) if i >= 45 else m
                  for i, m in enumerate(history)]
        result = forecast(bumped, economic_limit=10.0)
        self.assertTrue(any("above the curve" in w for w in result.warnings))
        self.assertTrue(any("less than half the days" in w for w in result.warnings))

    def test_already_below_the_limit(self):
        result = forecast(synthetic_history(50.0, 0.6, 0.4, 36), economic_limit=40.0)
        self.assertEqual(result.remaining, 0.0)
        self.assertEqual(result.forecast_months, [])
        self.assertTrue(any("already below" in w for w in result.warnings))

    def test_rejects_bad_settings(self):
        history = synthetic_history(500.0, 0.6, 0.4, 24)
        for kwargs in ({"economic_limit": 0}, {"economic_limit": 1, "model": "cubic"},
                       {"economic_limit": 1, "terminal_decline": 1.5},
                       {"economic_limit": 1, "b_max": 2.5}):
            with self.assertRaises(ValueError):
                forecast(history, **kwargs)
        with self.assertRaises(ValueError):
            forecast(history[:4], economic_limit=1.0)


if __name__ == "__main__":
    unittest.main()
