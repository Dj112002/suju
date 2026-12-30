# Try it yourself: step-by-step walkthrough (about 10 minutes)

This guide takes you through everything SuJu does, one click at a time.

- Code: https://github.com/Dj112002/suju
- Download: https://github.com/Dj112002/suju/releases/latest (`SuJu-mac-arm64.zip`)

## What SuJu does

SuJu is a local-first cost tracker for LLM APIs. It reads Claude Code's logs on your Mac, prices
every message with a versioned price file, and shows the money left, today's spend and the burn
rate. A small desktop kitten shows the same budget as a mood, and nothing leaves your computer.

## Before you start

- **Install it.** It needs a Mac with Apple silicon (M1 or newer).
  1. Download `SuJu-mac-arm64.zip` from the release page.
  2. Unzip it and move `SuJu.app` to **Applications**.
  3. Open it. The app isn't code-signed, so macOS blocks it the first time. Open
     **System Settings → Privacy & Security** and click **Open Anyway**.
- **Set up the dashboard once.** Click the cat icon in the menu bar → **Open dashboard**. On
  **Create your account**, pick a username and password. Then on the **Budget** page, under
  **I added credits**, enter the credits you bought (for example from the Claude Console).
- **Where the numbers come from.**
  - The **kitten** can use **demo data** (made-up numbers) from the menu-bar menu
    (**Data → Demo data (made up)**). You need no API keys and no real spending for that.
  - The **dashboard** always shows real numbers: it reads **your own** Claude Code logs on that
    Mac. It needs no API keys either, and the data stays on your Mac. If the Mac has never used
    Claude Code, the dashboard will be mostly empty; the kitten's demo data still works.
- **The "sleepy" mood.** After 20 minutes with no Claude Code prompts, the dashboard's mood says
  **sleepy** ("no activity for a while"). Send a Claude Code prompt and it wakes up.

## Step 1: Open the app (30 seconds)

**Click:** open **SuJu** from Applications (or it's already running if you turned on
**Open at login**).

**You'll see:** the kitten gliding onto the screen, and a cat icon in the menu bar. This one app
has two parts inside: a Python backend that does the tracking, and the desktop pet. Opening it
starts both; quitting it stops both.

## Step 2: The menu-bar menu and demo data (1 minute)

**Click:** the cat icon in the menu bar.

**Look at the top line**, for example `SuJu · happy · $23.10 left · demo data`. The menu always
shows her mood and the money left, so you can check it without opening anything.

**Click:** **Data → Demo data (made up)**.

The kitten now uses made-up numbers: **$35 of credits** ($25 Anthropic, $10 OpenAI), about a
third already spent, and a new made-up prompt every 30 to 120 seconds.

**Other items in the menu:**

- **Hide SuJu / Show SuJu**, **Say hi**, **Pin in place**, **Size** (Small, Medium, Large).
- With demo data, you also get **Coat**, **Eyes** and **Speech bubbles** right in this menu.
- **Open dashboard**, **Open at login**, **Quit SuJu**.

## Step 3: The kitten and her moods (2 minutes)

**Do:** move the mouse over the kitten.

**You'll see a hover panel**, top to bottom:

1. **Money left**, like `$23.10 left of $35.00`, with a bar.
2. **Today**: what was spent today. If some calls used a model with no known price, an orange
   line says how many (and which models). Their cost isn't in the totals, so real spend is higher.
3. **Burn rate**: dollars per hour, and how long until the **first** provider runs out at that
   pace (named when you have more than one).
4. One row per provider (Anthropic, OpenAI) with how long its credits last; the one that runs
   out first is marked. A small **demo data** label means it's never confused with real numbers.

When credits get low, SuJu names the provider: "only 5% left on OpenAI…".

**Click:** the kitten once. She hops and says something short. (**Say hi** in the menu does the
same kind of thing.)

Her mood follows the budget:

| Mood | When |
|---|---|
| **happy** | more than 40% of the credits left |
| **worried** | 10–40% left, or at this pace the money runs out within a day |
| **broke** | less than 10% left |
| **surprised** | one prompt cost more than 3× your average, or more than $0.50 (lasts about 4 seconds) |
| **sleepy** | no activity for 20 minutes, or quiet hours at night |

She never shows fake or old numbers: if the tracker isn't reachable she says *can't reach
tracker* instead of showing the last numbers she had.

Clicks go straight through to the apps behind her, except on the cat herself. You can drag her
and pin her somewhere.

## Step 4: The dashboard (3 minutes)

**Click:** cat icon → **Open dashboard**, and log in.

The dashboard runs on your own Mac at `127.0.0.1:8765`. It shows your **real** Claude Code
numbers, read from the logs on that computer. No API key needed.

**On Overview, top to bottom:**

1. **Money left**: the one big number. The credits you entered, minus what you've spent since
   then. Under it, one bar per provider (`$… of $… (…% left)`).
2. **SuJu's mood**, with a reason under it, like *"62% of your credits left"*. The backend
   decides the mood, and the kitten uses the same answer, so they always agree.
3. **Spent today**, with the number of API calls and tokens.
4. **Burn rate**: dollars per day, plus the last **1 h · 24 h · 7 d**.
5. **Credits last**: about how many days the money lasts at the current pace.
6. **≈ Prompts left**: a range, based on what your prompts cost over the last 7 days. Cheap
   prompts give the high end, expensive ones the low end.
7. **Spend per day, last 14 days**: click **Show as table** to see the same numbers as a table.
8. **Today by model** and **Today by token kind**: input, output, cache write and cache read are
   priced differently, so they're split.

**Click:** **Prompts** in the top bar.

This shows **per-prompt cost**: every API call with its time, model, project (your project folder
name), the four token types, and the cost.

**Optional, if you have a Claude Code window open:** send one short prompt and watch a new row
and the totals update within a few seconds. SuJu watches the log files and prices new messages
live.

## Step 5: Budget and "My balance is…" (1.5 minutes)

**Click:** **Budget**.

**You'll see:** **Credits added**, **Spent since** (the date of the first credit), **Pace** and
**Lasts about**.

The providers don't give a live balance through an API, so you enter the credits you buy, and
SuJu subtracts live usage.

**The "My balance is…" box** lines SuJu up with the provider's console. If the numbers drift
(for example, you entered your balance *after* already spending some of it that day, so it was
subtracted twice), type what the Console shows and click **Set my balance**. SuJu adds **one
visible entry**, *Balance set to $…*, to the list below. Nothing is silently rewritten, and you
can **Delete** that entry to undo it.

**Optional: make the kitten change mood live** (only if you've spent at least a few dollars
since your first credit):

1. Click cat icon → **Data → Real data: SuJu backend (127.0.0.1:8765)** so the kitten follows the
   dashboard.
2. In **My balance is…**, type a tiny balance like `0.50` and click **Set my balance**.
3. Look at **SuJu's mood** on Overview (**broke**) and at the kitten.
4. **Undo it right away:** on Budget, click **Delete** on the *Balance set to $0.50* entry.

## Step 6: Settings follow the kitten (1 minute)

**Click:** cat icon → **Data → Real data: SuJu backend (127.0.0.1:8765)** (if you didn't in
Step 5).

Now the kitten takes her look from the website, not from the menu. The menu shows
**Colours, speech & quiet hours… (website)** instead of Coat and Eyes.

**Click:** **Settings** in the dashboard. Pick a different **Coat**, click **Save settings**.

**You'll see:** the kitten changing colour within a few seconds. The app checks the website's
settings every 4 seconds with a **read-only** token.

**Also try:**

- **Mode**: **Normal (just a companion)** hides all money; **Developer (cost tracking)** shows it.
- **Show SuJu on the desktop**: untick it and she disappears within a few seconds (no need to
  save); tick it to bring her back.

## Step 7: How the prices work (1 minute)

**Open:** [`backend/config/prices.yaml`](../backend/config/prices.yaml) in the GitHub repo.

- Prices are **per million tokens**, per model, copied from the official pricing page. The file
  says the source link and the date it was checked.
- The file has **versions**. Each one has an `effective_from` date. A message is priced with the
  version that was valid on its date, and SuJu **remembers which version** priced it. So when
  prices change, old messages keep the price they were billed at.
- **Unknown models are never priced at $0.** They show as *⚠ unknown* on the Prompts page and a
  warning on Overview, until the model is added and a re-price is run.

## Step 8: Privacy (30 seconds)

- The server only listens on `127.0.0.1`, so other computers can't reach it, and it checks every
  request's Host and Origin, so other websites can't call it either.
- All data stays in `~/.suju/` on your Mac. Secrets like admin API keys live in the
  **macOS Keychain**, not in files.
- The kitten reads data with a **read-only token** that only works from that computer. It can
  read the numbers but can't change anything.

**Click:** cat icon → **Quit SuJu** when you're done. Quitting turns everything off, the backend
too.

## If something looks wrong

- **The dashboard looks empty:** it fills in from Claude Code usage on that Mac. Use the kitten's
  demo data in the meantime.
- **The kitten says *can't reach tracker*:** quit SuJu from the menu bar and open it again.
- **You changed your balance in Step 5:** undo it by deleting the *Balance set to $…* entry on
  the Budget page.
- **Want the details?** [`Architecture.md`](../Architecture.md) has the data flow, mood rules,
  security rules and the decisions log.
