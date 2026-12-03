"""Tests for hiding books that drop out of the sync (issue #42).

Runs without Bookscan files or Shopify: a fake Shopify client stands in.
Usage (from the workspace root):  python3 Sync/test_hide_dropped.py
"""

import os
import sys

os.environ.setdefault("SHOPIFY_ACCESS_TOKEN", "test-unused")   # import needs one; never used here
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bookscan_sync as bs  # noqa: E402


class FakeShopify:
    """Records status changes. `catalogue` maps SKU -> [(product_id, status, title)]."""

    def __init__(self, catalogue, fail=()):
        self.catalogue = catalogue
        self.fail = set(fail)
        self.set_calls = []

    def find_products_by_sku(self, sku):
        if sku in self.fail:
            raise RuntimeError("API unavailable")
        return list(self.catalogue.get(sku, []))

    def set_product_status(self, product_id, status):
        self.set_calls.append((product_id, status))


def test_find_dropped_reasons_and_titles():
    known = {"A", "B", "C"}
    products = [{"isbn": "A"}]
    reasons = {"B": "Bookscan status OP is not for the web", "A": "ignored: A is still current"}
    prev_fields = {"B": {"title": "Book B"}}
    dropped = bs.find_dropped(known, products, reasons, prev_fields)
    assert dropped == {
        "B": ("Book B", "Bookscan status OP is not for the web"),
        "C": ("(title unknown)", "No longer in Bookscan"),
    }, dropped


def test_process_dropped_actions():
    shop = FakeShopify({
        "ACTIVE":  [(1, "active", "Title ACTIVE")],
        "DRAFTED": [(2, "draft", "Title DRAFTED")],                           # Louisa hid it herself
        "DUPES":   [(3, "active", "Title DUPES"), (4, "active", "Title DUPES")],  # duplicates, both live
    }, fail={"ERR"})
    dropped = {isbn: (f"Title {isbn}", "reason") for isbn in ("ACTIVE", "DRAFTED", "ABSENT", "DUPES", "ERR")}
    hashes = {isbn: "h" for isbn in dropped}
    fields = {isbn: {"price": 10, "title": f"Title {isbn}"} for isbn in dropped}

    hidden, errors = bs.process_dropped(shop, dropped, hashes, fields)

    # Only Active copies are set to Draft; nothing else is touched.
    assert sorted(shop.set_calls) == [(1, "draft"), (3, "draft"), (4, "draft")], shop.set_calls
    assert [h[0] for h in hidden] == ["ACTIVE", "DUPES"], hidden
    assert all(h[2].startswith("Hidden from website") for h in hidden)

    # Hidden and absent: forgotten completely, so a return is treated like a new book.
    for isbn in ("ACTIVE", "DUPES", "ABSENT"):
        assert isbn not in hashes and isbn not in fields, isbn
    # Left (Louisa's own Draft): hash gone, fields kept, so a return keeps it Draft.
    assert "DRAFTED" not in hashes and "DRAFTED" in fields
    # API error: kept, so the next run tries again, and reported as an error.
    assert "ERR" in hashes and "ERR" in fields
    assert [e[0] for e in errors] == ["ERR"], errors


def test_unknown_title_is_filled_from_shopify():
    shop = FakeShopify({"Y": [(7, "active", "Real Title From Shopify")]})
    hidden, _ = bs.process_dropped(shop, {"Y": (bs.UNKNOWN_TITLE, "reason")}, {"Y": "h"}, {})
    assert hidden[0][1] == "Real Title From Shopify", hidden


def test_known_shrinks_so_each_book_is_handled_once():
    shop = FakeShopify({"X": [(9, "active", "X")]})
    hashes, fields = {"X": "h", "KEEP": "h"}, {"X": {"title": "X"}, "KEEP": {"title": "K"}}
    bs.process_dropped(shop, {"X": ("X", "reason")}, hashes, fields)
    # Next run: X is no longer known, so it can't be found as dropped again.
    again = bs.find_dropped(set(hashes), [{"isbn": "KEEP"}], {}, fields)
    assert again == {}, again


def test_bookkeeper_window_counts_hidden_separately():
    # The window must recognise the sync's hidden rows, or they show as warnings
    # ("action needed") again. Imported here: the GUI needs tkinter.
    import bookkeeper_gui as gui
    shop = FakeShopify({"H": [(5, "active", "Book H")]})
    hidden, _ = bs.process_dropped(shop, {"H": ("Book H", "Bookscan status OP is not for the web")}, {"H": "h"}, {})
    assert gui.split_warning(hidden[0]) == ("hidden", ["H", "Book H", "Bookscan status OP is not for the web"])
    assert gui.split_warning(["X", "Book X", "No price — synced as Draft"])[0] == "warning"
    assert gui.split_warning(["—", gui.HIDING_PAUSED, "2,028 books dropped out"])[0] == "warning"


if __name__ == "__main__":
    tests = [v for k, v in dict(globals()).items() if k.startswith("test_")]
    for t in tests:
        t()
        print(f"PASS  {t.__name__}")
    print(f"{len(tests)} tests passed")
