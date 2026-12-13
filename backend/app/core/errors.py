"""Manejo de errores centralizado.

Toda respuesta de error usa el mismo sobre JSON::

    {"error": {"code": "...", "message": "...", "details": ...}}

Códigos estables que el frontend puede usar para mostrar mensajes en español.
"""

from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)


class AppError(Exception):
    """Error de aplicación con código estable y mensaje para el usuario."""

    def __init__(
        self,
        status_code: int = 400,
        code: str = "bad_request",
        message: str = "Solicitud inválida.",
        details: object | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details


def _error_body(code: str, message: str, details: object | None = None) -> dict:
    body: dict = {"error": {"code": code, "message": message}}
    if details is not None:
        body["error"]["details"] = details
    return body


def install_exception_handlers(app: FastAPI) -> None:
    """Registra los manejadores de excepciones en la aplicación."""

    @app.exception_handler(AppError)
    async def _handle_app_error(_: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=_error_body(exc.code, exc.message, exc.details),
        )

    @app.exception_handler(RequestValidationError)
    async def _handle_validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        simplified = [
            {
                "field": ".".join(str(part) for part in err.get("loc", [])[1:]),
                "message": err.get("msg", ""),
            }
            for err in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content=_error_body(
                "validation_error",
                "La solicitud no pasó la validación.",
                simplified,
            ),
        )

    @app.exception_handler(StarletteHTTPException)
    async def _handle_http(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        # 404 de rutas desconocidas y similares, con el sobre estándar.
        code_map = {404: "not_found", 405: "method_not_allowed", 401: "unauthorized"}
        return JSONResponse(
            status_code=exc.status_code,
            content=_error_body(
                code_map.get(exc.status_code, "http_error"),
                str(exc.detail),
            ),
        )

    @app.exception_handler(Exception)
    async def _handle_unexpected(_: Request, exc: Exception) -> JSONResponse:
        logger.exception("Error interno no controlado: %s", exc)
        return JSONResponse(
            status_code=500,
            content=_error_body(
                "internal_error",
                "Error interno inesperado. Revisa los registros en data/logs.",
            ),
        )
