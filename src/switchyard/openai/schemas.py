from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ChatMessage(BaseModel):
    model_config = ConfigDict(extra="allow")

    role: str
    content: str | list[dict[str, Any]] | None = None

    def characters(self) -> int:
        match self.content:
            case str():
                return len(self.content)
            case list():
                return sum(len(part.get("text") or "") for part in self.content)
            case _:
                return 0


class StreamOptions(BaseModel):
    model_config = ConfigDict(extra="allow")

    include_usage: bool = False


class ChatCompletionRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    model: str = Field(min_length=1)
    messages: list[ChatMessage] = Field(min_length=1)
    stream: bool = False
    stream_options: StreamOptions | None = None
    max_tokens: int | None = Field(default=None, ge=1)
    max_completion_tokens: int | None = Field(default=None, ge=1)
    temperature: float | None = Field(default=None, ge=0, le=2)

    def upstream_body(self) -> dict[str, Any]:
        return self.model_dump(exclude_unset=True)

    def wants_usage(self) -> bool:
        return self.stream_options is not None and self.stream_options.include_usage

    def prompt_characters(self) -> int:
        return sum(message.characters() for message in self.messages)


class Usage(BaseModel):
    model_config = ConfigDict(extra="allow")

    prompt_tokens: int
    completion_tokens: int
    total_tokens: int


class ChatCompletion(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    object: str
    created: int | None = None
    model: str
    choices: list[dict[str, Any]]
    usage: Usage | None = None

    def output_characters(self) -> int:
        total = 0
        for choice in self.choices:
            content = (choice.get("message") or {}).get("content")
            if isinstance(content, str):
                total += len(content)
        return total


class EmbeddingRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    model: str = Field(min_length=1)
    input: str | list[str]

    @field_validator("input")
    @classmethod
    def not_empty(cls, value: str | list[str]) -> str | list[str]:
        if len(value) == 0:
            raise ValueError("must not be empty")
        return value

    def upstream_body(self) -> dict[str, Any]:
        return self.model_dump(exclude_unset=True)

    def prompt_characters(self) -> int:
        texts = [self.input] if isinstance(self.input, str) else self.input
        return sum(len(text) for text in texts)


class Embedding(BaseModel):
    model_config = ConfigDict(extra="allow")

    object: str = "embedding"
    index: int
    embedding: list[float] | str


class EmbeddingUsage(BaseModel):
    model_config = ConfigDict(extra="allow")

    prompt_tokens: int
    total_tokens: int


class EmbeddingResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    object: str = "list"
    data: list[Embedding]
    model: str
    usage: EmbeddingUsage | None = None


class ModelCard(BaseModel):
    id: str
    object: Literal["model"] = "model"
    created: int
    owned_by: str = "switchyard"


class ModelList(BaseModel):
    object: Literal["list"] = "list"
    data: list[ModelCard]
