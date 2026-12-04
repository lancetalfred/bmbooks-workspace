"""Build the final WordPress -> Shopify redirect map from fresh Shopify data.

Every target is resolved against a fresh product export (fetch_shopify_handles.py),
so no redirect points at a Draft or missing product:

  product rows   ISBN -> handle (ACTIVE preferred), else the old map's handle,
                 else the WordPress slug, else the slug minus WooCommerce's
                 "-N" duplicate suffix. ACTIVE -> /products/<handle>.
                 DRAFT -> the product's most specific subject collection
                 (repoint_hidden.py logic), else a title search.
                 No product at all -> /search?q=<slug words>.
  category rows  category_map.csv as reviewed.
  manual rows    small CSVs (source,target[,reason]) for pages, archives, old
                 slugs and hand-mapped high-traffic rows; these override
                 anything generated (--manual is repeatable, later files win).
  GSC rows       product URLs that earned impressions but are not in the WP
                 sitemap (deleted products) get the same product rule.

Output columns: source,target,target_type,reason. Sources are bare paths with
no domain, query string or trailing slash. Run validate_redirects.py next.

Usage (from the workspace root):
    python3 -u Tools/redirects/build_final_map.py \
        --products Reports/redirects/shopify_products_<date>.csv \
        --collections Reports/redirects/shopify_collections_api_<date>.csv \
        --manual Reports/redirects/manual_rows.csv \
        --manual Reports/redirects/overrides.csv \
        --out Reports/redirects/redirect_map_final.csv
"""

import argparse
import csv
import json
import re
import urllib.parse
from collections import Counter
from pathlib import Path

from repoint_hidden import (DEFAULT_CACHE, best_collection, load_membership,
                            product_handle, read_collection_sizes)

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "Reports" / "redirects"

SUFFIX_RE = re.compile(r"-\d{1,2}$")       # WooCommerce duplicate-slug suffix
LONG_NUM_RE = re.compile(r"-\d{5,}$")      # trailing stock/ID numbers in slugs
SEARCH_WORDS = 6                            # storefront search ANDs terms; keep it short
TITLE_WORDS = 4                             # distinctive words kept from a full title
STOPWORDS = {"a", "an", "the", "of", "and", "to", "in", "for", "with", "on", "at", "by", "from"}


def source_path(url):
    """Bare, lower-case path with no domain, query or trailing slash."""
    path = urllib.parse.urlsplit(url.strip()).path or "/"
    path = path.rstrip("/") or "/"
    return path.lower()


def read_csv(path):
    with open(path, newline="", encoding="utf-8-sig") as fh:
        return list(csv.DictReader(fh))


class Catalogue:
    """Fresh Shopify product export: handle -> status/title, ISBN -> handle."""

    def __init__(self, rows):
        self.status = {r["handle"]: r["status"] for r in rows}
        self.title = {r["handle"]: r["title"] for r in rows}
        self.by_sku = {}
        for r in rows:
            sku = (r.get("sku") or "").strip()
            if not sku:
                continue
            current = self.by_sku.get(sku)
            if current is None or (self.status[current] != "ACTIVE" and r["status"] == "ACTIVE"):
                self.by_sku[sku] = r["handle"]

    def find(self, isbn, old_handle, slug):
        """Return (handle, how) for the best match, or ("", "none").

        Tries ISBN, the old map's handle, the slug, then the slug without its
        "-N" suffix; the first ACTIVE hit wins, else the first Draft hit.
        """
        found = []
        for cand, how in ((self.by_sku.get(isbn) if isbn else "", "isbn"),
                          (old_handle, "old-map"), (slug, "slug"),
                          (SUFFIX_RE.sub("", slug), "slug-strip-n")):
            if cand and cand in self.status:
                if self.status[cand] == "ACTIVE":
                    return cand, how
                found.append((cand, how))
        return found[0] if found else ("", "none")


def slug_search(slug):
    words = LONG_NUM_RE.sub("", SUFFIX_RE.sub("", slug)).replace("-", " ").split()
    return "/search?q=" + urllib.parse.quote_plus(" ".join(words[:SEARCH_WORDS]))


def product_target(cat, isbn, old_target, slug, membership, sizes):
    """Return (target, target_type, reason) for one WordPress product URL."""
    handle, how = cat.find(isbn, product_handle(old_target), slug)
    if not handle:
        return slug_search(slug), "search", "no product: slug search"
    if cat.status[handle] == "ACTIVE":
        return f"/products/{handle}", "product", f"active ({how})"
    info = membership.get(handle)
    coll = best_collection(info["collections"], sizes) if info else ""
    if coll:
        return f"/collections/{coll}", "collection", f"draft ({how}): best collection"
    title = cat.title.get(handle) or (info or {}).get("title", "")
    if title:
        return short_title_search(title), "search", f"draft ({how}): title search"
    return slug_search(slug), "search", f"draft ({how}): slug search"


def short_title_search(title):
    """Search on the first TITLE_WORDS distinctive words of the main title.

    Full titles with subtitles and edition notes are what make Shopify's
    search return nothing, so drop everything after " - ", ":" or "(" and
    skip stopwords.
    """
    main = re.split(r"\s+-\s+|:|\(", title, maxsplit=1)[0]
    words = [w for w in re.findall(r"[A-Za-z0-9']+", main) if w.lower() not in STOPWORDS]
    words = words[:TITLE_WORDS] or re.findall(r"[A-Za-z0-9']+", title)[:TITLE_WORDS]
    return "/search?q=" + urllib.parse.quote_plus(" ".join(words))


def gsc_product_urls(path):
    """Product URLs from a GSC pages export (query strings dropped)."""
    data = json.loads(Path(path).read_text())
    out = set()
    for row in data.get("rows", []):
        src = source_path(row["keys"][0])
        if re.fullmatch(r"/product/[^/]+", src):
            out.add(src)
    return out


def build(args):
    cat = Catalogue(read_csv(args.products))
    sizes = read_collection_sizes(args.collections)
    old_rows = read_csv(args.map)

    product_rows = {}  # source -> (isbn, old_target)
    for r in old_rows:
        product_rows.setdefault(source_path(r["old_url"]), ((r.get("isbn") or "").strip(), r.get("new_path", "")))
    gsc_extra = 0
    if args.gsc:
        for src in sorted(gsc_product_urls(args.gsc) - set(product_rows)):
            product_rows[src] = ("", "")
            gsc_extra += 1

    # Collection membership is needed only for products that resolve to a Draft.
    drafts = set()
    for src, (isbn, old_target) in product_rows.items():
        slug = src.split("/")[-1]
        h, _ = cat.find(isbn, product_handle(old_target), slug)
        if h and cat.status[h] != "ACTIVE":
            drafts.add(h)
    membership = load_membership(sorted(drafts), args.cache, args.refresh, args.offline)

    final = {}
    for src, (isbn, old_target) in product_rows.items():
        slug = src.split("/")[-1]
        final[src] = product_target(cat, isbn, old_target, slug, membership, sizes)
    for r in read_csv(args.categories):
        if r.get("new_path"):
            final[source_path(r["old_url"])] = (r["new_path"], target_type(r["new_path"]),
                                                f"category map ({r.get('status', '')})")
    for manual in args.manual or []:  # later files win
        for r in read_csv(manual):
            final[source_path(r["source"])] = (r["target"], target_type(r["target"]),
                                               r.get("reason") or "manual")

    with open(args.out, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["source", "target", "target_type", "reason"])
        for src in sorted(final):
            w.writerow([src, *final[src]])

    print(f"Product rows: {len(product_rows)} ({gsc_extra} from GSC only); drafts resolved: {len(drafts)}")
    print("Reasons:")
    for reason, n in Counter(v[2] for v in final.values()).most_common():
        print(f"  {n:6}  {reason}")
    print(f"Wrote {len(final)} rows to {args.out}")


def target_type(target):
    if target == "/":
        return "home"
    m = re.match(r"^/(products|collections|pages|policies|blogs|search)\b", target)
    return {"products": "product", "collections": "collection", "pages": "page",
            "policies": "policy", "blogs": "blog", "search": "search"}[m.group(1)] if m else "other"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--map", type=Path, default=REPORTS / "redirect_map_draft.csv",
                    help="WP product map (old_url,new_path,isbn,...)")
    ap.add_argument("--products", type=Path, required=True, help="fresh fetch_shopify_handles.py export")
    ap.add_argument("--collections", type=Path, required=True, help="CSV with handle,products columns")
    ap.add_argument("--categories", type=Path, default=REPORTS / "category_map.csv")
    ap.add_argument("--manual", type=Path, action="append",
                    help="CSV source,target[,reason]; overrides generated rows. Repeatable; "
                         "later files win (e.g. manual_rows.csv then overrides.csv)")
    ap.add_argument("--gsc", type=Path, help="GSC pages JSON; adds product URLs missing from the map")
    ap.add_argument("--cache", type=Path, default=DEFAULT_CACHE)
    ap.add_argument("--refresh", action="store_true", help="refetch all collection memberships")
    ap.add_argument("--offline", action="store_true", help="never call Shopify; use cache only")
    ap.add_argument("--out", type=Path, default=REPORTS / "redirect_map_final.csv")
    build(ap.parse_args())


if __name__ == "__main__":
    main()
