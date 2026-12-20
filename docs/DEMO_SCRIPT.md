# Demo script (about 10 minutes)

A walkthrough for showing SuJu to someone. Each step says what to click, what to say, and what to
point at.

- Code: https://github.com/Dj112002/suju
- Download: https://github.com/Dj112002/suju/releases/latest (`SuJu-mac-arm64.zip`)

## Before you start

- **Install it the day before, not during the demo.**
  1. Download `SuJu-mac-arm64.zip` from the release page. It needs a Mac with Apple silicon
     (M1 or newer).
  2. Unzip it and move `SuJu.app` to **Applications**.
  3. Open it. The app isn't code-signed, so macOS blocks it the first time. Open
     **System Settings → Privacy & Security** and click **Open Anyway**.
- **Set up the dashboard once.** Click the cat icon in the menu bar → **Open dashboard**. On
  **Create your account**, pick a username and password. Then on the **Budget** page, under
  **I added credits**, enter the credits you bought (for example from the Claude Console).
- **Where the numbers come from.**
  - The **kitten** can use **demo data** (made-up numbers) from the menu-bar menu. You need no API
    keys and no real spending for that.
  - The **dashboard** always shows real numbers: it reads the Claude Code logs on this Mac. It
    needs no API keys either. If this Mac has never used Claude Code, the dashboard will be
    mostly empty; the kitten's demo data still works.
- **Send one or two Claude Code prompts 5 minutes before** the demo, so "Spent today" isn't $0.
  After 20 minutes with no prompts, the dashboard's mood says **sleepy** ("no activity for a
  while"), which is correct but less fun to show.
- **Check what's on screen.** The **Prompts** page has a **Project** column with your project
  folder names. Have a quick look before you share your screen.
- Have the GitHub repo open in a browser tab for Step 7.

## The one-sentence pitch (say this first)

> "SuJu is a **local-first cost tracker for LLM APIs**. It reads Claude Code's logs on my Mac,
> prices every message with a versioned price file, and shows **money left, today's spend and
> burn rate**. And there's a little **kitten on my desktop who gets worried when the budget runs
> low**. Nothing leaves my computer."

## Step 1: Open the app (30 seconds)

**Click:** open **SuJu** from Applications (or it's already running if you turned on
**Open at login**).

**Say:** "This one app has two parts inside: a Python backend that does the tracking, and the
desktop pet. Opening it starts both. Quitting it stops both."

**Point at:** the kitten gliding onto the screen, and the cat icon in the menu bar.

## Step 2: The menu-bar menu and demo data (1 minute)

**Click:** the cat icon in the menu bar.

**Point at the top line**, for example `SuJu · happy · $23.10 left · demo data`: "The menu always
shows her mood and the money left, so I can check it without opening anything."

**Click:** **Data → Demo data (made up)**.

**Say:** "For a demo I switch the kitten to made-up numbers, so I don't have to show my real
spending. The demo pretends I have **$35 of credits** ($25 Anthropic, $10 OpenAI), about a third
already spent, and it makes up a new prompt every 30 to 120 seconds."

**Quickly show the other items** (don't click them all):

- **Hide SuJu / Show SuJu**, **Say hi**, **Pin in place**, **Size** (Small, Medium, Large).
- With demo data, you also get **Coat**, **Eyes** and **Speech bubbles** right in this menu.
- **Open dashboard**, **Open at login**, **Quit SuJu**.

## Step 3: The kitten and her moods (2 minutes)

**Do:** move the mouse over the kitten.

**Point at the hover panel**, top to bottom:

1. **Money left**, like `$23.10 left of $35.00`, with a bar.
2. **Today**: what was spent today.
3. **Burn rate**: dollars per hour, and about how many hours the money lasts at that pace.
4. One row per provider (anthropic, openai), and a small **demo data** label so it's never
   confused with real numbers.

**Click:** the kitten once. She hops and says something short. (**Say hi** in the menu does the
same kind of thing.)

**Say:** "She's not just decoration. **Her mood is the budget**, so I notice it without opening a
dashboard."

| Mood | When |
|---|---|
| **happy** | more than 40% of the credits left |
| **worried** | 10–40% left, or at this pace the money runs out within a day |
| **broke** | less than 10% left |
| **surprised** | one prompt cost more than 3× my average, or more than $0.50 (lasts about 4 seconds) |
| **sleepy** | no activity for 20 minutes, or quiet hours at night |

**Say:** "And she **never shows fake or old numbers**. If the tracker isn't reachable she says
*can't reach tracker* instead of showing the last numbers she had."

Also mention: "Clicks go straight through to the apps behind her, except on the cat herself, so
she never gets in the way. I can drag her and pin her somewhere."

## Step 4: The dashboard (3 minutes)

**Click:** cat icon → **Open dashboard**, and log in.

**Say:** "The dashboard runs on my own Mac at `127.0.0.1:8765`. These are my **real** Claude Code
numbers, read from the logs on this computer. No API key needed."

**On Overview, point at, top to bottom:**

1. **Money left**: "The one big number. Credits I entered, minus what I've spent since then."
   Under it, one bar per provider (`$… of $… (…% left)`).
2. **SuJu's mood**, with a reason under it, like *"62% of your credits left"*: "The backend
   decides the mood, and the kitten uses the same answer, so they always agree."
3. **Spent today**, with the number of API calls and tokens.
4. **Burn rate**: dollars per day, plus the last **1 h · 24 h · 7 d**.
5. **Credits last**: "about how many days the money lasts at the current pace."
6. **≈ Prompts left**: "a range, based on what my prompts cost over the last 7 days. Cheap
   prompts give the high end, expensive ones the low end."
7. **Spend per day, last 14 days**: click **Show as table** to show the same numbers as a table.
8. **Today by model** and **Today by token kind**: "Input, output, cache write and cache read are
   priced differently, so I split them."

**Click:** **Prompts** in the top bar.

**Say:** "This is **per-prompt cost**: every API call with its time, model, project, the four
token types, and the cost. This is what the provider's console doesn't show me."

**Optional, if you have a Claude Code window open:** send one short prompt and watch a new row
and the totals update within a few seconds. "It watches the log files and prices new messages
live."

## Step 5: Budget and "My balance is…" (1.5 minutes)

**Click:** **Budget**.

**Point at:** **Credits added**, **Spent since** (the date of the first credit), **Pace** and
**Lasts about**.

**Say:** "The providers don't give a live balance through an API, so I enter the credits I buy,
and SuJu subtracts live usage."

**Point at the "My balance is…" box.**

**Say:** "Once SuJu showed $169.85 while the Console said $178.79. I had entered my balance
*after* already spending about $9 that day, so it was subtracted twice. The fix: I type what the
Console shows, click **Set my balance**, and SuJu adds **one visible entry**, *Balance set to
$…*, to the list below. Nothing is silently rewritten, and I can **Delete** that entry to undo
it."

**Optional, to make the kitten change mood live** (only if you've spent at least a few dollars
since your first credit):

1. Click cat icon → **Data → Real data: SuJu backend (127.0.0.1:8765)** so the kitten follows the
   dashboard.
2. In **My balance is…**, type a tiny balance like `0.50` and click **Set my balance**.
3. Point at **SuJu's mood** on Overview (**broke**) and at the kitten.
4. **Undo it right away:** on Budget, click **Delete** on the *Balance set to $0.50* entry.

## Step 6: Settings follow the kitten (1 minute)

**Click:** cat icon → **Data → Real data: SuJu backend (127.0.0.1:8765)** (if you didn't in
Step 5).

**Say:** "Now the kitten takes her look from the website, not from the menu." The menu now shows
**Colours, speech & quiet hours… (website)** instead of Coat and Eyes.

**Click:** **Settings** in the dashboard. Pick a different **Coat**, click **Save settings**.

**Point at:** the kitten changing colour within a few seconds. "The app checks the website's
settings every 4 seconds with a **read-only** token."

**Also show:**

- **Mode**: **Normal (just a companion)** hides all money; **Developer (cost tracking)** shows it.
- **Show SuJu on the desktop**: untick it and she disappears within a few seconds (no need to
  save); tick it to bring her back.

## Step 7: How the prices work (1 minute)

**Open:** `backend/config/prices.yaml` in the GitHub repo.

**Say:**

- "Prices are **per million tokens**, per model, copied from the official pricing page. The file
  says the source link and the date I checked it."
- "The file has **versions**. Each one has an `effective_from` date. A message is priced with the
  version that was valid on its date, and it **remembers which version** priced it. So when
  prices change, old messages keep the price they were billed at."
- "**Unknown models are never priced at $0.** They show as *⚠ unknown* on the Prompts page and a
  warning on Overview, until I add the model and run a re-price."

## Step 8: Privacy (30 seconds)

**Say:**

- "The server only listens on `127.0.0.1`, so other computers can't reach it, and it checks every
  request's Host and Origin, so other websites can't call it either."
- "All data stays in `~/.suju/` on my Mac. Secrets like admin API keys live in the
  **macOS Keychain**, not in files."
- "The kitten reads data with a **read-only token** that only works from this computer. It can
  read the numbers but can't change anything."

**Click:** cat icon → **Quit SuJu** (only at the very end): "And quitting turns everything off,
the backend too."

## Closing summary (say this at the end)

- **Real problem:** the console shows a balance late and not per prompt. SuJu prices each message
  the moment it happens.
- **Local-first:** reads local logs, runs on `127.0.0.1`, data in `~/.suju/`, nothing sent out.
- **Honest numbers:** versioned prices, unknown models flagged instead of guessed, balance fixes
  as visible entries, and the kitten never shows stale numbers.
- **Tested:** about 220 backend test functions (pytest) and about 115 desktop tests (vitest),
  plus lint and type checks.
- **Shipped:** one Mac app you can download from GitHub.

## Questions you might get

| Question | Short answer |
|---|---|
| "How is it built?" | Two parts in one Mac app. A **Python FastAPI** backend with **SQLite** (log watcher, cost engine, budget, dashboard, login). An **Electron + TypeScript** pet with a **Rive** animation. They talk only over `127.0.0.1`. |
| "Why local-first, not a website?" | The data is on my Mac (Claude Code logs) and it's sensitive. A server couldn't read those logs anyway, and staying on `127.0.0.1` removes a whole class of security problems. |
| "How accurate are the costs?" | Tokens come straight from the logs, split into input, output, cache write and cache read, and each is multiplied by the price for that model and date. Unknown models are flagged, not guessed. If the balance drifts from the Console, **My balance is…** lines it up with one visible entry. |
| "Where does the balance come from? Is there an API?" | Providers don't offer a live credit balance, so I enter my credits and SuJu subtracts live usage. |
| "How does the kitten get live numbers?" | A live stream from the backend (Server-Sent Events) for spending, and the settings are checked every 4 seconds. If the backend is down, she says *can't reach tracker*. |
| "How did you test it?" | pytest for the backend and vitest for the pet. Tests use fakes for the Keychain, email and file locations, so they never touch real data. The pet's "brain" (moods, messages) is plain TypeScript, so it's easy to unit-test. |
| "Why Electron for a small pet?" | I needed a see-through, always-on-top window where clicks pass through, and the Rive animation runs in a web view. The trade-off is a big app, which I'd revisit. |
| "What would you do next?" | Code-signing so macOS doesn't warn, Windows support, a smaller app, and charts by project or model. |
| "Did you use AI tools?" | Be honest: say how you used them, and that you made the design decisions and tested every feature yourself. |

## Tips

- **Don't install during the demo.** The "Open Anyway" step and the account setup take time.
- **Undo any balance change** you make in Step 5 by deleting the *Balance set to $…* entry.
- If the dashboard looks empty, stay on the kitten's demo data and explain that the dashboard
  fills in from Claude Code usage on that Mac.
- If the kitten says *can't reach tracker*, quit SuJu from the menu bar and open it again.
- For deeper questions, [`Architecture.md`](../Architecture.md) has the data flow, mood rules,
  security rules and the decisions log.
