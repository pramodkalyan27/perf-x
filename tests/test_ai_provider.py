"""Tests for optional LLM provider factory and NoOp fallback."""

from api.ai.provider import (
    GeminiProvider,
    GroqProvider,
    NoOpProvider,
    OllamaProvider,
    get_llm_provider,
)
from api.config import Settings


def test_llm_provider_factory():
    assert isinstance(get_llm_provider(Settings(ai_provider="none")), NoOpProvider)
    assert get_llm_provider(Settings(ai_provider="none")).is_enabled is False
    assert get_llm_provider(Settings(ai_provider="none")).complete("sys", "usr") == ""

    # Missing API key safely falls back to NoOp
    assert isinstance(get_llm_provider(Settings(ai_provider="gemini", gemini_api_key="")), NoOpProvider)

    gem = get_llm_provider(Settings(ai_provider="gemini", gemini_api_key="k"))
    assert isinstance(gem, GeminiProvider)
    assert gem.is_enabled is True

    groq = get_llm_provider(Settings(ai_provider="groq", groq_api_key="k"))
    assert isinstance(groq, GroqProvider)
    assert groq.is_enabled is True

    ollama = get_llm_provider(Settings(ai_provider="ollama"))
    assert isinstance(ollama, OllamaProvider)
    assert ollama.is_enabled is True
