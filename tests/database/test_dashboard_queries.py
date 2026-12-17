import re
from typing import Any

from httpx2 import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.support.dashboard import targets
from tests.support.keys import ADMIN_KEY, auth
from tests.support.polling import eventually

ADMIN = auth(ADMIN_KEY)


def without_grafana_macros(sql: str) -> str:
    sql = re.sub(
        r"\$__timeFilter\(([\w.]+)\)",
        r"\1 BETWEEN now() - interval '1 hour' AND now() + interval '1 minute'",
        sql,
    )
    return re.sub(
        r"\$__timeGroupAlias\(([\w.]+), '1m'\)",
        r"""floor(extract(epoch FROM \1) / 60) * 60 AS "time\"""",
        sql,
    )


async def rows(engine: AsyncEngine, sql: str) -> list[dict[str, Any]]:
    async with engine.connect() as connection:
        result = await connection.execute(text(without_grafana_macros(sql)))
        return [dict(row) for row in result.mappings()]


async def test_the_cost_panels_read_what_the_gateway_recorded(
    client: AsyncClient, engine: AsyncEngine
) -> None:
    created = await client.post(
        "/admin/keys", json={"name": "team-a", "allowed_aliases": ["cloud-sim"]}, headers=ADMIN
    )
    key = created.json()
    for _ in range(2):
        response = await client.post(
            "/v1/chat/completions",
            json={"model": "cloud-sim", "messages": [{"role": "user", "content": "hello"}]},
            headers=auth(key["key"]),
        )
        assert response.status_code == 200

    async def both_written() -> bool:
        async with engine.connect() as connection:
            count: int = await connection.scalar(text("SELECT count(*) FROM usage_records"))
        return count == 2

    await eventually(both_written)
    per_key, per_model = (target["rawSql"] for target in targets("postgres"))

    keys = await rows(engine, per_key)
    models = await rows(engine, per_model)

    assert len(keys) == 1
    assert keys[0]["key"] == "team-a"
    assert keys[0]["prefix"] == key["key_prefix"]
    assert keys[0]["requests"] == 2
    assert keys[0]["cost (USD)"] > 0
    assert {row["metric"] for row in models} == {"fake/sim-large"}
    assert sum(row["value"] for row in models) == keys[0]["cost (USD)"]
