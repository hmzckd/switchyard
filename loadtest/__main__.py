import argparse
import asyncio
import os
import sys
from collections.abc import Sequence
from typing import Any

import httpx2

from loadtest.report import Settings, markdown
from loadtest.run import Load, Summary, Target, calibrate, run_load, summarize

if sys.platform != "win32":
    import uvloop

UNLIMITED = {
    "rpm_limit": 10_000_000,
    "daily_token_limit": 10_000_000_000,
    "max_concurrent_streams": 100_000,
}


def root(base_url: str) -> str:
    return base_url.removesuffix("/").removesuffix("/v1")


async def create_key(
    client: httpx2.AsyncClient, gateway_url: str, admin_key: str, alias: str
) -> Any:
    response = await client.post(
        f"{root(gateway_url)}/admin/keys",
        json={"name": "loadtest", "allowed_aliases": [alias], **UNLIMITED},
        headers={"authorization": f"Bearer {admin_key}"},
    )
    response.raise_for_status()
    return response.json()


async def revoke_key(
    client: httpx2.AsyncClient, gateway_url: str, admin_key: str, key_id: str
) -> None:
    await client.post(
        f"{root(gateway_url)}/admin/keys/{key_id}/revoke",
        headers={"authorization": f"Bearer {admin_key}"},
    )


async def shape_fake(client: httpx2.AsyncClient, fake_url: str, settings: Settings) -> None:
    response = await client.put(
        f"{root(fake_url)}/_behavior",
        json={
            "first_token_delay_ms": settings.first_token_ms,
            "tokens_per_second": settings.tokens_per_second,
            "completion_tokens": settings.max_tokens,
        },
    )
    response.raise_for_status()


async def compare(args: argparse.Namespace) -> str:
    settings = Settings(
        seconds=args.seconds,
        max_tokens=args.max_tokens,
        first_token_ms=args.first_token_ms,
        tokens_per_second=args.tokens_per_second,
    )
    limits = httpx2.Limits(max_connections=None, max_keepalive_connections=max(args.concurrency))
    timeout = httpx2.Timeout(120, connect=10)
    async with httpx2.AsyncClient(limits=limits, timeout=timeout) as client:
        await shape_fake(client, args.fake_url, settings)
        key = await create_key(client, args.gateway_url, args.admin_key, args.gateway_model)
        fake_headers = {"authorization": f"Bearer {args.fake_api_key}"} if args.fake_api_key else {}
        direct = Target("direct", args.fake_url, args.fake_model, headers=fake_headers)
        gateway = Target(
            "gateway",
            args.gateway_url,
            args.gateway_model,
            headers={"authorization": f"Bearer {key['key']}", "x-switchyard-cache": "no-store"},
            metrics_url=f"{root(args.gateway_url)}/metrics",
        )
        try:
            stream_seconds = await calibrate(client, direct, args.max_tokens)
            summaries: list[Summary] = []
            for concurrency in args.concurrency:
                load = Load(concurrency, args.seconds, stream_seconds, args.max_tokens)
                for target in (direct, gateway):
                    outcomes, samples = await run_load(client, target, load)
                    summary = summarize(target, load, outcomes, samples)
                    summaries.append(summary)
                    print(progress(summary), file=sys.stderr)
                    await asyncio.sleep(args.pause)
        finally:
            await revoke_key(client, args.gateway_url, args.admin_key, key["id"])
    return markdown(settings, stream_seconds, summaries)


def progress(summary: Summary) -> str:
    return (
        f"{summary.concurrency} streams {summary.target}: {summary.requests} requests, "
        f"errors {sum(summary.errors.values())}, in flight {summary.in_flight:.0f}, "
        f"TTFT p95 {summary.ttft_ms.p95:.0f} ms"
    )


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="python -m loadtest",
        description="Stream the same open-loop load to the fake provider and via the gateway.",
    )
    parser.add_argument("--fake-url", default="http://127.0.0.1:8701/v1")
    parser.add_argument("--fake-model", default="sim-large")
    parser.add_argument(
        "--fake-api-key", default=os.environ.get("SWITCHYARD_FAKE_CLOUD_API_KEY", "")
    )
    parser.add_argument("--gateway-url", default="http://127.0.0.1:8700/v1")
    parser.add_argument("--gateway-model", default="cloud-sim")
    parser.add_argument("--admin-key", default=os.environ.get("SWITCHYARD_ADMIN_KEY", ""))
    parser.add_argument("--concurrency", type=int, nargs="+", default=[100, 300, 500, 1000])
    parser.add_argument("--seconds", type=float, default=30)
    parser.add_argument("--max-tokens", type=int, default=50)
    parser.add_argument("--first-token-ms", type=float, default=500)
    parser.add_argument("--tokens-per-second", type=float, default=10)
    parser.add_argument("--pause", type=float, default=5)
    args = parser.parse_args(argv)
    if not args.admin_key:
        parser.error("set --admin-key or SWITCHYARD_ADMIN_KEY")
    if sys.platform == "win32":
        print(asyncio.run(compare(args)))
    else:
        print(uvloop.run(compare(args)))


if __name__ == "__main__":
    main()
