from typing import Any

from switchyard.routing.catalog import Catalog


def fake_catalog(base_url: str = "http://fake/v1", **fake_provider: Any) -> Catalog:
    return Catalog.model_validate(
        {
            "providers": {"fake": {"base_url": base_url, **fake_provider}},
            "aliases": {
                "cloud-sim": {
                    "max_tokens": 1024,
                    "targets": [{"provider": "fake", "model": "sim-large"}],
                },
                "chat-smart": {
                    "max_tokens": 64,
                    "targets": [
                        {
                            "provider": "fake",
                            "model": "sim-small",
                            "params": {"reasoning_effort": "none"},
                        },
                        {"provider": "fake", "model": "sim-large"},
                    ],
                },
                "broken": {"targets": [{"provider": "fake", "model": "sim-missing"}]},
                "embed": {
                    "kind": "embedding",
                    "targets": [{"provider": "fake", "model": "sim-embed"}],
                },
            },
        }
    )
