"""Tests for ISBN -> EAN-13 barcode conversion and its use in the sync payload (issue #59).

Runs without Bookscan files or Shopify.
Usage (from the workspace root):  python3 Sync/test_isbn.py
"""

import os
import sys

os.environ.setdefault("SHOPIFY_ACCESS_TOKEN", "test-unused")   # import needs one; never used here
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bookscan_sync as bs  # noqa: E402
from isbn import to_ean13  # noqa: E402


def test_valid_isbn13_passes_through():
    assert to_ean13("9780306406157") == "9780306406157"
    assert to_ean13("9791090636071") == "9791090636071"        # 979 prefix


def test_valid_ean13_other_prefix_passes_through():
    assert to_ean13("4006381333931") == "4006381333931"        # non-book EAN, still a valid GTIN


def test_isbn10_converts_to_978():
    assert to_ean13("0306406152") == "9780306406157"


def test_isbn10_with_x_check_digit():
    assert to_ean13("080442957X") == "9780804429573"
    assert to_ean13("080442957x") == "9780804429573"


def test_bad_check_digits_rejected():
    assert to_ean13("9780306406158") is None
    assert to_ean13("0306406153") is None
    assert to_ean13("978030640615X") is None                   # X only valid in ISBN-10


def test_wrong_length_rejected():
    for raw in ["12345", "978030640615", "97803064061570", "03064061", "03064061521"]:
        assert to_ean13(raw) is None, raw


def test_non_numeric_internal_codes_rejected():
    for raw in ["ABC1234567890", "GIFTCARD", "BM-0001", "X306406152"]:
        assert to_ean13(raw) is None, raw


def test_whitespace_and_hyphens_ignored():
    assert to_ean13(" 978-0-306-40615-7 ") == "9780306406157"
    assert to_ean13("0 306 40615 2") == "9780306406157"


def test_blank_and_none_return_none_not_empty():
    for raw in [None, "", "   ", "-"]:
        assert to_ean13(raw) is None, repr(raw)


def _product(isbn):
    return {
        "isbn": isbn, "title": "A Book", "author": "", "publisher": "Pub", "binding": "Paperback",
        "body_html": "", "tags": [], "price": 20.0, "stock": 1, "weight_g": 300,
        "pages": 0, "pub_date": "",
    }


def test_payload_includes_barcode_for_valid_isbn():
    variant = bs.to_shopify_product(_product("0306406152"), is_new=True)["variants"][0]
    assert variant["sku"] == "0306406152"                      # SKU stays the Bookscan ISBN as-is
    assert variant["barcode"] == "9780306406157"


def test_payload_omits_barcode_for_invalid_isbn():
    variant = bs.to_shopify_product(_product("BM-0001"), is_new=True)["variants"][0]
    assert "barcode" not in variant                            # never "" or None: would blank the field


def test_hash_unchanged_so_no_mass_repush():
    # product_hash() must keep its pre-#59 key, or every product's stored hash
    # in sync_state.json would mismatch and ~20k products would re-push at once.
    import hashlib
    p = _product("9780306406157")
    pre_59_key = "A Book||Pub|20.0|1|Paperback|0||||"
    assert bs.product_hash(p) == hashlib.md5(pre_59_key.encode()).hexdigest()


if __name__ == "__main__":
    tests = [v for k, v in dict(globals()).items() if k.startswith("test_")]
    for t in tests:
        t()
        print(f"PASS  {t.__name__}")
    print(f"{len(tests)} tests passed")
