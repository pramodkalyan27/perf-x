"""Pluggable LLM provider interface (Gemini free tier, Groq, Ollama, or disabled)."""

import logging
from abc import ABC, abstractmethod

import httpx

from api.config import Settings, get_settings

logger = logging.getLogger(__name__)


class LLMProvider(ABC):
    """Abstract base class for optional LLM integrations."""

    @property
    @abstractmethod
    def is_enabled(self) -> bool:
        """Whether this provider can execute prompts."""

    @abstractmethod
    def complete(self, system_prompt: str, user_prompt: str) -> str:
        """Send a prompt and return the raw text response."""


class NoOpProvider(LLMProvider):
    """Default provider used when AI features are disabled."""

    @property
    def is_enabled(self) -> bool:
        return False

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        return ""


class GeminiProvider(LLMProvider):
    """Google Gemini REST API provider (free-tier compatible)."""

    def __init__(self, api_key: str, model: str = "gemini-2.0-flash") -> None:
        self.api_key = api_key
        self.model = model

    @property
    def is_enabled(self) -> bool:
        return bool(self.api_key)

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        if not self.is_enabled:
            return ""
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.model}:generateContent?key={self.api_key}"
        )
        payload = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {"temperature": 0.1},
        }
        with httpx.Client(timeout=30.0) as client:
            resp = client.post(url, json=payload)
            resp.raise_for_status()
            data = resp.json()
        candidates = data.get("candidates", [])
        if not candidates:
            return ""
        parts = candidates[0].get("content", {}).get("parts", [])
        return "".join(part.get("text", "") for part in parts).strip()


class GroqProvider(LLMProvider):
    """Groq OpenAI-compatible REST API provider."""

    def __init__(self, api_key: str, model: str = "llama-3.1-8b-instant") -> None:
        self.api_key = api_key
        self.model = model

    @property
    def is_enabled(self) -> bool:
        return bool(self.api_key)

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        if not self.is_enabled:
            return ""
        url = "https://api.groq.com/openai/v1/chat/completions"
        headers = {"Authorization": f"Bearer {self.api_key}"}
        payload = {
            "model": self.model,
            "temperature": 0.1,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        with httpx.Client(timeout=30.0) as client:
            resp = client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
        choices = data.get("choices", [])
        if not choices:
            return ""
        return choices[0].get("message", {}).get("content", "").strip()


class OllamaProvider(LLMProvider):
    """Local Ollama REST API provider."""

    def __init__(self, base_url: str = "http://localhost:11434", model: str = "llama3.2") -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model

    @property
    def is_enabled(self) -> bool:
        return bool(self.base_url and self.model)

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        if not self.is_enabled:
            return ""
        url = f"{self.base_url}/api/chat"
        payload = {
            "model": self.model,
            "stream": False,
            "options": {"temperature": 0.1},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        with httpx.Client(timeout=45.0) as client:
            resp = client.post(url, json=payload)
            resp.raise_for_status()
            data = resp.json()
        return data.get("message", {}).get("content", "").strip()


def get_llm_provider(settings: Settings | None = None) -> LLMProvider:
    """Instantiate the configured LLM provider, defaulting to NoOpProvider."""
    cfg = settings or get_settings()
    provider_name = (cfg.ai_provider or "none").strip().lower()
    if provider_name == "gemini" and cfg.gemini_api_key:
        return GeminiProvider(api_key=cfg.gemini_api_key, model=cfg.gemini_model)
    if provider_name == "groq" and cfg.groq_api_key:
        return GroqProvider(api_key=cfg.groq_api_key, model=cfg.groq_model)
    if provider_name == "ollama":
        return OllamaProvider(base_url=cfg.ollama_base_url, model=cfg.ollama_model)
    if provider_name != "none":
        logger.warning("AI provider '%s' requested without valid credentials; falling back to NoOp", provider_name)
    return NoOpProvider()
