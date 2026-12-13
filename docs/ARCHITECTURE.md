# Architecture

```
Visitor (no login) --> Chat widget / public page
                          | site key + anonymous session
Staff --> Dashboard (JWT) |
                          v
                    FastAPI backend (app/)
     +-----------+---------+-----------+-------------+
   Chat/RAG   Ingestion    Tools      Auth/Tenants
   (app/rag)  (app/services) (DB queries, forms)
        |          |             |
   pgvector     jobs table    Postgres
        |
   LLMProvider interface (app/llm) --> Ollama (default)
```

## Key rules
1. **Tenant isolation:** every tenant-owned table has `tenant_id`; query via `app/db/tenancy.py`.
2. **Anonymous by default:** visitors use a public site key + session token. Only staff log in.
3. **Provider interface:** nothing outside `app/llm/` imports `ollama` directly.
4. **Structured facts (fees, dates, seats) come from SQL tools, not from RAG text.**
5. **Portable column types:** Uuid/JSON/String only, so tests run on SQLite and prod on Postgres.

## Application form (Phase 7)
```
visitor: consent -> POST /apply/start (draft + signed token) -> PUT /apply/application (each step)
         -> POST /apply/application/submit -> reference code            (no LLM anywhere)
staff:   design form (JSON definition, versioned) -> review / status / note / CSV / delete
purge:   drafts after APPLICATION_DRAFT_DAYS idle, submissions after retention_days
         (app background loop + worker + `python -m scripts.purge_applications`)
```
See [APPLICATIONS.md](APPLICATIONS.md) for the privacy design and the field rules.

## Ingestion pipeline (Phase 2)
```
upload -> validate (type, size, signature, sha256 dedup) -> save file -> source=pending
      -> background: parse -> heading-aware chunks -> embed (bge-m3, batches) -> chunks table
      -> source=ready | failed (error shown to staff)
```
Chunks store `tenant_id`, `source_id`, `page`, `meta.heading` and a pgvector `embedding(1024)`
with an HNSW cosine index. Retrieval is always filtered by `tenant_id`.

## Optional: real-Postgres tests
```
docker exec -it admission-db psql -U admission -c "CREATE DATABASE admission_test;"
```

## Answering pipeline (Phase 3)
```
question -> clean -> embed -> vector top-20 (pgvector) \
                              keyword top-20 (BM25)     }-> RRF fusion -> top-5 chunks
                                                       /
   gate 1: best cosine < MIN_VECTOR_SCORE and weak keyword overlap -> skip LLM, escalate
   LLM (temperature 0.1, context-only prompt, must cite [n], must reply NOT_FOUND if unsure)
   gate 2: NOT_FOUND or LLM error -> polite fallback + escalate=true (+ reason)
   -> Answer(text, citations[source, section, page, snippet], escalate, reason, scores)
```
Why hybrid: embeddings match meaning but can bury exact terms ("migration certificate");
BM25 matches exact terms but misses paraphrases. RRF merges the two rankings using ranks only,
so cosine and BM25 scales never need calibrating against each other.
The BM25 index is in memory per tenant and rebuilds automatically when chunks change.

## Public chat (Phase 4)
```
Browser --(site key, optional session token, Origin)--> /api/v1/public/{site_key}/chat[/stream]
   1. site key -> tenant (404 if unknown/inactive)      4. token -> session (signed, expiring, tenant-bound)
   2. Origin must be in tenant.allowed_domains (403)    5. per-session rate limit + 40-message cap
   3. per-IP rate limit (429 + Retry-After)             6. generation gate: max 2 parallel LLM runs (503)
   -> history (last 3 turns) -> prepare (retrieval; short follow-ups are searched together with the
      previous question) -> stream_answer -> save both messages -> SSE events
```
- Sessions are anonymous: nothing about the visitor is stored except what they type.
- The stream holds back the first 9 characters so a `NOT_FOUND` decline is never shown half-typed.
- Streaming uses its own DB session (the request-scoped one may be closed before the stream ends).
- Limits are in-process (single server). Move counters to Redis when running several workers.
- Staff can see every conversation and the list of questions the bot could not answer.

## Website sources (Phase 5)
```
POST /domains -> token = HMAC(SECRET_KEY, "tenant:domain")  -> POST /domains/verify (file or meta tag)
POST /sources/website (verified domain only, max 3 per tenant) -> background crawl
crawl: robots.txt -> sitemap.xml seeds + old pages -> BFS, same site, depth/page caps
       every request: SafeFetcher (SSRF check, redirect re-check, size/time limits, per-host delay)
       page -> htmltext (markdown-ish) -> chunk (heading aware) -> bge-m3 -> chunks (meta: url, title)
re-crawl: per-page content hash in source.config["pages"]; only changed pages are re-embedded.
```
- Removed pages are deleted only on an explicit signal (404/410, noindex, robots-blocked). Pages that
  merely failed to load are kept, and a crawl that finds nothing never wipes old content.
- Embeddings are computed before any delete, so an Ollama failure leaves the old content intact.
- Scheduler (`scripts/worker.py`, `website.due_sources`): refresh every `refresh_hours`, retry a failed
  crawl after 1 h, recover crawls stuck for more than 2 h.
- No migration: website state lives in `KnowledgeSource.config` and `Chunk.meta`.
- Known limitation, DNS rebinding: the host is resolved once to check it, and again by the HTTP
  library when connecting. A hostile DNS server could answer differently the second time. Domain
  ownership proof makes this unlikely to matter; fully closing it means connecting to the checked IP.
- Other limits: pages rendered only by JavaScript are not seen; the BM25 cache is per process, so the
  worker's changes reach a running API after its next index rebuild (chunk count/time changes trigger it).
- Citations: `Hit.url` / `ChunkDoc.url` / `Citation.url` come from `chunk.meta["url"]`.
- Chat SSE events are now: `meta`, `status`* , `token`*, `done` | `error`.

## Staff auth (Phase 8a)
```
POST /auth/login (rate limited per IP and per email; same error for unknown user / wrong password)
  -> access JWT (30 min) + refresh JWT (7 days), HS256, key = HMAC(SECRET_KEY, "staff-jwt-v1")
Every /admin/{slug}/... call: authenticate -> load user from DB -> tenant must match slug -> role check
```
- Roles are ranked staff < admin < owner (`app/api/auth.py: require_role`). The role inside the token is
  never trusted: the user row is re-read per request, so deactivation and role changes apply at once.
- The `pv` claim fingerprints the password hash, so a password change or reset invalidates old tokens.
- A user of institution A asking for institution B gets 404 (same as an unknown institution).
- Admins manage staff only; owners manage everyone; nobody edits themselves; the last active owner
  cannot be demoted, deactivated or deleted.
- `X-Admin-Key` is accepted only when `APP_ENV=dev` and acts as an owner. Remove it before production.
- Logout is client-side (discard the tokens). There is no server-side token revocation list; tokens
  die by expiry, deactivation or password change. Add one if you need instant per-token revocation.
- Login rate limits are in-process (one server). Move to Redis with several workers.

## Staff dashboard (Phase 8b)
- React + Vite single-page app in `frontend/dashboard`, built to `dist/` and mounted by FastAPI at
  `/dashboard/` (`app/api/dashboard.py`). One origin means no CORS configuration for staff traffic.
- Routing uses the URL hash (`/dashboard/#/sources`), so the server needs no catch-all route.
- Auth: access token (30 min) kept in memory, refresh token in `sessionStorage`. On a 401 the client
  refreshes once (parallel requests share one refresh) and retries, otherwise signs out.
  Trade-off: any script running in the page could read the tokens, which is why the dashboard is
  served with a Content-Security-Policy that only allows its own files.
- The UI hides what a role cannot do, but the server enforces every permission (never trust the UI).
- Source links from chat answers are only rendered as links when they start with http(s).

## Chat widget and hosted page (Phase 9)
- `/chat?key=` serves `frontend/chat` (no build step). `widget.js` adds a launcher bubble and a lazily
  loaded, sandboxed iframe pointing at `/chat?key=...&embed=1`; the iframe asks the host page to close
  through `postMessage` (checked for origin AND source window).
- Who may embed the chat is enforced by the browser: `Content-Security-Policy: frame-ancestors` is
  built per request from the tenant's allowed websites (`app/api/routes/pages.py`). Only values that
  look like an origin are ever put in the header.
- API calls made from inside the iframe carry the bot host's own Origin. They are accepted when it
  equals `PUBLIC_BASE_URL` (dev mode also accepts localhost). We deliberately do not trust the Host
  header for this, which would let an attacker's domain pointed at the server pass the check.
- Remaining limit: Origin checks stop other websites in browsers; a script can still forge the header,
  which is why the per-IP and per-session rate limits exist.

## Deployment (Phase 11)
```
docker compose up -d --build
  db   pgvector/pgvector:pg16   127.0.0.1:5433 -> 5432     volume pgdata
  app  Dockerfile               127.0.0.1:8000 -> 8000     volume uploads (/app/data/uploads)
       CMD: alembic upgrade head && uvicorn app.main:app
  worker (profile "worker")     python -m scripts.worker
  tunnel-quick (profile "tunnel") / tunnel-named (profile "tunnel-named")   cloudflared -> http://app:8000
Ollama stays on the Windows host: app -> http://host.docker.internal:11434
```
- The Dockerfile is multi-stage: Node builds the dashboard (`frontend/dashboard/dist` is not needed in
  git or on the host), then a slim Python image runs as a non-root user. Migrations run on every start.
- Compose overrides `DATABASE_URL`, `OLLAMA_BASE_URL` and `UPLOAD_DIR` (they differ inside Docker);
  everything else comes from `.env`. The project name is pinned to `admission-bot` so the existing
  `admission-bot_pgdata` volume keeps working.
- Behind a proxy every request comes from the proxy's address. With `TRUST_FORWARDED_FOR=true` the
  rate limits use `CF-Connecting-IP`, else the LAST `X-Forwarded-For` entry (the one our proxy added;
  the first entry is chosen by the visitor). This is only safe because the app port is bound to
  127.0.0.1, so nothing except the tunnel can send those headers.
- `scripts/tunnel.ps1` refuses to open a tunnel unless `.env` has `APP_ENV=prod` (dev mode accepts the
  shared `X-Admin-Key`).
- Quick tunnels do not support server-sent events, so `frontend/chat/assets/chat.js` falls back to the
  non-streaming `/chat` endpoint when the stream returns nothing at all. It never retries after a
  stream that broke half way (the question was already processed).
