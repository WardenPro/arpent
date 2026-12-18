"""LLM adapters behind one interface (base.Provider.stream)."""
from __future__ import annotations

from ..config import ProviderSpec
from .base import Done, Event, Image, Message, Provider, TextDelta, ToolCall, ToolSpec, Usage


def make(spec: ProviderSpec, model: str) -> Provider:
    """The adapter for a configured provider."""
    if spec.type == "anthropic":
        from .anthropic import AnthropicProvider
        return AnthropicProvider(spec, model)
    if spec.type == "fake":
        from .fake import FakeProvider
        return FakeProvider.from_env()
    from .openai_compat import OpenAICompatProvider
    return OpenAICompatProvider(spec, model)


__all__ = ["Done", "Event", "Image", "Message", "Provider", "TextDelta", "ToolCall", "ToolSpec",
           "Usage", "make"]
