"""Static content pages: the content is in the HTML itself, readable without JavaScript."""
import json
import re
import unittest

from starlette.requests import Request

from app.pages import home, static_site


def request(path="/"):
    return Request({"type": "http", "method": "GET", "path": path, "headers": [],
                    "query_string": b"", "scheme": "http", "server": ("testserver", 80)})


def visible_text(html: str) -> str:
    """What a reader that doesn't run JavaScript sees."""
    html = re.sub(r"<(script|style)\b.*?</\1>", " ", html, flags=re.S)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


class HomePageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        response = home.home(request())
        cls.status = response.status_code
        cls.html = response.body.decode()
        cls.text = visible_text(cls.html)

    def test_the_content_is_readable_without_javascript(self):
        self.assertEqual(self.status, 200)
        self.assertIn("Data pipelines, dashboards and automation that keep running", self.text)
        self.assertIn("What I can do for you", self.text)
        for title, _, _ in home.SERVICES:
            self.assertIn(title, self.text)
        self.assertNotIn("Connection lost", self.html)
        self.assertNotIn("/_nicegui/", self.html)  # no NiceGUI runtime, no websocket

    def test_google_review_items_stay_on_the_home_page(self):
        # App name, purpose, how account data is used, and the privacy link.
        self.assertIn("Bizqlab", self.text)
        self.assertIn("Google sign-in uses your name and verified email", self.text)
        self.assertIn('href="/privacy"', self.html)

    def test_meta_and_link_preview_tags(self):
        self.assertIn(f'<meta name="description" content="{home.DESCRIPTION}">', self.html)
        self.assertIn('<link rel="canonical" href="https://www.bizqlab.com/">', self.html)
        self.assertIn('property="og:title" content="Bizqlab"', self.html)
        structured = re.search(r'<script type="application/ld\+json">(.*?)</script>', self.html, re.S)
        self.assertEqual(json.loads(structured.group(1))["@type"], "ProfessionalService")

    def test_the_shared_header_footer_and_theme_are_included(self):
        self.assertIn('class="portfolio-nav"', self.html)
        self.assertIn('href="/markets"', self.html)
        self.assertIn('class="sp-footer"', self.html)
        self.assertIn("/static/pages.css?v=", self.html)
        self.assertIn("document.documentElement.dataset.theme", self.html)

    def test_the_drawing_is_decorative_and_motion_can_be_switched_off(self):
        self.assertIn('class="sp-pipeline" viewBox="0 0 320 200" aria-hidden="true"', self.html)
        css = static_site.PAGES_STYLESHEET.read_text(encoding="utf-8")
        self.assertIn("prefers-reduced-motion: reduce", css)


class RenderPageTests(unittest.TestCase):
    def test_titles_and_descriptions_are_escaped(self):
        html = static_site.render_page(request("/x"), title='A "quoted" <title>', description="a & b",
                                       body="").body.decode()
        self.assertIn("<title>A &quot;quoted&quot; &lt;title&gt; · Bizqlab</title>", html)
        self.assertIn('content="a &amp; b"', html)
        self.assertIn('<link rel="canonical" href="https://www.bizqlab.com/x">', html)


if __name__ == "__main__":
    unittest.main()
