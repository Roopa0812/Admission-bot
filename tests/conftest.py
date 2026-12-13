import os

# Must be set before the app is imported so tests never touch the real database.
os.environ["DATABASE_URL"] = "sqlite+pysqlite://"
os.environ["ADMIN_API_KEY"] = "test-admin-key"
os.environ["BCRYPT_ROUNDS"] = "4"
os.environ["PURGE_INTERVAL_MINUTES"] = "0"  # no background purge loop in tests

# Tests must not depend on the developer's real .env (APP_ENV=prod, a real SECRET_KEY, a tunnel
# URL...): ignore the file completely and start from the built-in defaults plus the lines above.
from app.core.config import Settings as _Settings  # noqa: E402

_Settings.model_config["env_file"] = None

import re  # noqa: E402
import zlib  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from app.api.deps import get_session_factory  # noqa: E402
from app.core.config import Settings, get_settings  # noqa: E402
from app.core.security import new_site_key  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.models import Tenant  # noqa: E402
from app.db.session import get_db  # noqa: E402
from app.llm.base import LLMProvider  # noqa: E402
from app.llm.factory import get_llm  # noqa: E402
from app.main import create_app  # noqa: E402

DIM = 1024


def bow_embedding(text: str, dim: int = DIM) -> list[float]:
    """Deterministic bag-of-words vector: texts sharing words get similar vectors.
    Good enough to test ranking logic without a real embedding model."""
    vec = [0.0] * dim
    for word in re.findall(r"[a-z0-9]+", text.lower()):
        vec[zlib.crc32(word.encode()) % dim] += 1.0
    return vec


class FakeLLM(LLMProvider):
    def __init__(self, healthy: bool = True, fail_embed: bool = False, reply="fake answer"):
        self.healthy = healthy
        self.fail_embed = fail_embed
        self.reply = reply  # str, or an Exception instance to raise
        self.stream_pieces: list[str] | None = None  # exact pieces to stream (default: 4-char)
        self.stream_fail_after: int | None = None  # raise after this many streamed pieces
        self.calls = 0
        self.last_messages: list[dict] = []

    def generate(self, messages, temperature=0.2):
        self.calls += 1
        self.last_messages = messages
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply

    def stream(self, messages, temperature=0.2):
        self.calls += 1
        self.last_messages = messages
        if isinstance(self.reply, Exception):
            raise self.reply
        pieces = self.stream_pieces or [self.reply[i : i + 4] for i in range(0, len(self.reply), 4)]
        for n, piece in enumerate(pieces):
            if self.stream_fail_after is not None and n >= self.stream_fail_after:
                raise ConnectionError("stream interrupted")
            yield piece

    def embed(self, texts):
        if self.fail_embed:
            raise ConnectionError("embedding service down")
        return [bow_embedding(t) for t in texts]

    def health(self):
        return self.healthy


@pytest.fixture()
def engine():
    eng = create_engine(
        "sqlite+pysqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(eng)
    yield eng
    eng.dispose()


@pytest.fixture()
def session_factory(engine):
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@pytest.fixture()
def db_session(session_factory):
    with session_factory() as session:
        yield session


@pytest.fixture()
def settings(tmp_path):
    return Settings(
        database_url="sqlite+pysqlite://",
        admin_api_key="test-admin-key",
        upload_dir=str(tmp_path / "uploads"),
    )


@pytest.fixture()
def make_tenant(session_factory):
    def _make(slug: str = "demo") -> Tenant:
        with session_factory() as db:
            t = Tenant(slug=slug, name=slug.title(), site_key=new_site_key(), settings={})
            db.add(t)
            db.commit()
            return t

    return _make


@pytest.fixture()
def llm():
    return FakeLLM()


@pytest.fixture()
def client(session_factory, settings, llm):
    app = create_app()

    def _db():
        with session_factory() as s:  # one session per request, like production
            yield s

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_llm] = lambda: llm
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_session_factory] = lambda: session_factory
    with TestClient(app) as c:
        yield c
