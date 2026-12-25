"""
Custom middleware and error handling
"""

from typing import Callable, Optional

from fastapi import Request, status
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from starlette.datastructures import Headers
import logging
import traceback

logger = logging.getLogger(__name__)


class ErrorResponse:
    """Standardized error response format"""
    
    @staticmethod
    def to_dict(message: str, code: str = "INTERNAL_ERROR", details: dict = None):
        response = {
            "error": True,
            "code": code,
            "message": message
        }
        if details:
            response["details"] = details
        return response


async def global_exception_handler(request: Request, exc: Exception):
    """Handle uncaught exceptions globally"""
    logger.error(f"Error no controlado: {exc}")
    logger.error(traceback.format_exc())
    
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content=ErrorResponse.to_dict(
            "Ha ocurrido un error inesperado",
            code="INTERNAL_SERVER_ERROR",
            details={"path": str(request.url)}
        )
    )


async def validation_exception_handler(request: Request, exc: RequestValidationError):
    """Handle validation errors"""
    errors = []
    for error in exc.errors():
        errors.append({
            "field": ".".join(str(x) for x in error["loc"][1:]),
            "message": error["msg"],
            "type": error["type"]
        })
    
    logger.warning(f"Datos no válidos en {request.url}: {errors}")
    
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        content=ErrorResponse.to_dict(
            "Los datos enviados no son válidos",
            code="VALIDATION_ERROR",
            details={"errors": errors}
        )
    )


class CatchAllMiddleware:
    """
    Turn unhandled exceptions into the JSON 500 of global_exception_handler. It sits inside
    CORSMiddleware: Starlette's own handler runs outside it, so the browser got a 500 without
    CORS headers and the frontend could only say "Network Error".
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        response_started = False

        async def tracking_send(message):
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, receive, tracking_send)
        except Exception as exc:
            if response_started:
                raise
            response = await global_exception_handler(Request(scope), exc)
            await response(scope, receive, send)


SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def _hostname(host_header: str) -> str:
    """'localhost:8000' -> 'localhost', '[::1]:8000' -> '[::1]'"""
    host = host_header.strip().lower()
    if host.startswith("["):
        return host.split("]", 1)[0] + "]"
    return host.rsplit(":", 1)[0]


class LocalRequestGuard:
    """
    Reject requests that any website could make the user's browser send to this local API:
    - writes (POST...) from an Origin that is not an allowed frontend: CORS only hides the
      response from that site, the photo would still be deleted (CSRF);
    - a Host that is not this machine (DNS rebinding), when `allowed_hosts` is set.
    """

    def __init__(self, app, origin_allowed: Callable[[str], bool], allowed_hosts: Optional[set] = None):
        self.app = app
        self.origin_allowed = origin_allowed
        self.allowed_hosts = allowed_hosts

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            headers = Headers(scope=scope)
            if self.allowed_hosts is not None and _hostname(headers.get("host", "")) not in self.allowed_hosts:
                await self._reject(scope, receive, send, "Host no permitido")
                return
            origin = headers.get("origin")
            if scope["method"] not in SAFE_METHODS and origin is not None and not self.origin_allowed(origin):
                await self._reject(scope, receive, send, "Origen no permitido")
                return
        await self.app(scope, receive, send)

    @staticmethod
    async def _reject(scope, receive, send, message: str):
        logger.warning(f"Rechazado {scope.get('method')} {scope.get('path')}: {message}")
        response = JSONResponse(
            status_code=status.HTTP_403_FORBIDDEN,
            content=ErrorResponse.to_dict(message, code="FORBIDDEN"),
        )
        await response(scope, receive, send)


class LoggingMiddleware:
    """Middleware to log all requests and responses"""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        # Only handle HTTP requests
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # Log request
        path = scope.get("path", "")
        method = scope.get("method", "")
        logger.info(f"{method} {path}")

        # Process the request
        await self.app(scope, receive, send)
