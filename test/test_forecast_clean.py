"""Data cleaning on /forecast: months left out of the fit (app/forecast/api.py parse_months,
run_fit; app/pages/forecast.py; the chart in app/forecast/chart.py). The lasso itself is in
static/forecast.js; it only edits the same "exclude" list these tests cover, which the server
reads the same way with or without JavaScript.
"""
import re
import unittest
from datetime import date

from fastapi import HTTPException
from starlette.requests import Request

from app.forecast import api
from app.pages import forecast as page

MESSY = "29395-00"  # production stepped up late in life


def request(query=b""):
    return Request({"type": "http", "method": "GET", "path": "/forecast", "headers": [],
                    "query_string": query, "scheme": "http", "server": ("testserver", 80),
                    "client": ("203.0.113.40", 5000)})


class MonthListTests(unittest.TestCase):
    def test_months_and_ranges(self):
        months = api.parse_months("2016-06..2016-01; 2015-03 2015-04,2020-01")
        self.assertEqual(len(months), 9)
        self.assertIn(date(2016, 3, 1), months)
        self.assertEqual(api.format_months(months), "2015-03..2015-04,2016-01..2016-06,2020-01")
        self.assertEqual(api.parse_months(api.format_months(months)), months)  # round trip
        self.assertEqual(api.parse_months(None), frozenset())
        self.assertEqual(api.parse_months("  "), frozenset())

    def test_bad_items_say_what_is_wrong(self):
        for text in ("2015-13", "march", "2015-01..2015-02..2015-03", "2015-1"):
            with self.assertRaises(ValueError, msg=text):
                api.parse_months(text)

    def test_the_list_is_capped(self):
        with self.assertRaises(ValueError):
            api.parse_months("1900-01..2026-12")


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = api.run_fit(api.FitRequest(well_id=MESSY))
        cls.cleaned = api.run_fit(api.FitRequest(well_id=MESSY, exclude="2023-01..2026-12"))

    def test_left_out_months_change_the_fit_not_the_produced_volume(self):
        self.assertEqual(self.cleaned["volumes"]["history"], self.raw["volumes"]["history"])
        self.assertLess(self.cleaned["fit"]["points"], self.raw["fit"]["points"])
        self.assertNotEqual(self.cleaned["volumes"]["eur"], self.raw["volumes"]["eur"])
        self.assertTrue(any(w.startswith("You excluded") for w in self.cleaned["warnings"]))

    def test_the_list_is_echoed_tidy_and_limited_to_the_well(self):
        last = self.raw["series"]["history"][-1][0]
        self.assertEqual(self.cleaned["settings"]["exclude"], f"2023-01..{last}")
        self.assertEqual(self.raw["settings"]["exclude"], "")

    def test_bad_list_is_a_plain_error(self):
        with self.assertRaises(HTTPException) as caught:
            api.run_fit(api.FitRequest(well_id=MESSY, exclude="soon"))
        self.assertEqual(caught.exception.status_code, 400)
        self.assertIn("Excluded months", caught.exception.detail)


class PageTests(unittest.TestCase):
    def test_works_without_javascript(self):
        html = page.forecast_page(request(b"well_id=29395-00&exclude=2023-01..2023-06")).body.decode()
        self.assertIn('name="exclude" id="fc-exclude"', html)
        self.assertIn('value="2023-01..2023-06"', html)  # the box keeps what was sent
        self.assertIn('data-exclude="2023-01..2023-06"', html)
        # Six months drawn hollow in each of the two drawings, and named in the legend.
        self.assertEqual(len(re.findall(r'class="fc-point is-excluded"[^>]*data-key="2023-0[1-6]"', html)), 12)
        self.assertIn(">excluded<", html)
        self.assertIn("You excluded 6 months", html)

    def test_every_history_point_names_its_month(self):
        html = page.forecast_page(request(b"well_id=29395-00")).body.decode()
        history = api.run_fit(api.FitRequest(well_id=MESSY))["series"]["history"]
        drawn = set(re.findall(r'<circle class="fc-point[^"]*"[^>]*data-key="(\d{4}-\d{2})"', html))
        self.assertTrue(drawn)
        self.assertTrue(drawn <= {p[0] for p in history})

    def test_cleaning_controls_sit_beside_the_chart(self):
        html = page.forecast_page(request(b"well_id=29395-00")).body.decode()
        self.assertIn('data-tool="clean" aria-pressed="false">', html)
        for button in ("fc-clean-undo", "fc-clean-reset", "fc-clean-cancel", "fc-clean-done"):
            self.assertIn(f'id="{button}"', html)
        self.assertRegex(html, r'id="fc-clean-undo"[^>]*aria-label="Undo"[^>]* disabled>')  # nothing to undo yet
        tools = html.index('class="fc-tools"')
        self.assertLess(html.index('class="fc-toolbar"'), tools)
        self.assertLess(tools, html.index('<figure class="fc-figure">'))

    def test_bad_list_shows_a_message(self):
        html = page.forecast_page(request(b"well_id=29395-00&exclude=soon")).body.decode()
        self.assertIn("Excluded months: &#x27;soon&#x27; is not a month", html)

    def test_all_three_views_mark_left_out_points(self):
        for view in (b"x_axis=date", b"x_axis=months&x_scale=log", b"x_axis=cumulative"):
            html = page.forecast_page(request(b"well_id=29395-00&exclude=2020-01..2020-03&" + view)).body.decode()
            self.assertGreaterEqual(html.count("fc-point is-excluded"), 6, view)


if __name__ == "__main__":
    unittest.main()
