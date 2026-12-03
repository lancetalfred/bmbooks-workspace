"""Tests for open issues: books to fix in Bookscan stay listed until they're fixed.

Pure functions and fake data only: no Bookscan files, no Shopify.
Usage (from the workspace root):  python3 Sync/test_open_issues.py
"""

import json
import os
import sys
import tempfile

os.environ.setdefault("SHOPIFY_ACCESS_TOKEN", "test-unused")   # import needs one; never used here
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bookscan_sync as bs  # noqa: E402

DAY1, DAY2, DAY3 = "2026-12-04", "2026-12-05", "2026-12-06"


def book(isbn="9780000000001", title="Hometown", price=0.0, author="An Author", binding_code="PB"):
    return {"isbn": isbn, "title": title, "price": price, "author": author, "binding_code": binding_code}


def run(open_issues, processed, prev_fields, today, dropped=()):
    """What one sync run does to the open issues: dropped books are forgotten,
    each processed book is re-checked, unchanged books are left alone."""
    bs.forget_issues(open_issues, dropped)
    for p in processed:
        bs.record_issues(open_issues, p["isbn"], p["title"], bs.book_issues(p, prev_fields.get(p["isbn"])), today)
    return open_issues


def test_zero_price_book_stays_open_until_priced():
    hometown = book(price=0.0)
    issues = run({}, [hometown], {}, DAY1)                        # created at $0
    assert issues[hometown["isbn"]]["issues"] == ["No price — synced as Draft"], issues

    run(issues, [], {}, DAY2)                                      # next hour: unchanged, not processed
    assert hometown["isbn"] in issues                              # still orange

    priced = book(price=34.99)
    run(issues, [priced], {priced["isbn"]: {"price": 0.0}}, DAY3)  # Louisa prices it
    assert issues == {}, issues                                    # 0 -> price is not a price jump


def test_only_price_problems_stay_on_the_list():
    oi = {}
    bs.record_issues(oi, "A", "Pencil case", ["Missing author", "Unknown binding: FO"], "2026-12-04")
    assert oi == {}                                   # shows for the run only, not kept
    bs.record_issues(oi, "B", "Hometown", ["No price — synced as Draft", "Missing author"], "2026-12-04")
    assert oi["B"]["issues"] == ["No price — synced as Draft"], oi
    bs.record_issues(oi, "C", "Typo", ["Price changed a lot: $24.99 → $249.90 — check in Bookscan"], "2026-12-04")
    assert "C" in oi


def test_since_date_is_kept_while_issues_change():
    issues = run({}, [book(price=0.0, author="")], {}, DAY1)
    run(issues, [book(price=0.0, author="Fixed Author")], {}, DAY3)
    entry = issues["9780000000001"]
    assert entry["since"] == DAY1 and entry["issues"] == ["No price — synced as Draft"], entry


def test_dropped_book_is_removed():
    issues = run({}, [book(isbn="A", price=0), book(isbn="B", price=0)], {}, DAY1)
    run(issues, [], {}, DAY2, dropped={"A": ("A", "Bookscan status OP is not for the web")})
    assert list(issues) == ["B"], issues


def test_price_jump_up_and_down_is_flagged():
    up = bs.price_jump_issue(24.99, 249.90)
    assert up == "Price changed a lot: $24.99 → $249.90 — check in Bookscan", up
    assert bs.price_jump_issue(40.0, 15.0)                         # under half
    assert bs.price_jump_issue(20.0, 40.0) is None                 # exactly 2x is fine
    assert bs.price_jump_issue(20.0, 10.0) is None                 # exactly half is fine
    assert bs.price_jump_issue(24.99, 27.99) is None


def test_zero_on_either_side_is_not_a_jump():
    assert bs.price_jump_issue(0, 34.99) is None                   # just priced
    assert bs.price_jump_issue(None, 34.99) is None                # new book, no previous snapshot
    assert bs.price_jump_issue(34.99, 0) is None                   # "No price" covers this


def test_price_jump_is_an_open_issue_and_clears_next_processed_run():
    isbn = "9780000000002"
    issues = run({}, [book(isbn=isbn, price=249.90)], {isbn: {"price": 24.99}}, DAY1)
    assert issues[isbn]["issues"][0].startswith("Price changed a lot"), issues
    run(issues, [], {}, DAY2)                                      # unchanged: still open
    assert isbn in issues
    run(issues, [book(isbn=isbn, price=249.90)], {isbn: {"price": 249.90}}, DAY3)   # e.g. a sale changes stock
    assert issues == {}, issues


def test_new_book_has_no_price_jump():
    assert bs.book_issues(book(price=500.0), None) == []


def test_hidden_and_paused_are_not_open_issues():
    # Only book_issues() feeds open issues; hidden/paused rows live in warning_items only.
    issues = run({}, [book(isbn="OK", price=20)], {}, DAY1)
    assert issues == {}
    assert bs.open_issue_items(issues) == []


def test_summary_rows_have_issues_and_since_oldest_first():
    issues = {
        "B": {"title": "Book B", "issues": ["No price — synced as Draft", "Missing author"], "since": DAY2},
        "A": {"title": "Book A", "issues": ["Missing author"], "since": DAY1},
    }
    assert bs.open_issue_items(issues) == [
        ["A", "Book A", "Missing author", DAY1],
        ["B", "Book B", "No price — synced as Draft | Missing author", DAY2],
    ]


def test_summary_contains_open_issue_items():
    saved = bs.SUMMARY_FILE
    bs.SUMMARY_FILE = os.path.join(tempfile.mkdtemp(), "last_run_summary.json")
    try:
        items = bs.open_issue_items({"A": {"title": "Book A", "issues": ["Missing author"], "since": DAY1}})
        bs.write_summary("ok", "delta", warning_items=[], open_issues=len(items), open_issue_items=items)
        data = json.load(open(bs.SUMMARY_FILE, encoding="utf-8"))
        assert data["open_issues"] == 1 and data["open_issue_items"] == items, data
        assert data["warning_items"] == []                         # this run's warnings, unchanged
    finally:
        bs.SUMMARY_FILE = saved


def test_old_state_without_key_loads_and_seeds_once():
    saved = bs.STATE_FILE
    bs.STATE_FILE = os.path.join(tempfile.mkdtemp(), "sync_state.json")
    try:
        with open(bs.STATE_FILE, "w") as f:
            json.dump({"last_run": None, "hashes": {"X": "h"}, "fields": {}, "bookscan_tags": {}}, f)
        state = bs.load_state()
        assert bs.initial_open_issues(state, [], DAY1) == ({}, True)   # loads as {}

        products = [book(isbn="X", price=0), book(isbn="Y", price=20)]
        issues, seeded = bs.initial_open_issues(state, products, DAY1)
        assert seeded and list(issues) == ["X"], issues                # unfixed book found without being processed

        bs.save_state(bs.build_state({"X": "h"}, {}, {}, 0, issues))
        state = bs.load_state()
        again, seeded = bs.initial_open_issues(state, products + [book(isbn="Z", price=0)], DAY2)
        assert not seeded and list(again) == ["X"], again              # saved list used, no re-seed
    finally:
        bs.STATE_FILE = saved


def test_fresh_install_does_not_seed():
    saved = bs.STATE_FILE
    bs.STATE_FILE = os.path.join(tempfile.mkdtemp(), "missing.json")
    try:
        assert bs.initial_open_issues(bs.load_state(), [book(price=0)], DAY1) == ({}, False)
    finally:
        bs.STATE_FILE = saved


def test_build_state_keeps_every_key():
    state = bs.build_state({"h": 1}, {"f": 1}, {"t": 1}, 3, {"i": 1})
    assert set(state) == {"last_run", "hashes", "fields", "bookscan_tags", "hide_paused", "open_issues"}


def test_seed_makes_no_shopify_calls():
    # _check_warnings is local; seeding must work with requests unusable.
    real = bs.requests.request, bs.requests.post
    def boom(*a, **k):
        raise AssertionError("network call during seed")
    bs.requests.request = bs.requests.post = boom
    try:
        assert list(bs.seed_open_issues([book(price=0)], DAY1)) == ["9780000000001"]
    finally:
        bs.requests.request, bs.requests.post = real


if __name__ == "__main__":
    tests = [v for k, v in dict(globals()).items() if k.startswith("test_")]
    for t in tests:
        t()
        print(f"PASS  {t.__name__}")
    print(f"{len(tests)} tests passed")
