from switchyard.keys.cache import KeyCache
from switchyard.keys.records import KeyRecord
from switchyard.keys.secrets import hash_key
from tests.support.keys import StaticKeys, key_record

KEY_HASH = hash_key("sk-sy-cached")


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def cache_for(record: KeyRecord, clock: Clock) -> tuple[KeyCache, StaticKeys]:
    keys = StaticKeys({"sk-sy-cached": record})
    return KeyCache(keys, ttl_seconds=10, clock=clock), keys


async def test_a_found_key_is_served_from_memory_until_it_expires() -> None:
    clock = Clock()
    record = key_record()
    cache, keys = cache_for(record, clock)

    assert await cache.find(KEY_HASH) == record
    clock.now += 9.9
    assert await cache.find(KEY_HASH) == record
    assert keys.lookups == 1

    clock.now += 0.1
    assert await cache.find(KEY_HASH) == record
    assert keys.lookups == 2


async def test_a_change_in_the_database_shows_up_after_the_ttl() -> None:
    clock = Clock()
    record = key_record()
    cache, keys = cache_for(record, clock)
    await cache.find(KEY_HASH)

    keys.records[KEY_HASH] = key_record(id=record.id, revoked=True)

    assert await cache.find(KEY_HASH) == record
    clock.now += 10
    found = await cache.find(KEY_HASH)
    assert found is not None
    assert found.revoked


async def test_forgetting_a_key_makes_the_next_request_read_the_database() -> None:
    clock = Clock()
    record = key_record()
    cache, keys = cache_for(record, clock)
    await cache.find(KEY_HASH)

    cache.forget(record.id)
    await cache.find(KEY_HASH)

    assert keys.lookups == 2


async def test_an_unknown_key_is_not_remembered() -> None:
    clock = Clock()
    cache, keys = cache_for(key_record(), clock)

    assert await cache.find("missing") is None
    assert await cache.find("missing") is None
    assert keys.lookups == 2
    assert cache.entries.keys() == set()
