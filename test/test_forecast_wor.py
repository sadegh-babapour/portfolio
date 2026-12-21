"""Water-oil ratio forecasting (app/forecast/wor.py), its API (run_wor) and /forecast/water.

The maths is checked against a synthetic well that follows log10(WOR) = a + b*Np exactly at a
constant fluid rate, so the answers are known in closed form: the EUR is the Np where the line
meets the limit, and the time to get there is the integral of (1 + WOR) / qL dNp.
"""
import math
import re
import unittest
from datetime import date

from fastapi import HTTPException
from starlette.requests import Request

from app.forecast import api
from app.forecast.data import load_catalogue
from app.forecast.service import add_months, days_in_month
from app.forecast.wor import FluidMonth, WorFit, fit_wor, wor_forecast
from app.pages import forecast_water as water_page
from app.pages import llms_txt

A, B, QL = -0.5, 2e-5, 100.0  # log10 WOR at Np = 0, slope per m3, fluid m3/d
START = date(2015, 1, 1)


def synthetic(months: int = 96, a: float = A, b: float = B, ql: float = QL) -> list[FluidMonth]:
    """A well on the WOR line at a constant fluid rate, month by month (exact per month)."""
    line = WorFit(a, b, 1.0, 0)
    out, n = [], 0.0
    ln10 = math.log(10)
    for i in range(months):
        month = add_months(START, i)
        days = days_in_month(month)

        def elapsed(n2):  # closed-form days from n to n2
            return ((n2 - n) + (float(line.wor(n2)) - float(line.wor(n))) / (b * ln10)) / ql
        lo, hi = n, n + ql * days
        for _ in range(100):  # bisection is plenty for a test fixture
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if elapsed(mid) < days else (lo, mid)
        oil = lo - n
        out.append(FluidMonth(month, oil, ql * days - oil))
        n = lo
    return out


def request(path="/forecast/water", query=b""):
    return Request({"type": "http", "method": "GET", "path": path, "headers": [], "query_string": query,
                    "scheme": "http", "server": ("testserver", 80), "client": ("203.0.113.30", 5000)})


def visible_text(html: str) -> str:
    html = re.sub(r"<(script|style)\b.*?</\1>", " ", html, flags=re.S)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


class WorMathTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.history = synthetic()
        cls.result = wor_forecast(cls.history, oil_limit=0.5)

    # A month's water / oil is a month-long average, not the WOR at mid-month, so the line comes
    # back a hair off (about 1e-4 in a); that is the data's resolution, not a fitting error.
    def test_the_line_is_recovered(self):
        self.assertAlmostEqual(self.result.fit.a, A, delta=1e-3)
        self.assertAlmostEqual(self.result.fit.b / B, 1.0, delta=1e-3)
        self.assertGreater(self.result.fit.r2, 0.9999)

    def test_eur_is_the_cumulative_where_the_line_meets_the_limit(self):
        expected = (math.log10(49) - A) / B
        self.assertAlmostEqual(self.result.eur / expected, 1.0, delta=1e-4)
        self.assertEqual(self.result.stop_reason, "WOR limit")

    def test_fluid_rate_stays_constant_and_timing_matches_the_closed_form(self):
        r = self.result
        self.assertAlmostEqual(r.liquid_rate, QL, places=6)
        for _, oil, water, _, _ in r.forecast:
            self.assertAlmostEqual(oil + water, QL, places=6)
        n0, n1 = r.history_oil, r.eur
        days = ((n1 - n0) + (10 ** (A + B * n1) - 10 ** (A + B * n0)) / (B * math.log(10))) / QL
        months = len(r.forecast)
        self.assertAlmostEqual(months, days / (365.25 / 12), delta=1.0)
        self.assertEqual(r.limit_month, r.forecast[-1][0])

    def test_oil_falls_as_water_cut_rises(self):
        rates = [row[1] for row in self.result.forecast]
        self.assertTrue(all(b < a for a, b in zip(rates, rates[1:])))
        self.assertAlmostEqual(rates[-1], QL / 50, delta=QL / 50 * 0.02)  # qL / (1 + 49) at the end

    def test_the_tighter_limit_wins(self):
        r = wor_forecast(self.history, oil_limit=4.0)  # qL / 4 - 1 = WOR 24, below 49
        self.assertEqual(r.stop_reason, "oil limit")
        self.assertAlmostEqual(r.effective_limit, 24.0)
        self.assertAlmostEqual(r.eur / ((math.log10(24) - A) / B), 1.0, delta=1e-4)
        self.assertTrue(any("oil-rate limit stops the well first" in w for w in r.warnings))

    def test_fluid_rate_changes_the_timing_not_the_eur(self):
        slow = wor_forecast(self.history, oil_limit=0.1, liquid_rate=50.0)
        fast = wor_forecast(self.history, oil_limit=0.1, liquid_rate=200.0)
        self.assertAlmostEqual(slow.eur, fast.eur, delta=1e-6 * fast.eur)
        self.assertGreater(len(slow.forecast), len(fast.forecast))

    def test_a_flat_wor_has_no_forecast(self):
        r = wor_forecast(synthetic(b=-1e-7), oil_limit=0.5)
        self.assertEqual(r.forecast, [])
        self.assertEqual(r.remaining_oil, 0.0)
        self.assertIn("does not apply", r.warnings[0])

    def test_already_past_the_limit(self):
        r = wor_forecast(self.history, oil_limit=0.5, wor_limit=1.0)
        self.assertEqual(r.stop_reason, "already past the limit")
        self.assertEqual(r.remaining_oil, 0.0)

    def test_a_trend_that_has_changed_is_flagged(self):
        history = synthetic()
        tail = [FluidMonth(m.month, m.oil * 2.5, m.water - m.oil * 1.5) for m in history[-12:]]
        r = wor_forecast(history[:-12] + tail, oil_limit=0.5)
        self.assertTrue(any("last year's WOR sits" in w for w in r.warnings))

    def test_fit_needs_enough_months(self):
        with self.assertRaises(ValueError):
            wor_forecast(synthetic(months=10), oil_limit=0.5, fit_start=START)
        with self.assertRaises(ValueError):
            fit_wor([1, 1, 1], [2, 3, 4])


class WorApiTests(unittest.TestCase):
    def test_the_oil_group_is_bundled_with_water(self):
        catalogue = load_catalogue()
        group = catalogue["fields"]["hay-river"]
        self.assertGreaterEqual(len(group.well_ids), 60)
        for well_id in group.well_ids:
            well = catalogue["wells"][well_id]
            self.assertEqual(well.product, "oil")
            self.assertEqual(len(well.water), len(well.months))

    def test_field_total_sums_every_well(self):
        result = api.run_wor(api.WorRequest())
        catalogue = load_catalogue()
        oil = sum(v for w in catalogue["fields"]["hay-river"].well_ids for _, v, _ in catalogue["wells"][w].months)
        self.assertAlmostEqual(result["volumes"]["history"], oil, delta=1e-6 * oil)
        self.assertGreater(result["fit"]["b"], 0)
        self.assertGreater(result["fit"]["r2"], 0.8)  # the field-wide trend is clean
        v = result["volumes"]
        self.assertAlmostEqual(v["eur"], v["history"] + v["remaining"], delta=1e-6 * v["eur"])
        self.assertIsNotNone(result["arps"])

    def test_field_units_scale_volumes_not_the_ratio(self):
        metric = api.run_wor(api.WorRequest(target="27707-00"))
        field = api.run_wor(api.WorRequest(target="27707-00", units="field"))
        self.assertAlmostEqual(field["volumes"]["history"] / metric["volumes"]["history"], 6.28981, places=4)
        self.assertAlmostEqual(field["series"]["history"][-1][4], metric["series"]["history"][-1][4], places=4)

    def test_only_oil_groups_and_their_wells(self):
        for request_ in (api.WorRequest(field_id="swan-lake"), api.WorRequest(target="32256-00")):
            with self.assertRaises(HTTPException) as caught:
                api.run_wor(request_)
            self.assertEqual(caught.exception.status_code, 404)


class WaterPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        response = water_page.water_page(request())
        cls.status, cls.html = response.status_code, response.body.decode()
        cls.text = visible_text(cls.html)

    def test_readable_without_javascript(self):
        self.assertEqual(self.status, 200)
        for phrase in ("Water-oil ratio forecast", "Oil EUR", "Two methods, same oil", "How it works",
                       "Contains information licenced under the BC Energy Regulator Open Data Licence"):
            self.assertIn(phrase, self.text)
        self.assertEqual(self.html.count('<svg class="fc-chart is-wide"'), 2)
        self.assertIn('method="get" action="/forecast/water#results" data-results="/forecast/water/results"', self.html)
        self.assertRegex(self.html, r'<script src="/static/forecast-live\.js\?v=[0-9a-f]{12}" defer>')

    def test_chart_toolbars_and_tabs(self):
        for name in ("wor_x", "wor_y", "rate_x", "rate_y"):
            self.assertIn(f'<input type="radio" name="{name}"', self.html)
        self.assertIn('aria-current="page" class="is-current">Water-oil ratio', self.html)

    def test_views_and_wells(self):
        for query in (b"target=27707-00", b"wor_y=cut&wor_x=date", b"rate_x=cumulative&rate_y=linear",
                      b"units=field&wor_limit=99", b"fit_start=2018-01&liquid_rate=3000"):
            html = water_page.water_page(request(query=query)).body.decode()
            self.assertNotIn("fc-error", html, query)

    def test_bad_input_shows_a_message(self):
        self.assertIn("defaults are shown", water_page.water_page(request(query=b"wor_limit=-1")).body.decode())
        self.assertIn("Unknown well", water_page.water_page(request(query=b"target=nope")).body.decode())

    def test_results_fragment_is_rate_limited(self):
        api.limiter.hits.clear()
        self.assertEqual(water_page.water_results(request("/forecast/water/results")).status_code, 200)
        for _ in range(api.FITS_PER_MINUTE):
            api.limiter.allow("203.0.113.30")
        with self.assertRaises(HTTPException) as caught:
            water_page.water_results(request("/forecast/water/results"))
        self.assertEqual(caught.exception.status_code, 429)
        api.limiter.hits.clear()

    def test_escapes_names(self):
        result = api.run_wor(api.WorRequest())
        result["target"] = {**result["target"], "name": "<script>x</script>"}
        html = water_page.results_html(result, water_page.WaterPageRequest())
        self.assertNotIn("<script>x</script>", html)

    def test_listed_for_readers_and_search(self):
        from app.admin.service import TRACKED_PAGE_PATHS
        from app.blog.api import STATIC_SITEMAP_PATHS
        self.assertIn("/forecast/water", STATIC_SITEMAP_PATHS)
        self.assertIn("/forecast/water", TRACKED_PAGE_PATHS)
        self.assertIn("/forecast/water", llms_txt.llms_text())


if __name__ == "__main__":
    unittest.main()
