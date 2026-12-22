"""/llms.txt: a plain-text summary of the site for AI assistants and other automated readers
(the llms.txt convention: a title, a short summary, then links with one line each).
Keep it in step with the home page and content/projects.json.
"""
from __future__ import annotations

from fastapi.responses import PlainTextResponse
from nicegui import app as fastapi_app

from app.content import load_projects
from app.pages.home import DESCRIPTION, SERVICES
from app.pages.static_site import site_url


def llms_text() -> str:
    base = site_url()
    lines = [
        "# Bizqlab",
        "",
        f"> {DESCRIPTION}",
        "",
        "Bizqlab is Sadegh's site in Calgary, Canada: a portfolio of data systems that run in "
        "production on this site, and an offer of consulting work. Contact goes through the form "
        f"at {base}/contact; replies within three business days.",
        "",
        "## Services",
        "",
    ]
    lines += [f"- {title}: {copy}" for title, copy, _ in SERVICES]
    lines += ["", "## Projects", ""]
    try:
        projects = load_projects().projects
    except Exception:
        projects = ()
    lines += [f"- [{p.title}]({base}/projects#project-{p.id}): {p.summary}" for p in projects]
    lines += [
        "",
        "## Pages",
        "",
        f"- [Home]({base}/): services and how I work",
        f"- [Projects]({base}/projects): case studies with problem, result and limits",
        f"- [Engineering]({base}/engineering): hub for the petroleum engineering tools below",
        f"- [ESP sizing]({base}/engineering/esp): electric submersible pump sizing in field units (total dynamic head, stages, motor hp) and a start-up rotation check (works without JavaScript)",
        f"- [Production forecast]({base}/forecast): Arps decline curves on public BC Montney wells; EUR, 12/24-month volumes, fit warnings (works without JavaScript)",
        f"- [Field forecast and type curve]({base}/forecast/field): 35 public Montney gas wells fitted, rolled up by vintage year, and a type curve with P10-P90 range (works without JavaScript)",
        f"- [Water-oil ratio forecast]({base}/forecast/water): 64 public Hay River heavy-oil wells; log WOR against cumulative oil extrapolated to a water-cut limit, oil forecast at constant fluid rate, compared with a decline curve (works without JavaScript)",
        f"- [Canada rates]({base}/markets): Bank of Canada rates, loaded every weekday (interactive charts)",
        f"- [Live transit dashboard]({base}/dashboard): Calgary Transit pipeline numbers (interactive)",
        f"- [Calgary Transit map]({base}/calgary-transit-live/): live bus map (interactive)",
        f"- [Résumé]({base}/resume): work history and PDF",
        f"- [Contact]({base}/contact): message form",
        f"- [Privacy]({base}/privacy) and [Terms]({base}/terms)",
        "",
    ]
    return "\n".join(lines)


@fastapi_app.get("/llms.txt", include_in_schema=False)
def llms_txt():
    return PlainTextResponse(llms_text())
