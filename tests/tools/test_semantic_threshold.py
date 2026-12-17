from fastapi import FastAPI
from httpx2 import ASGITransport

from tools.semantic_threshold import (
    Measured,
    Pair,
    Row,
    load_pairs,
    recommend,
    report,
    run,
    table,
)


def measured(same: list[float], different: list[float]) -> list[Measured]:
    return [Measured(Pair(f"s{i}", f"t{i}", same=True), d) for i, d in enumerate(same)] + [
        Measured(Pair(f"d{i}", f"e{i}", same=False), d) for i, d in enumerate(different)
    ]


def test_the_pair_file_has_thirty_pairs_of_each_kind() -> None:
    pairs = load_pairs()

    same = [pair for pair in pairs if pair.same]
    different = [pair for pair in pairs if not pair.same]
    assert (len(same), len(different)) == (30, 30)
    assert all(pair.first.strip() and pair.second.strip() for pair in pairs)
    assert all(pair.first != pair.second for pair in pairs)
    assert len({(pair.first, pair.second) for pair in pairs}) == 60


def test_the_table_counts_pairs_at_or_below_each_limit() -> None:
    rows = table(measured([0.03, 0.08, 0.2], [0.1, 0.3]), thresholds=[0.02, 0.08, 0.1, 0.4])

    assert rows == [
        Row(0.02, found=0, wrong=0),
        Row(0.08, found=2, wrong=0),
        Row(0.1, found=2, wrong=1),
        Row(0.4, found=3, wrong=2),
    ]


def test_the_largest_limit_without_a_wrong_answer_is_recommended() -> None:
    rows = [Row(0.02, 0, 0), Row(0.04, 3, 0), Row(0.06, 5, 0), Row(0.08, 9, 1)]

    assert recommend(rows) == Row(0.06, 5, 0)


def test_nothing_is_recommended_when_every_useful_limit_gives_wrong_answers() -> None:
    assert recommend([Row(0.02, 0, 0), Row(0.04, 2, 1)]) is None


def test_the_report_names_the_closest_wrong_pair_and_the_recommendation() -> None:
    values = measured([0.03, 0.08, 0.2], [0.1, 0.3])

    text = report("model", values, table(values, thresholds=[0.02, 0.08, 0.1]))

    assert "| 0.08 | 2 | 0 |" in text
    assert "Closest pair with a different meaning: 0.1000  'd0' / 'e0'" in text
    assert "Farthest pair with the same meaning: 0.2000  's2' / 't2'" in text
    assert "Recommended SWITCHYARD_SEMANTIC_CACHE_MAX_DISTANCE: 0.08" in text


async def test_it_measures_through_an_openai_compatible_embeddings_endpoint(
    fake_app: FastAPI,
) -> None:
    text = await run(
        "http://fake/v1",
        "sim-embed",
        instructions=["Instruct: find the same question\nQuery:"],
        transport=ASGITransport(app=fake_app),
    )

    assert text.startswith("## sim-embed, no instruction")
    assert "## sim-embed, instruction 'Instruct: find the same question\\nQuery:'" in text
    assert text.count("| max distance |") == 2
    assert text.count("\nS ") == 60
    assert text.count("\nD ") == 60
