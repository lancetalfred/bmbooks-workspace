"""Tests for the one-off hide_untracked.py (issue #42).

Runs without Bookscan files or Shopify: a fake Shopify client stands in.
Usage (from the workspace root):  python3 Sync/test_hide_untracked.py
"""

import csv
import os
import sys
import tempfile

os.environ.setdefault("SHOPIFY_ACCESS_TOKEN", "test-unused")   # import needs one; never used here
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import hide_untracked as hu  # noqa: E402


def product(pid, skus, title=None, product_type="Book", gift=False):
    return {"id": pid, "title": title or f"Title {pid}", "product_type": product_type,
            "vendor": "Pub", "is_gift_card": gift, "skus": skus}


class FakeShopify:
    """Serves pages of Active products and product statuses; records status changes."""

    def __init__(self, pages=(), statuses=None, fail=()):
        self.pages = list(pages)          # each page: list of GraphQL product nodes
        self.statuses = statuses or {}    # product_id -> "ACTIVE" / "DRAFT" / None (deleted)
        self.fail = set(fail)
        self.set_calls = []
        self.cursors = []

    def _graphql(self, query, variables=None):
        if "activeProducts" in query:
            self.cursors.append(variables["cursor"])
            i = 0 if variables["cursor"] is None else int(variables["cursor"])
            more = i + 1 < len(self.pages)
            return {"data": {"products": {
                "pageInfo": {"hasNextPage": more, "endCursor": str(i + 1) if more else None},
                "nodes": self.pages[i]}}}
        pid = int(variables["id"].rsplit("/", 1)[-1])
        if pid in self.fail:
            raise RuntimeError("API unavailable")
        status = self.statuses.get(pid)
        return {"data": {"product": {"status": status} if status else None}}

    def set_product_status(self, product_id, status):
        self.set_calls.append((product_id, status))


def node(pid, skus, gift=False):
    return {"id": f"gid://shopify/Product/{pid}", "title": f"T{pid}", "productType": "Book",
            "vendor": "Pub", "isGiftCard": gift, "variants": {"nodes": [{"sku": s} for s in skus]}}


ALLOWED = {"9780000000001", "9780000000002"}
REASONS = {"9780000000009": "Bookscan status OP is not for the web"}


def test_allowed_sku_kept_and_excluded_flagged_with_reason():
    cands, skipped = hu.select_candidates(
        [product(1, ["9780000000001"]), product(2, ["9780000000009"])], ALLOWED, REASONS)
    assert [(c["id"], c["isbn"], c["reason"]) for c in cands] == [
        (2, "9780000000009", "Bookscan status OP is not for the web")], cands
    assert skipped["allowed by Bookscan"] == 1


def test_not_in_bookscan_flagged():
    cands, _ = hu.select_candidates([product(3, ["1234567890"])], ALLOWED, REASONS)
    assert [(c["id"], c["reason"]) for c in cands] == [(3, hu.NOT_IN_BOOKSCAN)]


def test_gift_card_and_no_sku_skipped():
    cands, skipped = hu.select_candidates(
        [product(4, ["GIFT"], gift=True), product(5, [""]), product(6, [])], ALLOWED, REASONS)
    assert cands == []
    assert skipped["gift card"] == 1 and skipped["no SKU"] == 2, skipped


def test_keep_list_by_sku_and_product_type():
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as f:
        f.write("# never hide\n978-0000000008\nTote Bag   # merch\n\n")
    try:
        keep = hu.load_keep(f.name)
    finally:
        os.remove(f.name)
    cands, skipped = hu.select_candidates(
        [product(7, ["9780000000008"]), product(8, ["BAG1"], product_type="tote bag"),
         product(9, ["9780000000009"])], ALLOWED, REASONS, keep)
    assert [c["id"] for c in cands] == [9], cands
    assert skipped["keep list"] == 2


def test_multi_variant_kept_if_any_variant_allowed():
    cands, _ = hu.select_candidates(
        [product(10, ["9780000000009", "9780000000002"]),     # one allowed -> keep
         product(11, ["9780000000009", "1234567890"])],       # none allowed -> flag
        ALLOWED, REASONS)
    assert [(c["id"], c["reason"]) for c in cands] == [(11, "Bookscan status OP is not for the web")]


def test_sku_formatting_ignored_and_truncated_variants_skipped():
    cands, skipped = hu.select_candidates(
        [product(12, [" 978-0000-000001 "]),                  # hyphens/spaces: still allowed
         product(13, [f"X{i}" for i in range(hu.VARIANT_LIMIT + 1)])],   # might have more variants
        ALLOWED, REASONS)
    assert cands == [] and skipped["allowed by Bookscan"] == 1, (cands, skipped)
    assert skipped[f"over {hu.VARIANT_LIMIT} variants (not all read)"] == 1, skipped


def test_exactly_variant_limit_is_judged():
    # The query reads VARIANT_LIMIT + 1 variants, so exactly VARIANT_LIMIT means "all of them".
    assert f"variants(first: {hu.VARIANT_LIMIT + 1})" in hu.ACTIVE_PRODUCTS_QUERY
    cands, _ = hu.select_candidates([product(14, [f"X{i}" for i in range(hu.VARIANT_LIMIT)])], ALLOWED, REASONS)
    assert [c["id"] for c in cands] == [14], cands


def test_query_cost_under_single_query_limit():
    # Shopify: connection = 2 + first x child cost; object = 1. Single-query limit is 1,000.
    per_product = 1 + 2 + (hu.VARIANT_LIMIT + 1)
    assert 2 + hu.PAGE_SIZE * per_product <= 1000


def test_match_key_isbn10_to_13():
    # Penguin Classics Odyssey: ISBN-10 0140449132 = ISBN-13 9780140449136
    assert hu.match_key("0-14-044913-2") == "9780140449136"
    assert hu.match_key("140449132") == "9780140449136"        # leading zero lost
    assert hu.match_key("9780140449136") == "9780140449136"
    assert hu.match_key("080442957x") == "9780804429573"        # X check digit, any case
    assert hu.match_key("0140449133") == "0140449133"           # bad checksum: left alone
    assert hu.match_key("123456780") == "123456780"             # not a valid ISBN-10 with a 0
    assert hu.match_key("036000291452") == "0036000291452"      # UPC-A -> EAN-13
    assert hu.match_key("BAG1") == "BAG1"


def test_isbn10_sku_matches_bookscan_isbn13():
    allowed = {hu.match_key("9780140449136")}
    reasons = {hu.match_key("9780804429573"): "Bookscan status OP is not for the web"}
    cands, skipped = hu.select_candidates(
        [product(20, ["0140449132"]), product(21, ["080442957X"])], allowed, reasons)
    assert skipped["allowed by Bookscan"] == 1
    assert [(c["id"], c["isbn"], c["reason"]) for c in cands] == [
        (21, "080442957X", "Bookscan status OP is not for the web")], cands


def test_keep_file_with_bom_and_isbn10():
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8-sig") as f:
        f.write("0-14-044913-2\nGift Wrap\n")
    try:
        keep = hu.load_keep(f.name)
    finally:
        os.remove(f.name)
    cands, skipped = hu.select_candidates(
        [product(22, ["9780140449136"]), product(23, ["W1"], product_type="Gift Wrap")], set(), {}, keep)
    assert cands == [] and skipped["keep list"] == 2, (cands, skipped)


def test_max_guard():
    hu.check_max([{}] * 3, 3)                                 # at the limit: fine
    try:
        hu.check_max([{}] * 4, 3)
    except SystemExit as e:
        assert "Refusing --apply" in str(e)
    else:
        raise AssertionError("expected --max to refuse")


def test_fetch_paginates():
    shop = FakeShopify(pages=[[node(1, ["A"]), node(2, ["B", "C"])], [node(3, [], gift=True)]])
    products = hu.fetch_active_products(shop)
    assert shop.cursors == [None, "1"], shop.cursors
    assert [(p["id"], p["skus"], p["is_gift_card"]) for p in products] == [
        (1, ["A"], False), (2, ["B", "C"], False), (3, [], True)], products


def test_apply_only_drafts_still_active():
    shop = FakeShopify(statuses={1: "ACTIVE", 2: "DRAFT", 3: None, 5: "ACTIVE"}, fail={4})
    cands = [dict(product(i, [f"S{i}"]), isbn=f"S{i}", reason="r") for i in (1, 2, 3, 4, 5)]
    done = hu.apply_candidates(shop, cands)
    assert shop.set_calls == [(1, "draft"), (5, "draft")], shop.set_calls
    assert [r for _, r in done] == ["Hidden (set to Draft)", "Left: now draft", "Left: now deleted",
                                    "Error: RuntimeError: API unavailable", "Hidden (set to Draft)"], done


def test_fetch_stops_on_stuck_cursor():
    class Stuck(FakeShopify):
        def _graphql(self, query, variables=None):
            return {"data": {"products": {"pageInfo": {"hasNextPage": True, "endCursor": None},
                                          "nodes": [node(1, ["A"])]}}}
    try:
        hu.fetch_active_products(Stuck())
    except RuntimeError as e:
        assert "pagination stuck" in str(e)
    else:
        raise AssertionError("expected a stuck cursor to stop the fetch")


def test_throttle_waits_for_bucket_to_refill():
    slept = []
    orig_sleep = hu.time.sleep
    hu.time.sleep = slept.append

    class Costly:
        def _graphql(self, query, variables=None):
            return {"data": {}, "extensions": {"cost": {
                "requestedQueryCost": 452,
                "throttleStatus": {"maximumAvailable": 1000.0, "currentlyAvailable": 252, "restoreRate": 50.0}}}}
    try:
        hu._graphql_paced(Costly(), "q", {})
    finally:
        hu.time.sleep = orig_sleep
    assert slept == [4.0], slept


def test_apply_log_lines_parse_as_bookkeeper_expects():
    import logging

    import bookkeeper_gui as gui   # needs tkinter, like test_hide_dropped.py
    assert hu.HIDDEN_PREFIX == gui.HIDDEN_PREFIX
    lines = []

    class Grab(logging.Handler):
        def emit(self, record):
            lines.append(record.getMessage())
    h = Grab()
    hu.bs.log.addHandler(h)
    try:
        shop = FakeShopify(statuses={1: "ACTIVE", 2: "DRAFT"}, fail={3})
        cands = [dict(product(i, [f"S{i}"], title=f"Book\n{i}"), isbn=f"S{i}", reason="Not in Bookscan")
                 for i in (1, 2, 3)]
        hu.apply_candidates(shop, cands)
    finally:
        hu.bs.log.removeHandler(h)
    hidden, left, error = lines
    m = gui.RE_WARN.search(hidden)
    assert gui.split_warning(m.groups()) == ("hidden", ["S1", "Book 1", "Not in Bookscan"]), hidden
    assert not any(r.search(left) for r in (gui.RE_CREATED, gui.RE_UPDATED, gui.RE_ERROR, gui.RE_WARN,
                                            gui.RE_STARTED, gui.RE_PROGRESS)), left
    assert gui.RE_ERROR.search(error).group(1) == "S3", error


def test_interrupted_apply_still_writes_done_csv():
    class Interrupting(FakeShopify):
        def set_product_status(self, product_id, status):
            if product_id == 2:
                raise KeyboardInterrupt
            super().set_product_status(product_id, status)
    shop = Interrupting(statuses={1: "ACTIVE", 2: "ACTIVE"})
    cands = [dict(product(i, [f"S{i}"]), isbn=f"S{i}", reason="r") for i in (1, 2)]
    with tempfile.TemporaryDirectory() as d:
        orig = hu.DONE_FILE
        hu.DONE_FILE = os.path.join(d, "done.csv")
        try:
            hu.apply_and_record(shop, cands)
        except KeyboardInterrupt:
            pass
        else:
            raise AssertionError("expected the interrupt to propagate")
        finally:
            done_path, hu.DONE_FILE = hu.DONE_FILE, orig
        with open(done_path, encoding="utf-8-sig") as f:
            rows = list(csv.reader(f))
        with open(done_path, "rb") as f:
            assert f.read(3) == b"\xef\xbb\xbf"          # BOM, so Excel reads it as UTF-8
    assert rows[0][-2:] == ["Shopify product ID", "Result"], rows
    assert rows[1:] == [["S1", "Title 1", "Book", "r", "Pub", "1", "Hidden (set to Draft)"]], rows


def test_lock_released_on_refusal_and_errors():
    calls = []
    orig = hu.bs.acquire_lock, hu.bs.release_lock, hu.run
    hu.bs.acquire_lock = lambda: True
    hu.bs.release_lock = lambda: calls.append("released")
    try:
        for exc in (SystemExit("Refusing --apply"), RuntimeError("boom"), KeyboardInterrupt()):
            def raiser(args, exc=exc):
                raise exc
            hu.run = raiser
            try:
                hu.main(["--apply"])
            except (SystemExit, RuntimeError, KeyboardInterrupt):
                pass
    finally:
        hu.bs.acquire_lock, hu.bs.release_lock, hu.run = orig
    assert calls == ["released"] * 3, calls


def test_refuses_while_sync_lock_held():
    held = []
    orig_acquire, orig_run = hu.bs.acquire_lock, hu.run
    hu.bs.acquire_lock = lambda: False
    hu.run = lambda args: held.append(args)
    try:
        hu.main([])
    except SystemExit as e:
        assert "sync is running" in str(e)
    else:
        raise AssertionError("expected refusal while locked")
    finally:
        hu.bs.acquire_lock, hu.run = orig_acquire, orig_run
    assert held == []


if __name__ == "__main__":
    tests = [v for k, v in dict(globals()).items() if k.startswith("test_")]
    for t in tests:
        t()
        print(f"PASS  {t.__name__}")
    print(f"{len(tests)} tests passed")
