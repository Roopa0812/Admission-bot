"""Background worker: re-crawls websites that are due. Run it next to the API.

    python -m scripts.worker           # loop forever, check every 60 s
    python -m scripts.worker --once    # one pass, then exit

To re-crawl the local demo site the worker also needs:  $env:SCRAPE_ALLOW_PRIVATE_HOSTS="true"
"""

import argparse
import logging
import time

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.llm.factory import get_llm
from app.services import applications, website
from app.services.crawler import SafeFetcher

log = logging.getLogger("worker")


def run_once() -> int:
    settings = get_settings()
    with SessionLocal() as db:
        ids = website.due_sources(db)
    for source_id in ids:
        log.info("crawling source %s", source_id)
        website.process_website_source(SessionLocal, get_llm(), settings, SafeFetcher, source_id)
    applications.purge_now()  # also delete expired application data (cheap; safe to repeat)
    return len(ids)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--interval", type=int, default=60)
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")
    while True:
        try:
            n = run_once()
            if n:
                log.info("finished %d crawl(s)", n)
        except Exception:  # noqa: BLE001 - e.g. database down: keep the loop alive
            log.exception("worker pass failed; will retry")
        if args.once:
            return
        time.sleep(args.interval)


if __name__ == "__main__":
    main()
