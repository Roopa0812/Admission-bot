# AI-Powered Admission Chatbot: project overview

A multi-tenant, privacy-first admission assistant. A college gets a chat page and a one-line website
widget that answer applicants' questions **only from that college's own documents, website and
database**, using a **local LLM** (nothing is sent to a cloud AI service). Built with free tools only.

## 1. The problem and the idea

Applicants ask the same questions all year (fees, seats, dates, documents, hostel, how to apply), often at
night, often on a phone. Staff are not available, and a generic chatbot may invent a fee or a date.
This project answers from the college's own material, shows the source of every answer, and hands the
conversation to a person when it does not know.

Design rules:
1. **Never guess.** If the documents do not contain the answer, the bot says so and offers a human.
2. **Numbers come from the database, not from the model.** Fees, seats, dates and hostel charges are read
   with fixed SQL queries and written with templates, so the LLM cannot alter them.
3. **Privacy first.** Local LLM and embeddings (Ollama). Visitors are anonymous. Only staff log in.
4. **Many colleges, one system.** Every row carries a `tenant_id`; one college can never see another's data.

## 2. Components

| Component | What it does | Where |
|---|---|---|
| Visitor chat page | Teal sidebar + white chat area, welcome screen with suggested questions, mobile drawer | `frontend/chat/`, served at `/chat?key=...` |
| Website widget | One `<script>` tag adds a chat bubble to any college site; chat runs in a sandboxed iframe | `frontend/widget/widget.js` |
| Public chat API | Site key to college, origin allow-list, anonymous signed sessions, per-IP and per-session rate limits, streaming (SSE) | `app/api/routes/public_chat.py` |
| Answering pipeline (RAG) | Hybrid retrieval (vector + BM25, rank fusion), confidence gates, grounded answer with `[n]` citations, escalation | `app/rag/`, `app/services/answering.py` |
| Database tools | Router picks one of 4 tools, one read-only query runs, an English template writes the answer | `app/tools/`, `app/services/tool_answers.py` |
| Document ingestion | Upload PDF/DOCX/CSV/TXT/MD, parse, heading-aware chunks, embed with bge-m3, store in pgvector | `app/services/` |
| Website scraper | Safe crawler (robots.txt, SSRF guard, domain ownership proof), incremental re-crawl, scheduler | `app/services/`, `scripts/worker.py` |
| Application form | Guided form with consent, drafts, document checklist, reference code; staff review, status, CSV export, auto purge | Phase 7, `docs/APPLICATIONS.md` |
| Staff dashboard | React app: sources, websites, conversations, unanswered questions, settings, staff accounts | `frontend/dashboard/`, at `/dashboard/` |
| Staff auth | JWT access + refresh, roles owner / admin / staff, rate-limited login | Phase 8a |
| Deployment | Docker Compose (app + Postgres/pgvector), optional worker and Cloudflare tunnel, CI | Phase 11 |

Stack: FastAPI, SQLAlchemy 2 + Alembic (migrations 0001-0004), Postgres + pgvector, Ollama
(`llama3.2:3b` chat, `bge-m3` embeddings), pydantic-settings, pytest, ruff, vitest, GitHub Actions.

## 3. How one question flows

```
Visitor types a question  (chat page or website widget)
   |
   v
Public API: site key -> college | origin allowed? | rate limit | session token
   |
   v
Database tools enabled for this college?
   |-- yes --> Router (keyword rules, then model) picks a tool + arguments
   |             fee / seats / date / hostel
   |             arguments checked against closed lists
   |             ONE fixed read-only query (role admission_tools_ro, row-level security per college)
   |             English template writes the sentence -> source "Admission database > <table>"
   |             (any miss, missing argument, no rows or error: fall through)
   |
   '-- no / fell through --> Document pipeline
         embed question -> vector top-20 + keyword top-20 -> rank fusion -> top-5 passages
         gate 1: weak match -> skip the model, offer a human
         local LLM answers using ONLY those passages, cites [n], or replies NOT_FOUND
         gate 2: NOT_FOUND or error -> polite fallback + "talk to admissions" handoff
   |
   v
Answer + sources streamed to the browser; both messages saved; staff can review them later
```

## 4. Features

- Answers with sources; fees, seats, dates and hostel charges are exact (from the database).
- Honest fallback and human handoff (contact form, flagged conversations, unanswered-questions list).
- Short follow-up questions are understood in context (known issue below).
- Guided online application with document checklist and reference code.
- Staff dashboard with roles; staff see every conversation and every question the bot could not answer.
- Embed on any website with one line; each college controls which sites may embed it.
- Light theme only, works on phones, tablets and desktops; a college's own colour via `?accent=RRGGBB`.
- Security: strict Content-Security-Policy (no inline code), SSRF-safe crawler, signed sessions,
  tenant isolation, read-only database role for tools, SECRET_KEY checks outside dev mode.

## 5. Where we are

| Phase | Status |
|---|---|
| 0-5 Setup, tenants, ingestion, RAG, public chat API, website scraper | Done, verified |
| 6 Database tools | Steps 1-4 done. Browser check passed: "tuition fee for CSE under merit" and "single AC room" answer instantly with source "Admission database". Router: 100% on a 46-question set and 100% on 10 fresh questions, 0 confidently wrong |
| 7 Application form | Done |
| 8a / 8b Staff auth and dashboard | Done |
| 9 Widget + hosted chat page | Done; this release redesigns the page (sidebar layout, responsive) |
| 11 Docker, CI, docs | Done (demo video dropped) |
| SECRET_KEY hardening | Done |
| 10 Hindi + English, talk-to-someone shortcut, analytics page | Done (Tamil dropped) |

Known issue (found in the browser check, fix planned next): a very short standalone question such as
"how do i apply" is treated as a follow-up and gets the previous question glued to its search, which can
pull the wrong passage and a wrong source label. Fix: only treat clear fragments ("and for ECE?") as
follow-ups, and choose the citation by overlap with the answer.

Limits to state honestly: database answers are English only; answers are English or Hindi (Hindi by script; Tamil and Hindi typed in English letters get
English); Hindi quality from documents is not yet measured; CPU-only model means document answers take
roughly 30-40 seconds, while database answers are instant; rate limits are per process (single server).

## 6. What is left

1. Screenshots (`docs/screenshots/README.md`). The demo video was dropped.
