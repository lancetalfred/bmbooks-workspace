"""Tests for run health: lock + heartbeat, run outcome, failure reasons.

Runs without Bookscan files or Shopify. Usage (from the workspace root):
    python3 Sync/test_run_health.py
"""

import json
import os
import sys
import tempfile
import time

os.environ.setdefault("SHOPIFY_ACCESS_TOKEN", "test-unused")   # never used here
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import requests  # noqa: E402

import bookscan_sync as bs  # noqa: E402


def _tmp(name):
    return os.path.join(tempfile.mkdtemp(), name)


def test_second_run_is_refused_while_first_is_alive():
    lock = _tmp("sync.lock")
    assert bs.acquire_lock(lock)
    assert open(lock).read() == str(os.getpid())
    assert not bs.acquire_lock(lock)          # e.g. Sync Now during the hourly run
    bs.release_lock(lock)
    assert bs.acquire_lock(lock)


def _dead_pid():
    import subprocess
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    return proc.pid


def _stale_lock(owner_pid):
    lock = _tmp("sync.lock")
    with open(lock, "w") as f:
        f.write(str(owner_pid))
    old = time.time() - bs.LOCK_STALE_SECONDS - 60
    os.utime(lock, (old, old))                # no heartbeat for 16 min
    return lock


def test_stale_lock_from_a_dead_run_is_taken_over():
    lock = _stale_lock(_dead_pid())           # power cut / killed
    assert bs.acquire_lock(lock)
    assert open(lock).read() == str(os.getpid())


def test_stale_lock_from_a_live_stuck_run_is_left_alone():
    lock = _stale_lock(os.getpid())           # process alive but silent: never run alongside it
    assert not bs.acquire_lock(lock)


def test_release_only_removes_our_own_lock():
    lock = _stale_lock(_dead_pid())           # someone else's lock
    bs.release_lock(lock)
    assert os.path.exists(lock)


def test_heartbeat_keeps_a_long_run_alive():
    lock = _tmp("sync.lock")
    assert bs.acquire_lock(lock)
    old = time.time() - bs.LOCK_STALE_SECONDS - 60
    os.utime(lock, (old, old))
    bs.heartbeat(lock)                        # a 3-hour full sync keeps touching it
    assert not bs.acquire_lock(lock)


def _http_error(code):
    r = requests.Response()
    r.status_code = code
    return requests.HTTPError(response=r)


def test_failure_reasons_are_plain_english():
    cases = [
        (bs.MissingTokenError("x"), "Shopify login failed"),
        (_http_error(401), "Shopify login failed"),
        (_http_error(503), "Shopify had a problem"),
        (requests.ConnectionError("x"), "No internet, or Shopify unreachable"),
        (requests.Timeout("x"), "No internet, or Shopify unreachable"),
        (RuntimeError("DBF schema validation failed — halting"), "Bookscan files changed"),
        (json.JSONDecodeError("x", "", 0), "Sync record damaged"),
        (FileNotFoundError("MASTER.DBF"), "Can't read the Bookscan files"),
        (ValueError("x"), "Unexpected problem"),
    ]
    for exc, want in cases:
        assert bs.failure_reason(exc) == want, (exc, bs.failure_reason(exc))


class _Patch:
    """Point the sync at temp files and a fake run, then restore."""

    def __init__(self, inner, **flags):
        self.inner, self.flags = inner, flags

    def __enter__(self):
        d = tempfile.mkdtemp()
        self.saved = {k: getattr(bs, k) for k in
                      ("_run_sync_inner", "SUMMARY_FILE", "LOCK_FILE", "ONCE", "DRY_RUN", "ISBN_FILTER", "_notify")}
        bs._run_sync_inner = self.inner
        bs.SUMMARY_FILE = os.path.join(d, "last_run_summary.json")
        bs.LOCK_FILE = os.path.join(d, "sync.lock")
        bs.ONCE = False
        bs.DRY_RUN = self.flags.get("dry", False)
        bs.ISBN_FILTER = self.flags.get("isbn")
        self.toasts = []
        bs._notify = lambda title, msg: self.toasts.append(msg)
        return self

    def __exit__(self, *exc):
        for k, v in self.saved.items():
            setattr(bs, k, v)


def _boom():
    raise requests.ConnectionError("network down")


def test_failed_run_is_recorded_and_lock_released():
    with _Patch(_boom) as p:
        bs.run_sync()
        data = json.load(open(bs.SUMMARY_FILE, encoding="utf-8"))
        assert data["status"] == "failed" and data["kind"] == "delta", data
        assert data["reason"] == "No internet, or Shopify unreachable"
        assert data["finished_utc"] > 0 and data["error_items"] == []
        assert not os.path.exists(bs.LOCK_FILE)
        assert p.toasts and "Sync failed" in p.toasts[0]


def test_dry_and_isbn_runs_leave_the_summary_alone():
    for flags in ({"dry": True}, {"isbn": "9780000000000"}):
        with _Patch(_boom, **flags):
            bs.run_sync()
            assert not os.path.exists(bs.SUMMARY_FILE), flags


def test_skipped_when_another_run_holds_the_lock():
    ran = []
    with _Patch(lambda: ran.append(1)):
        assert bs.acquire_lock()
        bs.run_sync()
        assert ran == [] and os.path.exists(bs.LOCK_FILE)   # didn't run, didn't steal the lock


def test_popup_always_says_successful():
    assert bs.success_toast(3, 12, 0, 0, 0, 0) == ("BookKeeper ✓", "Bookscan ↔ Shopify sync successful — 3 new, 12 updated")
    title, msg = bs.success_toast(0, 1, 2, 1, 0, 0)
    assert title == "BookKeeper ⚠" and msg.startswith("Bookscan ↔ Shopify sync successful")
    assert msg.endswith("· 2 hidden · 1 book to fix"), msg
    assert bs.success_toast(0, 0, 0, 0, 0, 2028)[1].endswith("· hiding paused")
    assert bs.success_toast(0, 0, 3, 0, 0, 0)[0] == "BookKeeper ✓"   # hidden alone is fine


def test_atomic_write_leaves_no_temp_file():
    path = _tmp("state.json")
    bs._write_json_atomic(path, {"a": 1})
    bs._write_json_atomic(path, {"a": 2})
    assert json.load(open(path)) == {"a": 2}
    assert not os.path.exists(path + ".tmp")


if __name__ == "__main__":
    tests = [v for k, v in dict(globals()).items() if k.startswith("test_")]
    for t in tests:
        t()
        print(f"PASS  {t.__name__}")
    print(f"{len(tests)} tests passed")
