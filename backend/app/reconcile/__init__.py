"""Phase 7: reconciliation - compare SuJu's numbers with the providers' official numbers.

    keys.py      admin keys in the OS Keychain (keyring)
    service.py   fetch + compare + store (run_reconcile)
    explain.py   plain-words likely causes for differences
    __main__.py  CLI: python -m app.reconcile [--days 7] [--provider anthropic]

The HTTP code that talks to the providers is in app/collectors/reconciler.py.
"""
