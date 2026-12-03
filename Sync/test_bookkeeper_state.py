"""Tests for BookKeeper's headline (All good / Needs attention / Not working / Syncing).

derive_state() is pure, so this runs without a screen or the shop machine.
Usage (from the workspace root):  python3 Sync/test_bookkeeper_state.py
"""

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bookkeeper_gui as gui  # noqa: E402

NOW = time.time()
MIN = 60


def ok(age_min=10, **extra):
    s = {"status": "ok", "kind": "delta", "finished_utc": NOW - age_min * MIN,
         "warning_items": [], "error_items": []}
    s.update(extra)
    return s


def state(summary, lock_age_min=None):
    lock = None if lock_age_min is None else NOW - lock_age_min * MIN
    return gui.derive_state(summary, lock, NOW)


def test_quiet_healthy_hour_is_all_good():
    assert state(ok()) == (gui.GOOD, "")


def test_hidden_books_alone_are_still_all_good():
    hidden = [["1", "A", gui.HIDDEN_PREFIX + "Bookscan status OP is not for the web"]] * 2028
    assert state(ok(warning_items=hidden))[0] == gui.GOOD


def test_books_to_fix_need_attention():
    w = [["1", "A", "No price — synced as Draft"], ["2", "B", "No author"]]
    assert state(ok(warning_items=w)) == (gui.ATTENTION, "2 books to fix in Bookscan")


def test_hiding_paused_needs_attention():
    w = [["—", gui.HIDING_PAUSED, "60 books dropped out"]]
    assert state(ok(warning_items=w)) == (gui.ATTENTION, "Hiding paused")


def test_open_issues_count_even_when_this_run_had_no_warnings():
    # Hometown: created at $0 one hour, unchanged the next. Still unpriced, so still orange.
    open_items = [["9781529539837", "Hometown", "No price — synced as Draft", "2026-12-04"]]
    assert state(ok(warning_items=[], open_issue_items=open_items)) == (gui.ATTENTION, "1 book to fix in Bookscan")


def test_open_issues_replace_this_runs_warnings_in_the_count():
    w = [["1", "A", "Missing author"]]
    open_items = [["1", "A", "Missing author", "2026-12-01"], ["2", "B", "No price — synced as Draft", "2026-12-02"]]
    assert state(ok(warning_items=w, open_issue_items=open_items)) == (gui.ATTENTION, "2 books to fix in Bookscan")


def test_empty_open_issues_is_all_good_with_hidden_books():
    hidden = [["1", "A", gui.HIDDEN_PREFIX + "Bookscan status OP is not for the web"]]
    assert state(ok(warning_items=hidden, open_issue_items=[])) == (gui.GOOD, "")


def test_hiding_paused_still_shows_with_open_issues_list():
    w = [["—", gui.HIDING_PAUSED, "60 books dropped out"]]
    assert state(ok(warning_items=w, open_issue_items=[])) == (gui.ATTENTION, "Hiding paused")


def test_warnings_list_shows_open_issues_with_since():
    w = [["1", "A", "Missing author"],
         ["—", gui.HIDING_PAUSED, "60 books dropped out"],
         ["3", "C", gui.HIDDEN_PREFIX + "Bookscan status OP is not for the web"]]
    open_items = [["1", "A", "Missing author", "2026-12-04"], ["2", "B", "No price — synced as Draft", "2026-12-01"]]
    warnings, hidden = gui.summary_lists({"warning_items": w, "open_issue_items": open_items})
    assert warnings == [["—", gui.HIDING_PAUSED, "60 books dropped out"]] + open_items, warnings
    assert hidden == [["3", "C", "Bookscan status OP is not for the web"]], hidden


def test_warnings_list_falls_back_for_older_summaries():
    w = [["1", "A", "Missing author"], ["3", "C", gui.HIDDEN_PREFIX + "OP"]]
    warnings, hidden = gui.summary_lists({"warning_items": w})
    assert warnings == [["1", "A", "Missing author"]] and hidden == [["3", "C", "OP"]]


def test_failed_run_is_not_working_with_reason():
    s = ok(status="failed", reason="Shopify login failed")
    assert state(s) == (gui.NOT_WORKING, "Shopify login failed")


def test_no_sync_for_two_hours_is_not_working():
    st, detail = state(ok(age_min=125))
    assert st == gui.NOT_WORKING and detail.startswith("No sync since"), detail


def test_per_book_errors_are_not_working():
    s = ok(error_items=[["1", "A", "boom"]])
    assert state(s) == (gui.NOT_WORKING, "1 book failed to sync")


def test_running_with_fresh_heartbeat_is_syncing_even_after_three_hours():
    # A 3-hour full sync: last finish is old, but the heartbeat is fresh.
    assert state(ok(age_min=180), lock_age_min=2) == (gui.SYNCING, "")


def test_dead_run_stale_heartbeat_is_not_working():
    assert state(ok(), lock_age_min=20) == (gui.NOT_WORKING, "Sync stopped partway")


def test_no_summary_yet_is_not_working():
    assert state(None) == (gui.NOT_WORKING, "No sync recorded yet")


def test_old_summary_format_without_status_still_works():
    # Summaries written before this change have only a local 'completed' time.
    completed = time.strftime("%Y-%m-%d %H:%M", time.localtime(NOW - 5 * MIN))
    old = {"completed": completed, "created": 1, "warnings": 0, "errors": 0,
           "warning_items": [], "error_items": []}
    assert state(old)[0] == gui.GOOD


def test_clock_format():
    t = time.mktime((2026, 12, 3, 14, 5, 0, 0, 0, -1))
    assert gui.clock(t) == "2:05 pm"


def test_book_titles_cant_trigger_control_lines():
    pre = "2026-12-03 21:00:39,332 [INFO] "
    created = gui.log_message(pre + "Created  [9780000000001] Getting Started: Sync complete in Mode: easy")
    assert gui.RE_CREATED.search(created)
    for pattern in (gui.RE_STARTED, gui.RE_COMPLETE, gui.RE_MODE, gui.RE_PROGRESS):
        assert not pattern.search(created), pattern.pattern
    assert gui.RE_STARTED.search(gui.log_message(pre + "Started: 2026-12-03 21:00:00"))
    assert gui.RE_PROGRESS.search(gui.log_message(pre + "  Progress: 100/2028 — Created: 0"))
    assert gui.RE_COMPLETE.search(gui.log_message(pre + "Sync complete — Created: 0"))
    warn = gui.log_message(pre + "WARN     [978X] Book ||| " + gui.HIDDEN_PREFIX + "Bookscan status OP is not for the web")
    assert gui.RE_WARN.search(warn).group(1) == "978X"
    err = gui.log_message("2026-12-03 21:00:39,332 [ERROR] Error    [978Y] Book — could not hide from website: boom")
    assert gui.RE_ERROR.search(err).group(1) == "978Y"


if __name__ == "__main__":
    tests = [v for k, v in dict(globals()).items() if k.startswith("test_")]
    for t in tests:
        t()
        print(f"PASS  {t.__name__}")
    print(f"{len(tests)} tests passed")
