# Running it in Docker and showing it to the world (Cloudflare Tunnel)

There is no free host that can run this app: the embedding model (bge-m3) needs about 2 GB of RAM
and the chat model needs a CPU for tens of seconds per answer. So the plan is: **everything runs on
your laptop in Docker, and a free Cloudflare Tunnel gives it a public https address** for demos,
interviews and the video.

```
visitor's browser --https--> Cloudflare --tunnel--> [ cloudflared container ] --> [ app container :8000 ] --> [ db container ]
                                                                                          |
                                                                      host.docker.internal:11434
                                                                                          v
                                                                            Ollama (on Windows)
```

## What to expect (read once)

- Your laptop must be on, awake, online, with Docker Desktop and the Ollama app running.
- Answers still take 20-40 seconds (CPU). Visitors see a "searching..." message while they wait.
- A **quick tunnel** needs no account and no domain, but: the address (like
  `https://random-words.trycloudflare.com`) is **new every time**, there is no uptime guarantee,
  and Cloudflare says quick tunnels **do not support server-sent events (streaming)**
  ([Cloudflare docs](https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/)).
  The chat page handles this: if streaming gets nothing back it asks again the plain way, so the
  answer appears all at once instead of word by word. Step 6 shows you which one you get.
- For a permanent address you need a (cheap) domain on a free Cloudflare account: see "Permanent
  address" at the end.

## 1. Start Docker, Ollama and the models

1. Start **Docker Desktop** and wait until it says *Engine running*.
2. Start the **Ollama** app (tray icon). Models pulled once: `ollama pull llama3.2:3b` and `ollama pull bge-m3`.
3. If you run `uvicorn` in another terminal, stop it (Ctrl+C): Docker needs port 8000.
   (Check: `Get-NetTCPConnection -LocalPort 8000 -ErrorAction SilentlyContinue` should print nothing.)

## 2. Put the app in production mode (do this before anything goes on the internet)

Open `.env` (in the project folder) and set:

```
APP_ENV=prod
SECRET_KEY=<long random text>
```

Create the random text in PowerShell (copy the single line it prints):

```powershell
$b = New-Object byte[] 48; [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b); [Convert]::ToBase64String($b).Replace('+','-').Replace('/','_').TrimEnd('=')
```

Why this matters: in dev mode the shared `ADMIN_API_KEY` from `.env.example` works as an owner
password, and your demo address would be public. In prod mode that key is ignored, the app refuses
to start with a placeholder `SECRET_KEY` (anything containing `change-me`) or one shorter than 32
characters, and `scripts/tunnel.ps1` refuses to open a tunnel unless
`APP_ENV=prod`. Changing `SECRET_KEY` signs everyone out (dashboard logins too). Edit `.env` with
Notepad or VS Code and keep the lines as plain `NAME=value` (no spaces around `=`).

## 3. Start everything and check it

```powershell
docker compose up -d --build
docker compose ps
```

The first build takes several minutes (it downloads images and builds the dashboard inside Docker;
you do not need Node.js). Success: `docker compose ps` shows `admission-db` and `admission-app` as
**healthy**. Then:

```powershell
docker compose exec app python -m scripts.check_ollama
```

Success: three lines starting with `OK:` (Ollama reachable, chat model replied, embeddings work).
Your existing database (demo college, sources, staff) is kept: the compose file keeps the same
project and volume names.

**If it says it cannot reach Ollama** (the container reaches Windows through `host.docker.internal`):
1. Make sure the Ollama app is running (`ollama list` works in PowerShell).
2. Allow Ollama to listen for Docker too: Windows Start menu > "Edit environment variables for your
   account" > New: name `OLLAMA_HOST`, value `0.0.0.0` > OK, then quit Ollama from the tray and start it again.
3. If Windows Firewall asks about Ollama, allow it on **private** networks.
4. Run the check again. Still failing? Send me the output of
   `docker compose exec app python -c "import urllib.request as u; print(u.urlopen('http://host.docker.internal:11434').read())"`.

## 4. Open the tunnel

```powershell
.\scripts\tunnel.ps1
```

(If Windows blocks the script: `powershell -ExecutionPolicy Bypass -File .\scripts\tunnel.ps1`.)
It starts the tunnel, waits for the address, restarts the app so it accepts that address, and
prints three lines: the dashboard, the chat page and the widget tag. Success: it prints `READY.`

Stop it any time with `.\scripts\tunnel.ps1 -Stop`. Starting again gives a **new** address.

## 5. Try it from outside

1. Open `https://<your-address>/dashboard/` and sign in with your staff account.
2. Open `https://<your-address>/chat?key=YOUR_SITE_KEY` (the `pk_...` key is in Dashboard > Settings).
3. Open the chat page on your phone with mobile data (Wi-Fi off). That is the real "someone else" test.

### Show the chat bubble on the fake college website

The widget only appears on websites the institution has allowed. In **Dashboard > Settings >
Allowed websites** add `http://localhost:9000` and save. Then:

```powershell
python -m scripts.serve_demo_site --widget-key YOUR_SITE_KEY --widget-host https://<your-address>
```

Open http://localhost:9000 and click the bubble.

## 6. Streaming check (which behaviour did you get?)

Ask any question in the chat page and watch:
- words appear one by one: streaming works through your tunnel;
- "Thinking... this can take up to a minute." and then the whole answer at once: Cloudflare did
  not stream it and the page used the plain fallback. Fine for a demo; mention it if you record a video.

To look at the raw stream (optional):

```powershell
'{"message":"What is the hostel fee for a double room?"}' | Out-File -Encoding ascii body.json
curl.exe -N -H "Content-Type: application/json" --data-binary "@body.json" "https://<your-address>/api/v1/public/YOUR_SITE_KEY/chat/stream"
Remove-Item body.json
```

Lines starting `event: token` arriving one by one = streaming. All lines at the end = buffered.

## 7. Security notes

- The app container only listens on `127.0.0.1:8000` and the database on `127.0.0.1:5433`, so
  other computers on your Wi-Fi cannot reach them; only the tunnel (and you) can.
- Rate limits count the visitor's real address (`CF-Connecting-IP`), so one noisy visitor cannot
  lock everybody out. That header is only trusted because nothing but the tunnel can reach the app.
- Anyone with the address can open the chat and the dashboard **login page**. Staff passwords are
  bcrypt-hashed, login attempts are rate limited, and every staff API checks role and institution.
  Use a strong password for the demo owner (`python -m scripts.set_password --email ...`).
- Don't leave the tunnel running when you are not demoing: `.\scripts\tunnel.ps1 -Stop`.
- Visitors' questions are stored (so staff can review them) on your laptop. Tell people so if you share the link.

## Optional: website re-crawl worker

```powershell
docker compose --profile worker up -d
```

Re-crawls websites that are due (every 24 h by default). It cannot crawl the fake college site on
`localhost:9000` (private addresses are blocked on purpose); crawl that one from Windows once with
`python -m scripts.add_website --url http://localhost:9000 --allow-private --skip-verification`.

## Permanent address (needs a domain)

A free Cloudflare account plus any domain you add to it (domains cost a few dollars a year; none of
this is required for the quick tunnel):

1. In the Cloudflare dashboard open **Zero Trust > Networks > Tunnels > Create a tunnel** (type
   *Cloudflared*), name it, and copy the **token** it shows.
2. Add a **public hostname** (for example `bot.yourdomain.com`) with service **HTTP** and URL `app:8000`.
3. In `.env` add `TUNNEL_TOKEN=<the token>` and `PUBLIC_BASE_URL=https://bot.yourdomain.com`.
4. `docker compose --profile tunnel-named up -d` (the app restarts with the new `PUBLIC_BASE_URL`).

Named tunnels do not have the quick-tunnel streaming limitation. This path was written from
Cloudflare's documentation and has not been run against a real account.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `tunnel.ps1` says "not in production mode" | Step 2: set `APP_ENV=prod` and `SECRET_KEY` in `.env`. |
| App container keeps restarting | `docker compose logs app`. "SECRET_KEY is still a placeholder" or "too short" = step 2 (the message says which). "connection refused" for the database = wait, or `docker compose up -d db`. |
| Chat says "This website is not allowed to use this chat" (403) | `PUBLIC_BASE_URL` does not match the tunnel address (the script sets it; run it again after a restart) or the embedding site is missing from Allowed websites. |
| Port 8000 already in use | Stop `uvicorn` on Windows, or set `APP_PORT=8001` in `.env` (and use that port locally). |
| Answers fail but the page loads | Ollama: step 3 (`check_ollama`). |
| "Too many requests" | Per-visitor limit (30/min per address, 10/min per chat). Wait a minute. |
| New address after every start | Normal for quick tunnels. Use a named tunnel for a fixed one. |
| `docker compose` complains about `env_file` / `required` | Update Docker Desktop (needs Compose 2.24 or newer). |
