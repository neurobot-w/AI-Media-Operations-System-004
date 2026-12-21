from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Literal, Protocol, TypeAlias

from pydantic import BaseModel

from app.core.config import ProviderName

MessageRole: TypeAlias = Literal["system", "user", "assistant"]


@dataclass(frozen=True, slots=True)
class LLMMessage:
    role: MessageRole
    content: str


@dataclass(frozen=True, slots=True)
class LLMRequest:
    messages: tuple[LLMMessage, ...]
    purpose: str = "text_generation"
    max_output_tokens: int = 512
    response_schema: type[BaseModel] | None = None
    request_id: uuid.UUID = field(default_factory=uuid.uuid4)
    # JPEG pictures shown to the model with the last user message (vision models only;
    # providers without vision ignore them).
    images: tuple[bytes, ...] = ()


@dataclass(frozen=True, slots=True)
class LLMResponse:
    content: str
    provider: ProviderName
    model: str
    duration_ms: float
    fallback_used: bool
    request_id: uuid.UUID
    status: Literal["success"] = "success"
    structured_output: BaseModel | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None


class LLMProvider(Protocol):
    name: ProviderName
    model_name: str

    @property
    def configured(self) -> bool: ...

    async def generate(self, request: LLMRequest) -> LLMResponse: ...

    async def check_connection(self) -> None: ...

    async def close(self) -> None: ...
