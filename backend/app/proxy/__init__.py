"""SuJu local proxy (Phase 5): exact usage of your own Anthropic / OpenAI API calls.

Start it:   .venv/bin/python -m app.proxy        (listens on 127.0.0.1:8766)
Then point your scripts at it (details in app/proxy/README.md):

    anthropic.Anthropic(base_url="http://127.0.0.1:8766/anthropic")
    openai.OpenAI(base_url="http://127.0.0.1:8766/openai/v1")

Files:
    settings.py   SUJU_PROXY_* settings (port, upstream URLs, ...)
    app.py        the forwarding app (Starlette + httpx, streaming)
    sse.py        server-sent-event splitter + decompression helper
    __main__.py   `python -m app.proxy` (runs uvicorn)
Usage parsing and saving live in app/collectors/proxy.py.
"""
