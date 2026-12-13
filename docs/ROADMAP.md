# Roadmap

- [x] **Phase 0** Setup: repo, Docker Postgres + pgvector, Ollama, LLM provider layer, CI
- [x] **Phase 1** Multi-tenant data model, migrations, seed script, public widget-config endpoint
- [x] **Phase 2** Document ingestion: upload, parse (PDF/DOCX/CSV/TXT/MD), chunk, embed, store in pgvector, vector search
- [x] **Phase 3** RAG core: hybrid retrieval (BM25 + vectors, RRF), grounded answers with citations, escalation, eval set
- [x] **Phase 4** Public chat API: anonymous sessions, signed tokens, origin allow-list, rate limits, streaming, memory, human handoff
- [x] **Phase 5** Website scraper: safe crawler (robots, SSRF guard), domain verification, incremental re-crawl, scheduler worker, citation links
- [x] **Phase 6** Database connector: approved read-only queries chosen by a router (rules + model), answered from fixed templates with row-level security per tenant (see docs/PHASE6.md to PHASE6_STEP4.md, PHASE6_FIX4.md)
- [x] **Phase 7** Guided application form and document checklist
- [x] **Phase 8a** Staff login (JWT + refresh), roles owner/admin/staff, user management, bot settings API
- [x] **Phase 8b** React dashboard (sources, websites, conversations, unanswered questions, settings, staff accounts), served at /dashboard/
- [x] **Phase 9** embeddable one-script-tag chat widget + hosted public chat page
- [x] **Phase 10** Hindi + English answers (Hindi found by script; Tamil is not supported), "talk to someone" shortcut, staff Analytics page (see docs/PHASE10.md, docs/PHASE10_ANALYTICS.md)
- [x] **Phase 11** Docker (app + database), Cloudflare Tunnel guide, CI with Docker smoke test, README, demo script (the demo video was dropped)
