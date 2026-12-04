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


def test_popup_always_says_successful():
    assert gui.notification_for(ok(created=3, updated=12)) == ("BookKeeper ✓", "Bookscan ↔ Shopify sync successful — 3 new, 12 updated")
    hidden = [["1", "A", gui.HIDDEN_PREFIX + "Bookscan status OP is not for the web"]] * 2
    s = ok(created=0, updated=1, hidden=2, warning_items=hidden + [["2", "B", "No price — synced as Draft"]])
    title, msg = gui.notification_for(s)
    assert title == "BookKeeper ⚠" and msg.endswith("· 2 hidden · 1 book to fix"), msg
    paused = ok(warning_items=[["—", gui.HIDING_PAUSED, "x"]])
    assert gui.notification_for(paused)[1].endswith("· hiding paused")
    assert gui.notification_for(ok(hidden=3))[0] == "BookKeeper ✓"     # hidden alone is fine


def test_failed_run_popup():
    t, m = gui.notification_for(ok(status="failed", reason="Shopify login failed"))
    assert t == "BookKeeper ✖" and m == "Sync failed — Shopify login failed. Contact Lance."


class _FakeApp:
    """Just enough of BookKeeperApp to test _announce without a window."""
    _announce = gui.BookKeeperApp._announce

    def __init__(self, last):
        self._last_notified = last


def test_announce_only_new_runs():
    shown = []
    real = gui.show_notification
    gui.show_notification = lambda t, m: shown.append(m)
    try:
        app = _FakeApp(None)                       # startup load: never announced
        app._announce(ok(age_min=5))
        assert shown == []
        first = ok(age_min=5)
        app = _FakeApp(gui.finished_at(first))     # startup done, old result remembered
        app._announce(first)
        assert shown == []                         # same run: no repeat
        app._announce(ok(age_min=0, created=1))    # a new run finished
        assert len(shown) == 1 and "1 new" in shown[0]
    finally:
        gui.show_notification = real


if __name__ == "__main__":
    tests = [v for k, v in dict(globals()).items() if k.startswith("test_")]
    for t in tests:
        t()
        print(f"PASS  {t.__name__}")
    print(f"{len(tests)} tests passed")
