"""ESP sizing maths (app/engineering/esp.py) and the /engineering pages (app/pages/engineering.py)."""

import json
import math
import re
import unittest
from html import escape, unescape

from starlette.requests import Request

from app.engineering import esp
from app.engineering.esp import Well, size
from app.forecast import api
from app.pages import engineering as page


def request(path="/engineering/esp", query=b""):
    return Request({"type": "http", "method": "GET", "path": path, "query_string": query, "headers": [],
                    "client": ("203.0.113.9", 1), "server": ("test", 80), "scheme": "http", "root_path": ""})


class FluidAndHeadTests(unittest.TestCase):
    def test_oil_gravity_from_api(self):
        self.assertAlmostEqual(esp.oil_sg(10), 1.0, places=3)  # 10 °API is water's density
        self.assertAlmostEqual(esp.oil_sg(35), 0.850, places=3)

    def test_mixture_gradient(self):
        s = size(Well(water_cut=100))
        self.assertAlmostEqual(s.sg, esp.BRINE_SG)
        self.assertAlmostEqual(s.gradient, 0.433 * esp.BRINE_SG)

    def test_tdh_is_its_parts(self):
        s = size(Well())
        self.assertAlmostEqual(s.tdh, s.net_lift + s.friction + s.wellhead_head)
        self.assertEqual(s.net_lift, Well().fluid_level)
        self.assertAlmostEqual(s.wellhead_head, 150 / s.gradient)

    def test_hazen_williams_friction(self):
        # 1,000 bbl/d = 29.17 gpm in 2.441 in ID: about 10 ft per 1,000 ft by the usual chart.
        per_1000 = esp.friction_ft(1000, 2.441, 1000)
        self.assertAlmostEqual(per_1000, 10.0, delta=1.5)
        self.assertGreater(esp.friction_ft(1000, 1.995, 1000), per_1000)  # smaller tubing, more friction
        self.assertAlmostEqual(esp.friction_ft(2000, 2.441, 1000) / per_1000, 2 ** 1.85, places=6)


class PumpTests(unittest.TestCase):
    def test_stages_cover_the_head(self):
        s = size(Well())
        self.assertEqual(s.stages, math.ceil(s.tdh / s.head_per_stage))
        self.assertGreaterEqual(s.stages * s.head_per_stage, s.tdh)

    def test_pump_series_by_rate(self):
        self.assertIn("small", esp.choose_pump(600).name)
        self.assertIn("medium", esp.choose_pump(1500).name)
        self.assertIn("large", esp.choose_pump(3500).name)

    def test_horsepower_and_motor(self):
        s = size(Well())
        self.assertAlmostEqual(s.hydraulic_hp, 1200 * s.tdh * s.sg * 7.36e-6)
        self.assertAlmostEqual(s.brake_hp, s.hydraulic_hp / s.efficiency)
        self.assertIn(s.motor_hp, esp.MOTOR_SIZES_HP)
        self.assertGreaterEqual(s.motor_hp, s.brake_hp * esp.MOTOR_MARGIN)
        smaller = [m for m in esp.MOTOR_SIZES_HP if m < s.motor_hp]
        self.assertTrue(all(m < s.brake_hp * esp.MOTOR_MARGIN for m in smaller))  # the next size up, not more

    def test_the_curve_and_efficiency_peak_at_the_best_point(self):
        pump = esp.PUMPS[1]
        self.assertEqual(pump.head(0), pump.shutoff_head)
        self.assertEqual(pump.head(pump.max_rate), 0)
        self.assertAlmostEqual(pump.efficiency(pump.bep), pump.best_efficiency)
        self.assertLess(pump.efficiency(pump.bep * 0.6), pump.best_efficiency)


class RotationTests(unittest.TestCase):
    def test_the_right_way_reads_higher(self):
        s = size(Well())
        self.assertGreater(s.forward.shut_in_psi, s.reverse.shut_in_psi)
        self.assertGreater(s.forward.flow, s.reverse.flow)
        self.assertLess(abs(s.forward.amps - s.reverse.amps) / s.forward.amps, 0.15)  # amps settle nothing

    def test_shut_in_pressure_from_the_static_level(self):
        w = Well()
        s = size(w)
        expected = (s.stages * s.pump.shutoff_head - w.static_level) * s.gradient
        self.assertAlmostEqual(s.forward.shut_in_psi, expected)

    def test_a_reversed_pump_may_not_reach_surface(self):
        s = size(Well(static_level=4500))
        self.assertEqual(s.reverse.shut_in_psi, 0)
        self.assertEqual(s.reverse.flow, 0)
        self.assertGreater(s.forward.shut_in_psi, 0)


class WarningTests(unittest.TestCase):
    def test_impossible_wells_are_refused(self):
        with self.assertRaisesRegex(ValueError, "above the pump"):
            size(Well(fluid_level=7000))
        with self.assertRaisesRegex(ValueError, "static level"):
            size(Well(static_level=5000))
        self.assertEqual(esp.problem(Well(fluid_level=7000)), "dry")
        self.assertEqual(esp.problem(Well(rate=6000)), "rate")
        self.assertIsNone(esp.problem(Well()))

    def test_warnings(self):
        cases = ((Well(pump_depth=7500, perf_depth=7000), "below the perforations"),
                 (Well(fluid_level=6400), "intake pressure"),
                 (Well(rate=4800), "outside every generic pump"))
        for well, text in cases:
            with self.subTest(text=text):
                self.assertTrue(any(text in w for w in size(well).warnings), size(well).warnings)
        self.assertEqual(size(Well()).warnings, [])


class SpeedTests(unittest.TestCase):
    """The drive frequency: pump laws on the stage curve, a straight-line inflow, the operating point."""

    def setUp(self):
        self.s = size(Well())
        self.table = {p.hz: p for p in esp.speed_table(self.s)}

    def test_design_speed_gives_about_the_design_rate(self):
        p = self.table[esp.DESIGN_HZ]
        self.assertAlmostEqual(p.rate, Well().rate, delta=0.03 * Well().rate)  # stages are rounded up
        self.assertAlmostEqual(p.level, esp.level_at(Well(), p.rate))

    def test_inflow_line_passes_through_both_levels(self):
        w = Well()
        self.assertEqual(esp.level_at(w, 0), w.static_level)
        self.assertEqual(esp.level_at(w, w.rate), w.fluid_level)

    def test_faster_means_more_rate_lower_level_more_load(self):
        points = [self.table[hz] for hz in esp.HZ_STEPS]
        for slow, fast in zip(points, points[1:]):
            self.assertGreater(fast.rate, slow.rate)
            self.assertGreater(fast.level, slow.level)
            self.assertLess(fast.intake_psi, slow.intake_psi)
            self.assertGreater(fast.motor_load, slow.motor_load)

    def test_operating_point_balances_pump_and_system(self):
        w, s = self.s.well, self.s
        for hz in (45, 60, 70):
            p = self.table[hz]
            ratio = hz / esp.DESIGN_HZ
            pump = s.stages * ratio ** 2 * s.pump.head(p.rate / ratio)
            self.assertAlmostEqual(pump, p.tdh, delta=1.0)  # ft
            self.assertAlmostEqual(p.tdh, p.level + esp.friction_ft(p.rate, esp.TUBING[w.tubing][1], w.pump_depth)
                                   + w.wellhead_psi / s.gradient, places=6)

    def test_pump_laws(self):
        pump = self.s.pump
        # Head at the scaled rate scales with the square of speed.
        self.assertAlmostEqual((50 / 60) ** 2 * pump.head(1000), (50 / 60) ** 2 * pump.head(1000 * 60 / 60))
        slow = esp.operating_point(self.s, 30)  # too slow to reach surface
        self.assertEqual(slow.rate, 0)
        self.assertTrue(any("no flow" in x for x in slow.warnings))

    def test_pump_off_when_the_well_cant_keep_up(self):
        tight = size(Well(fluid_level=6200))  # little room above the intake
        p = esp.operating_point(tight, 70)
        self.assertTrue(any("pumps off" in x or "Intake pressure" in x for x in p.warnings), p.warnings)
        self.assertLessEqual(p.level, tight.well.pump_depth + 1e-6)


class PageTests(unittest.TestCase):
    def setUp(self):
        api.limiter.hits.clear()

    def test_esp_page_works_without_javascript(self):
        response = page.esp_page(request())
        html = response.body.decode()
        self.assertEqual(response.status_code, 200)
        self.assertIn('method="get" action="/engineering/esp#results"', html)
        self.assertIn("Total dynamic head", html)
        self.assertEqual(html.count("<tr><th>Turning the right way</th>"), 1)
        self.assertIn("<svg class=\"esp-well\"", html)
        self.assertIn("/static/esp.js", html)
        self.assertRegex(html, r'class="esp-controls"[^>]*hidden')  # the JS-only parts start hidden
        self.assertRegex(html, r'class="esp-slider"[^>]*hidden')
        self.assertIn('<details class="esp-more">', html)  # less important settings folded
        self.assertEqual(html.count('class="esp-step"'), 7)
        self.assertIn("About rotation", html)

    def test_query_settings_are_used(self):
        html = page.esp_page(request(query=b"rate=3000&tubing=3.5&water_cut=")).body.decode()
        self.assertIn("Generic large", html)
        self.assertIn('<option value="3.5" selected>', html)

    def test_bad_settings_show_a_message_not_an_error(self):
        for query, text in ((b"rate=abc", "out of range"), (b"pump_depth=99999", "out of range"),
                            (b"fluid_level=7000", "above the pump")):
            with self.subTest(query=query):
                response = page.esp_page(request(query=query))
                self.assertEqual(response.status_code, 200)
                self.assertIn(text, response.body.decode())

    def test_results_endpoint(self):
        response = page.esp_results(page.EspRequest(rate=900), request())
        html = response.body.decode()
        self.assertEqual(response.status_code, 200)
        data = json.loads(unescape(re.search(r'data-esp="([^"]+)"', html)[1]))
        self.assertEqual(set(data), {"forward", "reverse", "rate", "water_cut", "depths", "points"})
        self.assertEqual([p["hz"] for p in data["points"]], list(esp.HZ_STEPS))
        self.assertEqual(data["depths"], {"perf": 7000, "pump": 6500, "producing": 4500, "static": 1500})
        self.assertGreater(data["forward"]["shut_in"], data["reverse"]["shut_in"])
        bad = page.esp_results(page.EspRequest(fluid_level=7000), request())
        self.assertEqual(bad.status_code, 400)
        self.assertIn(escape(esp.PROBLEMS["dry"]), bad.body.decode())  # a fixed sentence, not exception text

    def test_rive_assets_are_versioned_and_present(self):
        html = page.esp_page(request()).body.decode()
        for name in ("rive.js", "rive.wasm", "esp.riv"):
            with self.subTest(name=name):
                self.assertTrue((page.RIVE_DIR / name).is_file())
                self.assertRegex(html, rf'data-rive-[a-z]+="/static/rive/{re.escape(name)}\?v=[0-9a-f]{{12}}"')
        self.assertIn("<svg class=\"esp-well\"", html)  # the drawing stays for no-JS and failures

    def test_hub_links_every_tool(self):
        html = page.engineering_hub(request("/engineering")).body.decode()
        for href in ("/forecast", "/forecast/field", "/forecast/water", "/engineering/esp"):
            self.assertIn(f'href="{href}"', html)


class NavigationTests(unittest.TestCase):
    def test_engineering_is_current_on_its_pages_and_the_forecast_pages(self):
        from app.components.navbar import header_html
        for path in ("/engineering", "/engineering/esp", "/forecast", "/forecast/water"):
            with self.subTest(path=path):
                html = header_html(request(path))
                self.assertIn('<a href="/engineering" aria-current="page">Engineering</a>', html)
        html = header_html(request("/forecastle"))
        self.assertNotIn('aria-current="page">Engineering', html)
        self.assertIn('href="/projects" aria-current="page"', header_html(request("/projects")))


if __name__ == "__main__":
    unittest.main()
