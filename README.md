# AI-Powered Admission Chatbot

[![CI](../../actions/workflows/ci.yml/badge.svg)](../../actions/workflows/ci.yml)

A chatbot that answers admission questions using **the college's own documents and website**.
The AI runs on your own computer with [Ollama](https://ollama.com), so questions are not sent to a
cloud AI service. Built with free tools only.

- **Students and parents** ask questions, with no login.
- **Admission staff** use a dashboard to add information and follow up.

> The screenshots show a student demo built on public Sai University information. It is **not** an
> official Sai University service. That data is not in this repository: a fresh copy starts with a
> fictional "Demo College".

## Screenshots

| Chat with sources | Talk to a person |
|---|---|
| ![Chat answering with sources](docs/screenshots/01-chat-answer.png) | ![Handoff form](docs/screenshots/02-chat-handoff.png) |
| **Unanswered questions** | **Analytics** |
| ![Unanswered questions](docs/screenshots/05-dashboard-unanswered.png) | ![Analytics](docs/screenshots/08-dashboard-analytics.png) |

## How it works

1. Staff upload documents or add the college website.
2. A student asks a question.
3. The app searches that material for the most relevant passages.
4. The AI model writes an answer from those passages and shows its sources.
5. If it cannot find the answer, it offers to connect the student to a person.
6. Staff see the unanswered question and add the missing information.

```mermaid
flowchart LR
  S[Student] --> C[Chat page or website bubble]
  T[Staff] --> D[Dashboard]
  C --> A[FastAPI app]
  D --> A
  A --> DB[(Postgres + pgvector)]
  A --> O[Ollama on your computer]
```

## Features

**For students**
- Answers in English or Hindi, with sources
- "Talk to a person" when the bot cannot help
- Step-by-step application form with a consent screen and a document checklist

**For staff**
- Upload PDF, DOCX, CSV, TXT or MD files, or add a website
- Read conversations and unanswered questions
- Review applications and export them as CSV
- Analytics by topic and answer type
- Owner, admin and staff roles

**Under the hood**
- Search by meaning and by exact words (vector search + BM25)
- Safe website crawler that respects `robots.txt`
- Each institution's data is kept separate
- Optional read-only database answers for fees, seats, dates and hostel charges
  (off until you set it up)

## Run it on your computer (Windows)

**You need:** [Git](https://git-scm.com/download/win),
[Docker Desktop](https://www.docker.com/products/docker-desktop/) and
[Ollama](https://ollama.com/download). 16 GB of RAM is recommended. Python and Node.js are not
needed to run the app. Start Docker Desktop and Ollama first.

```powershell
# 1. Get the code
git clone https://github.com/Roopa0812/Admission-bot.git
cd Admission-bot

# 2. Download the AI models (only once)
ollama pull llama3.2:3b
ollama pull bge-m3

# 3. Create your settings file
copy .env.example .env

# 4. Build and start (the first time takes a few minutes)
docker compose up -d --build

# 5. Check the app can reach Ollama (expect 3 lines starting with OK)
docker compose exec app python -m scripts.check_ollama

# 6. Create the demo college and load its documents
docker compose exec app python -m scripts.seed_demo
docker compose exec app python -m scripts.ingest_folder
```

Step 6 prints an owner **email and password** (save them) and a **site key** that starts with `pk_`.

| Open | Address |
|---|---|
| Chat | `http://localhost:8000/chat?key=YOUR_SITE_KEY` |
| Staff dashboard | `http://localhost:8000/dashboard/` |
| API docs | `http://localhost:8000/docs` |

Try asking: *"What is the hostel fee for a double sharing room?"*

To stop the app: `docker compose down` (your data is kept).

## Share it with others

`.\scripts\tunnel.ps1` creates a free public link while your computer is on. It needs production
settings first, so follow [docs/DEPLOY.md](docs/DEPLOY.md). Stop it with
`.\scripts\tunnel.ps1 -Stop`.

To put the chat bubble on a college website, copy the one-line code from **Dashboard > Settings**.

## Common problems

| Problem | What to do |
|---|---|
| Chat says the assistant is busy | Wait a minute and ask once. Only 2 answers are generated at a time. |
| Chat says it is unavailable | Check that Docker Desktop and Ollama are running. |
| `check_ollama` fails | See the Ollama steps in [docs/DEPLOY.md](docs/DEPLOY.md). |
| Port 8000 or 5433 is busy | Close the program using it, or set `APP_PORT` in `.env` for port 8000. |
| Replies are slow | Normal without a graphics card. |

## Tech stack

FastAPI, SQLAlchemy, Alembic, Postgres with pgvector, Ollama (`llama3.2:3b` and `bge-m3`), React,
Docker and GitHub Actions.

## Tests

```powershell
pip install -r requirements.txt -r requirements-dev.txt
ruff check .
pytest                                  # 933 tests; Postgres ones are skipped without Postgres
cd frontend\dashboard; npm ci; npm test # 102 tests
```

## Limitations

- Without a graphics card, answers can take 20-40 seconds.
- A small AI model can miss details, so check important facts in the sources.
- Hindi answer quality has not been measured. Tamil is not supported.
- There is no signup page or command for adding a second institution yet.
- Websites that only load with JavaScript cannot be crawled.
- Application form data is not encrypted field by field.
- Built for a single server, and not yet tried with real users.

## More documentation

- [Project overview](docs/PROJECT_OVERVIEW.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Usage and development](docs/USAGE.md)
- [Deployment](docs/DEPLOY.md)
- [Application form](docs/APPLICATIONS.md)
- [Demo script](docs/DEMO_SCRIPT.md)
- [Roadmap](docs/ROADMAP.md)
