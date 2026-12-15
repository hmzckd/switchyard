import uuid
from typing import Any

import pytest
from sqlalchemy.exc import IntegrityError

from switchyard.keys.secrets import hash_key
from switchyard.keys.store import KeyStore, NewKey


def new_key(**overrides: Any) -> NewKey:
    fields: dict[str, Any] = {
        "name": "mobile app",
        "allowed_aliases": ["chat-fast", "embed"],
        "rpm_limit": 60,
        "daily_token_limit": 200_000,
        "max_concurrent_streams": 4,
    }
    return NewKey(**{**fields, **overrides})


async def test_only_the_hash_of_a_new_key_is_stored(store: KeyStore) -> None:
    row, key = await store.create(new_key())

    saved = await store.get(row.id)
    assert saved is not None
    assert saved.key_hash == hash_key(key)
    assert saved.key_prefix == key[:10]
    assert key not in {saved.key_hash, saved.key_prefix}
    assert saved.created_at is not None
    assert saved.revoked_at is None


async def test_a_key_is_found_by_its_hash(store: KeyStore) -> None:
    row, key = await store.create(new_key())

    record = await store.find(hash_key(key))

    assert record is not None
    assert record.id == row.id
    assert record.allowed_aliases == {"chat-fast", "embed"}
    assert not record.revoked


async def test_an_unknown_hash_finds_nothing(store: KeyStore) -> None:
    assert await store.find(hash_key("sk-sy-unknown")) is None


async def test_keys_are_listed_in_the_order_they_were_made(store: KeyStore) -> None:
    first, _ = await store.create(new_key(name="first"))
    second, _ = await store.create(new_key(name="second"))

    assert [row.id for row in await store.list()] == [first.id, second.id]


async def test_an_update_changes_only_the_given_fields(store: KeyStore) -> None:
    row, _ = await store.create(new_key())

    updated = await store.update(row.id, {"rpm_limit": 5})

    assert updated is not None
    assert updated.rpm_limit == 5
    assert updated.name == "mobile app"
    assert updated.key_hash == row.key_hash


async def test_revoking_twice_keeps_the_first_time(store: KeyStore) -> None:
    row, key = await store.create(new_key())

    first = await store.revoke(row.id)
    second = await store.revoke(row.id)

    assert first is not None
    assert second is not None
    assert first.revoked_at is not None
    assert second.revoked_at == first.revoked_at
    record = await store.find(hash_key(key))
    assert record is not None
    assert record.revoked


async def test_an_unknown_id_updates_nothing(store: KeyStore) -> None:
    assert await store.update(uuid.uuid7(), {"rpm_limit": 5}) is None
    assert await store.revoke(uuid.uuid7()) is None


async def test_the_database_refuses_a_zero_limit(store: KeyStore) -> None:
    with pytest.raises(IntegrityError, match="ck_api_keys_rpm_limit_positive"):
        await store.create(new_key(rpm_limit=0))
