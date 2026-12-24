"""Static content pages: the content is in the HTML itself, readable without JavaScript."""
import json
import os
import re
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from starlette.requests import Request

from app.auth.service import SessionUser
from app.pages import home, legal, llms_txt, projects, resume, static_site
from app.resume.models import ResumeEntry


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

    def test_the_video_files_exist_and_load_only_through_the_script(self):
        for theme in ("dark", "light"):
            for kind, suffix in (("video", "mp4"), ("still", "jpg")):
                url = re.search(rf'data-{theme}-{kind}="/static/([^"?]+)\?v=[0-9a-f]{{12}}"', self.html)
                self.assertIsNotNone(url, f"{theme} {kind}")
                self.assertEqual(url.group(1), f"hero/home-hero-{theme}.{suffix}")
                self.assertTrue((static_site.STATIC_DIR / url.group(1)).is_file())
        self.assertRegex(self.html, r'<script src="/static/home-hero\.js\?v=[0-9a-f]{12}" defer>')
        self.assertNotIn("<video", self.html)  # so no browser fetches both themes


class RenderPageTests(unittest.TestCase):
    def test_titles_and_descriptions_are_escaped(self):
        html = static_site.render_page(request("/x"), title='A "quoted" <title>', description="a & b",
                                       body="").body.decode()
        self.assertIn("<title>A &quot;quoted&quot; &lt;title&gt; · Bizqlab</title>", html)
        self.assertIn('content="a &amp; b"', html)
        self.assertIn('<link rel="canonical" href="https://www.bizqlab.com/x">', html)


class ProjectsPageTests(unittest.TestCase):
    def render(self, member=False, configured=True):
        user = SessionUser(user_id=uuid.uuid4(), display_name="A Visitor", email="a@example.com",
                           roles=frozenset({"registered"}), session_id=uuid.uuid4(),
                           csrf_digest="x") if member else None
        with patch.object(projects.AuthSettings, "configured", configured), \
                patch.object(projects, "current_session", return_value=user):
            response = projects.projects(request("/projects"))
        return response.status_code, response.body.decode()

    def test_every_case_study_is_readable_without_javascript(self):
        status, html = self.render()
        self.assertEqual(status, 200)
        text = visible_text(html)
        for heading in ("Calgary Transit Live", "Canada Rates Pipeline", "Automation behind this site",
                        "The problem", "The result", "How it works"):
            self.assertIn(heading, text)
        self.assertIn('id="project-automation"', html)
        self.assertNotIn("/_nicegui/", html)

    def test_build_notes_need_sign_in(self):
        _, html = self.render(member=False)
        self.assertIn("Sign in to read how it was built", html)
        self.assertNotIn("Sparse-feed enrichment", html)
        self.assertIn("/api/auth/google/login?return_to=%2Fprojects", html)

    def test_signed_in_members_see_the_build_notes_and_the_development_note(self):
        _, html = self.render(member=True)
        self.assertIn("Sparse-feed enrichment", html)
        self.assertIn("portfolio-development-note", html)
        self.assertIn("Signed in: build notes are open", html)


class LegalPageTests(unittest.TestCase):
    def test_privacy_keeps_its_sections_and_date(self):
        text = visible_text(legal.privacy(request("/privacy")).body.decode())
        self.assertIn("Last updated: September 2, 2026", text)
        for heading, paragraphs in legal.PRIVACY_SECTIONS:
            self.assertIn(heading, text)
        self.assertIn("they are not unique-visitor counts", text)

    def test_terms_describe_the_services_and_paid_work(self):
        text = visible_text(legal.terms(request("/terms")).body.decode())
        self.assertIn("About this site", text)
        self.assertIn("Any paid work is agreed separately, in writing.", text)
        self.assertNotIn("educational and professional portfolio", text)


class ResumePageTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.pdf = Path(self.directory.name) / "resume.pdf"
        patcher = patch.dict(os.environ, {"RESUME_PDF_PATH": str(self.pdf)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def render(self, entries):
        with patch.object(resume, "list_entries", return_value=entries):
            return resume.resume(request("/resume")).body.decode()

    def test_the_timeline_is_html_and_escaped(self):
        entry = ResumeEntry(id=uuid.uuid4(), position=0, period="2023 – 2026", title="Analyst <b>",
                            organization="Acme", kind="work", summary="", highlights=["Built a load"],
                            skills=["SQL"], visible=True)
        html = self.render([entry])
        self.assertIn("Analyst &lt;b&gt;", html)
        self.assertIn("Built a load", visible_text(html))

    def test_no_pdf_means_a_note_and_no_viewer(self):
        html = self.render([])
        self.assertIn("The PDF version is being updated", html)
        self.assertNotIn("<iframe", html)

    def test_a_pdf_gets_the_viewer(self):
        self.pdf.write_bytes(b"%PDF-1.7\n%%EOF\n")
        self.assertIn("<iframe", self.render([]))


class SiteAddressTests(unittest.TestCase):
    def test_the_configured_public_address_is_used_everywhere(self):
        with patch.dict(os.environ, {"AUTH_PUBLIC_BASE_URL": "https://bizqlab.com/"}):
            html = home.home(request()).body.decode()
            text = llms_txt.llms_text()
        self.assertIn('<link rel="canonical" href="https://bizqlab.com/">', html)
        self.assertIn('"url": "https://bizqlab.com/"', html)
        self.assertIn("(https://bizqlab.com/projects#project-automation)", text)

    def test_llms_txt_lists_the_services_projects_and_pages(self):
        text = llms_txt.llms_text()
        self.assertTrue(text.startswith("# Bizqlab\n"))
        for title, _, _ in home.SERVICES:
            self.assertIn(title, text)
        self.assertIn("Canada Rates Pipeline", text)
        self.assertIn("/markets", text)

    def test_the_sitemap_lists_markets(self):
        from app.blog import api
        self.assertIn("/markets", api.STATIC_SITEMAP_PATHS)


if __name__ == "__main__":
    unittest.main()
