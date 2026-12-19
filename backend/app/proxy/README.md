# SuJu local proxy (Phase 5)

Your own scripts send their Anthropic / OpenAI calls through SuJu. SuJu passes each
call on unchanged, sends the answer back unchanged (streaming included), and saves the
exact token `usage` with its cost in `~/.suju/suju.db` (`source = "proxy"`).

**Privacy:** your API key goes straight through to Anthropic / OpenAI and is never
stored or logged. Prompt and response text is never stored. Only ids, model names,
token counts and costs are saved.

## 1. Start it

```bash
cd ~/Desktop/Jun_proj/api_monitor/backend
.venv/bin/python -m app.proxy            # listens on http://127.0.0.1:8766 (Ctrl+C stops)
SUJU_PROXY_PORT=9000 .venv/bin/python -m app.proxy   # another port
```

It only listens on `127.0.0.1`, so nothing else on your network can use it.

## 2. Point your scripts at it

The first part of the URL picks the provider: `/anthropic` or `/openai`.

**Anthropic Python SDK** (`pip install anthropic`):

```python
import anthropic

client = anthropic.Anthropic(base_url="http://127.0.0.1:8766/anthropic")
# the API key is still read from ANTHROPIC_API_KEY as usual
```

**OpenAI Python SDK** (`pip install openai`). Note the `/v1` at the end:

```python
import openai

client = openai.OpenAI(base_url="http://127.0.0.1:8766/openai/v1")
# the API key is still read from OPENAI_API_KEY as usual
```

**Without changing code:** both SDKs read an environment variable.

```bash
export ANTHROPIC_BASE_URL=http://127.0.0.1:8766/anthropic
export OPENAI_BASE_URL=http://127.0.0.1:8766/openai/v1
python my_script.py
```

The async clients (`AsyncAnthropic`, `AsyncOpenAI`) take the same `base_url`.

## 3. What gets recorded

| Provider | Endpoint | Usage read from |
|---|---|---|
| Anthropic | `POST /v1/messages` (normal and `stream=True`) | `usage` / `message_start` + `message_delta` (cumulative) |
| OpenAI | `POST /v1/chat/completions` (normal and streamed) | `usage` / the final usage chunk |
| OpenAI | `POST /v1/responses` (normal and streamed) | `usage` / the `response.completed` event |

Thinking / reasoning tokens, cache reads and writes (Anthropic 5 min / 1 h, OpenAI
30 min / 12 h), web searches, fast mode / OpenAI service tier and Anthropic's US-only
inference are all included. Other endpoints (token counting, model lists, files,
batches, ...) are passed through but not recorded.

**Streamed OpenAI chat calls:** OpenAI only reports usage in a stream when the request
sets `stream_options={"include_usage": True}`. If your request doesn't, SuJu adds it and
hides the extra usage chunk again, so your script sees the stream it asked for. Set
`SUJU_PROXY_OPENAI_STREAM_USAGE=false` to forward such requests byte-for-byte instead
(their usage is then not recorded).

## 4. Check it

```bash
curl http://127.0.0.1:8766/_suju/health      # {"ok": true, "calls_saved": ...}
.venv/bin/python -m app.cli today            # proxy calls are in the daily report
```

The dashboard (Phase 2) shows `GET /api/proxy/status`: running or not, calls and cost today.

## 5. Settings (`SUJU_PROXY_*`, in the environment or `backend/.env`)

| Name | Default | Meaning |
|---|---|---|
| `SUJU_PROXY_PORT` | `8766` | port to listen on |
| `SUJU_PROXY_OPENAI_STREAM_USAGE` | `true` | add `include_usage` to streamed OpenAI chat calls (see above) |
| `SUJU_PROXY_READ_TIMEOUT` | `600` | seconds to wait for the real API (long thinking calls) |
| `SUJU_PROXY_ANTHROPIC_UPSTREAM` / `SUJU_PROXY_OPENAI_UPSTREAM` | the real APIs | for testing only; must be `https://` |

## 6. Limits

- If a stream is cut off (you stop reading, network error), Anthropic calls are saved
  with the tokens seen so far (a lower bound). OpenAI only sends usage at the very end,
  so a cut-off OpenAI stream isn't recorded. The log says so.
- OpenAI background mode (`background=True`): the usage only arrives later, when you
  fetch the finished response, so it isn't recorded.
- Prices: OpenAI Ultrafast / Scale tiers are flagged "pricing_error" (not guessed);
  Batch, background discounts and data-residency surcharges aren't modelled.
