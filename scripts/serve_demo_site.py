"""A tiny fictional college website on http://localhost:9000 for testing the crawler.

    python -m scripts.serve_demo_site
    python -m scripts.serve_demo_site --port 9000 --verify-token <token from add_website>
    python -m scripts.serve_demo_site --widget-key pk_...   # shows the chat bubble on every page

It contains facts that are NOT in the uploaded documents (open house date, helpline) plus traps
the crawler must respect: a page blocked by robots.txt, a noindex draft, and an off-site link.
"""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PAGE = """<!doctype html><html><head><title>{title}</title>{head}</head><body>
<nav><a href="/">Home</a> <a href="/admissions/open-house">Open House</a>
<a href="/contact">Contact</a> <a href="/private/budget">Staff</a>
<a href="/draft/new-course">Draft</a>
<a href="/news">News</a></nav>
<main>{body}</main>
<footer>Copyright Demo College. Footer text that must not be indexed.</footer>
{widget}</body></html>"""

PAGES = {
    "/": (
        "Demo College of Engineering - Admissions Portal",
        "<h1>Welcome</h1><p>Demo College of Engineering welcomes applicants for the 2027 batch. "
        "Browse our programmes, open house and contact details.</p>"
        '<p>See also <a href="https://www.example.org/ranking">an external ranking site</a>.</p>',
    ),
    "/admissions/open-house": (
        "Open House 2027 | Demo College",
        "<h1>Open House</h1><p>The Demo College Open House will be held on Saturday, "
        "14 February 2027 from 10:00 AM to 4:00 PM at the Main Auditorium.</p>"
        "<h2>What to expect</h2><ul><li>Campus tour every 30 minutes</li>"
        "<li>Meet the faculty of CSE, ECE and Mechanical</li><li>Free lunch for visitors</li></ul>",
    ),
    "/contact": (
        "Contact and Helpline | Demo College",
        "<h1>Contact</h1><p>The admissions helpline number is 1800-123-4567, available Monday to "
        "Saturday from 9 AM to 5 PM.</p><table><tr><th>Office</th><th>Email</th></tr>"
        "<tr><td>Admissions</td><td>admissions@demo-college.test</td></tr></table>",
    ),
    "/news": (
        "News | Demo College",
        "<h1>News</h1><p>The new Robotics lab was inaugurated this month. "
        '<a href="/news/robotics">Read about the Robotics lab</a>.</p>',
    ),
    "/news/robotics": (
        "Robotics Lab | Demo College",
        "<h1>Robotics Lab</h1><p>The Robotics lab has 12 workstations and is open to all "
        "first-year students on weekday evenings.</p>",
    ),
    "/private/budget": (
        "Private budget",
        "<h1>Internal</h1><p>SECRET-PRIVATE-BUDGET: the confidential "
        "internal budget is 9 crore.</p>",
    ),
    "/draft/new-course": (
        "Draft course",
        "<h1>Draft</h1><p>DRAFT-NOINDEX: a new course that is not announced yet and must not be "
        "answered by the chatbot.</p>",
    ),
}
NOINDEX_PAGES = {"/draft/new-course"}
ROBOTS = "User-agent: *\nDisallow: /private/\nCrawl-delay: 1\nSitemap: {base}/sitemap.xml\n"


def site_response(
    path: str, base: str, verify_token: str | None = None, widget_tag: str = ""
):
    """Returns (status, content_type, body). Reused by the tests."""
    path = path.split("?")[0]
    if path == "/robots.txt":
        return 200, "text/plain", ROBOTS.format(base=base)
    if path == "/sitemap.xml":
        urls = "".join(f"<url><loc>{base}{p}</loc></url>" for p in PAGES)
        return (
            200,
            "application/xml",
            f'<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            f"{urls}</urlset>",
        )
    if path == "/.well-known/admissionbot-verify.txt" and verify_token:
        return 200, "text/plain", verify_token
    if path in PAGES:
        title, body = PAGES[path]
        head = '<meta name="robots" content="noindex">' if path in NOINDEX_PAGES else ""
        return 200, "text/html; charset=utf-8", PAGE.format(
            title=title, head=head, body=body, widget=widget_tag
        )
    return 404, "text/html", "<html><body>Not found</body></html>"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=9000)
    parser.add_argument("--verify-token", default=None)
    parser.add_argument("--widget-key", default=None, help="site key: embeds the chat widget")
    parser.add_argument("--widget-host", default="http://localhost:8000")
    args = parser.parse_args()
    base = f"http://localhost:{args.port}"
    widget_tag = (
        f'<script src="{args.widget_host}/widget.js" data-key="{args.widget_key}" defer></script>'
        if args.widget_key
        else ""
    )

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            status, ctype, body = site_response(self.path, base, args.verify_token, widget_tag)
            data = body.encode()
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, fmt, *a) -> None:
            print("demo-site:", fmt % a)

    print(f"Demo site running at {base}  (Ctrl+C to stop)")
    ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
