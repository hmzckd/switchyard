from decimal import Decimal

import pytest

from switchyard.routing.catalog import Rate
from switchyard.usage.cost import cost_micro_usd, estimate_tokens, micro_to_usd
from switchyard.usage.entries import Tokens, count_tokens


def rate(input_per_mtok: str, output_per_mtok: str = "0") -> Rate:
    return Rate(input_per_mtok=Decimal(input_per_mtok), output_per_mtok=Decimal(output_per_mtok))


def test_a_price_per_million_tokens_is_micro_dollars_per_token() -> None:
    assert cost_micro_usd(rate("1.00", "5.00"), prompt_tokens=1_000, completion_tokens=200) == 2_000


def test_a_million_tokens_cost_the_listed_price() -> None:
    cost = cost_micro_usd(
        rate("0.05", "0.10"), prompt_tokens=1_000_000, completion_tokens=1_000_000
    )

    assert micro_to_usd(cost) == Decimal("0.150000")


@pytest.mark.parametrize(
    ("tokens", "expected"),
    [(10, 0), (25, 1), (30, 1), (75, 2)],
)
def test_fractions_of_a_micro_dollar_are_rounded_half_up(tokens: int, expected: int) -> None:
    assert cost_micro_usd(rate("0.02"), prompt_tokens=tokens, completion_tokens=0) == expected


def test_a_free_model_costs_nothing() -> None:
    assert cost_micro_usd(rate("0", "0"), prompt_tokens=5_000, completion_tokens=5_000) == 0


def test_micro_dollars_are_shown_with_six_decimals() -> None:
    assert str(micro_to_usd(0)) == "0.000000"
    assert str(micro_to_usd(1_500_000)) == "1.500000"
    assert str(micro_to_usd(150)) == "0.000150"


@pytest.mark.parametrize(("characters", "tokens"), [(0, 0), (1, 1), (3, 1), (4, 2), (300, 100)])
def test_a_token_is_estimated_as_three_characters(characters: int, tokens: int) -> None:
    assert estimate_tokens(characters) == tokens


def test_reported_tokens_win_over_the_estimate() -> None:
    assert count_tokens((12, 34), 300, 300, produced=True) == Tokens(12, 34, estimated=False)


def test_without_a_report_the_tokens_are_estimated_from_characters() -> None:
    assert count_tokens(None, 30, 61, produced=True) == Tokens(10, 21, estimated=True)


def test_a_request_that_produced_nothing_counts_nothing() -> None:
    assert count_tokens(None, 300, 0, produced=False) == Tokens(0, 0, estimated=False)
