import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from switchyard.api.auth import require_admin
from switchyard.api.dependencies import RouterDep
from switchyard.db.models import ApiKey
from switchyard.errors import invalid_request, not_found
from switchyard.keys.cache import KeyCache
from switchyard.keys.store import KeyStore, NewKey
from switchyard.routing.router import Router

router = APIRouter(prefix="/admin", dependencies=[Depends(require_admin)])


def unique_sorted(aliases: list[str]) -> list[str]:
    return sorted(set(aliases))


Aliases = Annotated[list[str], Field(min_length=1), AfterValidator(unique_sorted)]


class KeyCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    allowed_aliases: Aliases
    rpm_limit: int = Field(default=60, ge=1)
    daily_token_limit: int = Field(default=200_000, ge=1)
    max_concurrent_streams: int = Field(default=4, ge=1)


class KeyUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=100)
    allowed_aliases: Aliases | None = None
    rpm_limit: int | None = Field(default=None, ge=1)
    daily_token_limit: int | None = Field(default=None, ge=1)
    max_concurrent_streams: int | None = Field(default=None, ge=1)


class KeyView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    key_prefix: str
    allowed_aliases: list[str]
    rpm_limit: int
    daily_token_limit: int
    max_concurrent_streams: int
    created_at: datetime
    revoked_at: datetime | None


class CreatedKey(KeyView):
    key: str


class KeyList(BaseModel):
    data: list[KeyView]


async def get_store(request: Request) -> KeyStore:
    store: KeyStore = request.app.state.key_store
    return store


async def get_cache(request: Request) -> KeyCache:
    cache: KeyCache = request.app.state.keys
    return cache


StoreDep = Annotated[KeyStore, Depends(get_store)]
CacheDep = Annotated[KeyCache, Depends(get_cache)]


def check_aliases(aliases: list[str] | None, routes: Router) -> None:
    unknown = sorted(set(aliases or []) - set(routes.aliases()))
    if unknown:
        raise invalid_request(f"Unknown models: {', '.join(unknown)}.", "allowed_aliases")


def found(row: ApiKey | None, key_id: uuid.UUID) -> ApiKey:
    if row is None:
        raise not_found(f"No API key with id {key_id}.")
    return row


@router.post("/keys", status_code=201)
async def create_key(body: KeyCreate, store: StoreDep, routes: RouterDep) -> CreatedKey:
    check_aliases(body.allowed_aliases, routes)
    row, key = await store.create(NewKey(**body.model_dump()))
    return CreatedKey(**KeyView.model_validate(row).model_dump(), key=key)


@router.get("/keys")
async def list_keys(store: StoreDep) -> KeyList:
    return KeyList(data=[KeyView.model_validate(row) for row in await store.list()])


@router.patch("/keys/{key_id}")
async def update_key(
    key_id: uuid.UUID, body: KeyUpdate, store: StoreDep, cache: CacheDep, routes: RouterDep
) -> KeyView:
    check_aliases(body.allowed_aliases, routes)
    row = found(await store.update(key_id, body.model_dump(exclude_none=True)), key_id)
    cache.forget(key_id)
    return KeyView.model_validate(row)


@router.post("/keys/{key_id}/revoke")
async def revoke_key(key_id: uuid.UUID, store: StoreDep, cache: CacheDep) -> KeyView:
    row = found(await store.revoke(key_id), key_id)
    cache.forget(key_id)
    return KeyView.model_validate(row)
