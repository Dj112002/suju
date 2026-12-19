"""Estimator (Phase 6): what will an idea or plan cost, in credits?

Modules (pure logic first, database last):
    plan.py      idea / plan file -> work units; local token count (+ optional API count)
    estimate.py  work units x your average API call x prices -> low / likely / high
    history.py   reads your usage history and credits (read-only)
    store.py     the `estimates` table (title + numbers only, unless you opt in)
    service.py   glue used by the CLI and the API
    text.py      plain-text output for the CLI
    __main__.py  `python -m app.estimator ...`

The API routes live in app/api/routes_estimator.py.
"""
