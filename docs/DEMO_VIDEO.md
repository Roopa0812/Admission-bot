# Demo video: shot list (target 3 minutes)

**Goal:** someone who has never heard of the project understands, in three minutes, what it does,
that it is trustworthy (sources, "I don't know", handover to a person), and that you built it end to end.
**Where it lives:** upload as *unlisted* on YouTube and link it at the top of the README and on your CV / LinkedIn.

## Setup

- Free recording: **OBS Studio** (obsproject.com) or the built-in **Xbox Game Bar** (Win + G, then the record button).
- 1920x1080, browser zoom 110-125 %, a clean browser profile (no bookmarks, no other tabs), notifications off (Windows: Do Not Disturb).
- Never show `.env`, passwords or the terminal while a password prints. The `pk_` site key is public and fine.
- Do the warm-up question first (see DEMO_SCRIPT.md). Record the screen and your voice together, in short takes, one per row below.
- Answers take 20-40 s. Cut the waiting in editing (free: **Clipchamp** on Windows, or DaVinci Resolve) and put a small
  on-screen label **"answer time shortened"** so nobody feels misled.

## Shot list

| # | Time | On screen | Say (one idea per sentence) |
|---|---|---|---|
| 1 | 0:00-0:15 | Title card: project name, your name, "local LLM - RAG - free tools" | "Admissions offices answer the same questions all day. I built a chatbot that answers them from the college's own documents, and never invents an answer." |
| 2 | 0:15-0:50 | Chat page. Ask the hostel fee question. Answer streams in; hover/zoom on the Sources line | "It searches the college's documents, answers in plain language, and shows exactly where the answer came from." |
| 3 | 0:50-1:10 | Ask "When is the open house?"; click the source link to the website page | "It can also read the college's website, politely and safely, and links back to the page." |
| 4 | 1:10-1:40 | Ask the placement-package question; polite refusal; click Talk to a person, enter an email | "If the answer is not in the documents, it says so and offers a human. No made-up numbers." |
| 5 | 1:40-2:20 | Dashboard: Unanswered (placement question is there), Conversations, Sources, Settings with the embed snippet | "Staff see what the bot could not answer, which tells them what to document next, and every conversation with its sources." |
| 6 | 2:20-2:40 | http://localhost:9000, click the chat bubble, one quick question | "One line of code adds it to the college's own website. It runs in an isolated frame." |
| 7 | 2:40-3:00 | The README architecture diagram, then a terminal with `docker compose ps` (healthy) and the green CI badge | "Everything runs locally with Ollama and Postgres in Docker: private and free. FastAPI, React, hybrid retrieval, 320 automated tests and CI. Code is on GitHub." |

## After recording

- [ ] Captions (YouTube auto-captions, then fix the technical words).
- [ ] Thumbnail: the chat answering with its sources, large readable text.
- [ ] Title: "AI Admission Chatbot: local LLM + RAG with citations (FastAPI, Postgres, Docker)".
- [ ] Description: what it is, the tech list, the GitHub link, "all free tools", chapters from the table above.
- [ ] Put the video link in the README and on your CV, LinkedIn and portfolio.

## Optional 8-minute "deep dive" cut

Add after shot 7: hybrid retrieval (vector + BM25 + reciprocal rank fusion), the "gate" before the LLM,
tenant isolation, why the widget is an iframe with per-college `frame-ancestors`, and the eval script
(`python -m scripts.eval_retrieval`) with its results on screen.
