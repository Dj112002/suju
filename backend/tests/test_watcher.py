import hashlib
import json
import threading
import time

import pytest
from sqlalchemy import func, select

from app.collectors.claude_code_watcher import (
    find_log_files,
    import_all,
    ingest_file,
    parse_line,
    project_name_for,
    watch_projects,
)
from app.db.models import IngestFile, UsageEvent
from tests.conftest import FIXTURES, PROJECT


def assistant_line(msg_id, model="claude-opus-5-5", ts="2026-12-12T13:00:00.000Z", **usage):
    """Build a synthetic Claude Code assistant line."""
    usage.setdefault("input_tokens", 1)
    usage.setdefault("output_tokens", 1)
    record = {
        "type": "assistant",
        "sessionId": "session-test",
        "timestamp": ts,
        "message": {"id": msg_id, "model": model, "content": [], "usage": usage},
    }
    return json.dumps(record) + "\n"


def events(db):
    return {e.message_id: e for e in db.scalars(select(UsageEvent))}


# ---- parse_line --------------------------------------------------------------


def test_parse_line_reads_usage_only():
    line = (FIXTURES / "projects" / PROJECT / "session-aaaa.jsonl").read_text().splitlines()[4]
    msg = parse_line(line, PROJECT)
    assert msg.message_id == "msg_B"
    assert msg.model == "claude-opus-5-5"
    assert (msg.input_tokens, msg.output_tokens, msg.thinking_tokens) == (5, 100, 40)
    assert (msg.cache_write_5m, msg.cache_write_1h, msg.cache_read) == (1000, 2000, 20000)
    assert msg.session_id == "session-aaaa" and msg.project == PROJECT
    assert msg.ts.isoformat() == "2026-12-12T12:02:00+00:00"
    # No text field exists on the parsed object.
    assert "SYNTHETIC" not in repr(msg)


def test_parse_line_skips_non_assistant_and_synthetic():
    assert parse_line('{"type":"user","message":{"content":"x"}}') is None
    synthetic = assistant_line("m1", model="<synthetic>")
    assert parse_line(synthetic) is None


def test_parse_line_without_cache_split_counts_writes_as_5m():
    msg = parse_line(assistant_line("m1", cache_creation_input_tokens=400))
    assert (msg.cache_write_5m, msg.cache_write_1h) == (400, 0)


def test_parse_line_bad_json_raises():
    with pytest.raises(ValueError):
        parse_line("not json")


def test_project_name_and_file_discovery(projects_dir):
    files = find_log_files(projects_dir)
    assert len(files) == 2  # main session + sub-agent transcript
    for f in files:
        assert project_name_for(f, projects_dir) == PROJECT


# ---- import / dedupe -----------------------------------------------------------


def test_import_all_dedupes_and_prices(db, projects_dir, book):
    stats = import_all(db, projects_dir, book)
    ev = events(db)
    # msg_A appears 3 times (2 lines in the session + 1 copy in the sub-agent file).
    assert set(ev) == {"msg_A", "msg_B", "msg_C", "msg_D", "msg_E"}
    assert stats.new_events == 5
    assert stats.bad_lines == 1

    assert ev["msg_A"].cost_usd == pytest.approx(0.01004)
    assert ev["msg_B"].cost_usd == pytest.approx(0.02702)
    assert ev["msg_C"].cost_usd == pytest.approx(0.00085)  # dated Haiku 4.5 id
    assert ev["msg_C"].is_subagent is True
    assert ev["msg_A"].price_version == "anthropic-2026-12-12"


def test_unknown_model_flagged_not_zero(db, projects_dir, book):
    import_all(db, projects_dir, book)
    d = events(db)["msg_D"]
    assert d.cost_usd is None
    assert d.cost_status == "unknown_model"
    assert d.price_version is None


def test_rerun_does_not_double_count(db, projects_dir, book):
    import_all(db, projects_dir, book)
    again = import_all(db, projects_dir, book)
    assert again.new_events == 0 and again.lines_read == 0  # offsets remembered
    assert db.scalar(select(func.count(UsageEvent.id))) == 5


def test_forgotten_offsets_still_do_not_double_count(db, projects_dir, book):
    import_all(db, projects_dir, book)
    db.query(IngestFile).delete()
    db.commit()
    again = import_all(db, projects_dir, book)
    assert again.new_events == 0 and again.duplicates > 0
    assert db.scalar(select(func.count(UsageEvent.id))) == 5


def test_incremental_append_and_partial_line(db, projects_dir, book):
    path = projects_dir / PROJECT / "session-aaaa.jsonl"
    import_all(db, projects_dir, book)

    full = assistant_line("msg_NEW", output_tokens=1000)
    with open(path, "a") as fh:
        fh.write(full[:40])  # Claude Code is half-way through writing a line
    assert ingest_file(db, path, projects_dir, book).new_events == 0

    with open(path, "a") as fh:
        fh.write(full[40:])
    stats = ingest_file(db, path, projects_dir, book)
    assert stats.new_events == 1 and stats.lines_read == 1
    assert events(db)["msg_NEW"].output_tokens == 1000


def test_duplicate_with_bigger_numbers_updates(db, projects_dir, book):
    path = projects_dir / PROJECT / "session-aaaa.jsonl"
    import_all(db, projects_dir, book)
    with open(path, "a") as fh:
        fh.write(
            assistant_line(
                "msg_E", ts="2026-12-11T12:00:00.000Z", input_tokens=1000, output_tokens=2000
            )
        )
    stats = ingest_file(db, path, projects_dir, book)
    assert stats.updated_events == 1
    e = events(db)["msg_E"]
    assert e.output_tokens == 2000
    assert e.cost_usd == pytest.approx((1000 * 4 + 2000 * 20) / 1e6)


def test_truncated_file_is_reread_safely(db, projects_dir, book):
    path = projects_dir / PROJECT / "session-aaaa.jsonl"
    import_all(db, projects_dir, book)
    path.write_text(assistant_line("msg_A") + assistant_line("msg_Z"))  # smaller file
    stats = ingest_file(db, path, projects_dir, book)
    assert stats.new_events == 1  # only msg_Z is new
    assert db.scalar(select(func.count(UsageEvent.id))) == 6


# ---- privacy / read-only -----------------------------------------------------------


def _tree_digest(folder):
    h = hashlib.sha256()
    for p in sorted(folder.rglob("*")):
        h.update(str(p.relative_to(folder)).encode())
        if p.is_file():
            h.update(p.read_bytes())
    return h.hexdigest()


def test_no_text_stored_and_logs_untouched(tmp_path, session_factory, projects_dir, book):
    before = _tree_digest(projects_dir)
    with session_factory() as db:
        import_all(db, projects_dir, book)
    assert _tree_digest(projects_dir) == before  # read-only on the log folder

    raw_db = b"".join(p.read_bytes() for p in tmp_path.glob("test.db*"))
    assert b"SYNTHETIC" not in raw_db  # no prompt/response text in the database


# ---- watch -----------------------------------------------------------------------


def test_watch_picks_up_new_lines(session_factory, projects_dir, book):
    with session_factory() as db:
        import_all(db, projects_dir, book)

    seen = []
    stop = threading.Event()

    def on_batch(stats):
        seen.extend(e.message_id for e in stats.changed)
        if "msg_LIVE" in seen:
            stop.set()

    thread = threading.Thread(
        target=watch_projects,
        args=(session_factory, projects_dir, book),
        kwargs={"on_batch": on_batch, "stop_event": stop, "force_polling": True},
        daemon=True,
    )
    thread.start()
    time.sleep(0.5)  # let the watcher start
    with open(projects_dir / PROJECT / "session-aaaa.jsonl", "a") as fh:
        fh.write(assistant_line("msg_LIVE"))

    thread.join(timeout=15)
    stop.set()
    assert "msg_LIVE" in seen
