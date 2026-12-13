"""Add a website to a tenant's knowledge base and crawl it right now (in this process).

    python -m scripts.add_website --url http://localhost:9000 --allow-private --skip-verification
    python -m scripts.add_website --url https://www.college.edu --max-pages 40

--allow-private and --skip-verification exist ONLY for local demos (APP_ENV=dev).
Without --skip-verification the domain must be verified first; the script prints the token.
"""

import argparse
import time

from sqlalchemy import select

from app.core.config import get_settings
from app.db.models import KnowledgeSource, Tenant
from app.db.session import SessionLocal
from app.llm.factory import get_llm
from app.services import domains, website
from app.services.crawler import SafeFetcher, domain_of


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tenant", default="demo-college")
    ap.add_argument("--url", required=True)
    ap.add_argument("--name", default=None)
    ap.add_argument("--max-pages", type=int, default=30)
    ap.add_argument("--refresh-hours", type=int, default=None)
    ap.add_argument("--allow-private", action="store_true", help="dev only: allow localhost")
    ap.add_argument("--skip-verification", action="store_true", help="dev only")
    args = ap.parse_args()

    settings = get_settings()
    if (args.allow_private or args.skip_verification) and settings.app_env != "dev":
        print("--allow-private / --skip-verification are only allowed when APP_ENV=dev")
        return 1
    if args.allow_private:
        settings = settings.model_copy(update={"scrape_allow_private_hosts": True})

    def factory(s):
        return SafeFetcher(s)

    with SessionLocal() as db:
        tenant = db.scalar(select(Tenant).where(Tenant.slug == args.tenant))
        if tenant is None:
            print(f"Tenant '{args.tenant}' not found. Run: python -m scripts.seed_demo")
            return 1
        domain = domain_of(args.url)
        if not args.skip_verification and not domains.is_verified(tenant, domain):
            info = domains.add_domain(db, tenant, domain, settings)
            with factory(settings) as fetcher:
                ok, detail = domains.verify_domain(db, tenant, domain, settings, fetcher)
            if not ok:
                print(f"Domain {domain} is not verified yet. {detail}")
                print(f"Put this token in {domains.VERIFY_PATH} on the site: {info['token']}")
                print(f"or add this tag to the home page: {info['instructions']['meta_tag']}")
                return 1
            print(f"Domain {domain} verified.")
        try:
            source = website.create_website_source(
                db, tenant, args.url, settings, args.name, args.max_pages,
                args.refresh_hours, skip_verification=args.skip_verification,
            )  # fmt: skip
        except website.WebsiteError as e:
            print(f"Cannot add website: {e}")
            return 1
        print(f"Crawling {source.config['url']} (this embeds every page; CPU can be slow)...")
        t = time.time()
        website.process_website_source(SessionLocal, get_llm(), settings, factory, source.id)
        db.expire_all()
        source = db.get(KnowledgeSource, source.id)
        rep = (source.config or {}).get("report") or {}
        print(f"Status: {source.status} ({time.time() - t:.1f}s)")
        if source.error:
            print(f"Error: {source.error}")
        print(
            f"Pages indexed: {source.config.get('page_count')}  "
            f"chunks: {source.config.get('chunk_count')}"
        )
        print(f"Skipped: {rep.get('skipped')}")
        if rep.get("errors"):
            print(f"Problems: {rep['errors']}")
        return 0 if source.status == "ready" else 1


if __name__ == "__main__":
    raise SystemExit(main())
