# SuJu desktop pet (Phases 3–4)

SuJu is a little blue-grey kitten who lives on your desktop and keeps an eye on how
much money your LLM API calls are costing. This folder is the **desktop app**:
Electron + TypeScript + the Rive web runtime (WebGL2).

> **SuJu shows your real numbers from the SuJu backend** (`backend/`). **The app starts the
> backend by itself** (`src/main/backendProcess.ts`): if one is already running on port 8765 it
> is used and left alone; otherwise SuJu starts `backend/.venv/bin/python -m app.server` (the
> packaged app: its bundled copy) and stops it when you quit, also when SuJu is closed from
> Terminal, force-quit or crashes (the backend then notices the app is gone). Its output goes to
> `~/Library/Logs/SuJu/backend.log`. `SUJU_NO_BACKEND=1` turns this off. Made-up demo
> data is still one click away in the menu (Data → Demo data).

---

## 1. Install (once)

You need **Node.js 22.12 or newer** (you have Node 26 through nvm) and a Mac
(Windows should work too, see section 8).

```bash
cd ~/Desktop/Jun_proj/api_monitor/desktop
npm install
```

- npm may print *"install scripts blocked … esbuild, fsevents"*. That's fine, both work without them.
- The first `npm start` downloads Electron's app (about 100 MB) from Electron's GitHub releases, once.

## 2. Run SuJu

```bash
npm start
```

What you should see:

- A small **cat-head icon in the menu bar** (top right). That's SuJu's menu, and the only way to quit.
- After about 3 seconds SuJu **glides in like a ghost** from a random edge or corner of the
  screen and sits near the bottom.
- **Hover** over her: she waves and the **cost panel** opens: **$ left**, **spent today**, **burn rate**
  (and per provider). If the backend can't be reached it says **"can't reach tracker"** and shows no numbers.
- **Click** her: **one hop and one message** (usually about money; "can't reach tracker 🙈" when offline).
- **Drag** her anywhere: she dangles, and when you let go she stays there (and says "wheee!").
- **📌 Pin here** in the panel (or **Pin in place** in the menu): she stays exactly where you put her.
- Clicks **everywhere else go straight through** to your other apps. She never takes keyboard focus.

To see all the moods quickly, make the demo data 20× faster:

```bash
npm run build && SUJU_MOCK_SPEED=20 npx electron .
```

**Open the dashboard:** menu-bar icon → **Open dashboard** (the website in your browser).
**Open at login** (packaged SuJu.app only): tick it in the menu and SuJu appears after every restart.

**Quit:** menu-bar icon → **Quit SuJu** (she waves bye and poofs, and the backend she started stops).

## 3. The menu-bar menu

| Item | What it does |
|---|---|
| Hide / Show SuJu | Switch off (wave bye + poof) / switch on (ghost-style entrance) |
| Say hi | She waves and says hello |
| Pin in place | Stay put, no wandering (still shows moods and messages) |
| Colours, speech & quiet hours… (website) | Real data only: opens the website's Settings page (see below) |
| Wander around | Demo data only: after the first 10 minutes she walks along the bottom of the screen and peeks from corners |
| Coat / Eyes | Demo data only: her colours (presets from `backend/config/coats.yaml`) |
| Size | How big she is |
| Speech bubbles | Demo data only: switch each kind of message on/off; quiet hours (sleepy and silent) |
| Data | Demo data (made up) or the SuJu backend on `127.0.0.1` |
| Quit SuJu | Bye! |

**With real data, the cat follows the website.** Mode, colours (also "Custom…"), wandering,
speech topics and quiet hours are picked on the website's Settings page. **Normal** mode = just a
companion: no money lines or moods, and the panel shows the date instead of costs (the tray says
"companion mode"); **Developer** adds the cost tracking. **Show SuJu on the desktop** (Settings →
Movement) hides or shows her from the website within a few seconds (only when the switch changes,
so the tray's Hide/Show still works in between); the cat reads them every few
seconds (GET `/api/settings` with the read-only pet token; `src/main/websiteSync.ts`). Size, pin
and data source stay in this menu. If the backend is off, she keeps her last settings.

## 4. How SuJu behaves (Architecture.md §4.3–§4.7)

**Mood** comes from your budget: *happy* above 40 % of credits left, *worried* at 10–40 % (or
when the money would run out within a day at today's pace), *broke* below 10 %,
*surprised* for ~4 s when one prompt costs more than 3× your average or more than $0.50,
*sleepy* after 20 minutes with no keyboard/mouse activity, or during quiet hours.

**Messages** ("that one was $0.84 😮", "$6.40 left", "only 8% left…", "new credits! 🎉",
greetings, lunch time, idle chatter, optional water/stretch reminders). Ordinary lines come at most
once every 3 minutes; important money news can come sooner (but never closer than 20 s apart).

**Being polite:** clicks pass through everywhere except SuJu; she never steals keyboard focus;
she stays near the bottom of the screen and doesn't walk under your mouse; she doesn't start
walking while you're typing or moving the mouse; she is hidden on full-screen apps (macOS);
quiet hours.

## 5. Checks (no window is opened by any of these)

```bash
npm run typecheck   # TypeScript, main + web page
npm run lint        # ESLint
npm test            # unit tests (vitest): brain, moods, messages, motion, data, settings
npm run check       # all three
npm run build       # production build into dist/
npm run package     # stand-alone app: out/SuJu-darwin-arm64/SuJu.app
npm run smoke       # runs the packaged app HIDDEN: loads SuJu's .riv, checks every name, prints a report
```

`npm run smoke` needs `npm run package` first. Add `SUJU_SMOKE_PNG=/tmp/suju.png SUJU_SMOKE_SHOT_DELAY_MS=3000`
to also save a picture of the hidden window.

You can also double-click `out/SuJu-darwin-arm64/SuJu.app` to run the packaged app.
It isn't code-signed, so if macOS complains, right-click → Open.

**One app, backend included.** `npm run package` first turns the backend into a stand-alone
program with PyInstaller (`backend/packaging/suju-backend.spec`; needs, once:
`cd ../backend && .venv/bin/pip install -r requirements-build.txt`) and puts it in
`SuJu.app/Contents/Resources/suju-backend/`. So the app needs no Python: open SuJu.app, the
backend starts with it, **Open dashboard** opens the website, and **Open at login** makes it
start after every restart. Drag SuJu.app into Applications to keep it. To give it to someone
else, zip it; on their Mac they right-click → Open the first time (not code-signed).

## 6. Data: real backend vs. demo

| | SuJu backend (default) | Demo data |
|---|---|---|
| Where | `src/data/httpSource.ts` | `src/data/mockSource.ts` |
| What | `GET http://127.0.0.1:8765/api/summary` + live updates from `GET /api/stream` (Server-Sent Events: `hello`, `usage`, `mood`, `refresh`) | $35 of made-up credits ($25 Anthropic + $10 OpenAI), a prompt every 30–120 s, now and then an expensive one, "top-ups" when low |
| Switch | Menu → Data → Real data, or `SUJU_DATA=http` (port: `SUJU_PORT`, default 8765) | Menu → Data → Demo data, or `SUJU_DATA=mock` (`SUJU_MOCK_SPEED=20` = 20× faster) |

**Login (nothing to copy):** when the backend starts it writes a random token to
`~/.suju/pet_token` (readable only by you, mode 600). SuJu reads that file and sends it as
`Authorization: Bearer …` to `127.0.0.1` only. The token can only **read** `/api/summary` and
`/api/stream`, and the backend accepts it only from this computer. SuJu refuses the file if other
users could read it, and never copies the token into its settings or logs. If SuJu was started
before the backend, she picks the token up as soon as it appears. (`SUJU_API_TOKEN=...` overrides
the file, e.g. for testing.)

**No fake numbers:** while the backend is offline or still connecting, the panel, the tray and her
messages hide the last numbers (they could be stale) and say "can't reach tracker" instead.
Demo data is always labelled "demo data".

Upgrading from an older settings file: SuJu switches from demo data to the backend once; if you
pick demo data again in the menu, that choice is kept.

The JSON field names are mapped in `src/data/wire.ts` (checked against
`backend/app/api/schemas.py` on 2026-12-12; the tests in `tests/data.test.ts` use the same shapes).
When the backend gives a budget mood, SuJu uses it, so the pet and dashboard agree.

**Privacy:** the app never stores or shows prompt or response text. The parsers in `wire.ts` copy only
numbers, model names and times, and drop everything else (there is a unit test for that).

## 7. Where things are

```
desktop/
├── assets/            suju_rive.riv (copied from art/suju_rive/build/), tray icons, app icon
├── scripts/           build.mjs (esbuild), package.mjs (@electron/packager), smoke.mjs
├── src/
│   ├── main/          Electron main process: stage window, tray menu, settings file, pet token, suju:// file server
│   ├── preload/       the narrow bridge: exactly the functions in SujuBridge (src/shared/ipc.ts)
│   ├── renderer/      the web page: Rive SuJu, speech bubble, cost panel, mouse, the brain loop
│   ├── data/          spending sources: HTTP + SSE client (default), demo data, JSON mapping
│   └── shared/        pure logic, no Electron: brain/ (mood, messages, motion, carry, time), settings, colours
└── tests/             vitest unit tests
```

Brain code first written for the old phone app (removed 2026-12-18; see git tag `with-phone`)
is marked at the top of each file.

**Settings file:** `~/Library/Application Support/SuJu/settings.json` (delete it to reset SuJu).

**Security:** `contextIsolation` on, `nodeIntegration` off, sandboxed page, a strict Content
Security Policy (no network from the page at all), Rive's WebAssembly served from our own files
(no CDN), every message from the page checked in the main process.

## 8. Notes and known limits

- **Rive splash:** the `.riv` exported on Rive's free plan starts with a black "RIVE" splash for
  ~2 s. The app keeps SuJu invisible for 3 s after loading so you never see it.
  With a paid-plan export, set `RIVE_TIMING.splashMs` to `0` in `src/shared/brain/types.ts`.
- **New SuJu art:** after re-exporting `art/suju_rive/build/suju_rive.riv`, copy it to
  `desktop/assets/suju_rive.riv`, then `npm run package && npm run smoke` to check the names still match.
- **"Never over the text cursor":** apps can't see other apps' text cursors without special
  accessibility permissions, so SuJu uses simpler polite rules instead (see section 4).
- **Full-screen apps:** on macOS SuJu is not shown on full-screen Spaces. On Windows there is no
  such detection yet.
- **Windows:** the code avoids Mac-only calls, but it hasn't been run on Windows. Packaging for
  Windows also needs an `assets/icon.ico`.
- **Several monitors:** SuJu lives on one display at a time. Drag her onto another display and
  she moves there.
