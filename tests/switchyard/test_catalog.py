from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from switchyard.app import create_app
from switchyard.routing.catalog import Catalog, CatalogError, expand_variables, load_catalog
from tests.support.catalog import fake_catalog
from tests.support.keys import make_settings

REPOSITORY_CATALOG = Path(__file__).parents[2] / "config" / "models.yaml"


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "models.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_the_repository_catalog_has_the_documented_aliases() -> None:
    catalog = load_catalog(REPOSITORY_CATALOG, environ={})

    def chain(alias: str) -> list[str]:
        return [f"{t.provider}/{t.model}" for t in catalog.aliases[alias].targets]

    assert chain("chat-fast") == ["ollama/gemma3:4b"]
    assert chain("chat-smart") == ["ollama/qwen3:8b", "ollama/gemma3:4b"]
    assert chain("cloud-sim") == ["fake-cloud/sim-large", "ollama/gemma3:4b"]
    assert chain("embed") == ["ollama/qwen3-embedding:0.6b"]
    assert chain("chat-big") == ["vllm/Qwen3-32B", "ollama/qwen3:8b"]
    assert catalog.aliases["chat-smart"].targets[0].params == {"reasoning_effort": "none"}
    assert catalog.aliases["chat-big"].targets[0].params == {
        "chat_template_kwargs": {"enable_thinking": False}
    }
    assert catalog.aliases["chat-big"].targets[1].params == {"reasoning_effort": "none"}
    assert catalog.aliases["embed"].kind == "embedding"
    assert str(catalog.providers["ollama"].base_url) == "http://127.0.0.1:11434/v1"
    assert catalog.providers["fake-cloud"].api_key is None
    assert str(catalog.providers["vllm"].base_url) == "http://127.0.0.1:8702/v1"
    assert catalog.providers["vllm"].api_key is None
    assert catalog.semantic_aliases() == ["cloud-sim"]


def test_provider_addresses_come_from_the_environment() -> None:
    catalog = load_catalog(
        REPOSITORY_CATALOG,
        environ={
            "SWITCHYARD_OLLAMA_URL": "http://host.docker.internal:11434/v1",
            "SWITCHYARD_FAKE_CLOUD_API_KEY": "secret",
            "SWITCHYARD_VLLM_URL": "http://gpu.example:8702/v1",
            "SWITCHYARD_VLLM_API_KEY": "gpu-secret",
        },
    )

    assert str(catalog.providers["ollama"].base_url) == "http://host.docker.internal:11434/v1"
    api_key = catalog.providers["fake-cloud"].api_key
    assert api_key is not None and api_key.get_secret_value() == "secret"
    assert str(catalog.providers["vllm"].base_url) == "http://gpu.example:8702/v1"
    vllm_key = catalog.providers["vllm"].api_key
    assert vllm_key is not None and vllm_key.get_secret_value() == "gpu-secret"


@pytest.mark.parametrize(
    ("text", "environ", "expected"),
    [
        ("${HOST:-localhost}:1", {}, "localhost:1"),
        ("${HOST:-localhost}:1", {"HOST": "gpu"}, "gpu:1"),
        ("${HOST}/v1", {"HOST": "gpu"}, "gpu/v1"),
        ("${EMPTY:-}", {}, ""),
        ("no variables", {}, "no variables"),
    ],
)
def test_expands_variables(text: str, environ: dict[str, str], expected: str) -> None:
    assert expand_variables(text, environ) == expected


def test_a_missing_variable_without_a_default_is_an_error() -> None:
    with pytest.raises(CatalogError, match="OLLAMA_URL"):
        expand_variables("${OLLAMA_URL}", {})


def test_a_target_must_name_a_known_provider(tmp_path: Path) -> None:
    path = write(
        tmp_path,
        """
providers:
  ollama:
    base_url: http://127.0.0.1:11434/v1
aliases:
  chat-fast:
    targets:
      - provider: olama
        model: gemma3:4b
""",
    )

    with pytest.raises(CatalogError, match="olama"):
        load_catalog(path, environ={})


def test_a_typo_in_a_field_name_is_an_error() -> None:
    with pytest.raises(ValidationError, match="first_token_timeout"):
        Catalog.model_validate(
            {
                "providers": {"p": {"base_url": "http://p/v1", "first_token_timeout": 5}},
                "aliases": {},
            }
        )


def test_an_alias_needs_at_least_one_target() -> None:
    with pytest.raises(ValidationError, match="targets"):
        Catalog.model_validate(
            {"providers": {"p": {"base_url": "http://p/v1"}}, "aliases": {"a": {"targets": []}}}
        )


def test_chat_aliases_get_a_default_max_tokens_cap() -> None:
    catalog = Catalog.model_validate(
        {
            "providers": {"p": {"base_url": "http://p/v1"}},
            "aliases": {"a": {"targets": [{"provider": "p", "model": "m"}]}},
            "prices": {"p": {"m": {"input_per_mtok": 0}}},
        }
    )

    assert catalog.aliases["a"].max_tokens == 1024
    assert catalog.aliases["a"].kind == "chat"


def test_a_missing_file_is_a_clear_error(tmp_path: Path) -> None:
    with pytest.raises(CatalogError, match=r"models\.yaml"):
        load_catalog(tmp_path / "models.yaml", environ={})


def test_every_repository_target_has_a_price() -> None:
    catalog = load_catalog(REPOSITORY_CATALOG, environ={})

    for alias in catalog.aliases.values():
        for target in alias.targets:
            catalog.price(target)
    gemma = catalog.prices["ollama"]["gemma3:4b"]
    assert gemma.input_per_mtok == 0
    assert gemma.reference is not None
    assert gemma.reference.input_per_mtok == Decimal("0.05")
    assert gemma.reference.as_of == date(2026, 12, 16)
    assert catalog.prices["fake-cloud"]["sim-large"].output_per_mtok == Decimal("5.00")


def test_a_target_without_a_price_is_an_error(tmp_path: Path) -> None:
    path = write(
        tmp_path,
        """
providers:
  ollama:
    base_url: http://127.0.0.1:11434/v1
aliases:
  chat-fast:
    targets:
      - provider: ollama
        model: gemma3:4b
prices:
  ollama:
    "gemma3:12b":
      input_per_mtok: 0
""",
    )

    with pytest.raises(CatalogError, match="no price for ollama/gemma3:4b"):
        load_catalog(path, environ={})


def test_prices_for_an_unknown_provider_are_an_error() -> None:
    with pytest.raises(ValidationError, match="olama"):
        Catalog.model_validate(
            {
                "providers": {"ollama": {"base_url": "http://p/v1"}},
                "aliases": {},
                "prices": {"olama": {"m": {"input_per_mtok": 0}}},
            }
        )


def test_a_price_cannot_be_negative() -> None:
    with pytest.raises(ValidationError, match="input_per_mtok"):
        Catalog.model_validate(
            {
                "providers": {"p": {"base_url": "http://p/v1"}},
                "aliases": {},
                "prices": {"p": {"m": {"input_per_mtok": -1}}},
            }
        )


def test_without_a_reference_the_reference_rate_is_the_real_rate() -> None:
    catalog = Catalog.model_validate(
        {
            "providers": {"p": {"base_url": "http://p/v1"}},
            "aliases": {},
            "prices": {"p": {"m": {"input_per_mtok": "1.5", "output_per_mtok": "2"}}},
        }
    )

    price = catalog.prices["p"]["m"]
    assert price.reference_rate() is price


def test_the_semantic_cache_is_off_unless_an_alias_turns_it_on() -> None:
    catalog = Catalog.model_validate(
        {
            "providers": {"p": {"base_url": "http://p/v1"}},
            "aliases": {
                "plain": {"targets": [{"provider": "p", "model": "m"}]},
                "faq": {"semantic_cache": True, "targets": [{"provider": "p", "model": "m"}]},
            },
            "prices": {"p": {"m": {"input_per_mtok": 0}}},
        }
    )

    assert catalog.aliases["plain"].semantic_cache is False
    assert catalog.semantic_aliases() == ["faq"]


def test_an_embedding_alias_cannot_use_the_semantic_cache() -> None:
    with pytest.raises(ValidationError, match="only be turned on for chat aliases"):
        Catalog.model_validate(
            {
                "providers": {"p": {"base_url": "http://p/v1"}},
                "aliases": {
                    "e": {
                        "kind": "embedding",
                        "semantic_cache": True,
                        "targets": [{"provider": "p", "model": "m"}],
                    }
                },
                "prices": {"p": {"m": {"input_per_mtok": 0}}},
            }
        )


@pytest.mark.parametrize("name", ["missing", "cloud-sim"], ids=["unknown", "a chat alias"])
def test_the_gateway_does_not_start_without_an_embedding_alias_for_the_semantic_cache(
    name: str,
) -> None:
    settings = make_settings(semantic_cache_embedding_alias=name)

    with pytest.raises(CatalogError, match=f"embedding alias named '{name}'"):
        create_app(settings, catalog=fake_catalog())
