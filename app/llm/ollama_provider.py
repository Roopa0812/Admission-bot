from collections.abc import Iterator

import ollama

from app.llm.base import LLMProvider, Message


class OllamaProvider(LLMProvider):
    def __init__(self, base_url: str, chat_model: str, embed_model: str, timeout: float = 120.0):
        self._client = ollama.Client(host=base_url, timeout=timeout)
        self.chat_model = chat_model
        self.embed_model = embed_model

    def generate(self, messages: list[Message], temperature: float = 0.2) -> str:
        resp = self._client.chat(
            model=self.chat_model,
            messages=messages,
            options={"temperature": temperature},
        )
        return resp["message"]["content"]

    def generate_json(self, messages: list[Message], temperature: float = 0.0) -> str:
        resp = self._client.chat(
            model=self.chat_model,
            messages=messages,
            format="json",
            options={"temperature": temperature},
        )
        return resp["message"]["content"]

    def stream(self, messages: list[Message], temperature: float = 0.2) -> Iterator[str]:
        for chunk in self._client.chat(
            model=self.chat_model,
            messages=messages,
            options={"temperature": temperature},
            stream=True,
        ):
            piece = chunk["message"]["content"]
            if piece:
                yield piece

    def embed(self, texts: list[str]) -> list[list[float]]:
        resp = self._client.embed(model=self.embed_model, input=texts)
        return [list(v) for v in resp["embeddings"]]

    def health(self) -> bool:
        try:
            self._client.list()
            return True
        except Exception:
            return False
