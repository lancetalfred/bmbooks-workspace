"""Repoint WordPress product redirects whose Shopify product is being hidden.

A hidden (Draft) product 404s on the storefront, so a redirect to it is a dead
end. For every row in the redirect map whose ISBN is on the hidden list, this
rewrites new_path to the most specific Shopify collection the product belongs
to, or to a title search when it belongs to none. All other rows pass through
unchanged.

Collection membership comes from Shopify itself (read-only GraphQL, one call
per 50 products), because the product stays in its smart collections as a
Draft and those collections are built from the Bookscan category tags. Results
are cached in Reports/redirects/hidden_product_collections.json so re-runs only
fetch handles not seen before (use --refresh to refetch everything, --offline
to never call Shopify).

Usage (from the workspace root):
    python3 -u Tools/redirects/repoint_hidden.py
    python3 -u Tools/redirects/repoint_hidden.py --hidden Reports/sync/<final_list>.csv
"""

import argparse
import csv
import json
import time
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "Reports" / "redirects"
ENV_FILE = ROOT / ".env"
API_VERSION = "2025-10"
BATCH_SIZE = 50

DEFAULT_MAP = REPORTS / "redirect_map_draft.csv"
DEFAULT_HIDDEN = ROOT / "Reports" / "sync" / "hide_review_for_louisa_2026-12-03.csv"
DEFAULT_OUT = REPORTS / "redirect_map_repointed.csv"
DEFAULT_COLLECTIONS = REPORTS / "shopify_collections.csv"
DEFAULT_CACHE = REPORTS / "hidden_product_collections.json"

# Curated / merchandising collections: membership says nothing about the
# book's subject, and their contents churn, so never use them as a fallback.
EXCLUDED_COLLECTIONS = {
    "frontpage", "new-releases", "bestsellers", "staff-picks",
    "nz-authors", "forthcoming-titles",
}

ISBN_COLUMNS = ("ISBN / barcode", "isbn", "sku", "ISBN")
TITLE_COLUMNS = ("Title", "title")


def load_env(path):
    """Read KEY=VALUE pairs without printing them."""
    env = {}
    for line in path.read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def pick_column(fieldnames, candidates, label, path):
    for c in candidates:
        if c in fieldnames:
            return c
    raise SystemExit(f"{path}: no {label} column (expected one of {candidates})")


def read_hidden(path):
    """Return {isbn: title} from the hidden-list CSV."""
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        isbn_col = pick_column(reader.fieldnames or [], ISBN_COLUMNS, "ISBN", path)
        title_col = next((c for c in TITLE_COLUMNS if c in (reader.fieldnames or [])), None)
        hidden = {}
        for row in reader:
            isbn = (row.get(isbn_col) or "").strip()
            if isbn:
                hidden[isbn] = (row.get(title_col) or "").strip() if title_col else ""
    return hidden


def read_collection_sizes(path):
    """Return {handle: product_count} for the store's collections."""
    with open(path, newline="", encoding="utf-8") as fh:
        return {r["handle"]: int(r["products"] or 0) for r in csv.DictReader(fh)}


def product_handle(new_path):
    prefix = "/products/"
    return new_path[len(prefix):].strip("/") if new_path.startswith(prefix) else ""


# --- Shopify lookup -------------------------------------------------------

def _batch_query(handles):
    """One aliased query fetching collections for up to BATCH_SIZE handles."""
    parts = []
    for i, h in enumerate(handles):
        parts.append(
            f"p{i}: productByIdentifier(identifier: {{handle: {json.dumps(h)}}}) "
            "{ title collections(first: 50) { nodes { handle } } }"
        )
    return "query {\n" + "\n".join(parts) + "\n}"


def _graphql(store, token, query):
    req = urllib.request.Request(
        f"https://{store}/admin/api/{API_VERSION}/graphql.json",
        data=json.dumps({"query": query}).encode(),
        headers={"X-Shopify-Access-Token": token, "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=60) as r:
        body = json.load(r)
    if body.get("errors"):
        raise SystemExit(f"GraphQL error: {body['errors']}")
    return body


def fetch_collections(handles, store, token):
    """Return {handle: {"title": str, "collections": [handle, ...]} or None if not found}."""
    out = {}
    for start in range(0, len(handles), BATCH_SIZE):
        chunk = handles[start:start + BATCH_SIZE]
        body = _graphql(store, token, _batch_query(chunk))
        for i, h in enumerate(chunk):
            node = body["data"].get(f"p{i}")
            out[h] = None if node is None else {
                "title": node.get("title") or "",
                "collections": [c["handle"] for c in node["collections"]["nodes"]],
            }
        print(f"  fetched {min(start + BATCH_SIZE, len(handles))}/{len(handles)}")
        throttle = body.get("extensions", {}).get("cost", {}).get("throttleStatus", {})
        if throttle.get("currentlyAvailable", 1000) < 600:
            time.sleep(4)
    return out


def load_membership(handles, cache_path, refresh, offline):
    """Cached collection membership for the given product handles."""
    cache = {}
    if cache_path.exists() and not refresh:
        cache = json.loads(cache_path.read_text())
    missing = [h for h in handles if h not in cache]
    if missing and not offline:
        env = load_env(ENV_FILE)
        print(f"Looking up collections for {len(missing)} products in Shopify (read-only)...")
        cache.update(fetch_collections(missing, env["SHOPIFY_STORE_URL"], env["SHOPIFY_ACCESS_TOKEN"]))
        cache_path.write_text(json.dumps(cache, indent=1, sort_keys=True))
    elif missing:
        print(f"--offline: {len(missing)} products have no cached collections (will use search)")
    return cache


# --- Repointing -----------------------------------------------------------

def best_collection(member_handles, sizes):
    """Most specific subject collection: the smallest one the product is in.

    Smallest wins because the store nests collections (e.g. sport > sport-rugby);
    the narrower one is the closest substitute for the missing book.
    """
    candidates = [h for h in member_handles
                  if h not in EXCLUDED_COLLECTIONS and sizes.get(h, 0) > 0]
    if not candidates:
        return ""
    return min(candidates, key=lambda h: (sizes[h], h))


def search_path(title):
    return "/search?q=" + urllib.parse.quote_plus(title)


def repoint(rows, hidden, membership, sizes):
    """Return (output rows, Counter of outcomes)."""
    counts = Counter()
    out = []
    for row in rows:
        row = dict(row, repointed_from="", repoint_reason="")
        isbn = (row.get("isbn") or "").strip()
        if isbn not in hidden:
            counts["unchanged"] += 1
            out.append(row)
            continue
        handle = product_handle(row["new_path"])
        info = membership.get(handle) if handle else None
        target = best_collection(info["collections"], sizes) if info else ""
        row["repointed_from"] = row["new_path"]
        if target:
            row["new_path"] = f"/collections/{target}"
            row["repoint_reason"] = "hidden: product collection"
            counts["collection"] += 1
        else:
            title = hidden[isbn] or (info or {}).get("title", "")
            if title:
                row["new_path"] = search_path(title)
                row["repoint_reason"] = ("hidden: no subject collection, title search" if info
                                         else "hidden: product not found in Shopify, title search")
                counts["search"] += 1
            else:
                row["new_path"] = "/collections/all"
                row["repoint_reason"] = "hidden: no collection or title"
                counts["all"] += 1
        out.append(row)
    return out, counts


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--map", type=Path, default=DEFAULT_MAP)
    ap.add_argument("--hidden", type=Path, default=DEFAULT_HIDDEN)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--collections", type=Path, default=DEFAULT_COLLECTIONS)
    ap.add_argument("--cache", type=Path, default=DEFAULT_CACHE)
    ap.add_argument("--refresh", action="store_true", help="refetch all collection memberships")
    ap.add_argument("--offline", action="store_true", help="never call Shopify; use cache only")
    args = ap.parse_args()

    hidden = read_hidden(args.hidden)
    sizes = read_collection_sizes(args.collections)
    with open(args.map, newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        fieldnames = list(reader.fieldnames or []) + ["repointed_from", "repoint_reason"]
        rows = list(reader)

    handles = sorted({product_handle(r["new_path"]) for r in rows
                      if (r.get("isbn") or "").strip() in hidden} - {""})
    membership = load_membership(handles, args.cache, args.refresh, args.offline)

    out, counts = repoint(rows, hidden, membership, sizes)
    with open(args.out, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(out)

    repointed = counts["collection"] + counts["search"] + counts["all"]
    print(f"Hidden list: {len(hidden)} ISBNs; {repointed} redirects point at them")
    print(f"  repointed to collection: {counts['collection']}")
    print(f"  repointed to search:     {counts['search']}")
    if counts["all"]:
        print(f"  repointed to /collections/all: {counts['all']}")
    print(f"  unchanged:               {counts['unchanged']}")
    print(f"Wrote {len(out)} rows to {args.out}")


if __name__ == "__main__":
    main()
