from collections.abc import Mapping
from typing import Any

from switchyard.providers.errors import UpstreamError, UpstreamStatusError, UpstreamTimeoutError


class GatewayError(Exception):
    def __init__(
        self,
        status: int,
        type_: str,
        code: str,
        message: str,
        param: str | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.type = type_
        self.code = code
        self.message = message
        self.param = param
        self.headers = dict(headers or {})

    def body(self) -> dict[str, Any]:
        return {
            "error": {
                "message": self.message,
                "type": self.type,
                "param": self.param,
                "code": self.code,
            }
        }


def invalid_request(message: str, param: str | None = None) -> GatewayError:
    return GatewayError(400, "invalid_request_error", "invalid_request", message, param)


def invalid_api_key(message: str) -> GatewayError:
    return GatewayError(
        401,
        "invalid_request_error",
        "invalid_api_key",
        message,
        headers={"www-authenticate": "Bearer"},
    )


def model_not_allowed(name: str) -> GatewayError:
    return GatewayError(
        403,
        "invalid_request_error",
        "model_not_allowed",
        f"This API key may not use the model '{name}'.",
        "model",
    )


def not_found(message: str) -> GatewayError:
    return GatewayError(404, "invalid_request_error", "not_found", message)


def model_not_found(name: str) -> GatewayError:
    return GatewayError(
        404,
        "invalid_request_error",
        "model_not_found",
        f"The model '{name}' does not exist.",
        "model",
    )


def rate_limited(code: str, message: str, headers: Mapping[str, str]) -> GatewayError:
    return GatewayError(429, "requests", code, message, headers=headers)


def no_available_target(alias: str, retry_after_seconds: int) -> GatewayError:
    return GatewayError(
        503,
        "server_error",
        "no_available_target",
        f"Every target of the model '{alias}' is failing. Try again in {retry_after_seconds} s.",
        headers={"retry-after": str(retry_after_seconds)},
    )


CLIENT_ERROR_STATUSES = {400, 413, 422}


def from_upstream(error: UpstreamError) -> GatewayError:
    provider = f"The provider '{error.provider}'"
    if isinstance(error, UpstreamTimeoutError):
        return GatewayError(
            504, "server_error", "upstream_timeout", f"{provider} did not answer in time."
        )
    if isinstance(error, UpstreamStatusError) and error.status in CLIENT_ERROR_STATUSES:
        return GatewayError(
            400,
            "invalid_request_error",
            "upstream_rejected_request",
            f"{provider} rejected the request: {error.message}",
        )
    return GatewayError(
        502, "server_error", "upstream_error", f"{provider} failed: {error.message}"
    )
