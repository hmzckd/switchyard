import json
from pathlib import Path
from typing import Any

import yaml

DEPLOY = Path(__file__).parents[2] / "deploy"
DASHBOARD = DEPLOY / "grafana" / "dashboards" / "switchyard.json"
DATASOURCES = DEPLOY / "grafana" / "provisioning" / "datasources" / "datasources.yaml"


def panels() -> list[dict[str, Any]]:
    dashboard: dict[str, Any] = json.loads(DASHBOARD.read_text())
    return [panel for panel in dashboard["panels"] if panel["type"] != "row"]


def targets(datasource_uid: str) -> list[dict[str, Any]]:
    return [
        target
        for panel in panels()
        for target in panel["targets"]
        if target["datasource"]["uid"] == datasource_uid
    ]


def datasources() -> dict[str, str]:
    provisioning: dict[str, Any] = yaml.safe_load(DATASOURCES.read_text())
    return {source["uid"]: source["type"] for source in provisioning["datasources"]}
