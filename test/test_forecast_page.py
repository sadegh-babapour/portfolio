"""/forecast, its result panel and its JSON API (app/pages/forecast.py, app/forecast/api.py,
app/forecast/data.py): readable without JavaScript, honest about weak fits, safe with uploads.
"""
import json
import re
import unittest

from fastapi import HTTPException
from starlette.requests import Request

from app.forecast import api
from app.forecast.data import MAX_UPLOAD_BYTES, load_catalogue, parse_upload, well_history
from app.pages import forecast as page
from app.pages import llms_txt


def request(path="/forecast", query=b"", headers=()):
    return Request({"type": "http", "method": "GET", "path": path, "headers": list(headers),
                    "query_string": query, "scheme": "http", "server": ("testserver", 80),
                    "client": ("203.0.113.9", 5000)})


def visible_text(html: str) -> str:
    html = re.sub(r"<(script|style)\b.*?</\1>", " ", html, flags=re.S)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


class CatalogueTests(unittest.TestCase):
    def test_bundled_wells_carry_the_source_and_licence(self):
        catalogue = load_catalogue()
        self.assertIn("BC Energy Regulator Open Data Licence", catalogue["source"]["credit"])
        self.assertGreaterEqual(len(catalogue["wells"]), 5)
        for well in catalogue["wells"].values():
            self.assertIn(well.product, {"gas", "oil"})
            self.assertEqual(len(well.water), len(well.months))  # water rides along every month
        for well_id in catalogue["examples"]:  # field groups keep short-lived wells too
            self.assertGreater(len(catalogue["wells"][well_id].months), 60)

    def test_missing_months_become_zero_months(self):
        well = load_catalogue()["wells"]["29395-00"]
        history = well_history(well)
        recorded = {m for m, _, _ in well.months}
        self.assertGreater(len(history), len(recorded))
        gaps = [m for m in history if m.month.strftime("%Y-%m") not in recorded]
        self.assertTrue(all(m.rate == 0 and m.volume == 0 for m in gaps))

    def test_calendar_and_producing_day_rates(self):
        well = load_catalogue()["wells"]["33550-00"]
        calendar = well_history(well, basis="calendar")
        producing = well_history(well, basis="producing")
        part = [(c, p) for c, p in zip(calendar, producing) if 0 < c.producing_days < 28 and c.volume > 0]
        self.assertTrue(part)
        for c, p in part:
            self.assertGreater(p.rate, c.rate)
            self.assertAlmostEqual(c.volume, p.volume)

    def test_field_units_scale_rates(self):
        well = load_catalogue()["wells"]["32256-00"]
        metric = well_history(well)[5].rate
        field = well_history(well, factor=35.3147)[5].rate
        self.assertAlmostEqual(field / metric, 35.3147)


class UploadTests(unittest.TestCase):
    def test_monthly_csv_with_header(self):
        text = "date,rate\n2020-01-01,100\n2020-02-01,90\n2020-04-01,75\n"
        history = parse_upload(text)
        self.assertEqual([m.rate for m in history], [100.0, 90.0, 0.0, 75.0])  # March missing = 0
        self.assertAlmostEqual(history[0].volume, 3100.0)

    def test_daily_rows_are_averaged_per_month(self):
        text = "\n".join(f"2021-05-{d:02d},{100 + d}" for d in range(1, 32))
        history = parse_upload(text)
        self.assertEqual(len(history), 1)
        self.assertAlmostEqual(history[0].rate, 116.0)

    def test_semicolons_and_other_date_formats(self):
        self.assertEqual(len(parse_upload("2020/01;50\n2020/02;45\n")), 2)
        self.assertEqual(len(parse_upload("01/15/2020,50\n02/15/2020,45\n")), 2)

    def test_bad_files_are_refused_with_a_reason(self):
        for text, reason in (("", "no rows"), ("date,rate\n2020-01,abc\n", "line 2"),
                             ("2020-01,-5\n", "negative"), ("2020-01\n", "expected a date"),
                             ("x" * (MAX_UPLOAD_BYTES + 1), "KB")):
            with self.assertRaisesRegex(ValueError, reason):
                parse_upload(text)


class ApiTests(unittest.TestCase):
    def setUp(self):
        api.limiter.hits.clear()

    def test_fit_of_an_example_well(self):
        result = api.run_fit(api.FitRequest(well_id="32256-00"))
        self.assertEqual(result["units"], {"rate": "e3m3/d", "volume": "e3m3", "system": "metric"})
        self.assertAlmostEqual(result["fit"]["b"], 0.76, delta=0.05)
        self.assertGreater(result["fit"]["r2"], 0.95)
        self.assertEqual(set(result["comparison"]), {"exponential", "hyperbolic", "harmonic"})
        volumes = result["volumes"]
        self.assertAlmostEqual(volumes["eur"], volumes["history"] + volumes["remaining"])
        self.assertEqual(result["settings"]["economic_limit"], api.DEFAULT_LIMITS["gas"])
        json.dumps(result)  # serialisable: no NaN, dates or numpy types

    def test_field_units_convert_the_default_limit_and_volumes(self):
        metric = api.run_fit(api.FitRequest(well_id="32256-00"))
        field = api.run_fit(api.FitRequest(well_id="32256-00", units="field"))
        self.assertEqual(field["units"]["rate"], "Mcf/d")
        self.assertAlmostEqual(field["settings"]["economic_limit"], 3.0 * 35.3147)
        self.assertAlmostEqual(field["volumes"]["eur"] / metric["volumes"]["eur"], 35.3147, delta=0.01)
        self.assertAlmostEqual(field["fit"]["b"], metric["fit"]["b"], places=3)

    def test_high_b_is_allowed_on_request_and_flagged(self):
        held = api.run_fit(api.FitRequest(well_id="31048-00"))
        free = api.run_fit(api.FitRequest(well_id="31048-00", allow_high_b=True))
        self.assertAlmostEqual(held["fit"]["b"], 1.0, places=2)
        self.assertGreater(free["fit"]["b"], 1.0)
        self.assertTrue(any("above 1" in w for w in free["warnings"]))
        self.assertIsNotNone(free["terminal_switch_month"])

    def test_the_messy_well_gets_warnings(self):
        result = api.run_fit(api.FitRequest(well_id="29395-00"))
        self.assertTrue(any("above the curve" in w for w in result["warnings"]))

    def test_producing_day_basis_warns_about_volumes(self):
        result = api.run_fit(api.FitRequest(well_id="33550-00", basis="producing"))
        self.assertTrue(any("producing day" in w for w in result["warnings"]))

    def test_upload_fit(self):
        rows = "\n".join(f"{2019 + i // 12}-{i % 12 + 1:02d}-01,{500 * (1 + 0.8 * i / 12) ** -2:.3f}"
                         for i in range(48))
        result = api.run_fit(api.FitRequest(csv=rows, product="oil"))
        self.assertEqual(result["well"]["name"], "Your upload")
        self.assertEqual(result["units"]["rate"], "m3/d")
        self.assertAlmostEqual(result["fit"]["b"], 0.5, delta=0.03)

    def test_errors_are_plain_messages(self):
        cases = (
            (api.FitRequest(), 400, "Choose a well"),
            (api.FitRequest(well_id="nope"), 404, "Unknown well"),
            (api.FitRequest(csv="date,rate\n"), 400, "Could not read the file"),
            (api.FitRequest(well_id="32256-00", fit_start="2026-09"), 400, "at least 6"),
            (api.FitRequest(well_id="32256-00", fit_start="2020-13"), 400, "not a valid month"),
        )
        for payload, status, message in cases:
            with self.assertRaises(HTTPException) as caught:
                api.run_fit(payload)
            self.assertEqual(caught.exception.status_code, status)
            self.assertIn(message, caught.exception.detail)

    def test_rate_limit_per_visitor(self):
        visitor = request(headers=[(b"cf-connecting-ip", b"198.51.100.7")])
        for _ in range(api.FITS_PER_MINUTE):
            api.check_rate(visitor)
        with self.assertRaises(HTTPException) as caught:
            api.check_rate(visitor)
        self.assertEqual(caught.exception.status_code, 429)
        api.check_rate(request(headers=[(b"cf-connecting-ip", b"198.51.100.8")]))  # someone else

    def test_wells_listing(self):
        listing = api.wells()
        self.assertIn("32256-00", [w["id"] for w in listing["wells"]])
        self.assertEqual(listing["defaults"]["economic_limit"], api.DEFAULT_LIMITS)


class PageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        response = page.forecast_page(request())
        cls.status = response.status_code
        cls.html = response.body.decode()
        cls.text = visible_text(cls.html)

    def test_readable_without_javascript(self):
        self.assertEqual(self.status, 200)
        self.assertIn("Decline curves for BC Montney wells", self.text)
        self.assertIn("How it works", self.text)
        self.assertIn("EUR", self.text)
        self.assertIn("MURPHY HZ SWANLAKE", self.text)
        self.assertIn('<svg class="fc-chart is-wide"', self.html)  # the chart is in the HTML
        self.assertIn('<svg class="fc-chart is-compact"', self.html)  # and its phone size
        self.assertNotIn("/_nicegui/", self.html)

    def test_source_credit_and_licence_link(self):
        self.assertIn("Contains information licenced under the BC Energy Regulator Open Data Licence", self.text)
        self.assertIn("BCER-Open-Data-Licence.pdf", self.html)

    def test_form_submits_without_javascript(self):
        self.assertIn('method="get" action="/forecast#results"', self.html)
        self.assertRegex(self.html, r'<script src="/static/forecast\.js\?v=[0-9a-f]{12}" defer>')

    def test_query_settings_are_applied(self):
        html = page.forecast_page(request(query=b"well_id=31048-00&allow_high_b=on&units=field&years_ahead=all")).body.decode()
        self.assertIn("TOURMALINE HZ SUNDOWN", html)
        self.assertIn("Mcf/d", html)
        self.assertIn("above 1", html)
        self.assertIn('name="years_ahead" value="all" form="fc-form" checked', html)

    def test_bad_query_falls_back_to_defaults_with_a_message(self):
        response = page.forecast_page(request(query=b"model=cubic"))
        self.assertEqual(response.status_code, 200)
        self.assertIn("defaults are shown", response.body.decode())

    def test_settings_the_fit_rejects_show_as_a_message(self):
        html = page.forecast_page(request(query=b"well_id=nope")).body.decode()
        self.assertIn('class="fc-error"', html)
        self.assertIn("Unknown well", html)

    def test_results_fragment_escapes_well_text(self):
        result = api.run_fit(api.FitRequest(well_id="32256-00"))
        result["well"] = {**result["well"], "name": "<script>x</script>", "note": "<b>n</b>"}
        html = page.results_html(result, 10)
        self.assertNotIn("<script>x</script>", html)
        self.assertIn("&lt;script&gt;", html)

    def test_results_endpoint_returns_a_panel(self):
        api.limiter.hits.clear()
        response = page.forecast_results(page.ResultsRequest(well_id="33595-00"), request())
        self.assertEqual(response.status_code, 200)
        self.assertIn("ARCRES HZ PARKLAND", response.body.decode())
        bad = page.forecast_results(page.ResultsRequest(well_id="nope"), request())
        self.assertEqual(bad.status_code, 404)

    def test_listed_for_readers_and_search(self):
        from app.admin.service import TRACKED_PAGE_PATHS
        from app.blog.api import STATIC_SITEMAP_PATHS
        self.assertIn("/forecast", STATIC_SITEMAP_PATHS)
        self.assertIn("/forecast", TRACKED_PAGE_PATHS)
        self.assertIn("/forecast", llms_txt.llms_text())


if __name__ == "__main__":
    unittest.main()
