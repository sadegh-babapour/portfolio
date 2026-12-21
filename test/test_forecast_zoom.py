"""Zoom and the draggable fit start on the forecast charts (app/forecast/plot.py zoomed and
Plot.handle; the three pages). static/forecast-chart.js turns a dragged box into the hidden
zoom field and the dragged line into fit_start; these tests cover what the server does with
those fields, and that the chart carries what the script needs to read positions back.
"""
import re
import unittest

from starlette.requests import Request

from app.forecast.plot import Axis, Plot, Series, _Scale, parse_zoom, render, zoomed
from app.pages import forecast as page
from app.pages import forecast_field, forecast_water


def request(path, query=b""):
    return Request({"type": "http", "method": "GET", "path": path, "headers": [],
                    "query_string": query, "scheme": "http", "server": ("testserver", 80),
                    "client": ("203.0.113.40", 5000)})


def wide_svg(html):
    return re.search(r'<svg class="fc-chart is-wide.*?</svg>', html, re.S).group(0)


class ZoomParsingTests(unittest.TestCase):
    def test_good_and_bad_text(self):
        self.assertEqual(parse_zoom("1,2,3,4"), (1.0, 2.0, 3.0, 4.0))
        for text in (None, "", "1,2,3", "2,1,3,4", "1,2,4,3", "a,b,c,d", "1,2,3,inf"):
            self.assertIsNone(parse_zoom(text), text)

    def test_zoom_fixes_the_axes_exactly(self):
        plot = Plot(x=Axis("number"), y=Axis("number", log=True), series=[Series("points", "p", [(1, 1), (100, 1000)])])
        zoomed(plot, "10.5,20.25,3,70", "zoom")
        sx = _Scale(plot.x, [1, 100], 0, 100)
        sy = _Scale(plot.y, [1, 1000], 0, 100)
        self.assertEqual((sx.lo, sx.hi), (10.5, 20.25))  # not rounded out to nice steps
        self.assertAlmostEqual(10 ** sy.lo, 3)
        self.assertAlmostEqual(10 ** sy.hi, 70)  # log axes keep the range, not whole decades

    def test_a_log_zoom_below_zero_is_ignored(self):
        plot = Plot(x=Axis("number"), y=Axis("number", log=True), series=[])
        zoomed(plot, "0,10,-5,100", "zoom")
        self.assertFalse(plot.y.fixed)
        self.assertEqual(plot.zoom_name, "zoom")

    def test_a_zoomed_chart_clips_and_carries_its_frame(self):
        plot = zoomed(Plot(x=Axis("number"), y=Axis("number"), series=[Series("points", "p", [(1, 1), (9, 9)])]),
                      "2,5,2,5", "zoom")
        svg = render(plot)
        self.assertIn('data-zoom="zoom"', svg)
        self.assertIn('data-zoomed="1"', svg)
        self.assertRegex(svg, r'data-x="number 0 2 5"')
        self.assertIn('clip-path="url(#fc-clip-', svg)

    def test_months_are_labelled_when_zoomed_in_to_a_year(self):
        axis = Axis("month", lo=2024 * 12, hi=2025 * 12, fixed=True)
        labels = [label for _, label, _ in _Scale(axis, [], 0, 700).ticks(700)]
        self.assertIn("2024-07", labels)


class PageTests(unittest.TestCase):
    def test_single_well_zoom_and_handle(self):
        html = page.forecast_page(request("/forecast", b"well_id=29395-00")).body.decode()
        svg = wide_svg(html)
        self.assertIn('data-zoom="zoom"', svg)
        self.assertIn('class="fc-handle" data-input="fit_start"', svg)
        self.assertIn("fit from 2015-02", svg)
        self.assertIn('name="zoom"', html)
        self.assertIn('class="fc-field fc-nojs"', html)  # the box stays for readers without JS
        self.assertNotIn("data-zoom-reset", html)  # nothing to reset yet
        self.assertNotIn("data-fit-reset", html)

    def test_single_well_zoomed_link(self):
        html = page.forecast_page(request("/forecast", b"well_id=29395-00&zoom=24200,24300,10,300&fit_start=2018-01")).body.decode()
        self.assertIn('data-zoom-reset="zoom"', html)
        self.assertIn('data-fit-reset="fit_start"', html)
        self.assertIn('value="24200,24300,10,300"', html)
        self.assertRegex(wide_svg(html), r'data-y="number 1 1 2\.477')  # log10(10), log10(300)

    def test_a_bad_zoom_is_refused_by_the_form_not_crashing(self):
        response = page.forecast_page(request("/forecast", b"well_id=29395-00&zoom=1,2,3"))
        self.assertIn(response.status_code, (200, 422))
        self.assertNotEqual(response.status_code, 500)

    def test_field_charts_each_have_their_zoom(self):
        html = forecast_field.field_page(request("/forecast/field", b"zoom_type=0,60,10,500")).body.decode()
        self.assertIn('data-zoom="zoom_rollup"', html)
        self.assertIn('data-zoom="zoom_type"', html)
        self.assertIn('data-zoom-reset="zoom_type"', html)
        self.assertNotIn('data-zoom-reset="zoom_rollup"', html)

    def test_water_page_handle_on_the_wor_chart(self):
        html = forecast_water.water_page(request("/forecast/water", b"fit_start=2016-01")).body.decode()
        self.assertIn('data-input="fit_start"', html)
        self.assertIn("fit from 2016-01", html)
        self.assertIn('data-fit-reset="fit_start"', html)
        self.assertIn('data-zoom="zoom_wor"', html)
        self.assertIn('data-zoom="zoom_rate"', html)
        self.assertIn('data-key="2016-01"', html)  # the handle snaps to these


if __name__ == "__main__":
    unittest.main()
