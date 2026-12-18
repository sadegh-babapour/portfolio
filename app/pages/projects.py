"""/projects: case studies from content/projects.json (app/content.py), served as static HTML
(app/pages/static_site.py). The build notes ("lab") are rendered only for signed-in visitors;
everyone else gets a sign-in prompt. "How it works" uses <details>, so no script is needed.
"""
from __future__ import annotations

import logging
from html import escape
from urllib.parse import urlencode

from fastapi import Request
from nicegui import app as fastapi_app

from app.auth.config import AuthSettings
from app.auth.service import SESSION_COOKIE, SessionUser, current_session
from app.content import ContentValidationError, ProjectCaseStudy, load_projects
from app.pages.static_site import render_page

log = logging.getLogger(__name__)

DESCRIPTION = (
    "Case studies of the data systems running on bizqlab.com: a live Calgary Transit map, "
    "production forecasting for public BC wells, a Bank of Canada rates pipeline, and the "
    "automation behind the site."
)


def _list(items) -> str:
    return "<ul>" + "".join(f"<li>{escape(item)}</li>" for item in items) + "</ul>"


def _sign_in_url(return_to: str) -> str:
    return "/api/auth/google/login?" + urlencode({"return_to": return_to})


def _lab(project: ProjectCaseStudy, member: bool, auth_configured: bool) -> str:
    lab = project.lab
    if lab is None:
        return ""
    if member:
        techniques = "".join(
            f'<div class="sp-technique"><h4>{escape(t.title)}</h4>'
            f"<p><b>Concept.</b> {escape(t.concept)}</p>"
            f"<p><b>Implementation.</b> {escape(t.implementation)}</p>"
            f'<p class="sp-muted"><b>Trade-off.</b> {escape(t.tradeoff)}</p></div>'
            for t in lab.techniques
        )
        return (
            f'<details class="sp-details" open><summary>{escape(lab.heading)}</summary>'
            f"<p>{escape(lab.intro)}</p>{techniques}"
            f'<p class="sp-note portfolio-development-note"><b>Development note.</b> {escape(lab.working_method)}</p></details>'
        )
    prompt = (
        f'<a href="{escape(_sign_in_url(f"/projects#project-{project.id}"), quote=True)}">Sign in with Google</a>'
        if auth_configured else "Google sign-in is being configured."
    )
    return (
        f'<div class="sp-locked"><b>{escape(lab.heading)}</b> · '
        f"Sign in to read how it was built: techniques and trade-offs. {prompt}</div>"
    )


def _card(project: ProjectCaseStudy, member: bool, auth_configured: bool) -> str:
    links = "".join(
        f'<a class="sp-card-link" href="{escape(link.url, quote=True)}">{escape(link.label)} →</a>'
        for link in project.links
    )
    limits = (f"<h4>Limits</h4>{_list(project.limitations)}" if project.limitations else "")
    stack = "".join(f'<span class="sp-tag">{escape(item)}</span>' for item in project.stack)
    return f"""
<article class="sp-card sp-project" id="project-{escape(project.id, quote=True)}">
  <div class="sp-project-head">
    <h2>{escape(project.title)}</h2>
    <span class="sp-status">{escape(project.status)}</span>
  </div>
  <p class="sp-summary">{escape(project.summary)}</p>
  <h4>The problem</h4><p>{escape(project.problem)}</p>
  <h4>The result</h4>{_list(project.outcomes)}
  <details class="sp-details"><summary>How it works</summary>
    <h4>Architecture</h4><p>{escape(project.architecture)}</p>
    <h4>Data sources</h4>{_list(project.data_sources)}
    <h4>What it does</h4>{_list(project.pipeline)}
    {limits}
    <div class="sp-tags">{stack}</div>
  </details>
  {_lab(project, member, auth_configured)}
  <div class="sp-project-links">{links}</div>
</article>"""


def _session_user(request: Request, settings: AuthSettings) -> SessionUser | None:
    if not settings.configured:
        return None
    try:
        return current_session(request.cookies.get(SESSION_COOKIE))
    except Exception:
        log.exception("Unable to read the current authentication session")
        return None


@fastapi_app.get("/projects", include_in_schema=False)
def projects(request: Request):
    try:
        collection = load_projects()
    except ContentValidationError as exc:
        log.error("Unable to load project content: %s", exc)
        body = '<div class="sp-wrap sp-page"><h1>Projects</h1><p>Projects are temporarily unavailable.</p></div>'
        return render_page(request, title="Projects", description=DESCRIPTION, body=body, status_code=503)

    settings = AuthSettings.from_env()
    session_user = _session_user(request, settings)
    member = session_user is not None and "registered" in session_user.roles

    auth_result = request.query_params.get("auth")
    notice = {"cancelled": "Sign-in was cancelled.",
              "failed": "Sign-in could not be completed. Please try again."}.get(auth_result or "", "")
    if member:
        access = "Signed in: build notes are open under each project."
    else:
        access = "Everything here is public. Sign in for build notes and saved transit stops."
        if settings.configured:
            access += f' <a href="{escape(_sign_in_url("/projects"), quote=True)}">Sign in with Google</a>'
    ordered = sorted(collection.projects, key=lambda item: not item.featured)  # stable: file order
    cards = "".join(_card(project, member, settings.configured) for project in ordered)
    body = f"""
<div class="sp-wrap sp-page">
  <h1>{escape(collection.heading)}</h1>
  <p class="sp-lede">{escape(collection.intro)}</p>
  {f'<p class="sp-notice">{escape(notice)}</p>' if notice else ''}
  <p class="sp-access">{access}</p>
  <div class="sp-projects">{cards}</div>
</div>"""
    return render_page(request, title="Projects", description=DESCRIPTION, body=body)
