"""Stage 2 of the forecast: the field roll-up and type curve (app/forecast/field.py), the SVG
plotter and chart views (app/forecast/plot.py, chart.py), and /forecast/field.

The maths is checked on synthetic wells with known Arps parameters, so a right answer is known
in advance: the roll-up must equal the sum of its wells, and a type curve built from identical
wells started in different years must give back the wells' own curve.
"""
import re
import unittest
from datetime import date

from fastapi import HTTPException
from starlette.requests import Request

from app.forecast import api
from app.forecast.arps import arps_rate
from app.forecast.chart import decline_plot, rollup_plot, type_curve_plot
from app.forecast.data import load_catalogue
from app.forecast.field import WellRun, field_forecast, percentile_high
from app.forecast.plot import Axis, Plot, Series, render, tick_label
from app.forecast.service import Month, add_months, days_in_month, forecast
from app.pages import forecast_field as field_page
from app.pages import llms_txt

QI, DI, B = 100.0, 0.8, 0.6  # rate unit/d, nominal per year, b
LIMIT = 2.0
LAST = date(2024, 12, 1)


def synthetic_history(start: date, scale: float = 1.0, end: date = LAST) -> list[Month]:
    """A clean Arps decline from `start` (its peak) to `end`, as monthly calendar-day rates."""
    months = []
    i = 0
    while add_months(start, i) <= end:
        month = add_months(start, i)
        rate = scale * float(arps_rate((i + 0.5) / 12, QI, DI, B))
        months.append(Month(month, rate, rate * days_in_month(month), days_in_month(month)))
        i += 1
    return months


def run_for(well_id: str, start: date, scale: float = 1.0, end: date = LAST) -> WellRun:
    history = synthetic_history(start, scale, end)
    if end < LAST:
        return WellRun(well_id, well_id, start.year, history, None, "shut in")
    result = forecast(history, economic_limit=LIMIT, terminal_decline=None, compare=False)
    return WellRun(well_id, well_id, start.year, history, result, "forecast")


def request(path="/forecast/field", query=b""):
    return Request({"type": "http", "method": "GET", "path": path, "headers": [], "query_string": query,
                    "scheme": "http", "server": ("testserver", 80), "client": ("203.0.113.20", 5000)})


def visible_text(html: str) -> str:
    html = re.sub(r"<(script|style)\b.*?</\1>", " ", html, flags=re.S)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


class RollupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runs = [run_for("a", date(2016, 1, 1)), run_for("b", date(2018, 6, 1)),
                    run_for("c", date(2020, 3, 1), scale=1.5)]
        cls.result = field_forecast(cls.runs, last_history=LAST, economic_limit=LIMIT, terminal_decline=None)

    def test_field_rate_is_the_sum_of_the_wells_month_by_month(self):
        r = self.result
        for i, month in enumerate(r.months[:200]):
            expected = 0.0
            for run in self.runs:
                rates = {m.month: m.rate for m in run.history}
                rates.update({w: q for w, q, _ in run.result.forecast_months})
                expected += rates.get(month, 0.0)
            self.assertAlmostEqual(r.total_rate[i], expected, places=6, msg=str(month))

    def test_wells_are_time_shifted_to_their_own_start(self):
        r = self.result
        first_b = r.months.index(date(2018, 6, 1))
        self.assertAlmostEqual(r.vintage_rate[2018][first_b - 1], 0.0)
        self.assertGreater(r.vintage_rate[2018][first_b], 0.0)
        self.assertEqual(r.producing_wells[first_b - 1], 1)
        self.assertEqual(r.producing_wells[first_b], 2)

    def test_vintage_layers_add_up_to_the_total(self):
        r = self.result
        for i in range(len(r.months)):
            self.assertAlmostEqual(sum(v[i] for v in r.vintage_rate.values()), r.total_rate[i], places=6)

    def test_volumes_are_the_sums_of_the_wells(self):
        r = self.result
        self.assertAlmostEqual(r.eur, sum(run.result.eur for run in self.runs), delta=1e-6 * r.eur)
        self.assertAlmostEqual(r.next_12_months, sum(run.result.next_12_months for run in self.runs))
        self.assertAlmostEqual(r.history_cumulative, sum(m.volume for run in self.runs for m in run.history))

    def test_a_shut_in_well_keeps_its_history_but_gets_no_forecast(self):
        runs = self.runs + [run_for("stopped", date(2015, 1, 1), end=date(2019, 12, 1))]
        r = field_forecast(runs, last_history=LAST, economic_limit=LIMIT, terminal_decline=None)
        self.assertAlmostEqual(r.history_cumulative - self.result.history_cumulative,
                               sum(m.volume for m in runs[-1].history))
        self.assertAlmostEqual(r.remaining, self.result.remaining)
        self.assertTrue(any("stopped reporting" in w for w in r.warnings))

    def test_no_wells_is_an_error(self):
        with self.assertRaises(ValueError):
            field_forecast([], last_history=LAST, economic_limit=LIMIT, terminal_decline=None)


class TypeCurveTests(unittest.TestCase):
    def test_identical_wells_started_in_different_years_give_back_their_curve(self):
        runs = [run_for(str(y), date(y, 1, 1)) for y in (2014, 2016, 2018, 2020)]
        tc = field_forecast(runs, last_history=LAST, economic_limit=LIMIT, terminal_decline=None).type_curve
        self.assertAlmostEqual(tc.fit.qi, QI, delta=0.01 * QI)
        self.assertAlmostEqual(tc.fit.di, DI, delta=0.02 * DI)
        self.assertAlmostEqual(tc.fit.b, B, delta=0.02)
        self.assertEqual(tc.with_data[0], 4)
        self.assertGreater(tc.fit_months, 12 * 5)  # half the wells have at least 7 years of data
        # The spread of identical wells is nil.
        for lo, mid, hi in zip(tc.p90, tc.stat, tc.p10):
            self.assertAlmostEqual(lo, hi, places=6)
            self.assertAlmostEqual(mid, hi, places=6)

    def test_mean_and_p50_differ_on_skewed_wells(self):
        runs = [run_for(str(i), date(2016, 1, 1), scale=s) for i, s in enumerate((1, 1, 1, 6))]
        mean = field_forecast(runs, last_history=LAST, economic_limit=LIMIT, terminal_decline=None, stat="mean")
        p50 = field_forecast(runs, last_history=LAST, economic_limit=LIMIT, terminal_decline=None, stat="p50")
        self.assertAlmostEqual(mean.type_curve.stat[0] / p50.type_curve.stat[0], 9 / 4, places=6)
        self.assertGreater(mean.type_curve.eur, p50.type_curve.eur)

    def test_normalised_type_curve_starts_near_one_and_has_no_volumes(self):
        runs = [run_for(str(i), date(2015 + i, 1, 1), scale=1 + i) for i in range(4)]
        tc = field_forecast(runs, last_history=LAST, economic_limit=LIMIT, terminal_decline=None,
                            normalize=True).type_curve
        self.assertAlmostEqual(tc.stat[0], 1.0, places=6)
        self.assertIsNone(tc.eur)
        self.assertAlmostEqual(tc.fit.b, B, delta=0.02)  # the shape does not depend on size

    def test_older_wells_running_out_of_data_do_not_bend_the_curve(self):
        # Two strong old wells and two weak new ones. Without filling, the late months would
        # be the strong wells alone and the curve would bend up.
        runs = [run_for("old1", date(2012, 1, 1), 3), run_for("old2", date(2012, 6, 1), 3),
                run_for("new1", date(2021, 1, 1)), run_for("new2", date(2021, 6, 1))]
        tc = field_forecast(runs, last_history=LAST, economic_limit=LIMIT, terminal_decline=None).type_curve
        rates = tc.stat
        self.assertTrue(all(b <= a * 1.0001 for a, b in zip(rates, rates[1:])), "the mean never rises")

    def test_percentiles_follow_reserves_usage(self):
        values = list(range(1, 101))
        self.assertGreater(percentile_high(values, 10), percentile_high(values, 50))
        self.assertGreater(percentile_high(values, 50), percentile_high(values, 90))
        self.assertAlmostEqual(percentile_high(values, 10), 90.1)

    def test_a_single_well_has_no_type_curve(self):
        r = field_forecast([run_for("a", date(2016, 1, 1))], last_history=LAST, economic_limit=LIMIT,
                           terminal_decline=None)
        self.assertIsNone(r.type_curve)


class PlotTests(unittest.TestCase):
    def test_log_axes_leave_out_zero_and_break_the_line(self):
        plot = Plot(x=Axis("number"), y=Axis("number", log=True),
                    series=[Series("line", "l", [(0, 10), (1, 5), (2, 0), (3, 4), (4, 2)]),
                            Series("points", "p", [(0, 10), (1, 0)])])
        svg = render(plot)
        self.assertEqual(svg.count("<polyline"), 2)  # split at the zero
        self.assertEqual(svg.count('<circle class="p"'), 1)

    def test_log_axes_look_like_log_paper(self):
        log = render(Plot(x=Axis("number"), y=Axis("number", log=True),
                          series=[Series("line", "l", [(0, 1), (1, 1000)])]))
        self.assertEqual(log.count('class="fc-grid is-decade"'), 4)  # 1, 10, 100, 1000
        self.assertEqual(log.count('class="fc-grid is-log-minor"'), 3 * 8)  # 2-9 in each decade
        linear = render(Plot(x=Axis("number"), y=Axis("number"),
                             series=[Series("line", "l", [(0, 1), (1, 1000)])]))
        self.assertNotIn("is-log-minor", linear)
        self.assertNotIn("is-decade", linear)

    def test_log_minor_lines_carry_no_labels(self):
        svg = render(Plot(x=Axis("number", log=True), y=Axis("number"),
                          series=[Series("line", "l", [(1, 1), (10000, 2)])]))
        labels = re.findall(r'text-anchor="middle">([^<]+)<', svg)
        self.assertIn("1,000", labels)
        self.assertNotIn("3", labels)

    def test_tick_labels_are_short(self):
        self.assertEqual(tick_label(50.0), "50")
        self.assertEqual(tick_label(25000), "25k")
        self.assertEqual(tick_label(2_500_000), "2.5M")
        self.assertEqual(tick_label(0.01), "0.01")

    def test_a_long_legend_wraps_instead_of_running_off(self):
        series = [Series("band", f"v{i}", [(0, 0, 1), (1, 0, 1)], label=str(2010 + i)) for i in range(8)]
        narrow = render(Plot(x=Axis("number"), y=Axis("number", label="e3m3/d"), series=series), size=(400, 330, 46, 10, 34, 36))
        height = float(re.search(r'viewBox="0 0 400 ([0-9.]+)"', narrow).group(1))
        self.assertGreater(height, 330)  # grew a legend row
        for x in re.findall(r'<text class="fc-tick" x="([0-9.]+)"[^>]*>20\d\d<', narrow):
            self.assertLess(float(x), 400)


class ChartViewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = api.run_fit(api.FitRequest(well_id="32256-00"))

    def test_cumulative_axis_ends_at_the_eur(self):
        plot = decline_plot(self.result, years_ahead=None, x_axis="cumulative", y_scale="linear")
        forecast_line = next(s for s in plot.series if s.cls == "fc-forecast")
        self.assertAlmostEqual(forecast_line.points[-1][0], self.result["volumes"]["eur"],
                               delta=0.01 * self.result["volumes"]["eur"])
        history = next(s for s in plot.series if s.label == "history")
        xs = [p[0] for p in history.points]
        self.assertEqual(xs, sorted(xs))
        self.assertLess(xs[-1], self.result["volumes"]["history"])

    def test_months_on_production_starts_near_zero(self):
        plot = decline_plot(self.result, x_axis="months", x_scale="log")
        first = min(p[0] for s in plot.series if s.style == "points" for p in s.points)
        self.assertAlmostEqual(first, 0.5)
        self.assertTrue(plot.x.log)

    def test_every_view_renders_on_the_page(self):
        from app.pages import forecast as page
        for query in (b"x_axis=cumulative&y_scale=linear", b"x_axis=months&x_scale=log", b"y_scale=linear"):
            html = page.forecast_page(request("/forecast", query)).body.decode()
            self.assertIn('<svg class="fc-chart is-wide"', html, query)
            self.assertNotIn("fc-error", html, query)
        html = page.forecast_page(request("/forecast")).body.decode()
        self.assertIn('name="x_axis" value="cumulative" form="fc-form"', html)
        self.assertNotIn('name="x_scale"', html)  # a date axis has no log option
        bad = page.forecast_page(request("/forecast", b"x_axis=sideways")).body.decode()
        self.assertIn("defaults are shown", bad)


class FieldPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        response = field_page.field_page(request())
        cls.status, cls.html = response.status_code, response.body.decode()
        cls.text = visible_text(cls.html)

    def test_gas_fields_are_bundled_with_their_wells(self):
        catalogue = load_catalogue()
        self.assertGreaterEqual(len(catalogue["fields"]), 4)
        for group in catalogue["fields"].values():
            self.assertGreaterEqual(len(group.well_ids), 20, group.id)
            self.assertEqual(group.product, "gas")
            for w in group.well_ids:
                well = catalogue["wells"][w]
                self.assertEqual(well.product, "gas")
                self.assertTrue(any(v > 0 for _, v, _ in well.months), w)  # every well produced gas
        ids = [w for g in catalogue["fields"].values() for w in g.well_ids]
        self.assertEqual(len(ids), len(set(ids)))  # no well in two fields
        self.assertEqual(len(catalogue["examples"]), 9)  # the single-well examples are unchanged

    def test_readable_without_javascript(self):
        self.assertEqual(self.status, 200)
        for phrase in ("Field forecast and type curve", "Field EUR", "Type curve: the expected well",
                       "By vintage", "How it works", "P10"):
            self.assertIn(phrase, self.text)
        self.assertEqual(self.html.count('<svg class="fc-chart is-wide"'), 2)
        self.assertIn('method="get" action="/forecast/field#results"', self.html)
        self.assertRegex(self.html, r'<script src="/static/forecast-live\.js\?v=[0-9a-f]{12}" defer>')
        self.assertIn("Contains information licenced under the BC Energy Regulator Open Data Licence", self.text)

    def test_each_chart_has_its_own_view_controls(self):
        for name in ("rollup_x", "rollup_y", "type_x", "type_x_scale", "type_y", "years_ahead"):
            self.assertRegex(self.html, rf'<input type="radio" name="{name}" value="[a-z0-9]+" form="fc-field-form"')
        form = self.html[self.html.index('<form class="fc-form"'):self.html.index("</form>")]
        self.assertNotIn('name="rollup_y"', form)  # the view controls sit with the charts, not in the form
        self.assertEqual(self.html.count('class="fc-toolbar"'), 2)

    def test_tabs_link_the_two_pages(self):
        self.assertIn('href="/forecast"', self.html)
        self.assertIn('aria-current="page" class="is-current">Field roll-up', self.html)

    def test_a_field_is_picked_not_wells(self):
        self.assertIn('<select name="field_id">', self.html)
        self.assertNotIn('name="well"', self.html)
        self.assertNotIn("/forecast?well_id=", self.html)  # no per-well table
        for field_id, wells in (("kobes", 72), ("laprise", 63), ("blueberry", 30)):
            html = field_page.field_page(request(query=f"field_id={field_id}".encode())).body.decode()
            self.assertNotIn("fc-error", html, field_id)
            self.assertIn(f'value="{field_id}" selected', html)
            self.assertIn(f"{wells} wells", visible_text(html))
        # The single-well page lists only its nine examples, not the field wells.
        from app.pages import forecast as single_page
        single = single_page.forecast_page(request("/forecast")).body.decode()
        self.assertEqual(single.count("<optgroup"), 2)
        # An old link that named wells still shows the whole field.
        html = field_page.field_page(request(query=b"well=32256-00&well=32257-00")).body.decode()
        self.assertIn("35 wells", visible_text(html))

    def test_vintage_colours_are_never_reused(self):
        from app.forecast.chart import vintage_bands, vintage_class_of
        years = [str(y) for y in range(2012, 2021)]  # nine years, eight colours
        bands = vintage_bands(years)
        self.assertEqual(len(bands), 8)
        self.assertEqual(bands[0], ("2012-13", ["2012", "2013"]))
        colours = vintage_class_of(years)
        self.assertEqual(colours["2012"], colours["2013"])
        self.assertEqual(len(set(colours.values())), 8)
        html = field_page.field_page(request(query=b"field_id=kobes")).body.decode()
        self.assertIn(">2012-13<", html)  # the legend names the folded band

    def test_settings_and_views(self):
        for query in (b"rollup_x=cumulative&rollup_x_scale=log&rollup_y=log",
                      b"type_x=cumulative&type_x_scale=log&type_y=linear", b"normalize=on&stat=p50",
                      b"units=field&model=exponential", b"years_ahead=all&allow_high_b=on"):
            html = field_page.field_page(request(query=query)).body.decode()
            self.assertNotIn("fc-error", html, query)
        html = field_page.field_page(request(query=b"units=field")).body.decode()
        self.assertIn("Mcf/d", html)

    def test_bad_settings_fall_back_with_a_message(self):
        html = field_page.field_page(request(query=b"rollup_y=cubic")).body.decode()
        self.assertIn("defaults are shown", html)

    def test_unknown_fields_are_refused(self):
        with self.assertRaises(HTTPException) as caught:
            api.run_field(api.FieldRequest(field_id="atlantis"))
        self.assertEqual(caught.exception.status_code, 404)

    def test_results_fragment_is_rate_limited(self):
        api.limiter.hits.clear()
        response = field_page.field_results(request("/forecast/field/results", b"field_id=atlantis"))
        self.assertEqual(response.status_code, 404)
        for _ in range(api.FITS_PER_MINUTE):
            api.limiter.allow("203.0.113.20")
        with self.assertRaises(HTTPException) as caught:
            field_page.field_results(request("/forecast/field/results"))
        self.assertEqual(caught.exception.status_code, 429)
        api.limiter.hits.clear()

    def test_real_field_numbers_hang_together(self):
        result = api.run_field(api.FieldRequest())
        v = result["volumes"]
        self.assertAlmostEqual(v["eur"], v["history"] + v["remaining"], delta=1e-6 * v["eur"])
        p = result["eur_percentiles"]
        self.assertLess(p["P90"], p["P50"])
        self.assertLess(p["P50"], p["P10"])
        # The mean type well should land close to the mean of the single-well EURs.
        self.assertLess(abs(result["type_curve"]["eur"] / p["mean"] - 1), 0.15)
        self.assertTrue(rollup_plot(result).series)
        self.assertTrue(type_curve_plot(result).series)

    def test_escapes_field_text(self):
        result = api.run_field(api.FieldRequest())
        result["field"] = {**result["field"], "name": "<script>x</script>"}
        html = field_page.results_html(result, field_page.FieldPageRequest())
        self.assertNotIn("<script>x</script>", html)

    def test_listed_for_readers_and_search(self):
        from app.admin.service import TRACKED_PAGE_PATHS
        from app.blog.api import STATIC_SITEMAP_PATHS
        self.assertIn("/forecast/field", STATIC_SITEMAP_PATHS)
        self.assertIn("/forecast/field", TRACKED_PAGE_PATHS)
        self.assertIn("/forecast/field", llms_txt.llms_text())


if __name__ == "__main__":
    unittest.main()
