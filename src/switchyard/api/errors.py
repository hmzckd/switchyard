import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from switchyard.errors import GatewayError, from_upstream, invalid_request
from switchyard.providers.errors import UpstreamError

logger = logging.getLogger(__name__)


async def gateway_error_handler(request: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, GatewayError)
    return JSONResponse(error.body(), status_code=error.status, headers=error.headers)


async def upstream_error_handler(request: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, UpstreamError)
    logger.warning("upstream failure from %s: %s", error.provider, error.message)
    return await gateway_error_handler(request, from_upstream(error))


async def validation_error_handler(request: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, RequestValidationError)
    first = error.errors()[0]
    location = [str(part) for part in first["loc"][1:]]
    param = ".".join(location) or None
    message = f"{param}: {first['msg']}" if param else str(first["msg"])
    return await gateway_error_handler(request, invalid_request(message, param))


async def unexpected_error_handler(request: Request, error: Exception) -> JSONResponse:
    failure = GatewayError(500, "server_error", "internal_error", "Internal server error.")
    return await gateway_error_handler(request, failure)


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(GatewayError, gateway_error_handler)
    app.add_exception_handler(UpstreamError, upstream_error_handler)
    app.add_exception_handler(RequestValidationError, validation_error_handler)
    app.add_exception_handler(Exception, unexpected_error_handler)
