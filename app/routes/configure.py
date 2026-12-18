from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

router = APIRouter()

_PAGE = Path(__file__).parent.parent / "webapp" / "configure.html"

@router.get("/configure", response_class=HTMLResponse)
async def configure():
    return _PAGE.read_text()

@router.get("/{secret}/configure", response_class=HTMLResponse)
async def configure_edit(secret: str):
    return _PAGE.read_text()
