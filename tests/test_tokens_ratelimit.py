import uuid

import pytest

from app.core.ratelimit import Busy, GenerationGate, RateLimiter
from app.core.tokens import TokenError, issue_token, verify_token

SECRET = "unit-test-secret"


def test_token_roundtrip():
    sid, tid = uuid.uuid4(), uuid.uuid4()
    assert verify_token(issue_token(sid, tid, SECRET, 60), tid, SECRET) == sid


def test_token_rejects_tampering_wrong_tenant_wrong_secret_and_garbage():
    sid, tid = uuid.uuid4(), uuid.uuid4()
    tok = issue_token(sid, tid, SECRET, 60)
    head, payload, sig = tok.split(".")
    with pytest.raises(TokenError):
        verify_token(f"{head}.{payload}.{sig[:-2]}xx", tid, SECRET)
    with pytest.raises(TokenError):
        verify_token(tok, uuid.uuid4(), SECRET)  # another institution
    with pytest.raises(TokenError):
        verify_token(tok, tid, "different-secret")
    for junk in ["", "abc", "v1.x.y", "v2.a.b", "a.b.c.d"]:
        with pytest.raises(TokenError):
            verify_token(junk, tid, SECRET)


def test_token_expiry():
    sid, tid = uuid.uuid4(), uuid.uuid4()
    with pytest.raises(TokenError, match="expired"):
        verify_token(issue_token(sid, tid, SECRET, -10), tid, SECRET)


def test_rate_limiter_blocks_then_recovers():
    rl = RateLimiter(max_events=3, window_seconds=60)
    assert [rl.hit("a", now=t) for t in (0, 1, 2)] == [None, None, None]
    retry = rl.hit("a", now=3)
    assert retry is not None and 1 <= retry <= 60
    assert rl.hit("b", now=3) is None  # other keys unaffected
    assert rl.hit("a", now=61) is None  # first event left the window


def test_generation_gate_limits_parallelism():
    gate = GenerationGate(max_concurrent=1, wait_seconds=0.01)
    with gate.slot():
        with pytest.raises(Busy), gate.slot():
            pass
    with gate.slot():  # released again
        pass
