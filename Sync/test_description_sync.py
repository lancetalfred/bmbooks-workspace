"""Tests for syncing description (blurb) changes without a mass update (issue #45).

Runs without Bookscan files or Shopify.
Usage (from the workspace root):  python3 Sync/test_description_sync.py
"""

import json
import os
import sys
import tempfile

os.environ.setdefault("SHOPIFY_ACCESS_TOKEN", "test-unused")   # import needs one; never used here
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bookscan_sync as bs  # noqa: E402


def book(isbn="9780000000001", blurb="A fine book.", **over):
    p = {
        "isbn": isbn, "title": "Title", "author": "Author", "price": 25.0, "stock": 3,
        "binding": "Paperback", "binding_code": "PB", "publisher": "Pub", "pub_date": "",
        "pages": 200, "weight_g": 300.0, "dim_length": "", "dim_width": "", "dim_thickness": "",
        "body_html": blurb, "tags": ["Fiction"], "cstatus": "", "department": "",
    }
    p.update(over)
    return p


def synced_state(*products):
    """prev_hashes as a previous run would have left them."""
    return {p["isbn"]: bs.product_hash(p) for p in products}


def test_description_is_not_in_product_hash():
    # Otherwise every book's hash changes at once: the mass update this design avoids.
    assert bs.product_hash(book(blurb="old")) == bs.product_hash(book(blurb="new"))


def test_first_run_seeds_without_marking_changed():
    books = [book("A"), book("B", blurb="")]
    prev_hashes = synced_state(*books)
    changed, seeded = bs.check_descriptions(books, prev_hashes, {})
    assert changed == set(), changed
    assert seeded == {"A": bs.description_hash(books[0]), "B": bs.description_hash(books[1])}, seeded
    assert not any(bs.needs_sync(p, prev_hashes, changed) for p in books)


def test_changed_blurb_marks_changed_and_payload_sends_it():
    old = book("A", blurb="Old blurb.")
    prev_hashes = synced_state(old)
    prev_desc = {"A": bs.description_hash(old)}
    new = book("A", blurb="New blurb.")
    changed, seeded = bs.check_descriptions([new], prev_hashes, prev_desc)
    assert changed == {"A"} and seeded == {}, (changed, seeded)
    assert bs.needs_sync(new, prev_hashes, changed)
    payload = bs.to_shopify_product(new, is_new=False, variant_id=1,
                                    prev_bookscan_tags=["Fiction"], current_shopify_tags=["Fiction"])
    assert payload["body_html"] == "New blurb.", payload["body_html"]


def test_unchanged_blurb_is_skipped():
    p = book("A")
    prev_hashes = synced_state(p)
    changed, seeded = bs.check_descriptions([p], prev_hashes, {"A": bs.description_hash(p)})
    assert changed == set() and seeded == {}
    assert not bs.needs_sync(p, prev_hashes, changed)


def test_new_book_is_left_to_the_create_path():
    p = book("NEW")
    changed, seeded = bs.check_descriptions([p], {}, {})
    assert changed == set() and seeded == {}
    assert bs.needs_sync(p, {}, changed)          # new books are always synced


def test_update_detail_mentions_description():
    snap = bs._field_snapshot(book())
    assert bs.update_detail(snap, snap, True) == "Description updated"
    assert bs.update_detail(snap, snap, False) == "no field changes detected"
    priced = bs._field_snapshot(book(price=30.0))
    assert bs.update_detail(snap, priced, True).endswith(" | Description updated")


class FakeShopify:
    def __init__(self, catalogue):
        self.catalogue = catalogue

    def find_products_by_sku(self, sku):
        return list(self.catalogue.get(sku, []))

    def set_product_status(self, product_id, status):
        pass


def test_dropped_book_loses_its_description_hash():
    shop = FakeShopify({"ACTIVE": [(1, "active", "T")], "DRAFTED": [(2, "draft", "T")]})
    dropped = {isbn: ("T", "reason") for isbn in ("ACTIVE", "DRAFTED", "ABSENT")}
    hashes = {isbn: "h" for isbn in list(dropped) + ["KEEP"]}
    fields = {isbn: {"title": "T"} for isbn in hashes}
    desc = {isbn: "d" for isbn in hashes}
    bs.process_dropped(shop, dropped, hashes, fields, desc)
    assert desc == {"KEEP": "d"}, desc


def test_state_keeps_every_key_through_save_and_load():
    tmp = tempfile.mkdtemp()
    orig = bs.STATE_FILE
    bs.STATE_FILE = os.path.join(tmp, "sync_state.json")
    try:
        state = bs.build_state({"A": "h"}, {"A": {}}, {"A": ["Fiction"]}, {"A": "d"}, 0)
        assert set(state) == {"last_run", "hashes", "fields", "bookscan_tags", "desc_hashes", "hide_paused"}
        bs.save_state(state)
        loaded = bs.load_state()
        assert loaded["desc_hashes"] == {"A": "d"}
        assert loaded["hashes"] == {"A": "h"} and loaded["bookscan_tags"] == {"A": ["Fiction"]}

        # A state file from before this change loads with an empty desc_hashes.
        with open(bs.STATE_FILE, "w") as f:
            json.dump({"last_run": None, "hashes": {"A": "h"}, "fields": {}}, f)
        assert bs.load_state()["desc_hashes"] == {}
    finally:
        bs.STATE_FILE = orig


def test_every_save_point_uses_build_state():
    # Each save_state call in the run must carry desc_hashes; build_state guarantees it.
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "bookscan_sync.py"), encoding="utf-8") as f:
        src = f.read()
    calls = src.count("save_state(")
    built = src.count("save_state(build_state(")
    assert calls - 1 == built and built >= 3, (calls, built)   # -1 for the def itself


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for t in tests:
        t()
        print(f"ok  {t.__name__}")
    print(f"\n{len(tests)} passed")
