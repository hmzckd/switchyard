import uuid
from datetime import UTC, datetime

import pytest

from switchyard.keys.store import KeyStore, NewKey
from switchyard.usage.recorder import RejectedEntries
from switchyard.usage.store import UsageStore
from tests.support.usage import usage_entry


@pytest.fixture
def usage_store(store: KeyStore) -> UsageStore:
    return UsageStore(store.sessions)


async def new_key_id(store: KeyStore, name: str = "team") -> uuid.UUID:
    row, _ = await store.create(
        NewKey(
            name=name,
            allowed_aliases=["cloud-sim"],
            rpm_limit=60,
            daily_token_limit=200_000,
            max_concurrent_streams=4,
        )
    )
    return row.id


def at(day: int, hour: int = 12) -> datetime:
    return datetime(2026, 12, day, hour, tzinfo=UTC)


async def test_a_batch_is_written_in_one_go_and_summed_per_day(
    store: KeyStore, usage_store: UsageStore
) -> None:
    key_id = await new_key_id(store)
    await usage_store.insert_many(
        [
            usage_entry(key_id=key_id, created_at=at(15), cost_micro_usd=100),
            usage_entry(key_id=key_id, created_at=at(16, 0), status="error", cost_micro_usd=0),
            usage_entry(key_id=key_id, created_at=at(16, 23), tokens_estimated=True),
        ]
    )

    days = await usage_store.summary("day")

    assert [day.group for day in days] == ["2026-12-15", "2026-12-16"]
    assert (days[0].requests, days[0].cost_micro_usd) == (1, 100)
    assert (days[1].requests, days[1].errors, days[1].estimated) == (2, 1, 1)
    assert days[1].prompt_tokens == 20
    assert days[1].cost_micro_usd == 110


async def test_limited_requests_are_counted_on_their_own(
    store: KeyStore, usage_store: UsageStore
) -> None:
    key_id = await new_key_id(store)
    await usage_store.insert_many(
        [
            usage_entry(key_id=key_id),
            usage_entry(
                key_id=key_id,
                status="limited",
                prompt_tokens=0,
                completion_tokens=0,
                cost_micro_usd=0,
                reference_cost_micro_usd=0,
                ttft_ms=None,
            ),
        ]
    )

    [day] = await usage_store.summary("day")

    assert (day.requests, day.limited, day.errors) == (2, 1, 0)
    assert day.cost_micro_usd == 110


async def test_answers_from_a_backup_target_are_counted_as_fallbacks(
    store: KeyStore, usage_store: UsageStore
) -> None:
    key_id = await new_key_id(store)
    await usage_store.insert_many(
        [
            usage_entry(key_id=key_id),
            usage_entry(key_id=key_id, provider="backup", model="sim-small", fallback_used=True),
        ]
    )

    lines = {line.group: line for line in await usage_store.summary("model")}

    assert lines["fake/sim-large"].fallbacks == 0
    assert lines["backup/sim-small"].fallbacks == 1


async def test_cache_hits_and_the_cost_they_saved_are_summed(
    store: KeyStore, usage_store: UsageStore
) -> None:
    key_id = await new_key_id(store)
    await usage_store.insert_many(
        [
            usage_entry(key_id=key_id, cache="miss", cost_micro_usd=110),
            usage_entry(
                key_id=key_id,
                cache="hit",
                prompt_tokens=0,
                completion_tokens=0,
                cost_micro_usd=0,
                reference_cost_micro_usd=0,
                saved_micro_usd=110,
            ),
            usage_entry(
                key_id=key_id,
                cache="hit",
                prompt_tokens=0,
                completion_tokens=0,
                cost_micro_usd=0,
                reference_cost_micro_usd=0,
                saved_micro_usd=110,
            ),
            usage_entry(key_id=key_id),
        ]
    )

    [day] = await usage_store.summary("day")

    assert (day.requests, day.cache_hits) == (4, 2)
    assert day.cost_micro_usd == 220
    assert day.saved_micro_usd == 220


async def test_days_are_counted_in_utc(store: KeyStore, usage_store: UsageStore) -> None:
    key_id = await new_key_id(store)
    late_in_istanbul = datetime.fromisoformat("2026-12-16T01:30:00+03:00")
    await usage_store.insert_many([usage_entry(key_id=key_id, created_at=late_in_istanbul)])

    [day] = await usage_store.summary("day")

    assert day.group == "2026-12-15"


async def test_usage_can_be_grouped_by_model_and_filtered(
    store: KeyStore, usage_store: UsageStore
) -> None:
    mine = await new_key_id(store, "mine")
    other = await new_key_id(store, "other")
    await usage_store.insert_many(
        [
            usage_entry(key_id=mine, provider="ollama", model="gemma3:4b", created_at=at(15)),
            usage_entry(key_id=mine, provider="fake", model="sim-large", created_at=at(15)),
            usage_entry(key_id=mine, provider="fake", model="sim-large", created_at=at(16)),
            usage_entry(key_id=other, provider="fake", model="sim-large", created_at=at(15)),
        ]
    )

    models = await usage_store.summary("model", key_id=mine, start=at(15, 0), end=at(16, 0))

    assert [(m.group, m.requests) for m in models] == [
        ("fake/sim-large", 1),
        ("ollama/gemma3:4b", 1),
    ]


async def test_no_usage_is_an_empty_summary(usage_store: UsageStore) -> None:
    assert await usage_store.summary("day") == []


async def test_a_record_for_an_unknown_key_is_refused_not_retried(
    usage_store: UsageStore,
) -> None:
    with pytest.raises(RejectedEntries, match="foreign key"):
        await usage_store.insert_many([usage_entry()])
