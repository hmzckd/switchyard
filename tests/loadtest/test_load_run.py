import httpx2
import pytest

from fakeprovider.app import create_app as create_fake_app
from fakeprovider.config import FakeSettings
from loadtest.__main__ import main
from loadtest.run import Load, Target, run_load, summarize
from switchyard.app import create_app
from tests.support.cache import MemoryCache
from tests.support.catalog import fake_catalog
from tests.support.keys import StaticKeys, auth, make_settings
from tests.support.limits import MemoryLimiter
from tests.support.servers import running_server
from tests.support.usage import MemorySink

LOAD = Load(concurrency=4, seconds=1.5, stream_seconds=0.3, max_tokens=5)


async def test_streams_the_same_load_directly_and_through_the_gateway() -> None:
    fake_settings = FakeSettings(
        _env_file=None, first_token_delay_ms=100, tokens_per_second=50, completion_tokens=5
    )
    async with running_server(create_fake_app(fake_settings)) as fake_url:
        gateway_app = create_app(
            make_settings(),
            catalog=fake_catalog(f"{fake_url}/v1"),
            keys=StaticKeys(),
            usage_sink=MemorySink(),
            limiter=MemoryLimiter(),
            cache=MemoryCache(),
        )
        async with running_server(gateway_app) as gateway_url, httpx2.AsyncClient() as client:
            direct = Target("direct", f"{fake_url}/v1", "sim-large")
            gateway = Target(
                "gateway",
                f"{gateway_url}/v1",
                "cloud-sim",
                headers={**auth(), "x-switchyard-cache": "no-store"},
                metrics_url=f"{gateway_url}/metrics",
            )
            direct_outcomes, direct_samples = await run_load(client, direct, LOAD)
            gateway_outcomes, gateway_samples = await run_load(client, gateway, LOAD)

    for outcomes in (direct_outcomes, gateway_outcomes):
        assert len(outcomes) == LOAD.requests == 20
        assert [outcome.error for outcome in outcomes] == [None] * 20
        assert [round(outcome.scheduled, 3) for outcome in outcomes[:3]] == [0.0, 0.075, 0.15]
    assert direct_samples == []
    assert gateway_samples
    assert all(sample.resident_bytes > 0 for sample in gateway_samples)

    summary = summarize(gateway, LOAD, gateway_outcomes, gateway_samples)
    assert summary.errors == {}
    assert 100 <= summary.ttft_ms.p50 < 1000


def test_refuses_to_start_without_an_admin_key(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("SWITCHYARD_ADMIN_KEY", raising=False)

    with pytest.raises(SystemExit) as stopped:
        main([])

    assert stopped.value.code == 2
    assert "SWITCHYARD_ADMIN_KEY" in capsys.readouterr().err
