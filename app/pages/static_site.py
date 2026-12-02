"""Static content pages: plain HTML from FastAPI, readable without JavaScript or a websocket.

NiceGUI builds its pages in the browser over a websocket, so a reader that doesn't run
JavaScript (LLM fetchers, link previews, many crawlers) sees only "Connection lost". Pages
whose content is the same for every visitor are served here instead, with the same
header (app/components/navbar.py), theme and footer. Interactive pages (dashboard,
markets, account, contact, admin) stay on NiceGUI.

Every value interpolated into a page goes through escape(); page bodies are authored
HTML in this repository, never visitor input.
"""
from __future__ import annotations

import hashlib
from html import escape
from pathlib import Path

from fastapi import Request
from fastapi.responses import HTMLResponse

from app.components.navbar import head_html, header_html, nav_script

SITE_URL = "https://www.bizqlab.com"  # the canonical host (both serve the site)
SITE_NAME = "Bizqlab"
STATIC_DIR = Path(__file__).resolve().parents[2] / "static"
PAGES_STYLESHEET = STATIC_DIR / "pages.css"


def _versioned(path: Path) -> str:
    return f"/static/{path.name}?v=" + hashlib.sha256(path.read_bytes()).hexdigest()[:12]


def footer_html() -> str:
    return (
        '<footer class="sp-footer"><div class="sp-wrap sp-footer-row">'
        "<span>© 2026 Bizqlab</span>"
        '<nav aria-label="Legal"><a href="/privacy">Privacy</a><a href="/terms">Terms</a></nav>'
        "</div></footer>"
    )


def render_page(request: Request, *, title: str, description: str, body: str,
                status_code: int = 200) -> HTMLResponse:
    """A complete page: meta and link-preview tags, the shared header, the body, the footer."""
    path = request.url.path or "/"
    full_title = title if title == SITE_NAME else f"{title} · {SITE_NAME}"
    meta = (
        f"<title>{escape(full_title)}</title>"
        f'<meta name="description" content="{escape(description, quote=True)}">'
        f'<link rel="canonical" href="{escape(SITE_URL + path, quote=True)}">'
        '<meta property="og:type" content="website">'
        f'<meta property="og:site_name" content="{SITE_NAME}">'
        f'<meta property="og:title" content="{escape(full_title, quote=True)}">'
        f'<meta property="og:description" content="{escape(description, quote=True)}">'
        f'<meta property="og:url" content="{escape(SITE_URL + path, quote=True)}">'
        f'<meta property="og:image" content="{SITE_URL}/static/bizqlab_logo.png">'
        '<meta name="twitter:card" content="summary">'
    )
    html = (
        "<!doctype html>"
        '<html lang="en"><head>'
        '<meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        + meta
        + head_html()
        + f'<link rel="stylesheet" href="{_versioned(PAGES_STYLESHEET)}">'
        + "</head><body class=\"sp-body\">"
        + '<div class="sp-header">' + header_html(request) + "</div>"
        + f'<main id="main">{body}</main>'
        + footer_html()
        + f"<script>{nav_script()}</script>"
        + "</body></html>"
    )
    return HTMLResponse(html, status_code=status_code)
