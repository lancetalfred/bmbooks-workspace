"""One-off: hide Active Shopify books that Bookscan doesn't allow on the web,
but that the sync never tracked (issue #42).

bookscan_sync.py hides books that drop out of the sync, but only books in its
state file. Books that came across in the WooCommerce import and were never
synced are invisible to it, so a handful stay Active even though Bookscan's
web rules (web list, status, department, title) say they shouldn't be live.

A product is a candidate when it is Active and NONE of its variant SKUs is in
the set of ISBNs Bookscan allows on the web. SKUs are compared ignoring spaces,
hyphens and case, and ISBN-10s (including ones that lost a leading zero) are
compared as their ISBN-13, so a WooCommerce ISBN-10 SKU still matches Bookscan's
ISBN-13. Skipped (never touched): products with no SKU, gift cards, products
whose type or SKU is on the --keep list, and products with more than 5 variants
(only the first few are read, so an allowed one might be missed).

Run it AFTER the hide backlog run has finished, on the shop machine, from the
sync folder (it reads Bookscan's DBFs and the real SHOPIFY_ACCESS_TOKEN, like
the sync). It's a sync-folder script: copy it to C:\\BookKeeper\\ alongside
bookscan_sync.py before running.

    python hide_untracked.py                       # dry run: writes hide_untracked_preview.csv
    (review the CSV with Lance)
    python hide_untracked.py --apply               # sets each candidate to Draft, writes hide_untracked_done.csv

--apply works the list out again from scratch (it does not read the preview
CSV), so run it soon after the reviewed dry run. Both CSVs open in Excel and
include the Shopify product ID, so any row can be set back to Active by hand.

Options:
    --keep=FILE   one SKU or product type per line (# comments allowed); never hidden
    --max=N       refuse --apply if there are more than N candidates (default 200),
                  a guard against a bad Bookscan read flagging the whole shop

It takes the sync lock, so it won't run while the hourly sync is running (and
the sync won't start while this runs). It never deletes; Draft is reversible.
It doesn't write last_run_summary.json, so BookKeeper's counts still show the
last sync once this finishes.
"""

import argparse
import csv
import os
import re
import sys
import time
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bookscan_sync as bs  # noqa: E402

PREVIEW_FILE = os.path.join(bs._BASE_DIR, "hide_untracked_preview.csv")
DONE_FILE    = os.path.join(bs._BASE_DIR, "hide_untracked_done.csv")
DEFAULT_MAX  = 200
NOT_IN_BOOKSCAN = "Not in Bookscan"
HIDDEN          = "Hidden (set to Draft)"
HIDDEN_PREFIX   = "Hidden from website — "   # must match bookkeeper_gui.HIDDEN_PREFIX

# Products with more than VARIANT_LIMIT variants are skipped. The query reads one
# variant more than that, so a product with exactly VARIANT_LIMIT is still judged.
# Requested cost per page ~ 2 + PAGE_SIZE x (1 + 2 + VARIANT_LIMIT + 1) = 452,
# well under Shopify's 1,000-point single-query limit.
PAGE_SIZE     = 50
VARIANT_LIMIT = 5

ACTIVE_PRODUCTS_QUERY = """
query activeProducts($cursor: String) {
  products(first: %d, query: "status:active", after: $cursor) {
    pageInfo { hasNextPage endCursor }
    nodes {
      id title productType vendor isGiftCard
      variants(first: %d) { nodes { sku } }
    }
  }
}
""" % (PAGE_SIZE, VARIANT_LIMIT + 1)

PRODUCT_STATUS_QUERY = """
query productStatus($id: ID!) { product(id: $id) { status } }
"""


# ─────────────────────────────────────────────────────────────────────────────
# Pure logic (no Shopify, no DBFs) — unit-tested
# ─────────────────────────────────────────────────────────────────────────────

def norm_sku(sku):
    """Compare ISBNs ignoring spaces, hyphens and case (WooCommerce SKUs vary)."""
    return re.sub(r"[\s-]", "", sku or "").upper()


def _isbn10_valid(s):
    return sum((10 - i) * (10 if c == "X" else int(c)) for i, c in enumerate(s)) % 11 == 0


def _ean13_check(first12):
    return str((10 - sum(int(c) * (3 if i % 2 else 1) for i, c in enumerate(first12)) % 10) % 10)


def match_key(sku):
    """The form two SKUs are matched on: norm_sku, with ISBN-10s as their ISBN-13.

    A 9-digit SKU that is a valid ISBN-10 once its lost leading zero is put back
    (a spreadsheet round-trip drops it) is treated the same way, and so is a
    12-digit UPC against its 13-digit EAN (leading 0). Only checksum-valid codes
    are converted, and a wrong match can only keep a book Active, never hide one.
    """
    s = norm_sku(sku)
    if re.fullmatch(r"\d{9}", s) and _isbn10_valid("0" + s):
        s = "0" + s
    if re.fullmatch(r"\d{9}[\dX]", s) and _isbn10_valid(s):
        body = "978" + s[:9]
        return body + _ean13_check(body)
    if re.fullmatch(r"\d{12}", s) and _ean13_check("0" + s[:11]) == s[11]:
        return "0" + s
    return s


def load_keep(path):
    """Read the --keep file: a set of lower-case entries (SKUs or product types)."""
    if not path:
        return set()
    with open(path, encoding="utf-8-sig") as f:   # -sig: Notepad may save a BOM
        lines = (line.split("#", 1)[0].strip() for line in f)
        entries = [line for line in lines if line]
    # Each entry both as written (product types) and as an ISBN match key.
    return {e.lower() for e in entries} | {match_key(e).lower() for e in entries}


def _is_kept(product, skus, keep):
    if not keep:
        return False
    if (product.get("product_type") or "").strip().lower() in keep:
        return True
    return any(s.lower() in keep or match_key(s).lower() in keep for s in skus)


def select_candidates(products, allowed, reasons, keep=frozenset()):
    """
    products: [{id, title, product_type, vendor, is_gift_card, skus}] — Active Shopify products.
    allowed:  ISBNs Bookscan allows on the web (as match_key).
    reasons:  {match_key ISBN: Bookscan skip reason} for SKUs Bookscan has but excludes.
    keep:     lower-case SKUs / product types never to hide.

    Returns (candidates, skipped) — candidates are the product dicts plus
    `isbn` (first SKU) and `reason`; skipped is a Counter of why others were left.
    """
    candidates, skipped = [], Counter()
    for p in products:
        skus = [s.strip() for s in p.get("skus", []) if s and s.strip()]
        if p.get("is_gift_card"):
            skipped["gift card"] += 1
        elif not skus:
            skipped["no SKU"] += 1
        elif _is_kept(p, skus, keep):
            skipped["keep list"] += 1
        elif any(match_key(s) in allowed for s in skus):
            skipped["allowed by Bookscan"] += 1
        elif len(p.get("skus", [])) > VARIANT_LIMIT:
            skipped[f"over {VARIANT_LIMIT} variants (not all read)"] += 1
        else:
            reason = next((reasons[match_key(s)] for s in skus if match_key(s) in reasons), NOT_IN_BOOKSCAN)
            candidates.append({**p, "isbn": skus[0], "reason": reason})
    return candidates, skipped


def check_max(candidates, max_count):
    """Refuse to apply when the list is suspiciously large (likely a bad Bookscan read)."""
    if len(candidates) > max_count:
        raise SystemExit(
            f"Refusing --apply: {len(candidates):,} candidates is more than --max={max_count}. "
            "Check the Bookscan read and the preview CSV; raise --max only if the list is right."
        )


# ─────────────────────────────────────────────────────────────────────────────
# Shopify
# ─────────────────────────────────────────────────────────────────────────────

def _numeric_id(gid):
    return int(str(gid).rsplit("/", 1)[-1])


def _graphql_paced(shop, query, variables, retries=3):
    """shop._graphql, waiting for the cost bucket to refill and retrying if throttled."""
    for attempt in range(retries + 1):
        try:
            result = shop._graphql(query, variables)
        except RuntimeError as e:
            if "THROTTLED" not in str(e) or attempt == retries:
                raise
            time.sleep(5 * (attempt + 1))
            continue
        cost = (result.get("extensions") or {}).get("cost") or {}
        status = cost.get("throttleStatus") or {}
        need, have, rate = cost.get("requestedQueryCost"), status.get("currentlyAvailable"), status.get("restoreRate")
        if need and have is not None and rate and have < need:
            time.sleep((need - have) / rate)
        return result
    raise RuntimeError("unreachable")


def fetch_active_products(shop):
    """All Active products as [{id, title, product_type, vendor, is_gift_card, skus}]."""
    products, cursor, page = [], None, 0
    while True:
        data = _graphql_paced(shop, ACTIVE_PRODUCTS_QUERY, {"cursor": cursor})["data"]["products"]
        for n in data["nodes"]:
            products.append({
                "id":           _numeric_id(n["id"]),
                "title":        n.get("title") or "",
                "product_type": n.get("productType") or "",
                "vendor":       n.get("vendor") or "",
                "is_gift_card": bool(n.get("isGiftCard")),
                "skus":         [v.get("sku") or "" for v in n["variants"]["nodes"]],
            })
        page += 1
        bs.heartbeat()   # keeps the lock fresh so BookKeeper doesn't think a sync stalled
        print(f"  page {page}: {len(products):,} Active products so far", flush=True)
        if not data["pageInfo"]["hasNextPage"]:
            return products
        next_cursor = data["pageInfo"]["endCursor"]
        if not next_cursor or next_cursor == cursor:
            raise RuntimeError(f"Shopify pagination stuck after page {page} (no new cursor)")
        cursor = next_cursor


def product_status(shop, product_id):
    result = _graphql_paced(shop, PRODUCT_STATUS_QUERY, {"id": f"gid://shopify/Product/{product_id}"})
    product = result["data"]["product"]
    return product["status"].lower() if product else None


def _one_line(text):
    """Collapse whitespace so a title stays on one log line for BookKeeper's parser."""
    return " ".join(str(text).split())


def _log_result(c, result, error=None):
    """Log in the sync's own line formats, so BookKeeper files them the same way:
    hidden -> `WARN [isbn] title ||| Hidden from website — reason` (its Hidden list),
    error  -> `Error [isbn] title — ...` (its Errors list); "left" matches neither."""
    isbn, title = c["isbn"], _one_line(c["title"])
    if result == HIDDEN:
        bs.log.info(f"WARN     [{isbn}] {title} ||| {HIDDEN_PREFIX}{c['reason']}")
    elif error is not None:
        bs.log.error(f"Error    [{isbn}] {title} — could not hide from website: {_one_line(error)}")
    else:
        bs.log.info(f"Untracked [{isbn}] {title}: {c['reason']} ({result})")


def apply_candidates(shop, candidates, done=None):
    """Set each candidate to Draft if it is still Active.

    Appends (candidate, result) to `done` as it goes and returns it, so a caller
    can still record what was changed if the run is interrupted part way.
    """
    done = [] if done is None else done
    for i, c in enumerate(candidates, 1):
        error = None
        try:
            status = product_status(shop, c["id"])
            if status == "active":
                shop.set_product_status(c["id"], "draft")
                result = HIDDEN
            else:
                result = f"Left: now {status or 'deleted'}"
        except Exception as e:   # one failure shouldn't stop the rest
            error = f"{type(e).__name__}: {e}"
            result = f"Error: {error}"
        done.append((c, result))
        _log_result(c, result, error)
        print(f"  {i}/{len(candidates)} {c['isbn']}: {result}", flush=True)
        bs.heartbeat()
    return done


# ─────────────────────────────────────────────────────────────────────────────
# Bookscan + output
# ─────────────────────────────────────────────────────────────────────────────

def bookscan_allowed_and_reasons():
    """(allowed ISBNs, {ISBN: skip reason}) from Bookscan, both keyed by match_key.

    Reasons are collected for every skipped Bookscan record (watch=None) rather
    than just the Shopify SKUs as written, so an ISBN-10 SKU still gets the reason
    recorded against Bookscan's ISBN-13 (and vice versa).
    """
    raw_reasons = {}
    allowed = {match_key(p["isbn"]) for p in bs.read_products(reasons_out=raw_reasons, watch=None)}
    return allowed, {match_key(k): v for k, v in raw_reasons.items()}


def write_csv(path, header, rows):
    """Write a CSV Excel opens cleanly. If the file is open in Excel (Windows locks
    it), write a time-stamped copy alongside instead of losing the list."""
    try:
        f = open(path, "w", newline="", encoding="utf-8-sig")   # BOM: Excel reads accents right
    except PermissionError:
        base, ext = os.path.splitext(path)
        path = f"{base}_{time.strftime('%Y%m%d_%H%M%S')}{ext}"
        print("(The CSV is open in another program, so writing a new copy.)", flush=True)
        f = open(path, "w", newline="", encoding="utf-8-sig")
    with f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)
    print(f"Written: {path}", flush=True)
    return path


HEADER = ["ISBN", "Title", "Product type", "Reason", "Vendor", "Shopify product ID"]


def _row(c):
    return [c["isbn"], c["title"], c["product_type"], c["reason"], c["vendor"], c["id"]]


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description="Hide Active books Bookscan doesn't allow on the web (one-off).")
    ap.add_argument("--apply", action="store_true", help="set candidates to Draft (default: dry run)")
    ap.add_argument("--max", type=int, default=DEFAULT_MAX, help="refuse --apply above this many candidates")
    ap.add_argument("--keep", help="file of SKUs / product types never to hide")
    return ap.parse_args(argv)


def apply_and_record(shop, candidates):
    """Apply, and write the done CSV even if the run stops part way (Ctrl+C, crash)."""
    bs.log.info(f"hide_untracked --apply: {len(candidates):,} candidate(s)")
    done = []
    try:
        apply_candidates(shop, candidates, done)
    finally:
        write_csv(DONE_FILE, HEADER + ["Result"], [_row(c) + [r] for c, r in done])
        if len(done) < len(candidates):
            print(f"Stopped after {len(done):,} of {len(candidates):,}.", flush=True)
    return done


def run(args):
    if not bs.SHOPIFY_ACCESS_TOKEN:
        raise SystemExit("SHOPIFY_ACCESS_TOKEN is not set.")
    bs.validate_dbf_schema()
    keep = load_keep(args.keep)
    shop = bs.ShopifyAPI(bs.SHOPIFY_STORE_URL, bs.SHOPIFY_ACCESS_TOKEN)

    print("Fetching Active products from Shopify...", flush=True)
    products = fetch_active_products(shop)

    print("Reading Bookscan...", flush=True)
    allowed, reasons = bookscan_allowed_and_reasons()
    bs.heartbeat()
    print(f"  {len(allowed):,} ISBNs allowed on the web", flush=True)

    candidates, skipped = select_candidates(products, allowed, reasons, keep)
    print(f"\n{len(products):,} Active products — {len(candidates):,} to hide", flush=True)
    for why, n in sorted(skipped.items()):
        print(f"  left alone, {why}: {n:,}")
    for why, n in Counter(c["reason"] for c in candidates).most_common():
        print(f"  to hide, {why}: {n:,}")

    if not args.apply:
        write_csv(PREVIEW_FILE, HEADER, [_row(c) for c in candidates])
        if len(candidates) > args.max:
            print(f"WARNING: more than --max={args.max}; --apply would refuse.")
        print("Dry run — nothing changed. Review the CSV, then run again with --apply.")
        return

    check_max(candidates, args.max)
    done = apply_and_record(shop, candidates)
    for result, n in Counter(r for _, r in done).most_common():
        print(f"  {result}: {n:,}")


def main(argv=None):
    args = parse_args(argv)
    if not bs.acquire_lock():
        raise SystemExit("The sync is running (sync.lock is held). Try again when it has finished.")
    try:
        run(args)
    finally:
        bs.release_lock()


if __name__ == "__main__":
    main()
