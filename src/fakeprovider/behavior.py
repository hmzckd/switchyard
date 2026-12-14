from collections.abc import Mapping
from typing import Annotated

from pydantic import BaseModel, Field

from fakeprovider.config import FakeSettings
from fakeprovider.schemas import FailMode


class Behavior(BaseModel):
    first_token_delay_ms: Annotated[float, Field(ge=0)]
    tokens_per_second: Annotated[float, Field(ge=0)]
    completion_tokens: Annotated[int, Field(ge=1)]
    fail: FailMode = "none"
    fail_after_tokens: Annotated[int | None, Field(ge=0)] = None

    @classmethod
    def from_settings(cls, settings: FakeSettings) -> Behavior:
        return cls(
            first_token_delay_ms=settings.first_token_delay_ms,
            tokens_per_second=settings.tokens_per_second,
            completion_tokens=settings.completion_tokens,
        )

    def with_headers(self, headers: Mapping[str, str]) -> Behavior:
        changes: dict[str, str] = {}
        for field in type(self).model_fields:
            header = "x-fake-" + field.replace("_", "-")
            if header in headers:
                changes[field] = headers[header]
        return self.model_validate(self.model_dump() | changes)

    def seconds_per_token(self) -> float:
        return 0.0 if self.tokens_per_second == 0 else 1 / self.tokens_per_second

    def failing_token(self, completion_tokens: int) -> int:
        if self.fail_after_tokens is not None:
            return min(self.fail_after_tokens, completion_tokens)
        return completion_tokens // 2


class BehaviorPatch(BaseModel):
    first_token_delay_ms: Annotated[float | None, Field(ge=0)] = None
    tokens_per_second: Annotated[float | None, Field(ge=0)] = None
    completion_tokens: Annotated[int | None, Field(ge=1)] = None
    fail: FailMode | None = None
    fail_after_tokens: Annotated[int | None, Field(ge=0)] = None

    def apply_to(self, behavior: Behavior) -> Behavior:
        return behavior.model_copy(update=self.model_dump(exclude_none=True))
