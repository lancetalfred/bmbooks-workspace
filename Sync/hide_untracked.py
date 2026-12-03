"""One-off: hide Active Shopify books that Bookscan doesn't allow on the web,
but that the sync never tracked (issue #42).

bookscan_sync.py hides books that drop out of the sync, but only books in its
state file. Books that came across in the WooCommerce import and were never
synced are invisible to it, so a handful stay Active even though Bookscan's
web rules (web list, status, department, title) say they shouldn't be live.

A product is a candidate when it is Active and NONE of its variant SKUs is in
the set of ISBNs Bookscan allows on the web. Skipped (never touched): products
with no SKU, gift cards, products whose type or SKU is on the --keep list, and
products with 5+ variants (the fetch reads up to 5, so more might be hidden).

Run it AFTER the hide backlog run has finished, on the shop machine, from the
sync folder (it reads Bookscan's DBFs and the real SHOPIFY_ACCESS_TOKEN, like
the sync). It's a sync-folder script: copy it to C:\\BookKeeper\\ alongside
bookscan_sync.py before running.

    python hide_untracked.py                       # dry run: writes hide_untracked_preview.csv
    (review the CSV with Lance)
    python hide_untracked.py --apply               # sets each candidate to Draft, writes hide_untracked_done.csv

Options:
    --keep=FILE   one SKU or product type per line (# comments allowed); never hidden
    --max=N       refuse --apply if there are more than N candidates (default 200),
                  a guard against a bad Bookscan read flagging the whole shop

It takes the sync lock, so it won't run while the hourly sync is running (and
the sync won't start while this runs). It never deletes; Draft is reversible.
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

# 100 products x up to 5 variants keeps the requested query cost well under
# Shopify's 1,000-point limit per query (250 x variants would exceed it).
PAGE_SIZE     = 100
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
""" % (PAGE_SIZE, VARIANT_LIMIT)

PRODUCT_STATUS_QUERY = """
query productStatus($id: ID!) { product(id: $id) { status } }
"""


# ─────────────────────────────────────────────────────────────────────────────
# Pure logic (no Shopify, no DBFs) — unit-tested
# ─────────────────────────────────────────────────────────────────────────────

def norm_sku(sku):
    """Compare ISBNs ignoring spaces, hyphens and case (WooCommerce SKUs vary)."""
    return re.sub(r"[\s-]", "", sku or "").upper()


def load_keep(path):
    """Read the --keep file: a set of lower-case entries (SKUs or product types)."""
    if not path:
        return set()
    with open(path, encoding="utf-8") as f:
        lines = (line.split("#", 1)[0].strip() for line in f)
        entries = [line for line in lines if line]
    # Each entry both as written (product types) and normalised (ISBNs with hyphens).
    return {e.lower() for e in entries} | {norm_sku(e).lower() for e in entries}


def _is_kept(product, skus, keep):
    if not keep:
        return False
    if (product.get("product_type") or "").strip().lower() in keep:
        return True
    return any(s.lower() in keep or norm_sku(s).lower() in keep for s in skus)


def select_candidates(products, allowed, reasons, keep=frozenset()):
    """
    products: [{id, title, product_type, vendor, is_gift_card, skus}] — Active Shopify products.
    allowed:  ISBNs Bookscan allows on the web (normalised with norm_sku).
    reasons:  {normalised ISBN: Bookscan skip reason} for SKUs Bookscan has but excludes.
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
        elif any(norm_sku(s) in allowed for s in skus):
            skipped["allowed by Bookscan"] += 1
        elif len(p.get("skus", [])) >= VARIANT_LIMIT:
            skipped[f"{VARIANT_LIMIT}+ variants (not all read)"] += 1
        else:
            reason = next((reasons[norm_sku(s)] for s in skus if norm_sku(s) in reasons), NOT_IN_BOOKSCAN)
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
        cursor = data["pageInfo"]["endCursor"]


def product_status(shop, product_id):
    result = _graphql_paced(shop, PRODUCT_STATUS_QUERY, {"id": f"gid://shopify/Product/{product_id}"})
    product = result["data"]["product"]
    return product["status"].lower() if product else None


def apply_candidates(shop, candidates):
    """Set each candidate to Draft if it is still Active. Returns [(candidate, result)]."""
    done = []
    for i, c in enumerate(candidates, 1):
        try:
            status = product_status(shop, c["id"])
            if status == "active":
                shop.set_product_status(c["id"], "draft")
                result = "Hidden (set to Draft)"
            else:
                result = f"Left: now {status or 'deleted'}"
        except Exception as e:   # one failure shouldn't stop the rest
            result = f"Error: {type(e).__name__}"
        bs.log.info(f"hide_untracked: {c['isbn']} {c['title']!r} — {c['reason']} — {result}")
        print(f"  {i}/{len(candidates)} {c['isbn']}: {result}", flush=True)
        bs.heartbeat()
        done.append((c, result))
    return done


# ─────────────────────────────────────────────────────────────────────────────
# Bookscan + output
# ─────────────────────────────────────────────────────────────────────────────

def bookscan_allowed_and_reasons(watch_skus):
    """(allowed ISBNs, {ISBN: skip reason}) from Bookscan, both keyed by norm_sku."""
    raw_reasons = {}
    allowed = {norm_sku(p["isbn"]) for p in bs.read_products(reasons_out=raw_reasons, watch=watch_skus)}
    return allowed, {norm_sku(k): v for k, v in raw_reasons.items()}


def write_csv(path, header, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)
    print(f"Written: {path}", flush=True)


def _row(c):
    return [c["isbn"], c["title"], c["product_type"], c["reason"], c["vendor"]]


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description="Hide Active books Bookscan doesn't allow on the web (one-off).")
    ap.add_argument("--apply", action="store_true", help="set candidates to Draft (default: dry run)")
    ap.add_argument("--max", type=int, default=DEFAULT_MAX, help="refuse --apply above this many candidates")
    ap.add_argument("--keep", help="file of SKUs / product types never to hide")
    return ap.parse_args(argv)


def run(args):
    if not bs.SHOPIFY_ACCESS_TOKEN:
        raise SystemExit("SHOPIFY_ACCESS_TOKEN is not set.")
    bs.validate_dbf_schema()
    keep = load_keep(args.keep)
    shop = bs.ShopifyAPI(bs.SHOPIFY_STORE_URL, bs.SHOPIFY_ACCESS_TOKEN)

    print("Fetching Active products from Shopify...", flush=True)
    products = fetch_active_products(shop)

    print("Reading Bookscan...", flush=True)
    watch = {s.strip() for p in products for s in p["skus"] if s and s.strip()}
    watch |= {norm_sku(s) for s in watch}
    allowed, reasons = bookscan_allowed_and_reasons(watch)
    bs.heartbeat()
    print(f"  {len(allowed):,} ISBNs allowed on the web", flush=True)

    candidates, skipped = select_candidates(products, allowed, reasons, keep)
    print(f"\n{len(products):,} Active products — {len(candidates):,} to hide", flush=True)
    for why, n in sorted(skipped.items()):
        print(f"  left alone, {why}: {n:,}")
    for why, n in Counter(c["reason"] for c in candidates).most_common():
        print(f"  to hide, {why}: {n:,}")

    header = ["ISBN", "Title", "Product type", "Reason", "Vendor"]
    if not args.apply:
        write_csv(PREVIEW_FILE, header, [_row(c) for c in candidates])
        if len(candidates) > args.max:
            print(f"WARNING: more than --max={args.max}; --apply would refuse.")
        print("Dry run — nothing changed. Review the CSV, then run again with --apply.")
        return

    check_max(candidates, args.max)
    done = apply_candidates(shop, candidates)
    write_csv(DONE_FILE, header + ["Result"], [_row(c) + [r] for c, r in done])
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
