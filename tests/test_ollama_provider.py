from app.llm.ollama_provider import OllamaProvider


class FakeClient:
    def chat(self, model, messages, options, stream=False):
        if stream:
            return iter(
                [
                    {"message": {"content": "he"}},
                    {"message": {"content": ""}},
                    {"message": {"content": "llo"}},
                ]
            )
        return {"message": {"content": "hello"}}

    def embed(self, model, input):
        return {"embeddings": [[1.0, 2.0] for _ in input]}

    def list(self):
        return {"models": []}


def make():
    p = OllamaProvider("http://x", "chat", "embed")
    p._client = FakeClient()
    return p


def test_generate():
    assert make().generate([{"role": "user", "content": "hi"}]) == "hello"


def test_stream_skips_empty_chunks():
    assert "".join(make().stream([{"role": "user", "content": "hi"}])) == "hello"


def test_embed():
    assert make().embed(["a", "b"]) == [[1.0, 2.0], [1.0, 2.0]]


def test_health_true_and_false():
    p = make()
    assert p.health() is True

    class Broken(FakeClient):
        def list(self):
            raise ConnectionError

    p._client = Broken()
    assert p.health() is False
