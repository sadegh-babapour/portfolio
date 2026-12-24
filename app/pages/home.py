"""The home page, served as static HTML (app/pages/static_site.py) so any reader can see it.

Google's OAuth review asks a homepage to show the app's name, its purpose, how account data
is used and a privacy link: keep the "Bizqlab" name, the services intro, the sign-in line and
the /privacy link when editing.
"""
from __future__ import annotations

import json
from functools import lru_cache

from fastapi import Request
from nicegui import app as fastapi_app

from app.pages.static_site import STATIC_DIR, render_page, site_url, versioned_static

DESCRIPTION = (
    "Bizqlab builds data pipelines, dashboards and workflow automation that keep running: "
    "loaded on schedule, tested, and shown clearly. Based in Calgary; available for data "
    "roles and freelance projects."
)

def structured_data() -> str:
    """schema.org data for search engines; built per request so it names the configured host."""
    base = site_url()
    data = {
        "@context": "https://schema.org",
        "@type": "ProfessionalService",
        "name": "Bizqlab",
        "url": f"{base}/",
        "logo": f"{base}/static/bizqlab_logo.png",
        "description": DESCRIPTION,
        "areaServed": "CA",
        "address": {"@type": "PostalAddress", "addressLocality": "Calgary", "addressRegion": "AB",
                    "addressCountry": "CA"},
        "knowsAbout": ["Data engineering", "Data pipelines", "dbt", "PostgreSQL", "Dagster",
                       "Dashboards", "Workflow automation"],
    }
    return json.dumps(data).replace("</", "<\\/")  # never closes the <script> it sits in

# Sources flow into a database, which feeds a chart. Decorative (aria-hidden); colours come
# from the theme tokens; motion stops for visitors who ask for reduced motion (pages.css).
# Negative begin times start each dot mid-path, so none waits at the drawing's corner.
PIPELINE_SVG = """
<svg class="sp-pipeline" viewBox="0 0 320 200" aria-hidden="true" focusable="false"
     xmlns="http://www.w3.org/2000/svg">
  <g class="sp-sources">
    <rect x="12" y="30" width="44" height="28" rx="7"/>
    <rect x="12" y="86" width="44" height="28" rx="7"/>
    <rect x="12" y="142" width="44" height="28" rx="7"/>
  </g>
  <g class="sp-links">
    <path id="sp-l1" d="M56 44 C96 44 96 100 128 100"/>
    <path id="sp-l2" d="M56 100 H128"/>
    <path id="sp-l3" d="M56 156 C96 156 96 100 128 100"/>
    <path id="sp-l4" d="M176 100 H206"/>
  </g>
  <g class="sp-db">
    <path d="M128 72 v56 a24 8 0 0 0 48 0 v-56"/>
    <ellipse cx="152" cy="72" rx="24" ry="8"/>
    <path d="M128 92 a24 8 0 0 0 48 0 M128 110 a24 8 0 0 0 48 0"/>
  </g>
  <g class="sp-chart">
    <path class="sp-axis" d="M206 168 H308 M206 40 V168"/>
    <rect class="sp-bar b1" x="216" y="120" width="16" height="48" rx="3"/>
    <rect class="sp-bar b2" x="240" y="96" width="16" height="72" rx="3"/>
    <rect class="sp-bar b3" x="264" y="108" width="16" height="60" rx="3"/>
    <rect class="sp-bar b4 is-accent" x="288" y="64" width="16" height="104" rx="3"/>
  </g>
  <g class="sp-flow">
    <circle r="3.5"><animateMotion dur="2.4s" repeatCount="indefinite"><mpath href="#sp-l1"/></animateMotion></circle>
    <circle r="3.5"><animateMotion dur="2.4s" begin="-0.8s" repeatCount="indefinite"><mpath href="#sp-l2"/></animateMotion></circle>
    <circle r="3.5"><animateMotion dur="2.4s" begin="-1.6s" repeatCount="indefinite"><mpath href="#sp-l3"/></animateMotion></circle>
    <circle r="3.5" class="is-accent"><animateMotion dur="1.2s" begin="-0.4s" repeatCount="indefinite"><mpath href="#sp-l4"/></animateMotion></circle>
  </g>
</svg>
"""


@lru_cache(maxsize=1)
def _hero_media() -> str:
    """The picture: the drawing above, plus the files static/home-hero.js lays over it.

    Without JavaScript, or if a file fails to load, the drawing stays.
    """
    files = " ".join(
        f'data-{theme}-{kind}="{versioned_static(STATIC_DIR / "hero" / f"home-hero-{theme}.{suffix}")}"'
        for theme in ("dark", "light") for kind, suffix in (("video", "mp4"), ("still", "jpg"))
    )
    script = versioned_static(STATIC_DIR / "home-hero.js")
    return (f'<div class="sp-hero-media" aria-hidden="true" {files}>{PIPELINE_SVG}</div>'
            f'<script src="{script}" defer></script>')


SERVICES = (
    (
        "Data pipelines and automation",
        "Scheduled loads from APIs, files and databases into PostgreSQL, modelled and tested "
        "with dbt, run by an orchestrator that tells you when something breaks.",
        ("Canada rates: Bank of Canada data, loaded every weekday", "/markets"),
    ),
    (
        "Dashboards and analysis",
        "Dashboards and one-off analyses that say where each number came from and how fresh "
        "it is, so people can trust them without asking.",
        ("Live transit dashboard: recalculated every 30 seconds", "/dashboard"),
    ),
    (
        "Workflow automation for small teams",
        "Replace copy-paste and spreadsheet routines with small, reliable tools: imports, "
        "scheduled reports and alerts that run without anyone watching.",
        ("See what's automated behind this site", "/projects#project-automation"),
    ),
)

PRINCIPLES = (
    "Start from the question, and from how reliable the source is.",
    "Small, tested steps; every change is reviewed before it ships.",
    "Show freshness and limits instead of hiding them.",
    "You keep everything: the code, the data and the documentation.",
)


def _body() -> str:
    services = "".join(
        f'<article class="sp-card"><h3>{title}</h3><p>{copy}</p>'
        f'<a class="sp-card-link" href="{href}">{label} →</a></article>'
        for title, copy, (label, href) in SERVICES
    )
    principles = "".join(f"<li>{item}</li>" for item in PRINCIPLES)
    return f"""
<section class="sp-hero">
  <div class="sp-wrap sp-hero-grid">
    <div class="sp-hero-copy">
      <p class="sp-eyebrow">Bizqlab · Calgary</p>
      <h1>Data pipelines, dashboards and automation that keep running</h1>
      <p class="sp-lede">I'm Sadegh. I build the plumbing behind good decisions: data loaded on
        schedule, tested, and shown clearly. Available for data roles and for freelance projects.</p>
      <div class="sp-actions">
        <a class="sp-button is-primary" href="/contact">Start a conversation</a>
        <a class="sp-button" href="/projects">See the work</a>
      </div>
    </div>
    <div class="sp-hero-art">{_hero_media()}</div>
  </div>
</section>

<section class="sp-section">
  <div class="sp-wrap">
    <h2>What I can do for you</h2>
    <p class="sp-section-lede">Each service is backed by something running on this site right now.</p>
    <div class="sp-cards">{services}</div>
  </div>
</section>

<section class="sp-section">
  <div class="sp-wrap sp-split">
    <div class="sp-live">
      <p class="sp-eyebrow">Live now</p>
      <h2>Calgary Transit, every 30 seconds</h2>
      <p>The city's realtime bus feed, through a Python poller, PostgreSQL and an Express API,
        onto a map you can use. The same tables drive a live dashboard.</p>
      <a class="sp-card-link" href="/calgary-transit-live/">Open the map →</a>
    </div>
    <div class="sp-principles">
      <h2>How I work</h2>
      <ul>{principles}</ul>
    </div>
  </div>
</section>

<section class="sp-section sp-cta">
  <div class="sp-wrap">
    <h2>Have a data problem or a role in mind?</h2>
    <p>Tell me what you're working with. I reply within three business days.</p>
    <a class="sp-button is-primary" href="/contact">Get in touch</a>
  </div>
</section>

<section class="sp-wrap sp-account-note">
  <p>No account is needed to browse. Google sign-in uses your name and verified email only to
    unlock project build notes. <a href="/privacy">How account data is used</a></p>
</section>
<script type="application/ld+json">{structured_data()}</script>
"""


@fastapi_app.get("/", include_in_schema=False)
def home(request: Request):
    return render_page(request, title="Bizqlab", description=DESCRIPTION, body=_body())
