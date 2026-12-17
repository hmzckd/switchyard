import re

from fastapi import FastAPI
from httpx2 import AsyncClient
from prometheus_client import CollectorRegistry

from tests.support.dashboard import datasources, panels, targets

SAMPLE_SUFFIXES = {"counter": ("_total",), "histogram": ("_bucket", "_count", "_sum")}


def exported(registry: CollectorRegistry) -> set[str]:
    return {
        family.name + suffix
        for family in registry.collect()
        for suffix in SAMPLE_SUFFIXES.get(family.type, ("",))
    }


async def test_every_gateway_metric_on_the_dashboard_exists(
    gateway_app: FastAPI, client: AsyncClient
) -> None:
    used = {
        name
        for target in targets("prometheus")
        for name in re.findall(r"switchyard_[a-z_]+", target["expr"])
    }

    missing = used - exported(gateway_app.state.metrics.registry)

    assert len(used) >= 9
    assert missing == set()


def test_every_panel_asks_a_provisioned_data_source() -> None:
    provisioned = datasources()

    for panel in panels():
        for source in [panel["datasource"], *(target["datasource"] for target in panel["targets"])]:
            assert provisioned.get(source["uid"]) == source["type"], panel["title"]


def test_no_panel_groups_by_api_key() -> None:
    for target in targets("prometheus"):
        assert "key" not in target["expr"], target["expr"]
