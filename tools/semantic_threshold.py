import argparse
import asyncio
import os
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import httpx2
import yaml

from switchyard.cache.semantic import cosine_distance

PAIRS_FILE = Path(__file__).with_name("semantic_pairs.yaml")
THRESHOLDS = tuple(round(0.02 * step, 2) for step in range(1, 21))


@dataclass(frozen=True)
class Pair:
    first: str
    second: str
    same: bool


@dataclass(frozen=True)
class Measured:
    pair: Pair
    distance: float


@dataclass(frozen=True)
class Row:
    max_distance: float
    found: int
    wrong: int


def load_pairs(path: Path = PAIRS_FILE) -> list[Pair]:
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    same = [Pair(first, second, same=True) for first, second in document["same"]]
    different = [Pair(first, second, same=False) for first, second in document["different"]]
    return same + different


async def embed(
    client: httpx2.AsyncClient, model: str, texts: Sequence[str], instruction: str
) -> list[list[float]]:
    response = await client.post(
        "embeddings", json={"model": model, "input": [f"{instruction}{text}" for text in texts]}
    )
    response.raise_for_status()
    data = sorted(response.json()["data"], key=lambda item: item["index"])
    return [item["embedding"] for item in data]


async def measure(
    client: httpx2.AsyncClient, model: str, pairs: Sequence[Pair], instruction: str = ""
) -> list[Measured]:
    texts = sorted({text for pair in pairs for text in (pair.first, pair.second)})
    vectors = dict(zip(texts, await embed(client, model, texts, instruction), strict=True))
    return [
        Measured(pair, cosine_distance(vectors[pair.first], vectors[pair.second])) for pair in pairs
    ]


def table(measured: Sequence[Measured], thresholds: Sequence[float] = THRESHOLDS) -> list[Row]:
    return [
        Row(
            limit,
            found=sum(m.pair.same and m.distance <= limit for m in measured),
            wrong=sum(not m.pair.same and m.distance <= limit for m in measured),
        )
        for limit in thresholds
    ]


def recommend(rows: Sequence[Row]) -> Row | None:
    safe = [row for row in rows if row.wrong == 0 and row.found > 0]
    return max(safe, key=lambda row: row.max_distance) if safe else None


def describe(measured: Measured) -> str:
    return f"{measured.distance:.4f}  {measured.pair.first!r} / {measured.pair.second!r}"


def report(title: str, measured: Sequence[Measured], rows: Sequence[Row]) -> str:
    same = [m for m in measured if m.pair.same]
    different = [m for m in measured if not m.pair.same]
    lines = [
        f"## {title}",
        "",
        f"| max distance | same meaning found (of {len(same)}) "
        f"| different meaning matched (of {len(different)}) |",
        "|---|---|---|",
        *(f"| {row.max_distance:.2f} | {row.found} | {row.wrong} |" for row in rows),
        "",
        "Closest pair with a different meaning: "
        + describe(min(different, key=lambda m: m.distance)),
        "Farthest pair with the same meaning: " + describe(max(same, key=lambda m: m.distance)),
    ]
    best = recommend(rows)
    if best is None:
        lines.append("No limit in the table finds a reworded question without a wrong answer.")
    else:
        lines.append(
            f"Recommended SWITCHYARD_SEMANTIC_CACHE_MAX_DISTANCE: {best.max_distance:.2f} "
            f"(finds {best.found} of {len(same)} reworded questions, no wrong answers)"
        )
    lines += ["", "All pairs, nearest first (S = same meaning, D = different):"]
    for m in sorted(measured, key=lambda m: m.distance):
        lines.append(f"{'S' if m.pair.same else 'D'} {describe(m)}")
    return "\n".join(lines)


async def run(
    base_url: str,
    model: str,
    api_key: str = "",
    instructions: Sequence[str] = (),
    pairs_file: Path = PAIRS_FILE,
    transport: httpx2.AsyncBaseTransport | None = None,
) -> str:
    headers = {"authorization": f"Bearer {api_key}"} if api_key else {}
    pairs = load_pairs(pairs_file)
    sections = []
    async with httpx2.AsyncClient(
        base_url=base_url.rstrip("/") + "/", headers=headers, timeout=600, transport=transport
    ) as client:
        for instruction in ["", *instructions]:
            measured = await measure(client, model, pairs, instruction)
            setting = f"instruction {instruction!r}" if instruction else "no instruction"
            sections.append(report(f"{model}, {setting}", measured, table(measured)))
    return "\n\n".join(sections)


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Measure which cosine distance separates reworded questions from "
        "questions that only look alike."
    )
    parser.add_argument("--base-url", default="http://127.0.0.1:11434/v1")
    parser.add_argument("--model", default="qwen3-embedding:0.6b")
    parser.add_argument("--api-key", default=os.environ.get("SWITCHYARD_KEY", ""))
    parser.add_argument("--instruction", action="append", default=[])
    parser.add_argument("--pairs", type=Path, default=PAIRS_FILE)
    args = parser.parse_args(argv)
    print(asyncio.run(run(args.base_url, args.model, args.api_key, args.instruction, args.pairs)))


if __name__ == "__main__":
    main()
