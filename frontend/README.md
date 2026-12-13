# Frontend

- `chat/`      hosted visitor chat page, served at /chat (and /demo); plain HTML/CSS/JS, no build step.
               Sidebar + white chat area on desktop, a slide-in menu on phones. Light theme only.
               No inline scripts or styles and no external fonts: the page runs under a strict CSP.
- `widget/`    `widget.js`, the one-line loader that adds a chat bubble to any website (served at /widget.js)
- `dashboard/` staff dashboard: React + Vite, served at /dashboard/ (see the main README)
