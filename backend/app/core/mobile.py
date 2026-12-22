"""Acceso desde el móvil por la red local (opcional, desactivado por defecto).

Solo existe si se arranca con ``ANIVERSE_LAN_TOKEN``. Entonces cualquier
petición que no venga de este equipo necesita el código y únicamente puede ver
la biblioteca, lanzar y exportar Shorts y descargarlos: ni importar rutas, ni
editar, ni borrar, ni cambiar ajustes.
"""

from __future__ import annotations

import hmac
import ipaddress
import json
import re
import socket
from urllib.parse import parse_qs

import psutil

_ID = r"[A-Za-z0-9-]{1,64}"
_PUBLIC = re.compile(r"/m/?|/api/health")
_READ = re.compile(
    rf"/api/episodes(?:/{_ID}(?:/thumbnail)?)?|/api/shorts(?:/{_ID}(?:/(?:video|thumbnail))?)?"
    rf"|/api/tasks(?:/{_ID})?"
)
_WRITE = re.compile(
    rf"/api/episodes/{_ID}/auto-shorts|/api/shorts/{_ID}/export|/api/tasks/{_ID}/cancel"
)


def normalize_code(code: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", code.upper())


def is_local(host: str | None) -> bool:
    try:
        return ipaddress.ip_address(host or "").is_loopback
    except ValueError:
        return False


class LanAccessMiddleware:
    """Filtro ASGI: lo local pasa; lo remoto, solo con código y en la lista."""

    def __init__(self, app, token: str) -> None:  # noqa: ANN001
        self.app = app
        self.token = normalize_code(token)

    async def __call__(self, scope, receive, send) -> None:  # noqa: ANN001
        if scope["type"] == "lifespan" or is_local((scope.get("client") or ("",))[0]):
            await self.app(scope, receive, send)
            return
        if scope["type"] != "http":
            await send({"type": "websocket.close", "code": 1008})
            return
        status, code, message = self._refusal(scope)
        if status == 0:
            await self.app(scope, receive, send)
            return
        body = json.dumps({"error": {"code": code, "message": message, "details": None}}).encode()
        await send({
            "type": "http.response.start",
            "status": status,
            "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())],
        })
        await send({"type": "http.response.body", "body": body})

    def _refusal(self, scope) -> tuple[int, str, str]:  # noqa: ANN001
        method, path = scope["method"], scope["path"]
        reading = method in ("GET", "HEAD")
        if reading and _PUBLIC.fullmatch(path):
            return 0, "", ""
        headers = dict(scope["headers"])
        given = headers.get(b"authorization", b"").decode("latin-1").removeprefix("Bearer ")
        if not given:  # <img> y <video> no pueden enviar cabeceras
            given = parse_qs(scope.get("query_string", b"").decode("latin-1")).get("token", [""])[0]
        if not self.token or not hmac.compare_digest(normalize_code(given).encode(), self.token.encode()):
            return 401, "unauthorized", "Código de conexión incorrecto. Cópialo de Ajustes en el PC."
        if (reading and _READ.fullmatch(path)) or (method == "POST" and _WRITE.fullmatch(path)):
            return 0, "", ""
        return 403, "desktop_only", "Esta acción solo está disponible en el PC."


def lan_addresses() -> list[str]:
    """Direcciones IPv4 privadas de este equipo; primero la de la ruta activa."""
    found: list[str] = []
    try:
        # UDP: elige la interfaz de salida sin enviar ningún paquete.
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))
            found.append(probe.getsockname()[0])
    except OSError:
        pass
    for addresses in psutil.net_if_addrs().values():
        found += [item.address for item in addresses if item.family == socket.AF_INET]
    return [
        address
        for address in dict.fromkeys(found)
        if (ip := ipaddress.ip_address(address)).is_private and not ip.is_loopback and not ip.is_link_local
    ]
