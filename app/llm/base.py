from abc import ABC, abstractmethod
from collections.abc import Iterator

Message = dict[str, str]  # {"role": "system" | "user" | "assistant", "content": "..."}


class LLMProvider(ABC):
    """Everything else in the app talks to this interface, never to Ollama directly.
    That makes the model/provider swappable per tenant (Ollama, Groq, ...)."""

    @abstractmethod
    def generate(self, messages: list[Message], temperature: float = 0.2) -> str: ...

    def generate_json(self, messages: list[Message], temperature: float = 0.0) -> str:
        """Like generate(), but asks the model for a JSON object when the backend supports it.
        Providers without a JSON mode just use generate() (callers must still validate)."""
        return self.generate(messages, temperature)

    @abstractmethod
    def stream(self, messages: list[Message], temperature: float = 0.2) -> Iterator[str]: ...

    @abstractmethod
    def embed(self, texts: list[str]) -> list[list[float]]: ...

    @abstractmethod
    def health(self) -> bool: ...
