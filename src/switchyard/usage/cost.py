from decimal import ROUND_HALF_UP, Decimal
from typing import Protocol

MICRO = Decimal("0.000001")


class Rate(Protocol):
    @property
    def input_per_mtok(self) -> Decimal: ...

    @property
    def output_per_mtok(self) -> Decimal: ...


def cost_micro_usd(rate: Rate, prompt_tokens: int, completion_tokens: int) -> int:
    micro = prompt_tokens * rate.input_per_mtok + completion_tokens * rate.output_per_mtok
    return int(micro.to_integral_value(rounding=ROUND_HALF_UP))


def micro_to_usd(micro: int) -> Decimal:
    return (Decimal(micro) * MICRO).quantize(MICRO)


def estimate_tokens(characters: int) -> int:
    return -(-characters // 3)
