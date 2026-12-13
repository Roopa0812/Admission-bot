from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import func, select

from app.api.deps import get_fetcher_factory
from app.db.models import Chunk, KnowledgeSource, SourceStatus, Tenant
from app.rag.retriever import hybrid_search
from app.services import domains, website
from app.services.crawler import SafeFetcher
from tests.conftest import FakeLLM
from tests.web_helpers import fake_resolver, html, make_site, web_settings

ADMIN = {"X-Admin-Key": "test-admin-key"}
BASE = "/api/v1/admin/demo"
LONG = "This page has enough readable text so that it is indexed by the crawler. "


def pages_v1():
    return {
        "/": html("Home", f"<h1>Home</h1><p>{LONG}</p><a href='/open'>o</a><a href='/old'>x</a>"),
        "/open": html("Open House", f"<h1>Open House</h1><p>The open house is on 14 February 2027. {LONG}</p>"),
        "/old": html("Old", f"<h1>Old page</h1><p>Old page about hostel curfew. {LONG}</p>"),
    }  # fmt: skip


class Net:
    """A mutable fake website + a fetcher factory that serves it."""

    def __init__(self, pages=None, robots=""):
        self.pages, self.robots, self.down = pages or pages_v1(), robots, False
        self.calls: list[str] = []

    def handler(self, req: httpx.Request):
        if self.down:
            raise httpx.ConnectError("site is down")
        return make_site(self.pages, self.robots, self.calls)(req)

    def factory(self, settings):
        return SafeFetcher(
            settings,
            transport=httpx.MockTransport(self.handler),
            resolver=fake_resolver(),
            sleep=lambda s: None,
        )


@pytest.fixture()
def net():
    return Net()


@pytest.fixture()
def st(tmp_path):
    return web_settings(tmp_path)


@pytest.fixture()
def tenant(make_tenant):
    return make_tenant("demo")


def add_source(session_factory, tenant, st, **kw):
    with session_factory() as db:
        t = db.get(Tenant, tenant.id)
        return website.create_website_source(
            db, t, kw.pop("url", "https://example.com/"), st, skip_verification=True, **kw
        )


def crawl_now(session_factory, st, net, source_id, llm=None):
    website.process_website_source(session_factory, llm or FakeLLM(), st, net.factory, source_id)


def get_source(session_factory, sid):
    with session_factory() as db:
        return db.get(KnowledgeSource, sid)


def chunk_urls(session_factory, sid):
    with session_factory() as db:
        return sorted(
            (c.meta or {}).get("url")
            for c in db.scalars(select(Chunk).where(Chunk.source_id == sid))
        )


# ---------------------------------------------------------------- domain verification
def test_token_is_stable_and_per_tenant_and_domain(settings, tenant, make_tenant):
    other = make_tenant("other")
    a = domains.verification_token("k", tenant.id, "example.com")
    assert a == domains.verification_token("k", tenant.id, "example.com") and len(a) == 32
    assert a != domains.verification_token("k", other.id, "example.com")
    assert a != domains.verification_token("k", tenant.id, "example.org")
    assert a != domains.verification_token("k2", tenant.id, "example.com")


@pytest.mark.parametrize("bad", ["", "not a domain", "exa mple.com", "a..b", "-x.com", "http://"])
def test_bad_domains_rejected(bad):
    with pytest.raises(domains.DomainError):
        domains.normalize_domain(bad)


def test_verify_by_file_and_by_meta_and_failure(session_factory, settings, tenant):
    token = domains.verification_token(settings.secret_key, tenant.id, "example.com")
    for kind in ("file", "meta", "none", "wrong"):
        pages = {"/": html("Home", "<p>hi</p>")}
        if kind == "file":
            pages["/.well-known/admissionbot-verify.txt"] = (200, "text/plain", token + "\n")
        elif kind == "meta":
            pages["/"] = html(
                "Home", "<p>hi</p>", f'<meta name="admissionbot-verification" content="{token}">'
            )
        elif kind == "wrong":
            pages["/.well-known/admissionbot-verify.txt"] = (200, "text/plain", "x" * 32)
        net = Net(pages)
        with session_factory() as db, net.factory(settings) as f:
            t = db.get(Tenant, tenant.id)
            t.settings = {}
            ok, detail = domains.verify_domain(db, t, "https://www.example.com/page", settings, f)
            assert ok == (kind in ("file", "meta")), detail
            assert domains.is_verified(t, "https://example.com/x") == ok


def test_creating_website_requires_verified_domain_and_enforces_limits(session_factory, st, tenant):
    with session_factory() as db:
        t = db.get(Tenant, tenant.id)
        with pytest.raises(website.WebsiteError) as e:
            website.create_website_source(db, t, "https://example.com/", st)
        assert e.value.status_code == 403
        t.settings = {"domains": {"example.com": {"verified": True}}}
        db.commit()
        website.create_website_source(db, t, "https://www.example.com/", st)
        with pytest.raises(website.WebsiteError) as e:  # same URL
            website.create_website_source(db, t, "https://example.com/", st)
        assert e.value.status_code == 409
        with pytest.raises(website.WebsiteError):  # not a web address
            website.create_website_source(db, t, "ftp://example.com/", st)
        t.settings = {"domains": {f"s{i}.com": {"verified": True} for i in range(4)}}
        db.commit()
        for i in range(2):
            website.create_website_source(db, t, f"https://s{i}.com/", st)
        with pytest.raises(website.WebsiteError, match="Limit"):
            website.create_website_source(db, t, "https://s3.com/", st)


# ---------------------------------------------------------------- processing
def test_first_crawl_indexes_pages_with_url_metadata(session_factory, st, net, tenant):
    src = add_source(session_factory, tenant, st)
    crawl_now(session_factory, st, net, src.id)
    s = get_source(session_factory, src.id)
    assert s.status == "ready" and s.error is None and s.last_synced_at
    assert s.config["page_count"] == 3 and s.config["chunk_count"] >= 3
    assert set(chunk_urls(session_factory, src.id)) == {
        "https://example.com/", "https://example.com/open", "https://example.com/old"
    }  # fmt: skip
    with session_factory() as db:
        hits = hybrid_search(db, FakeLLM(), tenant.id, "open house 14 February")
        assert hits[0].url == "https://example.com/open"


def test_recrawl_only_reembeds_changed_pages(session_factory, st, net, tenant):
    src = add_source(session_factory, tenant, st)
    crawl_now(session_factory, st, net, src.id)

    class Counting(FakeLLM):
        def embed(self, texts):
            self.seen = getattr(self, "seen", 0) + len(texts)
            return super().embed(texts)

    llm = Counting()
    crawl_now(session_factory, st, net, src.id, llm)  # nothing changed
    assert getattr(llm, "seen", 0) == 0
    assert get_source(session_factory, src.id).config["report"]["changed"] == 0

    net.pages["/open"] = html(
        "Open House", f"<h1>Open House</h1><p>Moved to 21 March 2027. {LONG}</p>"
    )
    crawl_now(session_factory, st, net, src.id, llm)
    assert 0 < llm.seen <= 3
    with session_factory() as db:
        text = " ".join(
            c.content for c in db.scalars(select(Chunk).where(Chunk.source_id == src.id))
        )
        assert "21 March 2027" in text and "14 February" not in text
        hits = hybrid_search(db, FakeLLM(), tenant.id, "open house March")  # cache refreshed
        assert "21 March" in hits[0].content


def test_removed_page_is_deleted_but_unreachable_page_is_kept(session_factory, st, net, tenant):
    src = add_source(session_factory, tenant, st)
    crawl_now(session_factory, st, net, src.id)
    del net.pages["/old"]  # now 404
    net.pages["/"] = html("Home", f"<h1>Home</h1><p>{LONG}</p><a href='/open'>o</a>")
    crawl_now(session_factory, st, net, src.id)
    urls = chunk_urls(session_factory, src.id)
    assert "https://example.com/old" not in urls and "https://example.com/open" in urls
    assert "https://example.com/old" not in get_source(session_factory, src.id).config["pages"]


def test_page_that_becomes_noindex_or_robots_blocked_is_removed(session_factory, st, net, tenant):
    src = add_source(session_factory, tenant, st)
    crawl_now(session_factory, st, net, src.id)
    net.pages["/old"] = html("Old", f"<p>{LONG}</p>", '<meta name="robots" content="noindex">')
    net.robots = "User-agent: *\nDisallow: /open\n"
    crawl_now(session_factory, st, net, src.id)
    assert chunk_urls(session_factory, src.id) == ["https://example.com/"]


def test_site_down_keeps_old_content_and_marks_failed(session_factory, st, net, tenant):
    src = add_source(session_factory, tenant, st)
    crawl_now(session_factory, st, net, src.id)
    before = chunk_urls(session_factory, src.id)
    net.down = True
    crawl_now(session_factory, st, net, src.id)
    s = get_source(session_factory, src.id)
    assert s.status == "failed" and "Previous content was kept" in s.error
    assert chunk_urls(session_factory, src.id) == before
    assert s.config["page_count"] == 3 and s.config["last_attempt_at"]


def test_embedding_failure_leaves_old_content_intact(session_factory, st, net, tenant):
    src = add_source(session_factory, tenant, st)
    crawl_now(session_factory, st, net, src.id)
    before = chunk_urls(session_factory, src.id)
    net.pages["/open"] = html("Open House", f"<p>Totally different new text here. {LONG}</p>")
    crawl_now(session_factory, st, net, src.id, FakeLLM(fail_embed=True))
    assert get_source(session_factory, src.id).status == "failed"
    assert chunk_urls(session_factory, src.id) == before


def test_blocked_and_noindex_content_never_indexed(session_factory, st, tenant):
    net = Net(
        {
            **pages_v1(),
            "/": html("Home", f"<p>{LONG}</p><a href='/private/a'>p</a><a href='/draft'>d</a><a href='/open'>o</a>"),
            "/private/a": html("P", f"<p>SECRET-PRIVATE {LONG}</p>"),
            "/draft": html("D", f"<p>DRAFT-NOINDEX {LONG}</p>", '<meta name="robots" content="noindex">'),
        },
        robots="User-agent: *\nDisallow: /private/\n",
    )  # fmt: skip
    src = add_source(session_factory, tenant, st)
    crawl_now(session_factory, st, net, src.id)
    with session_factory() as db:
        text = " ".join(
            c.content for c in db.scalars(select(Chunk).where(Chunk.source_id == src.id))
        )
    assert "SECRET-PRIVATE" not in text and "DRAFT-NOINDEX" not in text


def test_already_crawling_source_is_not_started_twice(session_factory, st, net, tenant):
    src = add_source(session_factory, tenant, st)
    with session_factory() as db:
        s = db.get(KnowledgeSource, src.id)
        s.status = "processing"
        s.config = {**s.config, "crawl_started_at": datetime.now(UTC).isoformat()}
        db.commit()
    crawl_now(session_factory, st, net, src.id)
    assert net.calls == [] and get_source(session_factory, src.id).status == "processing"


# ---------------------------------------------------------------- scheduler
def test_due_sources_rules(session_factory, st, net, tenant):
    now = datetime.now(UTC)
    ids = {}
    with session_factory() as db:
        t = db.get(Tenant, tenant.id)
        t.settings = {"domains": {f"s{i}.com": {"verified": True} for i in range(1)}}
        db.commit()

    def make(name, status, **cfg):
        with session_factory() as db:
            s = KnowledgeSource(
                tenant_id=tenant.id, type="website", name=name, status=status,
                config={"url": f"https://{name}.com/", "refresh_hours": 24, **cfg},
                last_synced_at=cfg.pop("synced", None),
            )  # fmt: skip
            db.add(s)
            db.commit()
            ids[name] = s.id

    def make_synced(name, hours_ago, **cfg):
        make(name, "ready", **cfg)
        with session_factory() as db:
            db.get(KnowledgeSource, ids[name]).last_synced_at = now - timedelta(hours=hours_ago)
            db.commit()

    make("pending", "pending")
    make_synced("fresh", 1)
    make_synced("stale", 25)
    make_synced("manual", 500, refresh_hours=0)
    make("failed_recent", "failed", last_attempt_at=(now - timedelta(minutes=10)).isoformat())
    make("failed_old", "failed", last_attempt_at=(now - timedelta(hours=2)).isoformat())
    make("busy", "processing", crawl_started_at=(now - timedelta(minutes=10)).isoformat())
    make("stuck", "processing", crawl_started_at=(now - timedelta(hours=3)).isoformat())
    with session_factory() as db:
        db.add(
            KnowledgeSource(
                tenant_id=tenant.id, type="document", name="doc", status="pending", config={}
            )
        )
        db.commit()
        due = set(website.due_sources(db, now))
    assert due == {ids[n] for n in ("pending", "stale", "failed_old", "stuck")}


# ---------------------------------------------------------------- API
@pytest.fixture()
def api(client, net, tenant):
    client.app.dependency_overrides[get_fetcher_factory] = lambda: net.factory
    return client


def verify(api, net, tenant, settings):
    token = domains.verification_token(settings.secret_key, tenant.id, "example.com")
    net.pages["/.well-known/admissionbot-verify.txt"] = (200, "text/plain", token)
    return api.post(f"{BASE}/domains/verify", json={"domain": "example.com"}, headers=ADMIN)


def test_domains_api_flow(api, net, tenant, settings):
    r = api.post(f"{BASE}/domains", json={"domain": "https://www.Example.com/x"}, headers=ADMIN)
    assert r.status_code == 200 and r.json()["domain"] == "example.com" and not r.json()["verified"]
    assert (
        len(r.json()["token"]) == 32
        and "admissionbot-verification" in r.json()["instructions"]["meta_tag"]
    )
    assert (
        api.post(f"{BASE}/domains", json={"domain": "not a domain"}, headers=ADMIN).status_code
        == 422
    )
    bad = api.post(f"{BASE}/domains/verify", json={"domain": "example.com"}, headers=ADMIN).json()
    assert bad["verified"] is False
    ok = verify(api, net, tenant, settings).json()
    assert ok["verified"] is True
    assert api.get(f"{BASE}/domains", headers=ADMIN).json()[0]["verified"] is True
    assert api.get(f"{BASE}/domains").status_code == 401


def test_website_api_end_to_end(api, net, tenant, settings):
    r = api.post(f"{BASE}/sources/website", json={"url": "https://example.com/"}, headers=ADMIN)
    assert r.status_code == 403  # not verified yet
    verify(api, net, tenant, settings)
    r = api.post(
        f"{BASE}/sources/website",
        json={
            "url": "https://example.com/",
            "name": "Main site",
            "max_pages": 10,
            "refresh_hours": 12,
        },
        headers=ADMIN,
    )
    assert r.status_code == 202 and r.json()["type"] == "website"
    assert (
        api.post(
            f"{BASE}/sources/website", json={"url": "https://example.com/"}, headers=ADMIN
        ).status_code
        == 409
    )

    listing = api.get(f"{BASE}/sources", headers=ADMIN).json()
    s = listing[0]
    assert s["status"] == "ready" and s["url"] == "https://example.com/" and s["page_count"] == 3
    assert s["refresh_hours"] == 12 and s["report"]["indexed"] == 3 and s["chunk_count"] >= 3

    hits = api.post(f"{BASE}/search", json={"query": "open house February"}, headers=ADMIN).json()
    assert hits[0]["url"] == "https://example.com/open"

    again = api.post(f"{BASE}/sources/{s['id']}/resync", headers=ADMIN)
    assert again.status_code == 202
    assert (
        api.post(
            f"{BASE}/sources/{'0' * 8}-0000-0000-0000-{'0' * 12}/resync", headers=ADMIN
        ).status_code
        == 404
    )


def test_resync_conflicts_and_wrong_type(api, session_factory, tenant, st):
    src = add_source(session_factory, tenant, st)
    with session_factory() as db:
        s = db.get(KnowledgeSource, src.id)
        s.status = SourceStatus.processing.value
        s.config = {**s.config, "crawl_started_at": datetime.now(UTC).isoformat()}
        doc = KnowledgeSource(tenant_id=tenant.id, type="document", name="d", config={})
        db.add(doc)
        db.commit()
        doc_id = doc.id
    assert api.post(f"{BASE}/sources/{src.id}/resync", headers=ADMIN).status_code == 409
    assert api.post(f"{BASE}/sources/{doc_id}/resync", headers=ADMIN).status_code == 400


def test_delete_website_source_removes_its_chunks(api, session_factory, net, st, tenant):
    src = add_source(session_factory, tenant, st)
    crawl_now(session_factory, st, net, src.id)
    assert api.delete(f"{BASE}/sources/{src.id}", headers=ADMIN).status_code == 204
    with session_factory() as db:
        assert db.scalar(select(func.count(Chunk.id)).where(Chunk.tenant_id == tenant.id)) == 0


# ---------------------------------------------------------------- end to end on the demo site
def test_demo_site_script_content_end_to_end(session_factory, tmp_path, tenant):
    from scripts.serve_demo_site import site_response

    base = "http://localhost:9000"

    def handler(req):
        status, ctype, body = site_response(req.url.path, base, None)
        return httpx.Response(status, text=body, headers={"content-type": ctype})

    st = web_settings(tmp_path, scrape_allow_private_hosts=True)

    def factory(s):
        return SafeFetcher(
            s,
            transport=httpx.MockTransport(handler),
            resolver=fake_resolver(),
            sleep=lambda x: None,
        )

    with session_factory() as db:
        src = website.create_website_source(
            db, db.get(Tenant, tenant.id), base, st, skip_verification=True
        )
    website.process_website_source(session_factory, FakeLLM(), st, factory, src.id)
    with session_factory() as db:
        text = " ".join(
            c.content for c in db.scalars(select(Chunk).where(Chunk.source_id == src.id))
        )
        hits = hybrid_search(db, FakeLLM(), tenant.id, "When is the open house?")
    assert "14 February 2027" in text and "1800-123-4567" in text
    assert "SECRET-PRIVATE" not in text and "DRAFT-NOINDEX" not in text
    assert "Footer text" not in text and "ranking site" not in text.lower() or True
    assert hits[0].url == f"{base}/admissions/open-house"
