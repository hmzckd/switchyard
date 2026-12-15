from pathlib import Path

import pytest
from pydantic import ValidationError

from switchyard.app import create_app
from switchyard.config import Settings, environment
from switchyard.routing.catalog import CatalogError
from tests.support.keys import ADMIN_KEY, make_settings


def test_defaults_match_the_documented_local_setup() -> None:
    settings = make_settings()

    assert settings.host == "127.0.0.1"
    assert settings.port == 8700
    assert settings.log_level == "info"


def test_environment_variables_override_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SWITCHYARD_PORT", "9000")
    monkeypatch.setenv("SWITCHYARD_LOG_LEVEL", "debug")
    monkeypatch.setenv("SWITCHYARD_ADMIN_KEY", ADMIN_KEY)

    settings = Settings(_env_file=None)

    assert settings.port == 9000
    assert settings.log_level == "debug"


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("SWITCHYARD_PORT", "eighty"),
        ("SWITCHYARD_PORT", "70000"),
        ("SWITCHYARD_LOG_LEVEL", "verbose"),
    ],
)
def test_invalid_values_stop_the_app_from_starting(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)

    with pytest.raises(ValidationError):
        make_settings()


@pytest.mark.parametrize("admin_key", [None, "short"])
def test_the_app_does_not_start_without_a_long_admin_key(
    monkeypatch: pytest.MonkeyPatch, admin_key: str | None
) -> None:
    monkeypatch.delenv("SWITCHYARD_ADMIN_KEY", raising=False)
    if admin_key is not None:
        monkeypatch.setenv("SWITCHYARD_ADMIN_KEY", admin_key)

    with pytest.raises(ValidationError, match="admin_key"):
        Settings(_env_file=None)


def test_the_model_catalog_is_read_from_the_config_folder() -> None:
    assert make_settings().models_file == Path("config/models.yaml")


def test_the_environment_includes_the_env_file_but_real_variables_win(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("SWITCHYARD_OLLAMA_URL=http://from-file/v1\nONLY_IN_FILE=yes\n")
    monkeypatch.setenv("SWITCHYARD_OLLAMA_URL", "http://from-shell/v1")

    environ = environment(str(env_file))

    assert environ["SWITCHYARD_OLLAMA_URL"] == "http://from-shell/v1"
    assert environ["ONLY_IN_FILE"] == "yes"


def test_a_broken_model_catalog_stops_the_app_from_starting(tmp_path: Path) -> None:
    settings = make_settings(models_file=tmp_path / "models.yaml")

    with pytest.raises(CatalogError, match=r"models\.yaml"):
        create_app(settings)
