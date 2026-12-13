# Admission Bot

[![CI](../../actions/workflows/ci.yml/badge.svg)](../../actions/workflows/ci.yml)

A multi-tenant, privacy-first **admission chatbot** for colleges, schools and hospitals. It answers
applicants' questions **only from the institution's own material** (documents and its website),
cites its sources, hands over to a human when it does not know, and runs on a **local LLM** (Ollama)
so no student data leaves the machine. Visitors chat without logging in; staff manage everything
from a dashboard. Everything used is free.

**Status:** All phases are done (0-11). Answers come in English or Hindi (Tamil is not
supported). See [docs/ROADMAP.md](docs/ROADMAP.md).

## Screenshots

| Visitor chat | Staff dashboard |
|---|---|
| ![Chat answering with sources](docs/screenshots/01-chat-answer.png) | ![Analytics](docs/screenshots/08-dashboard-analytics.png) |
| ![Talk to a person](docs/screenshots/02-chat-handoff.png) | ![Unanswered questions](docs/screenshots/05-dashboard-unanswered.png) |

## What it does

| For visitors | For staff |
|---|---|
| Ask in plain language, answers stream in with `[1]` source citations (documents, or clickable website pages) | Upload PDF / DOCX / CSV / TXT / MD, or add the institution's website (robots.txt respected, SSRF-safe, domain ownership proven first) |
| "I could not find that" instead of made-up answers, then **Talk to a person** collects an email or phone | See every conversation, who asked for a person, and the **questions the bot could not answer** (= what to document next) |
| One script tag puts a chat bubble on the college's own website | Roles (owner / admin / staff), bot name and greeting, allowed websites, ready-made embed snippet |
| **Apply now**: a guided step-by-step form with a consent screen and a "documents to keep ready" checklist; continue later from a private link | Design the form and checklist yourself, review submissions, set a review status, export CSV; data is deleted automatically after a retention period (default 90 days). See [docs/APPLICATIONS.md](docs/APPLICATIONS.md) |

## How it works

```mermaid
flowchart LR
  V[Visitor] -->|site key + anonymous session| W[Chat page / website widget]
  S[Staff] -->|JWT login| D[React dashboard]
  W --> API
  D --> API
  subgraph Docker
    API[FastAPI app] --> PG[(Postgres + pgvector)]
    WK[Worker: re-crawls websites] --> PG
  end
  API -->|host.docker.internal| O[Ollama on the host: llama3.2:3b + bge-m3]
  T[Cloudflare Tunnel] -.->|optional public https address| API
```

Question answering (details in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)):

1. The question is embedded (bge-m3) and searched two ways: **vector search** (meaning) and **BM25**
   (exact words such as "migration certificate"). The rankings are merged with reciprocal rank fusion.
2. If nothing relevant is found the model is not even called: the visitor is offered a human.
3. Otherwise the top chunks go to the LLM with a context-only prompt: cite `[n]` or reply `NOT_FOUND`.
4. A `NOT_FOUND` or an error becomes a polite fallback plus an escalation, and shows up in the
   staff "Unanswered" list.

Design choices worth knowing about:
- **Tenant isolation**: every table has `tenant_id`; all queries go through one helper.
- **Privacy**: visitors are anonymous (signed, expiring session tokens); the LLM runs locally.
- **Embedding safety**: a website can only embed an institution's chat if the institution allowed it
  (enforced by the browser through a per-institution `frame-ancestors` header).
- **Provider interface**: nothing outside `app/llm/` imports Ollama, so another model backend is one class.

## Quick start (Windows + Docker, all free)

You need [Docker Desktop](https://www.docker.com/products/docker-desktop/) and
[Ollama](https://ollama.com/download). Node.js and Python are **not** needed to run it.

```powershell
# 1. Models (once; 16 GB RAM and a CPU are enough)
ollama pull llama3.2:3b
ollama pull bge-m3

# 2. Settings
copy .env.example .env

# 3. Build and start the database and the app (first build takes a few minutes)
docker compose up -d --build

# 4. Check that the app can reach Ollama (3 lines starting with OK)
docker compose exec app python -m scripts.check_ollama

# 5. Demo data: a demo college, an owner login (the output shows both) and its documents
docker compose exec app python -m scripts.seed_demo
docker compose exec app python -m scripts.ingest_folder
```

Open **http://localhost:8000/chat?key=YOUR_SITE_KEY** (the `pk_...` key from step 5) and ask
*"What is the hostel fee for a double sharing room?"*. Staff dashboard: **http://localhost:8000/dashboard/**.
API docs: http://localhost:8000/docs.

| Command | What it does |
|---|---|
| `docker compose up -d --build` | start / rebuild database + app |
| `docker compose logs -f app` | follow the app's log |
| `docker compose --profile worker up -d` | also run the website re-crawl worker |
| `.\scripts\tunnel.ps1` | public https address for demos ([docs/DEPLOY.md](docs/DEPLOY.md)) |
| `docker compose down` | stop (your data stays in Docker volumes) |

Want to run the Python code directly (development, tests)? See [docs/USAGE.md](docs/USAGE.md).
`docker compose up -d db` starts only the database for that.

## Show it to someone else

- [docs/DEPLOY.md](docs/DEPLOY.md): run in Docker and publish a demo from your laptop with a free Cloudflare Tunnel.
- [docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md): a 6-minute live demo, with the exact questions to ask.
- [docs/DEMO_VIDEO.md](docs/DEMO_VIDEO.md): shot list for a 3-minute demo video.

## Tests and quality

```powershell
pip install -r requirements.txt -r requirements-dev.txt
ruff check .
pytest                                  # 270 tests, no Docker or Ollama needed (SQLite + a fake LLM)
cd frontend\dashboard; npm ci; npm test # 50 tests (dashboard, chat page, widget)
python -m scripts.eval_retrieval        # retrieval quality on 33 graded questions (needs Ollama)
```

GitHub Actions runs ruff + pytest (Python 3.12 and 3.13, with a real Postgres + pgvector), the
dashboard tests and build, and finally builds the Docker image and smoke-tests it.

## Project layout

```
app/api/        FastAPI routes (health, public chat, admin, auth, pages)
app/core/       settings, password hashing, site keys, session tokens, rate limits
app/db/         models, session, tenant-isolation helper
app/llm/        LLMProvider interface + Ollama implementation
app/rag/        parsers, chunker, tokenizer, BM25, hybrid retriever
app/services/   ingestion, answering, chat, crawler, domains, website
migrations/     Alembic migrations
scripts/        seed_demo, ingest_folder, ask, search, eval_retrieval, add_website, worker, tunnel.ps1, ...
tests/          pytest suite
eval/           33 graded questions (27 answerable, 6 not in the documents)
frontend/       chat page, widget.js, React dashboard (built inside Docker)
data/           fictional "Demo College" documents
docs/           ARCHITECTURE, USAGE, DEPLOY, DEMO_SCRIPT, DEMO_VIDEO, ROADMAP
Dockerfile, docker-compose.yml
```

## Known limitations (honest list)

- CPU-only answers take 20-40 s; a 3B model can still miss details, which is why every answer shows its sources.
- Rate limits and the search index cache live in one process; several servers would need Redis.
- Pages that only render with JavaScript are not seen by the crawler.
- Quick Cloudflare tunnels do not stream and change address every time (see [docs/DEPLOY.md](docs/DEPLOY.md)).
- The application form collects personal data in the database as plain JSON (no field-level encryption); it relies on the database being private, a retention period and consent. Documents are a self-declared checklist: nothing is uploaded or verified.
- Origin checks stop other websites in browsers; scripts can fake the header, which is what the rate limits are for.

## Common problems

- **Port 8000 or 5433 busy:** another program (or `uvicorn` on Windows) uses it. Stop it, or set `APP_PORT` in `.env`.
- **`check_ollama` fails inside Docker:** see the Ollama steps in [docs/DEPLOY.md](docs/DEPLOY.md) (step 3).
- **Chat says the service is unavailable:** is Docker Desktop (the database) running?
- **Slow replies:** normal on CPU. Keep `llama3.2:3b`.
