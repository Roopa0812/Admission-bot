# Export a public website to files (local demo helper)

Use this when you want the chatbot to know a public website but you cannot prove you own the
domain (the dashboard crawler needs that proof). It saves the pages as text files and the linked
PDFs, then you upload them on the dashboard's **Sources** page.

    python -m scripts.export_site --url https://www.saiuniversity.edu.in/ --name "Sai University"

Output folder: `data/site-export/`

| What | Where |
|------|-------|
| Text files, one topic per file (upload in number order) | `01-admissions.txt`, `02-schools-programs.txt`, ... |
| Contact details shown on every page, kept once | `00-sitewide-contact.txt` |
| News and blogs (optional, can be old) | `99-news-blogs.txt` |
| Linked PDFs (anti-ragging, POSH, UGC ...) | `pdfs/` |
| What was and was not captured | `COVERAGE.md` |

Rules it follows: robots.txt is obeyed (if the site forbids crawling nothing is exported), one
request per second, same site only, no private addresses. Pages marked noindex are skipped.

Limits: text inside images/videos or loaded only by script is not captured. Facts on the site
can be old or contradict each other; `COVERAGE.md` lists pages that mention old years and
different application-fee amounts so you can fix the text files before uploading.

This is a demo helper. A real college should verify its domain and use the website crawler.
