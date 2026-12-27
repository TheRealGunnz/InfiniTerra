from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, HTMLResponse

router = APIRouter()

_PAGE = Path(__file__).parent.parent / "webapp" / "configure.html"
_STATIC = _PAGE.parent / "static"
_ASSETS = {"sky.js": "text/javascript", "filters.js": "text/javascript", "logo.svg": "image/svg+xml",
           "logo-animated-256.png": "image/png", "icon-96.png": "image/png",
           "apple-touch-icon.png": "image/png"}


# Staging copy of the page (and its own assets) at /test/configure, for
# overhauling without touching production; promote by copying it back over.
_TEST_PAGE = _PAGE.parent / "test" / "configure.html"
_TEST_STATIC = _TEST_PAGE.parent / "static"


def _page() -> str:
    """Names its script by the file's age, so browsers fetch a changed one."""
    age = int((_STATIC / "filters.js").stat().st_mtime)
    return _PAGE.read_text().replace('"/assets/filters.js"', f'"/assets/filters.js?v={age}"')


def _test_page() -> str:
    age = int((_TEST_STATIC / "filters.js").stat().st_mtime)
    return _TEST_PAGE.read_text().replace('"/test/assets/filters.js"',
                                          f'"/test/assets/filters.js?v={age}"')


@router.get("/assets/{name}", include_in_schema=False)
async def asset(name: str):
    if name not in _ASSETS:
        raise HTTPException(404)
    return FileResponse(_STATIC / name, media_type=_ASSETS[name],
                        headers={"Cache-Control": "public, max-age=86400"})


@router.get("/test/assets/{name}", include_in_schema=False)
async def test_asset(name: str):
    if name not in _ASSETS:
        raise HTTPException(404)
    return FileResponse(_TEST_STATIC / name, media_type=_ASSETS[name],
                        headers={"Cache-Control": "no-cache"})


# registered before /{secret}/configure, which would otherwise take "test" as a secret
@router.get("/test/configure", response_class=HTMLResponse, include_in_schema=False)
async def test_configure():
    return HTMLResponse(_test_page(), headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex"})


@router.get("/test/{secret}/configure", response_class=HTMLResponse, include_in_schema=False)
async def test_configure_edit(secret: str):
    return HTMLResponse(_test_page(), headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex"})


@router.get("/configure", response_class=HTMLResponse)
async def configure():
    return _page()


@router.get("/{secret}/configure", response_class=HTMLResponse)
async def configure_edit(secret: str):
    return _page()
