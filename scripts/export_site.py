"""Export a public website to text files + PDFs for manual upload (local demo helper).

    python -m scripts.export_site --url https://www.saiuniversity.edu.in/ --name "Sai University"

Output goes to data/site-export/ (text files, a pdfs folder and COVERAGE.md). Upload the files on
the dashboard's Sources page. The site's robots.txt is obeyed and requests are slow and polite.
This does NOT use or change the database, and it does not replace the verified website crawler
that colleges use on their own domains.
"""

import argparse
from pathlib import Path

from app.core.config import get_settings
from app.services.crawler import domain_of
from app.services.site_export import RecordingFetcher, export_site


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="https://www.saiuniversity.edu.in/")
    ap.add_argument("--name", default=None, help='institution name, e.g. "Sai University"')
    ap.add_argument("--out", default="data/site-export")
    ap.add_argument("--max-pages", type=int, default=300)
    ap.add_argument("--max-depth", type=int, default=5)
    ap.add_argument("--max-pdfs", type=int, default=40, help="0 = do not download PDFs")
    ap.add_argument("--delay", type=float, default=1.0, help="seconds between requests")
    args = ap.parse_args()

    base = get_settings()
    settings = base.model_copy(
        update={
            "scrape_max_pages_cap": max(args.max_pages, 1),
            "scrape_max_depth": args.max_depth,
            "scrape_delay_seconds": max(args.delay, 0.5),
            "scrape_max_bytes": max(base.scrape_max_bytes, 5_000_000),
            "scrape_timeout_seconds": max(base.scrape_timeout_seconds, 20.0),
        }
    )
    name = args.name or domain_of(args.url)
    out = Path(args.out)
    print(f"Exporting {args.url} (up to {args.max_pages} pages). This can take 10-20 minutes.")
    print("You can leave it running. Press Ctrl+C to stop.\n")
    with RecordingFetcher(settings, progress=lambda m: print(m, flush=True)) as fetcher:
        result = export_site(
            fetcher, args.url, out, name, max_pages=args.max_pages, max_pdfs=args.max_pdfs
        )

    print()
    if result.blocked_by_robots:
        print("The site's robots.txt does not allow crawling, so nothing was exported.")
        print(f"Details: {out / 'COVERAGE.md'}")
        return 1
    if not result.pages:
        print("No pages could be read. See the problems listed in COVERAGE.md:")
        print(out / "COVERAGE.md")
        for e in result.report.errors:
            print(" -", e)
        return 1
    saved_pdfs = sum(1 for p in result.pdfs if p.status == "saved")
    print(f"Saved {len(result.pages)} pages into {len(result.files)} files, {saved_pdfs} PDFs.")
    print(f"Folder:   {out.resolve()}")
    print(f"Coverage: {(out / 'COVERAGE.md').resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
