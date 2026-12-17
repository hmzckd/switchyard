from typing import Any

from switchyard.routing.catalog import Catalog

FAKE_PRICES = {
    "sim-large": {"input_per_mtok": "1.00", "output_per_mtok": "5.00"},
    "sim-small": {
        "input_per_mtok": "0",
        "output_per_mtok": "0",
        "reference": {
            "name": "a small cloud model",
            "source": "https://example.com/pricing",
            "as_of": "2026-12-16",
            "input_per_mtok": "0.05",
            "output_per_mtok": "0.10",
        },
    },
    "sim-missing": {"input_per_mtok": "0"},
    "sim-embed": {"input_per_mtok": "0.02"},
}


def fake_document(base_url: str, **fake_provider: Any) -> dict[str, Any]:
    return {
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
            "faq": {
                "max_tokens": 256,
                "semantic_cache": True,
                "targets": [{"provider": "fake", "model": "sim-large"}],
            },
            "broken": {"targets": [{"provider": "fake", "model": "sim-missing"}]},
            "embed": {
                "kind": "embedding",
                "targets": [{"provider": "fake", "model": "sim-embed"}],
            },
        },
        "prices": {"fake": FAKE_PRICES},
    }


def fake_catalog(base_url: str = "http://fake/v1", **fake_provider: Any) -> Catalog:
    return Catalog.model_validate(fake_document(base_url, **fake_provider))


def catalog_with_backup(
    base_url: str = "http://fake/v1", backup_url: str = "http://backup/v1", **fake_provider: Any
) -> Catalog:
    document = fake_document(base_url, **fake_provider)
    document["providers"]["backup"] = {"base_url": backup_url}
    document["prices"]["backup"] = FAKE_PRICES
    document["aliases"]["with-backup"] = {
        "max_tokens": 1024,
        "targets": [
            {"provider": "fake", "model": "sim-large"},
            {"provider": "backup", "model": "sim-small"},
        ],
    }
    document["aliases"]["embed-with-backup"] = {
        "kind": "embedding",
        "targets": [
            {"provider": "fake", "model": "sim-embed"},
            {"provider": "backup", "model": "sim-embed"},
        ],
    }
    return Catalog.model_validate(document)
