from functools import lru_cache

from app.core.config import get_settings
from app.llm.base import LLMProvider
from app.llm.ollama_provider import OllamaProvider


@lru_cache
def get_llm() -> LLMProvider:
    s = get_settings()
    if s.llm_provider == "ollama":
        return OllamaProvider(
            base_url=s.ollama_base_url,
            chat_model=s.chat_model,
            embed_model=s.embed_model,
            timeout=s.llm_timeout_seconds,
        )
    raise ValueError(f"Unsupported LLM_PROVIDER: {s.llm_provider!r}")
