"""Emparejamiento con el móvil y la página que usa la aplicación Android."""

from __future__ import annotations

from pathlib import Path

import segno
from fastapi import APIRouter, Request
from fastapi.responses import FileResponse

from app.config import Settings
from app.core.mobile import lan_addresses

router = APIRouter(prefix="/mobile", tags=["mobile"])
page_router = APIRouter()

_PAGE = Path(__file__).resolve().parents[2] / "assets" / "mobile.html"


@router.get("/pairing")
def pairing(request: Request) -> dict:
    """Dirección, código y QR. El filtro de red impide leerlo desde fuera del PC."""
    settings: Settings = request.app.state.settings
    if not settings.lan_token:
        return {"enabled": False, "code": None, "addresses": [], "qr": None}
    addresses = [f"{address}:{settings.port}" for address in lan_addresses()]
    qr = None
    if addresses:
        # El código va tras «#»: no viaja en la petición ni queda en registros.
        link = f"http://{addresses[0]}/m#{settings.lan_token}"
        qr = segno.make(link, error="m").svg_data_uri(scale=5, border=3, dark="#000", light="#fff")
    return {"enabled": True, "code": settings.lan_token, "addresses": addresses, "qr": qr}


@page_router.get("/m", include_in_schema=False)
def mobile_page() -> FileResponse:
    return FileResponse(
        _PAGE,
        media_type="text/html",
        headers={
            "Cache-Control": "no-cache",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": (
                "default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
                "frame-ancestors 'none'"
            ),
        },
    )
