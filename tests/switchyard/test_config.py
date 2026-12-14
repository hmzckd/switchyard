import pytest
from pydantic import ValidationError

from switchyard.config import Settings


def test_defaults_match_the_documented_local_setup() -> None:
    settings = Settings(_env_file=None)

    assert settings.host == "127.0.0.1"
    assert settings.port == 8700
    assert settings.log_level == "info"


def test_environment_variables_override_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SWITCHYARD_PORT", "9000")
    monkeypatch.setenv("SWITCHYARD_LOG_LEVEL", "debug")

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
        Settings(_env_file=None)
