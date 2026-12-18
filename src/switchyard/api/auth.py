import hmac
from typing import Annotated

from fastapi import Depends, Request

from switchyard.config import Settings
from switchyard.errors import invalid_api_key
from switchyard.keys.cache import KeyCache
from switchyard.keys.records import KeyRecord
from switchyard.keys.secrets import hash_key


def bearer_token(request: Request) -> str:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise invalid_api_key("No API key provided. Send it as 'Authorization: Bearer <key>'.")
    return token.strip()


async def get_caller(request: Request) -> KeyRecord:
    keys: KeyCache = request.app.state.keys
    record = await keys.find(hash_key(bearer_token(request)))
    if record is None:
        raise invalid_api_key("Incorrect API key provided.")
    if record.revoked:
        raise invalid_api_key("This API key has been revoked.")
    return record


async def require_admin(request: Request) -> None:
    settings: Settings = request.app.state.settings
    expected = settings.admin_key.get_secret_value().encode()
    if not hmac.compare_digest(bearer_token(request).encode(), expected):
        raise invalid_api_key("Incorrect admin key provided.")


CallerDep = Annotated[KeyRecord, Depends(get_caller)]
