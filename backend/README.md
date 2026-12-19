# SuJu backend (Phase 1 tracker core + Phase 2 web dashboard)

Reads Claude Code's local logs, works out what each message cost from a versioned price
file, saves the numbers in SQLite, and prints "spent today". Phase 2 adds a local web
dashboard and API (FastAPI): see section 7 onwards.

**Privacy:** only token counts, model names, message/session ids, timestamps and the
Claude Code project folder name are stored. Prompt and response text is never stored
or printed. `~/.claude` is only ever read, never written.

## 1. One-time setup

```bash
cd ~/Desktop/Jun_proj/api_monitor/backend
/opt/anaconda3/bin/python3.13 -m venv .venv          # create the virtual environment
.venv/bin/pip install -r requirements-dev.txt         # app packages + pytest + ruff
```

Always use `.venv/bin/python` (or `source .venv/bin/activate` first). Conda's
`python` is a different interpreter and doesn't have these packages.

## 2. Commands

Run these from the `backend/` folder:

```bash
.venv/bin/python -m app.cli import                   # one-shot import of all Claude Code logs
.venv/bin/python -m app.cli today                    # "spent today": by model, tokens by kind, cache savings
.venv/bin/python -m app.cli today --date 2026-12-11  # another day (your local calendar day)
.venv/bin/python -m app.cli watch                    # catch up, then print each new message's cost live (Ctrl+C stops)
.venv/bin/python -m app.cli reprice                  # after adding a missing model to prices.yaml
.venv/bin/python -m app.cli reprice --all            # re-price every stored event
```

You can run `import` as often as you like. It remembers how far it read each file
(table `ingest_files`), and it deduplicates by message id, so nothing is counted twice.

## 3. Where things live

| What | Where | Change it with |
|---|---|---|
| Database (SQLite) | `~/.suju/suju.db` (outside the repo, because it is personal data) | `SUJU_DB_PATH` |
| Claude Code logs (read-only) | `~/.claude/projects/**/*.jsonl` (sub-agent transcripts included) | `SUJU_CLAUDE_PROJECTS_DIR` |
| Prices | `backend/config/prices.yaml` | `SUJU_PRICES_FILE` |

Set these as environment variables or in `backend/.env` (copy `.env.example`). Use
absolute paths or `~/...`. A relative path is resolved from the folder you run the
command in.

## 4. Prices

`config/prices.yaml` holds Anthropic's first-party API prices per million tokens, copied
from <https://platform.claude.com/docs/en/about-claude/pricing> on 2026-12-12. The
header comment in that file says how to add a new price version. Old events keep the
version they were billed with.

- **Unknown models are never priced at $0.** Their cost is saved as "unknown", and
  `today` prints a warning that lists them. Add the model to `prices.yaml`, then run
  `reprice`.
- The engine handles: 5-minute and 1-hour cache writes, cache reads, fast mode,
  US-only inference (`inference_geo: "us"`, x1.1), the Claude Haiku 5.5 >100k-token
  prompt tier, and web search ($10 per 1,000 searches).
- OpenAI entries are a placeholder for Phase 5.

**Note:** if you use Claude Code through a Claude subscription instead of an API key,
these numbers show what the same usage *would* cost at API prices. They aren't what
you actually paid.

## 5. Tests and lint

```bash
.venv/bin/python -m pytest        # tests use synthetic logs in tests/fixtures/, never your real ones
.venv/bin/ruff check .            # lint
.venv/bin/ruff format .           # auto-format
```

## 6. Code map

```
app/
  config.py                         settings (paths) from env / .env
  cli.py                            `python -m app.cli ...`
  reports.py                        spent_on_day() -> DaySummary (Phase 2 /api/summary can reuse it)
  collectors/claude_code_watcher.py parse lines, dedupe by message id, file offsets, watchfiles loop
  cost/prices.py                    load + validate prices.yaml, model-id normalising, versions
  cost/engine.py                    tokens x price -> USD (pure functions, no database)
  cost/service.py                   price/re-price stored events, copy prices into the DB
  db/models.py                      tables: usage_events, prices, credits, ingest_files
  db/session.py                     SQLite engine + sessions (tables created with create_all for now)
config/prices.yaml                  versioned price table
tests/                              pytest + synthetic .jsonl fixtures
```

---

# Phase 2: web server + dashboard

A FastAPI app on **127.0.0.1 only** with a login, a browser dashboard (overview, per-prompt
table, budget, settings), a JSON API and a live stream for the pet.

## 7. Run it

```bash
cd ~/Desktop/Jun_proj/api_monitor/backend
.venv/bin/pip install -r requirements-dev.txt   # once, after pulling Phase 2
.venv/bin/python -m app.server                   # then open http://127.0.0.1:8765
```

- **First run:** the browser goes to `/setup` ("Create your account"). There is exactly one
  account. After that, `/login`.
- **Change password:** Settings → Change password (other browsers are logged out).
- **Forgot password:** `/login` → "Forgot password?" → "Make a reset code". The code is written
  to `~/.suju/reset_code` (mode 600, only your user can read it; works once, for 10 minutes,
  5 tries). Type it with a new password; every session is logged out. Your data is not touched
  (`app/auth/reset.py`).
- **Reset code by email (optional):** Settings → Password reset email. Use your own Gmail with an
  **app password** (Google Account → Security → 2-Step Verification → App passwords; 16 letters,
  not your normal password). Both are stored in the macOS Keychain (service `suju`), never shown
  again. Then "Forgot password?" also offers "Email me a reset code" (sent from your Gmail to
  itself via smtp.gmail.com:465; needs internet; one email per minute). `app/auth/mailer.py`.
- The server also imports your Claude Code logs and **keeps watching them**, so the
  dashboard updates live. You don't need `python -m app.cli watch` at the same time
  (running both is harmless: duplicates are skipped by message id).
- Options: `--port 9000`, `--no-watch` (don't read Claude Code logs), `--reload` (restart
  when you edit code). Stop with Ctrl+C.
- Same thing with uvicorn directly: `.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8765`.

## 8. Pages and API

| Page | What it shows |
|---|---|
| `/` | Money left (per provider, with a meter), SuJu's mood, spent today, burn rate, days left, ≈ API calls left, 14-day chart (or table), today by model / token kind, cache savings |
| `/events` | One row per API call: time, model, project, tokens by kind, cost (filters + pages) |
| `/budget` | Add / edit / delete credits (optional amount paid, info only), $ left, pace, calls left per model. **My balance is…**: type the balance from the Claude Console and SuJu adds one "Balance set to $…" entry so $ left matches it exactly (delete it to undo) |
| `/estimate` | Estimator: paste an idea or plan (or pick a file; the browser reads it) → low / likely / high in credits, per model; recent estimates |
| `/settings` | SuJu's coat and eyes (presets or custom) with a live preview, mode, quiet hours, wander, message categories; change password |
| `/forgot-password` | Not logged in: make a reset code (in `~/.suju/reset_code`), then set a new password |

| Endpoint | Login | Purpose |
|---|---|---|
| `GET /api/health` | no | is the server up (no data) |
| `GET /api/auth/status` | no | account exists? logged in? (+ CSRF token if logged in) |
| `POST /api/auth/setup` | no | first run only: create the account and log in |
| `POST /api/auth/login` / `POST /api/auth/logout` | - / yes | JSON login (sets the session cookie) / logout |
| `POST /api/auth/password` | yes | change password: `{"current_password", "new_password"}`; other sessions logged out |
| `GET /api/summary?day=` | yes, or pet token | $ left, mood, today (the same `spent_on_day()` report as the CLI), 7 days, burn rate, per provider, 14-day series |
| `GET /api/budget` | yes | per provider: credits, spent, left, pace, days left, calls-left range, per model |
| `GET /api/events?since=&until=&provider=&model=&page=&page_size=` | yes | per-prompt rows, newest first (max 500 per page), numbers only |
| `GET/POST /api/credits`, `PUT/DELETE /api/credits/{id}` | yes | credit entries |
| `POST /api/credits/balance` | yes | "my balance is $X": adds the adjustment entry, returns it + the new $ left |
| `GET/PUT /api/settings` | yes | pet settings (PUT: send only what changes) + resolved ARGB colours |
| `GET /api/settings/presets` | yes | coats.yaml |
| `GET /api/stream` | yes, or pet token | Server-Sent Events: `hello`, `usage` (each new row, with cost + mood), `mood`, `refresh` |

Routers from other phases are mounted when their file exists: `/api/estimate`,
`GET /api/estimate/models` (models to pick) and `GET /api/estimates?limit=`
(recent saved estimates: title + numbers, never the text) (Phase 6) and `/api/reconcile/*` (Phase 7) need the login; the proxy
(Phase 5) doesn't, because your scripts call it with their API key.

**Pet token:** on start the server writes a random token to `~/.suju/pet_token` (mode 600;
`SUJU_PET_TOKEN_FILE` to move it). The desktop pet sends it as `Authorization: Bearer …`. It is
accepted only on the read-only `GET /api/summary` and `GET /api/stream`, and only from a loopback
address (`app/auth/pet_token.py`). Delete the file and restart to get a new token.

The API schema is at `/openapi.json`. The interactive `/docs` page is **off**, because
FastAPI loads Swagger UI from a CDN and SuJu loads nothing from the internet.

Every POST/PUT/DELETE needs the header `X-CSRF-Token: <csrf_token>` (you get it from
login or `/api/auth/status`). Example with curl:

```bash
curl -c jar -H 'Content-Type: application/json' -d '{"username":"me","password":"..."}' \
     http://127.0.0.1:8765/api/auth/login                      # prints {"csrf_token": ...}
curl -b jar http://127.0.0.1:8765/api/summary
curl -b jar -H 'X-CSRF-Token: <token>' -H 'Content-Type: application/json' \
     -d '{"provider":"anthropic","amount_usd":10}' http://127.0.0.1:8765/api/credits
```

### How the budget numbers work

- **$ left** = your credits (what you typed) − measured spend since the day of your first
  credit entry. Credits only: the optional "amount paid" on a credit is never counted.
- **Burn rate** = spend in the last 1 h / 24 h / 7 d. **Days left** uses the last 24 h, or
  the 7-day average if nothing was spent in 24 h.
- **≈ API calls left** is a range from your last 7 days of calls: low = at your pricier
  calls (75th percentile), likely = at the average, high = at your cheaper calls (25th).
  In Claude Code, one thing you type can make many API calls; the count is API calls.
- Usage that couldn't be priced (model missing from prices.yaml) is never counted as $0:
  it's left out and shown as a warning.
- **Mood** (section 4.3), first match wins: surprised (newest call > 3× your average or
  > $0.50, for ~4 s) → broke (< 10 % left) → sleepy (quiet hours, or no usage for 20 min)
  → worried (≤ 40 % left, or < 1 day left at this pace) → happy. Thresholds live in
  `config/pet.yaml`. The lowest provider counts.

## 9. Security (Architecture.md section 7)

| Protection | How |
|---|---|
| Only this computer | binds to `127.0.0.1`; `SUJU_HOST` refuses anything that isn't loopback |
| Other web pages pretending to be localhost (DNS rebinding) | the `Host` header must be `127.0.0.1` or `localhost` |
| Passwords | argon2id (argon2-cffi defaults), re-hashed automatically if the defaults get stronger |
| Sessions | random 256-bit token in an HttpOnly, SameSite=Strict cookie; the DB stores only its SHA-256; idle timeout 12 h, absolute 7 days; logout deletes it server-side |
| CSRF | per-session token (header or hidden form field) on every change; login/setup forms use a double-submit cookie; browsers' `Origin` / `Sec-Fetch-Site` from another site → 403 |
| Browser hardening | Content-Security-Policy (scripts only from this server), `X-Frame-Options: DENY`, `nosniff`, API answers `Cache-Control: no-store` |
| Privacy | no prompt/response text anywhere (tests check it); FastAPI's OpenTelemetry hooks are switched off |

## 10. Settings (env vars / `backend/.env`)

| Variable | Default | Meaning |
|---|---|---|
| `SUJU_PORT` | `8765` | port |
| `SUJU_HOST` | `127.0.0.1` | must be a loopback address |
| `SUJU_ALLOWED_HOSTS` | `["127.0.0.1","localhost"]` | JSON list of allowed `Host` names |
| `SUJU_SESSION_IDLE_MINUTES` / `SUJU_SESSION_MAX_HOURS` | `720` / `168` | login expiry |
| `SUJU_WATCH_CLAUDE_CODE` | `true` | follow Claude Code logs inside the server |
| `SUJU_STREAM_POLL_SECONDS` / `SUJU_STREAM_MAX_SECONDS` | `2` / `1800` | live stream timing (the browser reconnects itself) |
| `SUJU_PET_FILE` / `SUJU_COATS_FILE` | `config/pet.yaml` / `config/coats.yaml` | mood thresholds / colour presets |

## 11. Front-end files (vendored, no CDN)

Downloaded once from the npm registry (tarball checked against the registry's sha512
"integrity" value) and committed in `static/vendor/`:

| File | Package | Version | License |
|---|---|---|---|
| `alpinejs-3.17.6.min.js` | `alpinejs` (`dist/cdn.min.js`) | 3.17.6 | MIT |
| `tailwindcss-browser-4.3.5.js` | `@tailwindcss/browser` (`dist/index.global.js`) | 4.3.5 | MIT (`LICENSE-tailwindcss`) |

Tailwind's browser build turns the classes in the templates into CSS inside the page, so
there is no build step: edit a template, reload. To upgrade a library, download the new
file the same way, put it in `static/vendor/`, and change its name in
`app/api/templating.py`. (If you ever want a pre-built CSS file instead, the Tailwind
standalone CLI can generate one from `templates/`.)

## 12. How it maps to Flask

| Flask | FastAPI here | Where |
|---|---|---|
| `app = Flask(__name__)` in `create_app()` | `create_app()` returns `FastAPI(...)` | `app/main.py` |
| `flask run` | `python -m app.server` (runs uvicorn) | `app/server.py` |
| Blueprint + `register_blueprint` | `APIRouter` + `app.include_router` | `app/api/routes_*.py` |
| `@bp.route("/x", methods=["POST"])` | `@router.post("/x")` | |
| `request.get_json()` + manual checks | a Pydantic model as a parameter (`body: CreditIn`); bad input → 422 automatically | `app/api/schemas.py` |
| `jsonify(...)` | return the object; `response_model=` shapes it | |
| `request.args.get("page")` | a function parameter `page: int = 1` | `routes_summary.py` |
| `request.form["x"]` | `x: Annotated[str, Form()]` | `app/auth/routes.py` |
| `render_template("x.html", ...)` | `templates.TemplateResponse(request, "x.html", {...})` | `app/api/templating.py` |
| `g`, `current_app`, `db.session` | dependencies: `db: DbSession`, `book: Book` (FastAPI calls `get_db()` per request) | `app/api/deps.py` |
| `@login_required` | `user: ApiUser` / `PageUser` parameter, or `dependencies=[Depends(require_api_user)]` on a router | `app/auth/deps.py` |
| Flask-WTF CSRF | `require_api_user` checks the token on POST/PUT/DELETE | `app/auth/deps.py` |
| `before_request` / `after_request` | middleware classes | `app/main.py` |
| `@app.before_first_request` / teardown | `lifespan()` (startup + shutdown in one function) | `app/main.py` |
| `app.test_client()` | `TestClient(app)` (use `with` so startup runs) | `tests/web/conftest.py` |

`def` routes run in a thread pool (fine for SQLAlchemy); `async def` is used only for the
live stream, which waits a lot.

## 13. Phase 2 code map

```
app/
  main.py               create_app(): middleware, routers, lifespan (DB, prices, watcher thread)
  server.py             `python -m app.server`
  web_settings.py       WebSettings (port, host, sessions, stream, pet/coats files)
  auth/                 passwords.py (argon2), sessions.py (accounts, sessions), deps.py
                        (login + CSRF dependencies), routes.py (/api/auth/*, /login, /setup, /logout,
                        /forgot-password), reset.py (reset code), mailer.py (Gmail reset email)
  budget/               credits.py (credit entries), calculator.py ($ left, burn, days, calls left),
                        mood.py (section 4.3 rules, quiet hours)
  api/                  deps.py, schemas.py (Pydantic), pet_settings.py, templating.py,
                        routes_summary.py, routes_credits.py, routes_settings.py,
                        routes_stream.py (SSE), routes_pages.py (HTML pages)
  db/models_web.py      tables: users, web_sessions, settings
config/pet.yaml         mood thresholds
templates/              Jinja pages (base, login/setup, overview, events, budget, estimate, settings)
static/                 css/app.css, js/api.js (fetch + CSRF + formatting), js/pages.js (Alpine
                        components + chart), js/estimate.js (Estimator page component),
                        vendor/ (Alpine.js, Tailwind)
tests/web/              auth/security, budget + mood, API/stream/pages tests
```
