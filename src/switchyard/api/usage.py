import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel

from switchyard.api.auth import require_admin
from switchyard.errors import invalid_request
from switchyard.usage.cost import micro_to_usd
from switchyard.usage.store import GroupBy, UsageGroup, UsageStore

router = APIRouter(prefix="/admin", dependencies=[Depends(require_admin)])


class UsageLine(BaseModel):
    group: str
    requests: int
    errors: int
    cancelled: int
    limited: int
    fallbacks: int
    cache_hits: int
    semantic_hits: int
    estimated: int
    prompt_tokens: int
    completion_tokens: int
    cost_usd: Decimal
    reference_cost_usd: Decimal
    saved_usd: Decimal

    @classmethod
    def from_group(cls, group: UsageGroup) -> UsageLine:
        return cls(
            group=group.group,
            requests=group.requests,
            errors=group.errors,
            cancelled=group.cancelled,
            limited=group.limited,
            fallbacks=group.fallbacks,
            cache_hits=group.cache_hits,
            semantic_hits=group.semantic_hits,
            estimated=group.estimated,
            prompt_tokens=group.prompt_tokens,
            completion_tokens=group.completion_tokens,
            cost_usd=micro_to_usd(group.cost_micro_usd),
            reference_cost_usd=micro_to_usd(group.reference_cost_micro_usd),
            saved_usd=micro_to_usd(group.saved_micro_usd),
        )


class UsageReport(BaseModel):
    group_by: GroupBy
    data: list[UsageLine]
    total: UsageLine


async def get_store(request: Request) -> UsageStore:
    store: UsageStore = request.app.state.usage_store
    return store


UsageStoreDep = Annotated[UsageStore, Depends(get_store)]


def in_utc(moment: datetime | None) -> datetime | None:
    if moment is None or moment.tzinfo is not None:
        return moment
    return moment.replace(tzinfo=UTC)


def add_up(groups: list[UsageGroup]) -> UsageGroup:
    return UsageGroup(
        group="total",
        requests=sum(g.requests for g in groups),
        errors=sum(g.errors for g in groups),
        cancelled=sum(g.cancelled for g in groups),
        limited=sum(g.limited for g in groups),
        fallbacks=sum(g.fallbacks for g in groups),
        cache_hits=sum(g.cache_hits for g in groups),
        semantic_hits=sum(g.semantic_hits for g in groups),
        estimated=sum(g.estimated for g in groups),
        prompt_tokens=sum(g.prompt_tokens for g in groups),
        completion_tokens=sum(g.completion_tokens for g in groups),
        cost_micro_usd=sum(g.cost_micro_usd for g in groups),
        reference_cost_micro_usd=sum(g.reference_cost_micro_usd for g in groups),
        saved_micro_usd=sum(g.saved_micro_usd for g in groups),
    )


@router.get("/usage")
async def usage_report(
    store: UsageStoreDep,
    group_by: GroupBy = "day",
    key_id: uuid.UUID | None = None,
    start: Annotated[datetime | None, Query(alias="from")] = None,
    end: Annotated[datetime | None, Query(alias="to")] = None,
) -> UsageReport:
    start, end = in_utc(start), in_utc(end)
    if start is not None and end is not None and start >= end:
        raise invalid_request("'from' must be earlier than 'to'.", "from")
    groups = await store.summary(group_by, key_id, start, end)
    return UsageReport(
        group_by=group_by,
        data=[UsageLine.from_group(group) for group in groups],
        total=UsageLine.from_group(add_up(groups)),
    )
