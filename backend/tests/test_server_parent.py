"""The bundled backend stops itself when the SuJu app that started it is gone (app/server.py)."""

import threading

from app.server import exit_with_parent


def test_stops_when_the_parent_changes():
    ppids = iter(
        [100, 100, 100, 1]
    )  # start, two checks with the app alive, then launchd (app gone)
    stopped = threading.Event()
    thread = exit_with_parent(get_ppid=lambda: next(ppids), stop=stopped.set, every=0.01)
    assert stopped.wait(2) and not thread.join(2) and not thread.is_alive()


def test_keeps_running_while_the_parent_is_alive():
    stopped = threading.Event()
    done = threading.Event()
    exit_with_parent(get_ppid=lambda: 100, stop=stopped.set, every=0.01, done=done)
    assert not stopped.wait(0.1)
    done.set()  # end the watcher
