# Usage guide (step by step, per feature)

Hands-on commands for every feature, in the order they were built. For a project overview start with
the [README](../README.md); for putting the demo on the internet see [DEPLOY.md](DEPLOY.md).
If you cloned the project from GitHub, `frontend/dashboard/dist` is not in the repository (it is git-ignored):
build it once with `cd frontend\dashboard; npm ci; npm run build`, or just use Docker, which builds it for you.

These commands run the app **on your computer** (Python virtual environment). To run it in Docker
instead, follow the README quick start.

## Local setup (without Docker for the app)

```powershell
# 1. Models (16 GB RAM, CPU is fine)
ollama pull llama3.2:3b
ollama pull bge-m3

# 2. Python environment
python -m venv .venv
.venv\Scripts\Activate.ps1          # if blocked: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
pip install -r requirements.txt -r requirements-dev.txt

# 3. Config
copy .env.example .env

# 4. Database
docker compose up -d
alembic upgrade head

# 5. Verify
python -m scripts.check_ollama      # LLM + embeddings
pytest                              # unit tests
python -m scripts.seed_demo         # demo tenant + owner (prints site key + password)

# 6. Run
uvicorn app.main:app --reload
```

Open http://localhost:8000/docs, then try:
- `GET /health/ready` should show `database: true, llm: true`
- `GET /api/v1/public/<site_key>/config` (use the key printed by the seed script)

## Phase 2: load the demo knowledge base

```powershell
pip install -r requirements.txt          # new dependencies
alembic upgrade head                     # creates the chunks table (pgvector)
python -m scripts.ingest_folder          # ingests data/institutions/demo_college/*
python -m scripts.search "what is the hostel fee for a double room"
```

Or use the API. In Swagger UI (http://localhost:8000/docs) click **Authorize**, paste your
`ADMIN_API_KEY`, then try the upload and search endpoints. Or use curl:

```powershell
curl.exe -X POST "http://localhost:8000/api/v1/admin/demo-college/sources/upload" `
  -H "X-Admin-Key: YOUR_KEY" -F "file=@data/institutions/demo_college/02_fee_structure.md"
curl.exe "http://localhost:8000/api/v1/admin/demo-college/sources" -H "X-Admin-Key: YOUR_KEY"
```

`X-Admin-Key` is a temporary stand-in for real staff login (JWT, Phase 8).

Real-Postgres tests: `$env:PG_TEST_URL="postgresql+psycopg://admission:admission@localhost:5433/admission_test"`
then `pytest` (create the `admission_test` database first; see docs/ARCHITECTURE.md).

## Phase 3: hybrid search and grounded answers

No migration or re-ingestion needed. Try:

```powershell
python -m scripts.search "do I need a migration certificate" --mode vector   # meaning only
python -m scripts.search "do I need a migration certificate"                 # hybrid (default)
python -m scripts.ask "How much refund do I get if I withdraw on 20 July 2027?"
python -m scripts.ask "What is the average placement package?" --show-context
python -m scripts.eval_retrieval                # retrieval quality + threshold sweep (~1 min)
python -m scripts.eval_retrieval --answers      # also grades LLM answers on 33 questions (slow)
```

API: `POST /api/v1/admin/{tenant}/ask` (full pipeline) and `/search` with `mode` =
`hybrid` | `vector` | `keyword`. Tuning knobs (all optional, in `.env`): `RETRIEVAL_K`,
`MIN_VECTOR_SCORE`, `MIN_KEYWORD_COVERAGE`, `ANSWER_TEMPERATURE`.

## Phase 4: public chat (no login)

```powershell
pip install -r requirements.txt      # unchanged, safe to run
docker compose up -d
uvicorn app.main:app --reload
```

Open **http://localhost:8000/chat?key=YOUR_SITE_KEY** (`/demo?key=...` still works) (the `pk_...` key printed by `seed_demo`)
and chat. Answers stream in word by word, the conversation survives a page refresh, and when the
bot cannot answer a "Talk to a person" button collects an email or phone number.

Public API (no login), all under `/api/v1/public/{site_key}`:

| Endpoint | Purpose |
|---|---|
| `POST /chat` | one question, one complete answer (omit `session_token` to start) |
| `POST /chat/stream` | same, streamed as server-sent events: `meta`, `token`..., `done` / `error` |
| `GET /history` | restore a conversation (header `X-Session-Token`) |
| `POST /escalate` | applicant asks a human to follow up (header `X-Session-Token`) |

Staff (temporary `X-Admin-Key`): `GET /api/v1/admin/{tenant}/conversations?escalated=true`,
`/conversations/{id}`, and `/unanswered` (questions the bot declined = documents to add).

Protections: signed expiring session tokens, per-institution allowed origins, per-IP and
per-session rate limits, 500-character messages, 40 messages per conversation, and at most
2 parallel LLM generations. Outside dev mode the app refuses to start with the default
`SECRET_KEY`; set a long random one in `.env` (changing it signs everyone out).

## Phase 5: website scraper

Staff can add their institution's website; it is crawled, chunked, embedded and answered from
like any document, and chat answers link back to the page they came from.

```powershell
# Terminal 1: the fictional demo college website (has an open house date, a robots-blocked
# private page, a noindex draft and an off-site link)
python -m scripts.serve_demo_site

# Terminal 2: crawl it into the demo tenant (dev-only flags: localhost + skip ownership proof)
python -m scripts.add_website --url http://localhost:9000 --allow-private --skip-verification
```
Then open the chat page and ask **"When is the open house?"**: the answer cites the page as a
clickable link. Questions about the private or draft pages must stay unanswered.

Real websites: prove ownership first (`POST /domains`, put the token in
`/.well-known/admissionbot-verify.txt` or a `<meta name="admissionbot-verification">` tag, then
`POST /domains/verify`), then `POST /sources/website`. `POST /sources/{id}/resync` re-crawls now.
Only changed pages are re-embedded. Run `python -m scripts.worker` for automatic refreshes
(every `refresh_hours`, default 24). To let the worker re-crawl the local demo site set
`$env:SCRAPE_ALLOW_PRIVATE_HOSTS="true"` first; never enable that on a public server.

The crawler obeys robots.txt and noindex, crawls one site only, waits between requests and
refuses private/internal addresses (SSRF protection). If the database is down the API now
answers 503 with a clear message instead of hanging.

## Phase 8a: staff login and roles (backend)

Staff now sign in with email + password and get a JWT (30 min) plus a refresh token (7 days).
Roles: **staff** (read conversations, unanswered questions, sources), **admin** (+ upload/delete
sources, websites, domains, bot settings, manage staff) and **owner** (+ manage admins/owners,
rename the institution). The dev-only `X-Admin-Key` header still works while `APP_ENV=dev`.

```powershell
# Forgot the owner password from seed_demo? Set a new one (it is asked without echo):
python -m scripts.set_password --email admin@demo-college.test

# Log in (PowerShell): the response has access_token, refresh_token, user, tenant
$body = '{"email":"admin@demo-college.test","password":"YOUR-PASSWORD"}'
$r = Invoke-RestMethod -Method Post -Uri http://localhost:8000/api/v1/auth/login -ContentType "application/json" -Body $body
$h = @{ Authorization = "Bearer $($r.access_token)" }
Invoke-RestMethod -Headers $h http://localhost:8000/api/v1/admin/demo-college/sources
```
Endpoints: `POST /auth/login`, `/auth/refresh`, `GET /auth/me`, `POST /auth/change-password`,
`GET|POST|PATCH|DELETE /admin/{slug}/users`, `GET|PUT /admin/{slug}/settings`. Open
http://localhost:8000/docs and use **Authorize** to try them in the browser.
Changing a password signs out all older logins. Outside dev mode set a strong `SECRET_KEY`.

## Phase 8b: staff dashboard

A React dashboard for institution staff, served by the same app (no second server, no Node needed
to use it; the built files are included in `frontend/dashboard/dist`).

```powershell
uvicorn app.main:app --reload
```
Open **http://localhost:8000/dashboard/** and sign in with your staff account. Pages:

| Page | Who | What |
|---|---|---|
| Sources | staff read, admin+ change | upload documents, see status (auto-refreshes while processing), crawl report, re-crawl, delete |
| Websites | admin+ | add a domain, prove ownership (token file or meta tag), then crawl it |
| Conversations | staff | every chat, filter "asked for a person", full transcript with source links |
| Unanswered | staff | questions the bot declined = what documents to add next |
| Settings | staff read, admin+ edit | bot name, greeting, admissions email, languages, allowed websites; owners can rename |
| Staff | admin+ | create people, change roles (owner), disable/enable, delete |
| My account | everyone | change your password (signs out other devices) |

The sign-in token lives in memory and a refresh token in the browser tab only (closing the tab
signs you out). The page is served with a strict Content-Security-Policy.

Developing the dashboard itself (needs Node 20+; the free download is at https://nodejs.org):
```powershell
cd frontend\dashboard
npm ci                 # install exactly what package-lock.json says
npm run dev            # http://localhost:5173/dashboard/ (proxies /api to port 8000)
npm test               # 46 tests (dashboard, widget, chat page)
npm run build          # rebuilds frontend/dashboard/dist for the app to serve
```

## Phase 9: chat widget and hosted chat page

**Hosted page:** `http://localhost:8000/chat?key=YOUR_SITE_KEY`: a full-page chat you can link to.

**Widget:** one line on an institution's own website adds a chat bubble:
```html
<script src="https://YOUR-BOT-HOST/widget.js" data-key="pk_..." defer></script>
```
Optional attributes: `data-position="left"`, `data-color="#2f5bea"`, `data-label="Chat with us"`,
`data-open="true"`. The dashboard (Settings) shows this exact snippet for your institution.

Try it locally with the fictional college site (it now has a `--widget-key` option):
```powershell
python -m scripts.serve_demo_site --widget-key pk_QD2QKVG7Sxo34sxWellAfjEV
```
Open http://localhost:9000 and click the bubble in the corner.

How it stays safe:
- The chat runs in an **iframe** from the bot host, so the college's CSS and scripts cannot touch it.
- The hosted page is sent with `frame-ancestors` built from the institution's "allowed websites"
  (Dashboard > Settings), so **other websites cannot embed it**. The browser enforces this.
- The chat page and the widget use no inline scripts or styles (works under strict site CSPs).
- **Production:** set `PUBLIC_BASE_URL=https://your-bot-host` in `.env`, otherwise the iframe's API
  calls are refused (they come from the bot host itself, which is not in the institution's list).
