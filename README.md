# SuJu: a desktop kitten that watches your LLM API spending

SuJu is a **local-first** cost tracker for LLM APIs (Anthropic Claude, incl. Claude Code, and
OpenAI) with a **desktop pet**: a little kitten who lives on your screen, shows how much money is
left, and gets worried when you're burning through credits.

Everything runs on **your own Mac**. The backend listens only on `127.0.0.1`, reads Claude Code's
local logs, and keeps its data in `~/.suju/`. Nothing is sent to any server, except the optional
password-reset email that goes out through your own Gmail.

## What it does

**Cost tracking (backend + dashboard)**
- Prices every Claude Code message from its local logs (tokens by kind, cache savings, fast mode)
  and follows new messages live.
- Shows **$ left** from the credits you entered, spent today, burn rate and runway, per provider.
- Web dashboard at `http://127.0.0.1:8765` with a login (argon2 passwords, sessions, CSRF protection).
- Change your password in Settings. **Forgot password?** gives you a one-time code either from a
  private file or by email from your own Gmail (app password kept in the macOS Keychain).

**The desktop pet (Electron + Rive)**
- Glides in, wanders, peeks from corners, can be dragged and pinned; clicks pass through to your apps.
- Hover: a panel with $ left, today's spend and burn rate. Click: a hop and a short message.
- Moods follow your budget (happy → worried → broke). She **never shows fake or stale numbers**:
  when the tracker can't be reached she says so.
- **Follows the website's settings:** coat and eye colours (including custom colours), wandering,
  speech topics, quiet hours, and **Normal** (just a companion) or **Developer** (cost tracking) mode.
- Demo data is one click away in the menu-bar menu.

**One app**
- `SuJu.app` contains the backend: open it and the cat appears and the dashboard starts. Quit
  it and both stop. The menu-bar menu has **Open dashboard** and **Open at login**.

## Download

**[Download SuJu for Mac (latest release)](https://github.com/Dj112002/suju/releases/latest)**:
`SuJu-mac-arm64.zip`, for Macs with Apple silicon (M1 or newer). Unzip it and move `SuJu.app` to
Applications. It isn't code-signed, so the first time macOS blocks it: open **System Settings →
Privacy & Security** and click **Open Anyway**. Your data stays on your Mac (`~/.suju/`).

Step-by-step walkthrough: [docs/WALKTHROUGH.md](docs/WALKTHROUGH.md)

## Run it

**The packaged app** (after building it, see below):

```bash
open desktop/out/SuJu-darwin-arm64/SuJu.app    # first time: right-click → Open (not code-signed)
```

Then click the menu-bar cat icon → **Open dashboard**, create your account and enter your credits.
**Quit SuJu** in the same menu turns everything off.

**For development:**

```bash
# backend (Python 3.13)
cd backend
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m app.server            # http://127.0.0.1:8765

# desktop pet (Node.js 22.12+); it also starts the backend by itself if it isn't running
cd desktop
npm install
npm start
```

**Build the app:**

```bash
cd backend && .venv/bin/pip install -r requirements-build.txt   # once (PyInstaller)
cd desktop && npm run package     # → desktop/out/SuJu-darwin-arm64/SuJu.app
```

## Tests

```bash
cd backend && .venv/bin/python -m pytest -q && .venv/bin/ruff check app tests
cd desktop && npm run check       # typecheck + lint + vitest
```

## Project layout

| Folder | What's inside |
|---|---|
| `backend/` | FastAPI + SQLite: Claude Code log import, pricing (`config/prices.yaml`), credits, budget and moods, dashboard (Jinja + Alpine.js), auth and password reset, local **proxy** for exact API usage, cost **estimator** for plans, **reconciliation** with provider usage APIs, CLI, PyInstaller recipe (`packaging/`). Coat/eye colour presets: `config/coats.yaml` |
| `desktop/` | Electron + TypeScript desktop pet: Rive runtime + the built `.riv` (`assets/`), pet brain (moods, messages, motion), backend link and settings sync, starting the backend, tray menu, packaging |
| `art/` | Design sources: SuJu's Rive source (`suju_rive/`), background scenes, early concept sketches, colour preview images, and the icon design (`suju_icon/`) |
| `Architecture.md` | The design: data flow, moods, security rules and the decisions log |

More detail: [`backend/README.md`](backend/README.md) and [`desktop/README.md`](desktop/README.md).

## Privacy and security

- **Stored locally, but not offline.** Everything SuJu records stays in `~/.suju/` on your Mac, and the
  dashboard server binds to `127.0.0.1` and checks the Host and Origin of every request. Some features do
  connect to the internet:

  | Feature | Connects to | What is sent |
  |---|---|---|
  | Claude Code tracking | nothing | reads the usage numbers in `~/.claude/projects/*.jsonl` on your Mac |
  | Proxy (optional, `python -m app.proxy`) | `api.anthropic.com`, `api.openai.com` | your own app's requests, forwarded unchanged (prompts included, because the provider needs them), with your API key. SuJu keeps only model, token counts, cost and time; never prompt or response text, keys or headers |
  | Reconcile (optional) | Anthropic Admin API (`/v1/organizations/analytics/cost` and `/usage`), OpenAI organization API (`/v1/organization/costs` and `/usage/completions`) | your Admin API key and the date range. The replies are daily totals only |
  | Password reset email (optional) | `smtp.gmail.com:465` | your email address and the reset code |
  | Estimator, dashboard, pet | nothing | all worked out on your Mac |
- The pet reads data with a **read-only token** in `~/.suju/pet_token` (mode 600, accepted from
  this computer only). It can read the summary and settings but never change them. Its one write is
  `POST /api/pet/activity`: "the user is at the keyboard now" (a time, kept in memory, no keystrokes),
  so the dashboard's mood counts typing as activity exactly like the pet does.
- Admin API keys and the Gmail app password live in the **macOS Keychain**, never in files.
