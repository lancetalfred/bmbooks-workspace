"""Tests for negative Bookscan stock (issue #70).

Shopify rejects negative on-hand quantities, so the sync sends 0 instead.
Runs without Bookscan files or Shopify: no network calls are made.
Usage (from the workspace root):  python3 Sync/test_negative_stock.py
"""

import os
import sys

os.environ.setdefault("SHOPIFY_ACCESS_TOKEN", "test-unused")   # import needs one; never used here
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bookscan_sync as bs  # noqa: E402


def _book(stock):
    return {
        "isbn": "9780000000002", "title": "Test Book", "author": "A. Writer",
        "publisher": "Test Press", "binding": "Paperback", "body_html": "",
        "price": 25.0, "stock": stock, "pages": 0, "tags": ["Fiction"],
        "weight_g": 300, "dim_length": "", "dim_width": "", "dim_thickness": "",
        "binding_code": "", "pub_date": "",
    }


class RecordingAPI(bs.ShopifyAPI):
    """ShopifyAPI whose GraphQL calls are recorded, never sent."""

    def __init__(self):
        super().__init__("example.myshopify.com", "test-unused")
        self.calls = []

    def _graphql(self, query, variables=None):
        self.calls.append(variables)
        return {"data": {"inventorySetOnHandQuantities": {"userErrors": []}}}


def test_shopify_quantity_clamps_at_zero():
    assert bs.shopify_quantity(-3) == 0
    assert bs.shopify_quantity(-1) == 0
    assert bs.shopify_quantity(0) == 0
    assert bs.shopify_quantity(4) == 4
    assert bs.shopify_quantity(None) == 0


def test_set_inventory_sends_zero_for_negative_stock():
    api = RecordingAPI()
    api.set_inventory(111, 222, -2)
    qty = api.calls[0]["input"]["setQuantities"][0]["quantity"]
    assert qty == 0, qty


def test_set_inventory_keeps_positive_stock():
    api = RecordingAPI()
    api.set_inventory(111, 222, 5)
    assert api.calls[0]["input"]["setQuantities"][0]["quantity"] == 5


def test_new_product_never_created_with_negative_stock():
    variant = bs.to_shopify_product(_book(-4), is_new=True)["variants"][0]
    assert variant["inventory_quantity"] == 0, variant["inventory_quantity"]
    assert variant["inventory_policy"] == "continue"          # still orderable


def test_hash_ignores_moves_below_zero():
    # -1 -> -2 sends Shopify the same 0, so it must not trigger a write.
    assert bs.product_hash(_book(-1)) == bs.product_hash(_book(-2))
    assert bs.product_hash(_book(-1)) == bs.product_hash(_book(0))


def test_hash_unchanged_for_normal_stock():
    # Books at 0 or above hash exactly as before the fix, so they aren't all re-pushed.
    assert bs.product_hash(_book(3)) != bs.product_hash(_book(0))
    key = "|".join(["Test Book", "A. Writer", "Test Press", "25.0", "3", "Paperback",
                    "0", "", "", "", "Fiction"])
    assert bs.product_hash(_book(3)) == bs.hashlib.md5(key.encode()).hexdigest()


def test_negative_stock_is_a_warning():
    assert "Stock below zero in Bookscan" in bs._check_warnings(_book(-1))
    assert "Stock below zero in Bookscan" not in bs._check_warnings(_book(0))


if __name__ == "__main__":
    tests = [v for k, v in dict(globals()).items() if k.startswith("test_")]
    for t in tests:
        t()
        print(f"PASS  {t.__name__}")
    print(f"{len(tests)} tests passed")
