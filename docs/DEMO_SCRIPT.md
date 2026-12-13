# Live demo script (about 6 minutes)

Audience: an interviewer, a professor or a college administrator. The story: *"Admissions offices
answer the same questions all day. This bot answers from the college's own documents, shows its
sources, and hands over to a person when it does not know."*

## Before you start (10 minutes earlier)

- [ ] Docker Desktop running, Ollama running (`ollama list` shows both models).
- [ ] `docker compose up -d` and `docker compose exec app python -m scripts.check_ollama` shows three `OK:` lines.
- [ ] Demo documents loaded (`docker compose exec app python -m scripts.ingest_folder`: re-running is safe).
- [ ] Fake college website crawled once, from Windows (so the "open house" answer has a clickable page source):
      `python -m scripts.serve_demo_site` in one terminal, then in another
      `python -m scripts.add_website --url http://localhost:9000 --allow-private --skip-verification`.
- [ ] **Warm the model up:** ask one throw-away question in the chat. The first answer after Ollama
      starts is the slowest (model loading).
- [ ] Clear the audience's view: close other tabs, hide the bookmarks bar, zoom the browser to 110-125 %.
- [ ] Optional public address: `.\scripts\tunnel.ps1` (see DEPLOY.md) and demo from your phone.
- [ ] Have the dashboard already signed in on a second tab. Know your site key (Dashboard > Settings).

Because each answer takes 20-40 s on a CPU, **ask the next question, then talk while it thinks**.
Suggested talking points are in italics.

## 1. The visitor's view (2 min)

Open `http://localhost:8000/chat?key=YOUR_SITE_KEY`.

1. Ask: **"What is the hostel fee for a double sharing room?"** Expect 1,05,000 and a *Sources* line.
   *"The answer is built only from the college's documents. Every claim carries a source."*
2. Ask: **"Do I need a migration certificate?"** (expected: only for students from CBSE, ICSE and other non-state boards).
   *"Here the exact words matter, so the search combines meaning search with keyword search."*
3. Ask: **"When is the open house?"** Expect 14 February 2027 and a **clickable link** to the college website page.
   *"This one came from the website we crawled, not from a document."*

## 2. When it does not know (1 min)

4. Ask: **"What is the average placement package?"** (not in the documents).
   Expect the polite "could not find" answer and a **Talk to a person** button. Click it, type an email like `me@example.com`, send.
   *"It refuses to invent a number. A person follows up. The college sees what it should document next."*

## 3. The staff's view (2 min)

Switch to `http://localhost:8000/dashboard/` (signed in).

5. **Unanswered**: the placement question is there. *"This is the to-do list for the admissions team."*
6. **Conversations** > filter "asked for a person": your conversation, the email, the full transcript with sources.
7. **Sources**: documents and the website with their status; mention re-crawl and that removed pages are only deleted on a clear signal.
8. **Settings**: bot name, greeting, **Allowed websites** and the one-line embed snippet.
   *"Only websites the college lists can embed the bot; the browser enforces it."*
9. **Staff**: roles owner / admin / staff.

## 4. On the college's own website (30 s)

10. Open `http://localhost:9000` (fake college site started with `--widget-key ...`). Click the bubble and ask *"When do classes begin?"* (expect 2 August 2027).
    *"One script tag. The chat runs in an isolated iframe, so the college's page cannot read it."*

## 5. Under the hood (30 s, only if asked)

- Local LLM (Ollama, llama3.2:3b) + bge-m3 embeddings: nothing leaves the machine.
- Hybrid retrieval (pgvector + BM25, reciprocal rank fusion) and a confidence gate before the model is called.
- FastAPI, Postgres/pgvector, React dashboard, Docker Compose, CI with a real Postgres, 933 Python and 102 dashboard tests.
- Honest limits: CPU speed; scanned PDFs need OCR; JavaScript-only web pages are not crawled.

## Questions that are known to work (verified against the demo documents)

| Question | Expected key fact |
|---|---|
| What is the tuition fee for CSE under merit quota? | 1,10,000 |
| How much is the management quota fee for ECE? | 1,85,000 |
| How much refund do I get if I withdraw on 20 July 2027? | 50% of the tuition fee |
| What is the last date to apply? | 30 April 2027 |
| What scholarship do the top 10 DCET rankers get? | 100% tuition |
| What time must girls return to the hostel on weekdays? | 8:30 PM |
| What documents do NRI students need? | includes FRRO registration |
| Can I change my branch after the first year? | CGPA of at least 8.5, subject to vacancy |

## Questions that must be declined (not in the documents)

Which companies visit for recruitment? What is the fee for the BBA programme? Who is the principal? What is the NIRF ranking? What is the weather in Chennai in June?

## If something goes wrong on stage

| Problem | Say / do |
|---|---|
| Answer is slow | "A small model on a laptop CPU: that is the privacy trade-off." Keep talking about sources. |
| "service unavailable" | Docker Desktop (database) is not running. Start it, wait 20 s. |
| Wrong or vague answer | Point at the sources line: "this is why every answer shows where it came from", then ask the question again more specifically. |
| Tunnel address stopped working | Quick tunnels have no uptime guarantee: demo on `localhost:8000`. |
