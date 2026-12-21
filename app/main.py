# Entry point (and the NiceGUI reload worker): resolve the runtime before any app
# import or configuration read. A refusal exits before serving or connecting. No
# dotenv discovery: development settings come only from the strict root profile.
# Imported without this block (tests, a bare ASGI import), database access raises
# runtime_not_bootstrapped.
if __name__ in {"__main__", "__mp_main__"}:
    from app.runtime_state import bootstrap_entry_point

    bootstrap_entry_point("web")

from fastapi import HTTPException
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from nicegui import app as fastapi_app
from nicegui import ui
import logging
import os
from pathlib import Path

# One Python process serves the whole site (docs/lessons/08):
# - static content pages (home, projects, résumé, privacy, terms, forecast; app/pages/static_site.py);
# - NiceGUI pages (dashboard, markets, contact, account, blog, admin), built in the browser;
# - JSON routes (the *.api modules), plain FastAPI under /api/...;
# - static files, and the built React transit map under /calgary-transit-live/.
# Importing an api module is what registers its routes (the decorators run on import).
import app.contact.api  # noqa: F401,E402
import app.auth.api  # noqa: F401,E402
import app.admin.api  # noqa: F401,E402
import app.blog.api  # noqa: F401,E402
import app.forecast.api  # noqa: F401,E402
import app.security_headers  # noqa: F401,E402
from app.resume.document import DEFAULT_RESUME_PDF, resume_pdf_path  # noqa: E402,F401

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s — %(message)s",
)

# ── static mounts ─────────────────────────────────────────────────
REPO_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = REPO_ROOT / 'static'
TRANSIT_FRONTEND_DIR = REPO_ROOT / 'frontend' / 'dist'

fastapi_app.mount('/static', StaticFiles(directory=STATIC_DIR), name='static')
if TRANSIT_FRONTEND_DIR.is_dir():
    fastapi_app.mount(
        '/calgary-transit-live',
        StaticFiles(directory=TRANSIT_FRONTEND_DIR, html=True),
        name='calgary-transit-live',
    )
else:
    logging.getLogger(__name__).warning(
        'React transit build not found at %s; run npm run build in frontend/',
        TRANSIT_FRONTEND_DIR,
    )


@fastapi_app.get('/resume/document.pdf', include_in_schema=False)
async def resume_document(download: bool = False):
    pdf_path = resume_pdf_path()
    if not pdf_path.is_file():
        raise HTTPException(status_code=404, detail='Resume PDF is not available')

    disposition = 'attachment' if download else 'inline'
    return FileResponse(
        pdf_path,
        media_type='application/pdf',
        headers={
            'Content-Disposition': f'{disposition}; filename="resume.pdf"',
            'Cache-Control': 'public, max-age=3600',
        },
    )

# Financial Research was retired on 2026-10-21; old links and search results land on
# the projects page instead of a 404.
@fastapi_app.get('/research/financials', include_in_schema=False)
@fastapi_app.get('/research/financials/{rest:path}', include_in_schema=False)
async def retired_financial_research(rest: str = ''):
    return RedirectResponse('/projects', status_code=301)

# About was folded into the home page on 2026-10-23.
@fastapi_app.get('/about', include_in_schema=False)
async def retired_about():
    return RedirectResponse('/', status_code=301)

# ── pages ─────────────────────────────────────────────────────────
def _import_pages():
    import app.pages.contact  # noqa: F401
    import app.pages.dashboard  # noqa: F401
    import app.pages.markets  # noqa: F401
    import app.pages.home  # noqa: F401
    import app.pages.projects  # noqa: F401
    import app.pages.resume  # noqa: F401
    import app.pages.legal  # noqa: F401
    import app.pages.account  # noqa: F401
    import app.pages.admin  # noqa: F401
    import app.pages.blog  # noqa: F401
    import app.pages.admin_blog  # noqa: F401
    import app.pages.admin_resume  # noqa: F401
    import app.pages.not_found  # noqa: F401  (replaces NiceGUI's default 404 page)
    import app.pages.llms_txt  # noqa: F401  (/llms.txt for AI readers)
    import app.pages.forecast  # noqa: F401  (/forecast, decline curves)
    import app.pages.forecast_field  # noqa: F401  (/forecast/field, roll-up and type curve)
    import app.pages.forecast_water  # noqa: F401  (/forecast/water, water-oil ratio)
    import app.pages.engineering  # noqa: F401  (/engineering hub, /engineering/esp)


# ── run ───────────────────────────────────────────────────────────
if __name__ in {"__main__", "__mp_main__"}:
    _import_pages()
    ui.run(
        title='Bizqlab',
        favicon=str(STATIC_DIR / 'bizqlab_logo.png'),
        port=int(os.getenv("PORT", default=8086)),
        host='0.0.0.0',
        dark=False,
    )
