from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from app.services.llm.errors import ErrorCategory, ProviderError


def strict_json_schema(model: type[BaseModel], provider: str) -> dict[str, Any]:
    """Prepare a strict JSON Schema payload and reject schemas that cannot be represented safely."""
    schema = model.model_json_schema()

    def normalize(value: Any) -> None:
        if isinstance(value, dict):
            if value.get("type") == "object":
                properties = value.get("properties", {})
                if not isinstance(properties, dict):
                    raise ProviderError(provider, ErrorCategory.UNSUPPORTED_CAPABILITY)
                value["additionalProperties"] = False
                value["required"] = list(properties.keys())
            for child in value.values():
                normalize(child)
        elif isinstance(value, list):
            for child in value:
                normalize(child)

    try:
        normalize(schema)
    except RecursionError:
        raise ProviderError(provider, ErrorCategory.UNSUPPORTED_CAPABILITY) from None
    return schema
