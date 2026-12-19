# SuJu: LLM API Cost Monitor (Architecture)

> **Status:** v1.0, built (desktop only)  |  **Last updated:** 2026-12-19
> All phases in Section 12 are done. How to run: the top-level `README.md` and Section 16.
> Add your notes in **Section 17 (Open Notes)**.

---

## 1. What we are building

A **local-first** tool that tracks how many tokens and **real dollars** each prompt costs on
Anthropic (Claude, incl. Claude Code) and OpenAI, shows what is left from the money you
added ("I added $10 → $6.40 left ≈ N more prompts like this"), and estimates the cost of a
new idea *before* you start it, as a range rather than a single guess.

It is fronted by **SuJu**, an original animated kitten (a virtual pet) that:
- floats on the **desktop**, reacts to your spending with moods, and opens the cost panel on hover;

Who it is for: beginners (simple panel, plain words) and pros (per-model, per-session detail, cache and thinking breakdown).

### 1.1 Two ways to use SuJu (chosen on first launch)

```
            ┌──────────────── Welcome! Who is SuJu for? ────────────────┐
            │   🐱  Just a companion            🧑‍💻  I'm a developer     │
            │   (Normal mode)                   (Developer mode)        │
            └───────────────────────────────────────────────────────────┘
```

| | **Normal mode** | **Developer mode** |
|---|---|---|
| For | Anyone who just wants a cute companion | People who use Claude / OpenAI APIs and want to watch their spend |
| Needs | Nothing: no account, no API keys, no computer pairing | The backend on your computer, credits entered |
| SuJu does | Battery & charging lines, time-of-day greetings, gentle reminders, idle life, peeking, wandering | **Everything in Normal mode** + spend moods, "that prompt cost $0.84", $ / tokens left, estimator |
| Tap / hover SuJu | Card with battery %, time to full (estimate), today's date | Cost card: $ left per provider, tokens today, burn rate |
| Mood comes from | Time of day, battery level, how long since you last interacted | Budget (Section 4.3), falling back to Normal rules when idle |

The choice can be changed any time in Settings. Developer mode is a superset: it never removes Normal-mode features.

---

## 2. Architecture at a Glance

```
┌──────────────────────────── YOUR COMPUTER (everything runs locally) ────────────────────────────┐
│                                                                                                   │
│  COLLECTORS (where usage comes from)                                                              │
│   ├─ Claude Code log watcher   reads ~/.claude/projects/*/*.jsonl  (usage per message)            │
│   ├─ Local proxy (Phase 5)     your apps → 127.0.0.1 proxy → Anthropic / OpenAI (reads "usage")   │
│   └─ Reconciler (Phase 7)      Anthropic Usage & Cost API, OpenAI usage API (lagging, for checks) │
│                │                                                                                  │
│                ▼                                                                                  │
│  PYTHON BACKEND (FastAPI, bound to 127.0.0.1)                                                     │
│   ├─ Cost engine        tokens × versioned price table → $ per prompt (input, output,           │
│   │                     cache write/read, thinking)                                              │
│   ├─ Budget             "credits you added" − spend = $ left; burn rate; mood signal             │
│   ├─ Estimator          token counting + history → cost RANGE for a new idea                     │
│   ├─ Auth               local login, sessions; keys in the OS Keychain                           │
│   └─ Event stream       pushes "new usage / mood changed" to the pet (WebSocket / SSE)           │
│                │                                                                                  │
│                ▼                                                                                  │
│  SQLite database  (usage events, prices, budgets, settings; NO prompt text)                       │
│                                                                                                   │
│  FRONT ENDS                                                                                       │
│   ├─ Dashboard (browser)        login, charts, budget, estimator, settings (coat colour, etc.)    │
│   └─ Desktop pet (Electron)     transparent always-on-top window + Rive SuJu + hover panel        │
└───────────────────────────────────────────────────────────────────────────────────────────────────┘
```

**Core principles**
1. **Local-first and private.** Everything runs on your computer. We store token counts, model names, times and costs, **never prompt or response text**.
2. **Money comes from the provider's own numbers.** Costs are computed from the `usage` block each API response returns, times a **versioned price file**, not from guesses.
3. **Estimates are ranges.** "This idea will cost about $0.40–$1.10", never one exact number.
4. **The pet is polite.** It never covers what you are working on, never makes noise, and goes quiet when you are busy.
5. **The brain is in code, the body is in Rive.** The app decides *what* SuJu does and *where*; the Rive file decides *how* it moves. They talk only through named properties (Section 4.2).

---

## 3. Components

### 3.1 Collectors

| Collector | Source | What it gives | Notes |
|---|---|---|---|
| **Claude Code watcher** (Phase 1, ✅) | `~/.claude/projects/**/*.jsonl` (recursive: sub-agent transcripts live in `<project>/<session>/subagents/agent-*.jsonl` and are billed usage) | Per message: model, input/output tokens, cache-creation (5 min and 1 h) and cache-read tokens, web searches, speed (fast mode), inference region, time, session, sub-agent flag | Watches files as they grow, remembering each file's byte offset (`ingest_files`). **Deduplicate by message id globally** (one message can appear on several lines and be copied into sub-agent or resumed-session files). Skips Claude Code's `<synthetic>` placeholder messages (0 tokens, no API call). |
| **Local proxy** (Phase 5) | Your own scripts/apps point their base URL at `http://127.0.0.1:<port>` | Exact `usage` of every Anthropic / OpenAI call, including thinking/reasoning tokens | Your API key passes through and is never stored. Streaming is supported (usage is read from the final event). |
| **Reconciler** (Phase 7) | Anthropic Usage & Cost API, OpenAI usage/costs API | Official totals per day/model | Lags by hours, so it only **checks** our numbers and flags differences. It is never the live source. |

> There is **no "balance" API** for prepaid credits. You type in what you added ("$10 on Dec 11"),
> and the app subtracts the measured spend.

### 3.2 Cost engine

```
cost = input_tokens        × price_in
     + output_tokens       × price_out          (thinking / reasoning tokens are billed as output)
     + cache_write_5m      × price_cache_write_5m   (normally 1.25 × input)
     + cache_write_1h      × price_cache_write_1h   (normally 2 × input)
     + cache_read_tokens   × price_cache_read       (0.05× input on Opus/Sonnet 5.5, 0.025× on Fable/Mythos 5.1–5.2, 0.1× elsewhere)
     + web_searches        × $10 / 1,000
  then × fast-mode multiplier and × 1.1 for US-only inference (Claude 4.6+) where they apply
```
- `prices.yaml` stores **all five prices explicitly** per model (no formula), plus fast-mode
  prices, the Haiku 5.5 >100k-token tier, the US-only multiplier and web search. It is validated
  on load (unknown field, negative price, or cache-write prices that aren't 1.25× / 2× input → error).
- Unknown models are stored with `cost_usd = NULL` and `cost_status = unknown_model`, and reports
  warn about them. They are **never priced at $0**.
- Prices live in `config/prices.yaml` with a **version and an "effective from" date**, so old events keep the price they were billed at.
- Each event stores the price version it used, so a re-price is always explainable.
- Example rows, per 1M tokens (verified against https://platform.claude.com/docs/en/about-claude/pricing on 2026-12-12; the full table is in `backend/config/prices.yaml`):

| Model | Input | Output | Cache read |
|---|---|---|---|
| Claude Opus 5.5 | $4.00 | $20.00 | $0.20 |
| Claude Sonnet 5.5 | $2.00 | $10.00 | $0.10 |
| Claude Haiku 5.5 (≤100k prompt) | $0.10 | $0.50 | $0.01 |
| OpenAI models | fill in from OpenAI pricing page in Phase 5 | | |

### 3.3 Budget

- You add a **credit entry** (amount, provider, date). `$ left = total credits − spend since then`.
- **Burn rate** = spend over the last 1 h / 24 h / 7 d gives "at this pace, credits last ~3 days".
- **"≈ prompts left"** = $ left ÷ average cost of your recent prompts (per model). Shown as a range.
- The budget also produces the **mood signal** for SuJu (Section 4.3).

### 3.4 Estimator (Phase 6)

1. You describe the idea, **or upload a whole plan file** (e.g. a final `Architecture.md`). For a plan file, the estimator reads its phases and components and estimates each one, then adds them up.
2. Count the tokens of the input you would send (Anthropic token-counting endpoint / local tokenizer for OpenAI).
3. Use **your own history** (average output and turns per task type, effort level) to project output and thinking tokens.
4. Return **low / likely / high** in tokens and $, plus "your $X left covers about N of these".
5. **Credits only.** The estimate shows credits used (the token cost, taken from your credit balance), never a card/tax amount.
   Example: *"Building this plan ≈ $40.00 / $70.00 / $110.00 in credits (low / likely / high, Claude Opus 5.5)."*

**Budget link.** A credit entry stores the credits you added (`amount_usd`) and, optionally, the amount you paid (`paid_total_usd`, for your records only). "$ left" counts **credits only**.

### 3.5 Backend API (FastAPI)

| Endpoint | Purpose |
|---|---|
| `POST /api/auth/login`, `POST /api/auth/logout` | Local account login (session cookie) |
| `GET /api/summary` | $ left, spend today/7d, burn rate, current mood, per-provider totals |
| `GET /api/events?since=` | Usage events (per prompt) for the dashboard tables |
| `GET /api/stream` | Live updates for the pet / dashboard (Server-Sent Events) |
| `POST /api/credits` | Add a credit entry ("I added $10") |
| `POST /api/estimate` | Idea **or plan file (e.g. Architecture.md)** → cost range in credits |
| `GET/PUT /api/settings` | Pet settings: coat colour, eye colour, quiet hours, pin position, … |

### 3.6 Dashboard (browser)

Login → overview (money left, today, burn rate, chart) → per-prompt table (model, tokens by type, $) →
budget page → estimator → settings (including **"Choose SuJu's colour"** with live preview).

### 3.7 Desktop pet (Electron)

- A **transparent, frameless, always-on-top** window that only captures the mouse over SuJu itself, so clicks pass through everywhere else.
- Renders `suju_rive.riv` with the Rive web runtime (WebGL2 build, needed for the soft feathered shading).
- Talks to the backend over `127.0.0.1` (SSE for live updates).
- **Hover** → small cost panel. **Click** → hop. **Drag** → `dragged=true` (SuJu dangles). **Pin** → stays put.

---

## 4. SuJu (the character)

### 4.1 Files

| Path | What |
|---|---|
| `art/suju_rive/suju.rml` | **The character**: shapes, 22 animations, 7-layer state machine, view model. Hand-written Rive markup. |
| `art/suju_rive/build/suju_rive.riv` | Exported file the apps load (`rive . --publish`). Free Rive plan → contains a Rive splash watermark. |
| `art/concepts/` | History: v1 SVG concepts (ghost, bun, cloud), `suju_cloud_v2.rml` (cloud version) |
| `art/source/suju_v2.svg` | Cloud v2 source art (history) |
| `references/` | Your reference GIFs/PNGs/MOVs (style only; we never copy characters) |

**Design:** original chubby kitten. Big glossy eyes with white sparkles (default eye colour: ocean blue), cream muzzle and paws,
pink ears and nose, rosy cheeks, three forehead stripes, a curled tail with a darker tip, a **gold coin tag**
(the "money" hint). No outlines; soft feathered shading. All drawn by hand in Rive (Rive's AI
illustrator needs a paid workspace with credits).

### 4.2 The contract between app and Rive (view model `SuJu`)

| Property | Type | Set by the app when… |
|---|---|---|
| `mood` | enum: `happy` `surprised` `worried` `sleepy` `broke` | budget / activity changes (4.3) |
| `lookX`, `lookY` | number −1…1 | the mouse or a wander target moves. Smoothed inside Rive. |
| `hop` | trigger | SuJu is clicked, or a cheerful moment happens |
| `wave` | trigger | greeting, hover, "hi!" moments |
| `talk` | trigger | a message bubble appears (mouth bobs, head nods; works with every mood) |
| `walking` | boolean | the app is moving the window/position |
| `dragged` | boolean | the user is dragging SuJu |
| `visible` | boolean | switch on (ghost appear) / switch off (wave bye, poof) |
| `furColor`, `furShade` | colour (ARGB) | the user picks a coat (4.4) |
| `eyeColor` | colour (ARGB) | the user picks an eye colour (4.4) |

**State machine "SuJu Brain"**: 7 layers running at once (later layers win on conflicts):
Breathe → Blink → **Idle life** (head tilts, ear flicks, whisker twitch, tail swish) → Mood → Movement → Actions → Presence.

### 4.3 Mood rules (app side)

| Mood | When | What SuJu does |
|---|---|---|
| happy | > 40 % of credits left | smile, ears up |
| surprised | one prompt cost more than 3× your average (or > $0.50); lasts ~4 s, then back | eyes pop, ears perk, "!" |
| worried | 10–40 % left, or burn rate says < 1 day left | worried brows, ears droop, sweat drop |
| broke | < 10 % left | frown, ears flat, little rain cloud |
| sleepy | no activity for 20 min, or quiet hours (night) | eyes closed, "Zzz" |

### 4.4 Personalisation (coat and eyes)

Presets live in the app (`backend/config/coats.yaml`); a custom colour picker is offered too.
Preview sheets: `art/previews/coat_options.png`, `art/previews/eye_options.png`.

| Coat | `furColor` | `furShade` |
|---|---|---|
| Blue-grey (default) | `FFA7B4CB` | `B85D6B8C` |
| Light pink | `FFFBE1E7` | `A6C27C93` |
| Lavender | `FFD9CCEE` | `B07D6A9E` |
| Cream | `FFF3ECE3` | `99B3A493` |
| Snow white | `FFF8F6FA` | `8C9C98B0` |
| Peach | `FFF8D6BE` | `99C28F6E` |
| Charcoal | `FF5E6372` | `CC23262F` |

*(Baby pink `FFF7C8D4` was removed 2026-12-11; its rose shade `A6C27C93` was kept. The blue-grey rose-shade variant was also removed on 2026-12-11; `A6C27C93` is still used by Light pink.)*

| Eyes | `eyeColor` | | Eyes | `eyeColor` |
|---|---|---|---|---|
| Ocean blue (default) | `FF5C8FD6` | | Hazel | `FF8A6A4A` |
| Ice blue | `FF9CC9F0` | | Violet | `FF9B7FD4` |
| Emerald | `FF4FA77A` | | Rose | `FFE48AA8` |
| Teal | `FF45B3A8` | | Silver-white | `FFDCE3EE` |

Anyone can pick any coat and eyes; the choice is saved per user in `settings`.

### 4.5 Pet behaviour ("the brain", app side)

| Behaviour | Rule |
|---|---|
| Switch on | Appear like a ghost from a **random** screen edge or corner (`visible=true`) |
| First 10 min | Float/sit near where it appeared, idle life only |
| After 10 min | Wanders occasionally (`walking=true` while the window moves), peeks from corners |
| Hover | Cost panel pops up; SuJu waves |
| Drag | `dragged=true` while held; drop where released |
| Pin mode | Stays where you put it until un-pinned; shows expressions and short messages ("hi? what you doin?") |
| Polite rules | Never over the focused window's text caret; hides or moves away during full-screen apps; message bubbles at most every few minutes; quiet hours |
| Switch off | Waves bye and poofs away (`visible=false`), then the window closes |

### 4.7 What SuJu says (message catalogue)

Short lines in a speech bubble (drawn by the app, so they can be translated), always with `talk` and often `wave`/`hop`.
Each line has a cooldown so SuJu never chatters. Users can switch categories off.

| Category | Mode | Example lines | Trigger | SuJu does |
|---|---|---|---|---|
| Greeting | both | "hi!", "hi? what you doin?", "good morning ☀️", "welcome back!" | app opens, first interaction of the day, you come back after a while | wave |
| Charging | both | "charging… 63 %", "plugged in, yay!", "about 40 min to full" | charger connected; every +10–20 % | talk |
| Fully charged | both | "fully charged! 🔋", "100 %, you can unplug me" | level reaches 100 % | hop + sparkles |
| Unplugged | both | "bye bye charger!", "62 %, see you later" | charger removed | wave, then leaves |
| Low battery | both | "I'm getting hungry… 15 %", "charge me please 🥺" | ≤ 20 %, ≤ 10 % (not charging) | worried |
| Time of day | both | "it's late… sleep soon? 🌙", "lunch time!" | clock; quiet hours | sleepy at night |
| Gentle reminders (opt-in) | both | "drink some water 💧", "stretch break?" | every N minutes of activity | wave |
| Idle | both | "tap me!", "…", "*yawn*" | nobody touched SuJu for a while | idle life, peeks |
| Spend | developer | "that one was $0.84 😮", "$6.40 left", "you're spending fast today" | new usage event, thresholds | surprised / worried |
| Budget | developer | "only 10 % left…", "out of credits 🌧️", "new credits! 🎉" | budget levels, credit added | worried / broke / hop |

### 4.8 Rive workflow (how the character is edited)

1. Edit `art/suju_rive/suju.rml` by hand (no generator scripts; ids must stay stable).
2. `~/.rive/bin/rive . --verify` (must say 0 errors) and `rive inspect . --summary`.
3. Check visually without a window: `rive . --commands` (send `data mood=worried`, `advance 1s`, `screenshot …`).
4. Preview interactively: `rive .` (type `data mood=sleepy`, `data furColor=FFF7C8D4`, `data hop=1` in the terminal).
5. Export: `rive . --publish` (needs `rive login`) → `build/suju_rive.riv`, copied into the apps.
6. Never `rive push` unless you want it uploaded to your Rive account.

---

## 5. Request flow examples

**A Claude Code prompt costs money**
1. Claude Code writes a line with `usage` to its session `.jsonl`.
2. The watcher sees the new line, dedupes by message id, saves a `usage_event`.
3. Cost engine prices it, the budget updates `$ left` and the mood.
4. The SSE stream tells the pet: `{cost: 0.84, mood: "surprised"}` → the app sets `mood=surprised`, shows "that one was $0.84!".

---

## 6. Data models (SQLite)

| Table | Main columns |
|---|---|
| `users` | id, username, password_hash (argon2), created_at |
| `usage_events` | id, source (claude_code/proxy), provider, model, message_id (unique), session_id, project, ts (UTC), is_subagent, input_tokens, output_tokens, thinking_tokens (info only: already inside output), cache_write_5m, cache_write_1h, cache_read, web_search_requests, speed, inference_geo, cost_usd (NULL if not priced), cost_status (ok / unknown_model / pricing_error), price_version |
| `prices` | provider, model, version, effective_from, price_in, price_out, price_cache_write_5m, price_cache_write_1h, price_cache_read, extra (JSON: fast / long-context / region multipliers), source_url, checked_on |
| `ingest_files` | path, inode, byte offset (so re-imports never double count) |
| `credits` | id, provider, amount_usd (credits typed), paid_total_usd (optional amount paid, info only), added_on, note |
| `estimates` | id, ts, idea_title (no full text unless you opt in), low/likely/high tokens + $ |
| `settings` | key, value (mode = normal/developer, coat, eyes, message categories on/off, quiet hours, pin position, wander on/off, …) |


---

## 7. Security & privacy

| Risk | Protection |
|---|---|
| Someone else on your computer opens the dashboard | Local login; sessions expire; backend listens on `127.0.0.1` only |
| API keys leaking | Stored in the **OS Keychain** (macOS Keychain / Windows Credential Manager) via `keyring`, never in files or the DB; the proxy only passes them through |
| Prompt content leaking | Never stored, only counts and costs |
| Tampered price file | Price file is versioned and validated on load; unknown models are flagged, not guessed |
| Pet app attack surface | Electron: `contextIsolation` on, `nodeIntegration` off, only talks to `127.0.0.1` |

---

## 8. Configuration & secrets

| Kind | Where |
|---|---|
| Provider API keys (proxy, reconciler) | OS Keychain |
| Prices | `config/prices.yaml` (versioned) |
| Coat / eye presets | `backend/config/coats.yaml` |
| Mood thresholds, quiet hours, wander timing | `config/pet.yaml` (+ per-user overrides in `settings`) |
| Database | `~/.suju/suju.db` (outside the repo; never inside `~/.claude`). Override with `SUJU_DB_PATH` |
| Ports, paths (Claude Code log folder) | `backend/.env`: `SUJU_DB_PATH`, `SUJU_CLAUDE_PROJECTS_DIR`, `SUJU_PRICES_FILE` (see `backend/.env.example`) |

---

## 9. Proposed folder structure

```
api_monitor/
├── Architecture.md
├── references/                 (your inspiration files)
├── art/
│   ├── suju_rive/              (Rive project: suju.rml, build/suju_rive.riv)
│   ├── previews/               (coat_options.png, eye_options.png)
│   ├── concepts/               (history)
│   └── source/                 (history)
├── backend/                    (Python, Phase 1–2)
│   ├── app/
│   │   ├── main.py             (FastAPI app)
│   │   ├── config.py cli.py reports.py   (settings from .env; CLI; "spent today" report reused by /api/summary)
│   │   ├── collectors/         (claude_code_watcher, proxy, reconciler)
│   │   ├── cost/               (engine, prices loader)
│   │   ├── budget/             (credits, burn rate, mood)
│   │   ├── estimator/
│   │   ├── auth/               (login, sessions)
│   │   ├── api/                (routes, SSE stream)
│   │   └── db/                 (models, migrations)
│   ├── config/                 (prices.yaml, coats.yaml, pet.yaml)
│   ├── templates/ static/      (dashboard pages)
│   ├── tests/
│   ├── requirements.txt
│   └── requirements-dev.txt
└── desktop/                    (Electron pet, Phase 3–4)
    ├── package.json
    └── src/ (main process: window, tray, wandering; renderer: Rive + hover panel)
```

---

## 10. Tech choices (recommended, to confirm)

| Area | Recommendation | Why | Alternative |
|---|---|---|---|
| Backend | **Python + FastAPI** | You know Python/Flask; FastAPI adds async (file watching, SSE, proxy streaming) and typed models | Flask (familiar, weaker at streaming) |
| DB | **SQLite + SQLAlchemy** | Local, zero setup, one file | raw `sqlite3` |
| Validation | **Pydantic** | Same as your last project | — |
| File watching | **watchfiles** | Fast, simple async API for the `.jsonl` logs | watchdog |
| Proxy HTTP client | **httpx** | Async + streaming | aiohttp |
| Password hashing | **argon2-cffi** | Modern, recommended | bcrypt |
| Key storage | **keyring** | Uses the OS Keychain | — |
| Dashboard | **Jinja + Alpine.js + Tailwind** (served by FastAPI) | Same stack you used in Nutrition Guide, no SPA needed | React |
| Desktop pet | **Electron + TypeScript + Rive web runtime (WebGL2)** | Transparent always-on-top windows on Mac/Windows; Rive's best-supported runtime | Tauri (smaller, less mature transparency), PySide6 (no Rive runtime) |
| Character | **Rive** (hand-written `.rml`, CLI 1.14.1) | Real-time, data-driven animation that runs in the desktop pet | Lottie (no state machine / data binding) |

---

## 11. Dependencies

- **Python backend → `backend/requirements.txt`: yes, needed.** It is created at the start of Phase 1
  with **exact pinned versions** taken from the real install (`pip freeze`), like Nutrition Guide.
  Planned packages: `fastapi`, `uvicorn`, `pydantic`, `pydantic-settings`, `SQLAlchemy`, `watchfiles`,
  `httpx`, `argon2-cffi`, `keyring`, `PyYAML`, `jinja2`, `python-dotenv` (+ `anthropic` for
  token counting / reconciliation; `openai` in Phase 5).
  Dev tools in `requirements-dev.txt`: `pytest`, `pytest-asyncio`, `ruff`.
- **Desktop pet → `desktop/package.json`** (Node/npm): `electron`, `@rive-app/webgl2`, `typescript`.
- **Tools already installed:** Rive CLI 1.14.1 at `~/.rive/bin/rive` (signed in).

---

## 12. Build order

| # | Phase | Delivers | Status |
|---|---|---|---|
| 0 | Character | SuJu kitten in Rive: moods, actions, look-at, idle life, colours | ✅ done (2026-12-11) |
| 1 | Tracker core | Claude Code log watcher, price file, cost engine, SQLite, CLI report "spent today" | ✅ done (2026-12-12): `backend/README.md`, 45 tests |
| 2 | Backend + dashboard | FastAPI, login, credits/budget, summary, per-prompt table, settings | ✅ done (2026-12-12): `python -m app.server` → http://127.0.0.1:8765; login, credits, budget/mood, SSE |
| 3 | Desktop pet shell | Electron transparent window, Rive SuJu, hover panel, drag, pin | ✅ done (2026-12-12): `desktop/` (`npm start`); mock data by default |
| 4 | Pet brain | Appear/wander/peek/messages, mood from budget, polite rules | ✅ done (2026-12-12): shared brain adapted from the phone; polite rules |
| 5 | Proxy | Anthropic + OpenAI passthrough with exact usage (incl. streaming) | ✅ done (2026-12-12): `python -m app.proxy` on 127.0.0.1:8766 |
| 6 | Estimator | Idea or whole plan file (Architecture.md) → cost range in credits | ✅ done (2026-12-12): `python -m app.estimator`, `/api/estimate`; dashboard page `/estimate` (paste text or pick a file, read in the browser; full text saved only if you opt in) |
| 7 | Reconciliation | Compare with provider usage/cost APIs | ✅ done (2026-12-12): `python -m app.reconcile` (needs Admin keys) |
| 8 | One app | Desktop pet starts the backend itself; PyInstaller bundle inside `SuJu.app`; Open dashboard / Open at login | ✅ done (2026-12-19): `cd desktop && npm run package` |

---

## 13. Decisions log

| Date | Decision |
|---|---|
| 2026-12-11 | Use API key + Console credits (real $), not a subscription |
| 2026-12-11 | Widget = original desktop virtual pet named **SuJu**; must not copy Dudu/Bubu, Desktop Goose, etc. |
| 2026-12-11 | Animation with **Rive** (data binding, not deprecated inputs) |
| 2026-12-11 | Cloud concept → replaced by an original **kitten** (reference: a private style image, not in the repo; style only) |
| 2026-12-11 | Sprout removed; golden eyes replaced by dark-sparkle eyes; **coat and eye colour are user choices** |
| 2026-12-11 | Phone companion added: Android screen saver + iPhone nightstand mode/StandBy widget; data over home Wi-Fi with QR pairing |
| 2026-12-11 | Rive AI illustrator unavailable on the free workspace (nothing charged); art hand-drawn |
| 2026-12-11 | Baby-pink coat removed (rose shade kept); 8 coats and 10 eye colours offered |
| 2026-12-11 | **Two user modes**: Normal (companion only, no keys, no computer) and Developer (adds cost tracking); chosen at first launch |
| 2026-12-11 | iPhone must match Android: Nightstand screen auto-opened by a Shortcuts charger automation + StandBy widget/Live Activity |
| 2026-12-11 | New Rive trigger `talk` for message bubbles |
| 2026-12-11 | Eye colours dark sparkle and midnight removed (default now ocean blue); coat 'blue-grey rose shade' removed → 7 coats, 8 eye colours |
| 2026-12-11 | Estimates include the **tax the platform adds on credit purchases**; new card-limit helper picks the largest credit amount whose total with tax fits the card (e.g. $5,000 limit → type $4,629.63 at 8 %) |
| 2026-12-11 | Phone app Normal mode coded (Expo SDK 58, `mobile/`): onboarding, settings, Nightstand screen, message brain, motion planner; 83 unit tests |
| 2026-12-12 | Phase 1 done. Prices verified against the official pricing page (2026-12-12); unknown models are flagged, never $0. Database at `~/.suju/suju.db`; tables via SQLAlchemy `create_all` for now (Alembic later). Days are your local calendar day; times stored in UTC |
| 2026-12-12 | Phases 2–7 built in parallel by sub-agents, then integrated: 239 backend tests, 86 desktop tests. Dashboard 127.0.0.1:8765 (server-side sessions + CSRF, Host allow-list, no CDNs — Alpine/Tailwind vendored), proxy 127.0.0.1:8766 (path prefixes `/anthropic`, `/openai/v1`; adds then hides OpenAI `include_usage`), reconciler uses Anthropic Usage & Cost Analytics API + OpenAI org costs/usage with **Admin** keys from the Keychain (service `suju`). Estimator: exact vs **safe** top-up (safe = still fits if tax rounds up). Desktop pet: one click-through stage window per display; not shown on full-screen Spaces |
| 2026-12-12 | Confirmed by the user: Claude Code on this Mac uses the **API key (Console credits)**, so Claude Code usage is real spend and is subtracted from credits (no subscription mode needed for now) |
| 2026-12-18 | **Scope change: desktop only.** The phone app (iOS/Android) is cancelled. Removed `mobile/`, the phone listener (`app/phone/`), QR pairing, the whole device-token system (`devices` + `pairing_requests` tables, `/api/devices*`, `/api/phone/*`, desktop pet sign-in) and phone settings. Old §3.8 and Phases 8–10 removed. Everything is kept in git tag `with-phone`. |
| 2026-12-18 | **Tax and card-limit helper removed** (old §3.4.1, `/api/topup-plan`, `/api/settings/billing`, `billing_settings` table, tax/card-fee settings, "card cost incl. tax"). Estimator shows credits only; "$ left" counts credits only; credit entries keep an optional "amount paid". Old databases drop the retired tables/columns on start (`app/db/session.py`). Replaces the 2026-12-11 tax decision. |
| 2026-12-18 | **Desktop pet uses the real backend by default.** Login = random token in `~/.suju/pet_token` (mode 600, made by the backend on start), sent as a bearer token; read-only (`/api/summary`, `/api/stream`) and loopback-only. No more hand-copied browser cookie. Offline → "can't reach tracker", never stale or fake numbers. Demo data stays as a menu option. |
| 2026-12-18 | **Passwords:** change password in Settings (other sessions logged out); **Forgot password?** on the login page gives a one-time code (10 min, works once, 5 tries) written to `~/.suju/reset_code` (mode 600). |
| 2026-12-19 | **Reset code by email (optional):** sent from the user's own Gmail to itself (SMTP over TLS, smtp.gmail.com:465) with a Gmail **app password**; address + app password in the macOS Keychain; set up only while logged in (never from the login page); one email per minute. |
| 2026-12-19 | **The website is the place for pet settings.** The pet reads GET `/api/settings` with its read-only token every 4 s: colours (incl. custom), wander, speech topics, quiet hours and **Normal/Developer mode** (Normal = no money lines, moods or numbers). Size, pin and data source stay in the tray. |
| 2026-12-19 | **One app:** the desktop app starts the backend (reuses one already running; restarts it after a crash; stops it on quit). `npm run package` bundles the backend with PyInstaller into `SuJu.app`, so no Python is needed. Not code-signed yet. |

---

## 14. Open questions

1. Desktop pet: **Electron** confirmed? (recommended)
2. v1 scope: Claude Code + Anthropic first, OpenAI in the proxy phase. OK?
3. ~~Phone: React Native or Flutter?~~ → phone app cancelled (2026-12-18).
4. Remove the Rive splash watermark later (paid Rive plan) or keep it for now?
5. ~~Which phone first?~~ → phone app cancelled (2026-12-18).
6. ~~Build the phone app first?~~ → phone app cancelled (2026-12-18).
7. Normal mode on the **desktop** too (laptop battery lines, greetings, break reminders)? Recommended: yes, same rules.

---

## 15. Glossary (plain words)

| Word | Meaning |
|---|---|
| Token | A small piece of text (~¾ of a word) that the model reads or writes. You pay per token. |
| Cache write / read | Re-sending the same long context can be cached. Writing the cache costs a bit more once; reading it later costs much less. |
| Thinking tokens | The model's internal reasoning. Billed like output. |
| Proxy | A small local "middle-man" server your apps talk to, which forwards to the real API and notes the usage. |
| SSE | A simple way for the server to push live updates to the pet. |
| Rive state machine | The part of the Rive file that decides which animation plays, based on the properties the app sets. |

---

## 16. How to try SuJu today

**The app:** build it once (`cd desktop && npm run package`), then open
`desktop/out/SuJu-darwin-arm64/SuJu.app` (first time: right-click → Open). The cat appears and the
backend starts with her; menu-bar icon → **Open dashboard** (http://127.0.0.1:8765), **Open at
login**, **Quit SuJu** (stops both). For development: `npm start` in `desktop/` (it starts
`backend/.venv` by itself if no backend is running).

**Only the character (Rive preview):**

```
cd art/suju_rive && ~/.rive/bin/rive .
```
Then type in the terminal, for example:
`data mood=worried` · `data mood=sleepy` · `data hop=1` · `data wave=1` · `data lookX=1` ·
`data furColor=FFFBE1E7` + `data furShade=A6C27C93` (light pink) · `data eyeColor=FF4FA77A` (emerald eyes) · `data talk=1` ·
`data visible=false` (wave bye).

---

## 17. Open Notes

> _Free space for your ideas, links, references, and decisions._


-
