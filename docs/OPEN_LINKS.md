# How to open the chatbot and every other page

Everything below assumes the app is running (README quick start: `docker compose up -d`) and that
you use the `pk_...` **site key** printed by `python -m scripts.seed_demo`. Forgot it? Sign in to the
dashboard, open **Settings**: the embed snippet there contains your key.

| What | Address (replace `pk_...`) | Who uses it |
|---|---|---|
| **Chatbot (visitor page)** | http://localhost:8000/chat?key=pk_... | applicants |
| Same page, compact/embed look | http://localhost:8000/chat?key=pk_...&embed=1 | what the website bubble shows |
| Custom colour | add `&accent=0d8079` (6 hex digits, no #) | optional |
| **Staff dashboard** | http://localhost:8000/dashboard/ | staff (email + password from seed_demo) |
| API documentation | http://localhost:8000/docs | developers |
| Health check | http://localhost:8000/health/ready | you (should show database + llm true) |
| Website bubble demo | `python -m scripts.serve_demo_site --widget-key pk_...` then http://localhost:9000 | to show the widget on a college site |

## Checklist when a page does not open
1. Docker Desktop is running (`docker compose ps` shows `admission-db` and `admission-app` Up).
2. Ollama is running (`ollama list` shows llama3.2:3b and bge-m3).
3. Address has `?key=pk_...` (without it the chat says so).
4. Port 8000 busy? Set `APP_PORT` in `.env`.

## Open it on your phone (same Wi-Fi)
1. Find your PC address: `ipconfig` -> IPv4, for example 192.168.1.5.
2. In `.env` add `PUBLIC_BASE_URL=http://192.168.1.5:8000`, then `docker compose up -d`.
3. Allow port 8000 in Windows Firewall when asked.
4. On the phone open http://192.168.1.5:8000/chat?key=pk_...

## Show it to someone anywhere
`.\scripts\tunnel.ps1` gives a public https address (see DEPLOY.md). Quick tunnels do not stream
answers; the chat page automatically falls back to a complete answer.

## What the chat page can do now
- Sidebar: **New chat**, search, recent chats of this browser tab, Apply now, Talk to a person, theme (Auto/Light/Dark).
- Recent chats live only in the browser tab (privacy-first: no login, nothing extra stored on the server).
  Staff still see every conversation in the dashboard.
- Answers support Markdown (lists, tables, code blocks), each has a **Copy** button.
- Enter sends, Shift+Enter makes a new line.

## Design notes
- Colours (chat and dashboard): teal #12808f sidebar, yellow #f6b01e main buttons, white content, dark theme included.
- Fonts: Inter (text) and Lora (headings), open source, bundled in `frontend/chat/assets/fonts` with their licences. The pages allow fonts only from the app itself (`font-src 'self'`).
- Text size scales smoothly from phones to ultrawide screens.
- The college's name is not printed on the chat page or in the dashboard sidebar. Set the real name
  (used in answers) and the welcome message in the dashboard: **Settings > Institution name / Welcome message**.
