"""Tests for label_hidden_books.plan(). Usage: python3 Sync/test_label_hidden_books.py"""

import os
import sys

os.environ.setdefault("SHOPIFY_ACCESS_TOKEN", "test-unused")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import label_hidden_books as lh  # noqa: E402

FOUND = {
    "LIVE":  [(1, "active", "Live book", ["Fiction"])],
    "DRAFT": [(2, "draft", "Hidden book", ["Fiction"])],
    "DONE":  [(3, "draft", "Labelled", ["bookkeeper-hidden", "hidden-op", "hidden-2026-12"])],
    "ARCH":  [(4, "archived", "Old", [])],
}
WANTED = {k: "Bookscan status OP" for k in ("LIVE", "DRAFT", "DONE", "ARCH", "GONE")}


def by_isbn(actions):
    return {a["isbn"]: a for a in actions}


def test_hide_mode_hides_live_and_labels_drafts():
    a = by_isbn(lh.plan(WANTED, FOUND, hide=True, month="2026-12"))
    assert a["LIVE"]["action"] == "hide + label"
    assert a["LIVE"]["tags"] == ["bookkeeper-hidden", "hidden-op", "hidden-2026-12"]
    assert a["DRAFT"]["action"] == "label"
    assert a["DONE"]["action"] == "already labelled"
    assert a["ARCH"]["action"] == "skip: archived"
    assert a["GONE"]["action"] == "not in Shopify"


def test_label_mode_never_touches_live_books():
    a = by_isbn(lh.plan(WANTED, FOUND, hide=False, month="2026-12"))
    assert a["LIVE"]["action"] == "skip: live now"      # came back: don't label it hidden
    assert a["DRAFT"]["action"] == "label"


def test_only_missing_tags_are_added():
    found = {"X": [(5, "draft", "X", ["bookkeeper-hidden"])]}
    a = lh.plan({"X": "No longer in Bookscan"}, found, hide=False, month="2026-12")[0]
    assert a["tags"] == ["hidden-not-in-bookscan", "hidden-2026-12"], a


if __name__ == "__main__":
    tests = [v for k, v in dict(globals()).items() if k.startswith("test_")]
    for t in tests:
        t()
        print(f"PASS  {t.__name__}")
    print(f"{len(tests)} tests passed")
