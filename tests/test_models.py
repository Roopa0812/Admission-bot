import pytest

from app.core.security import hash_password, new_site_key, verify_password
from app.db.models import ChatMessage, ChatSession, Tenant, User
from app.db.tenancy import tenant_select


def make_tenant(db, slug):
    t = Tenant(slug=slug, name=slug.title(), site_key=new_site_key(), settings={})
    db.add(t)
    db.flush()
    return t


def test_password_hashing():
    h = hash_password("s3cret!")
    assert h != "s3cret!"
    assert verify_password("s3cret!", h)
    assert not verify_password("wrong", h)


def test_site_keys_are_unique_and_prefixed():
    a, b = new_site_key(), new_site_key()
    assert a != b and a.startswith("pk_")


def test_tenant_isolation_for_sessions(db_session):
    a, b = make_tenant(db_session, "alpha"), make_tenant(db_session, "beta")
    db_session.add_all([ChatSession(tenant_id=a.id), ChatSession(tenant_id=b.id)])
    db_session.commit()

    rows_a = db_session.scalars(tenant_select(ChatSession, a.id)).all()
    assert len(rows_a) == 1
    assert rows_a[0].tenant_id == a.id


def test_tenant_select_rejects_global_tables():
    class NoTenant: ...

    with pytest.raises(TypeError):
        tenant_select(NoTenant, None)  # type: ignore[arg-type]


def test_chat_messages_ordered_and_linked(db_session):
    t = make_tenant(db_session, "gamma")
    s = ChatSession(tenant_id=t.id)
    db_session.add(s)
    db_session.flush()
    db_session.add_all(
        [
            ChatMessage(tenant_id=t.id, session_id=s.id, role="user", content="What is the fee?"),
            ChatMessage(tenant_id=t.id, session_id=s.id, role="assistant", content="See fees."),
        ]
    )
    db_session.commit()
    db_session.refresh(s)
    assert [m.role for m in s.messages] == ["user", "assistant"]


def test_user_belongs_to_tenant(db_session):
    t = make_tenant(db_session, "delta")
    db_session.add(User(tenant_id=t.id, email="a@b.test", password_hash="x", role="owner"))
    db_session.commit()
    assert db_session.get(Tenant, t.id).users[0].email == "a@b.test"
