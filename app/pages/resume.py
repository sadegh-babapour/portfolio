"""/resume: the timeline (database, edited at /admin/resume) above the PDF viewer, served as
static HTML (app/pages/static_site.py).
"""
from __future__ import annotations

import logging
from html import escape

from fastapi import Request
from nicegui import app as fastapi_app

from app.components.pdf_viewer import pdf_viewer_html
from app.pages.static_site import render_page
from app.resume.document import resume_pdf_path, resume_pdf_version
from app.resume.service import list_entries

log = logging.getLogger(__name__)

DESCRIPTION = "Résumé: where I've worked and studied, with a downloadable PDF."
KIND_LABELS = {"work": "Work", "education": "Education", "project": "Project", "milestone": "Milestone"}


def _entry(entry) -> str:
    highlights = (
        "<ul>" + "".join(f"<li>{escape(item)}</li>" for item in entry.highlights) + "</ul>"
        if entry.highlights else ""
    )
    skills = (
        '<div class="sp-tags">' + "".join(f'<span class="sp-tag">{escape(s)}</span>' for s in entry.skills) + "</div>"
        if entry.skills else ""
    )
    summary = f"<p>{escape(entry.summary)}</p>" if entry.summary else ""
    kind = KIND_LABELS.get(entry.kind, "")
    return (
        '<li class="sp-entry">'
        f'<p class="sp-entry-when">{escape(entry.period)}{f" · {escape(kind)}" if kind else ""}</p>'
        f"<h3>{escape(entry.title)}</h3>"
        f'<p class="sp-entry-org">{escape(entry.organization)}</p>'
        f"{summary}{highlights}{skills}</li>"
    )


@fastapi_app.get("/resume", include_in_schema=False)
def resume(request: Request):
    try:
        entries = list_entries(visible_only=True)
    except Exception:
        log.exception("Unable to load the résumé timeline")
        entries = []
    parts = ['<div class="sp-wrap sp-page"><h1>Résumé</h1>']
    if entries:
        parts.append('<section class="sp-timeline"><h2>Career</h2>'
                     '<p class="sp-muted">Where I’ve worked and studied.</p><ol>')
        parts.extend(_entry(entry) for entry in entries)
        parts.append("</ol></section>")
    if resume_pdf_path().is_file():
        if entries:
            parts.append('<h2 class="sp-pdf-heading">Full résumé</h2>')
        parts.append(pdf_viewer_html(f"/resume/document.pdf?v={resume_pdf_version()}"))
    else:
        # Without the file the viewer would show an empty frame with buttons that 404.
        parts.append('<p class="sp-muted">The PDF version is being updated. Please check back soon.</p>')
    parts.append("</div>")
    return render_page(request, title="Résumé", description=DESCRIPTION, body="".join(parts))
