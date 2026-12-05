"""Validate the final redirect map and write Shopify-importable CSVs.

Checks (errors block the export unless --force):
  - every source is a bare ASCII path: leading "/", no trailing slash, no
    query string, no whitespace, <= MAX_LEN chars, unique (case-insensitive)
  - no source sits under a live Shopify route or a prefix Shopify refuses to
    redirect (those rows would never fire or be rejected at import)
  - no source == target, no chains (a target that is itself a source)
  - /products/<h> targets are ACTIVE in the fresh export; /collections/<h>
    exist and are non-empty; /pages/<h> are in the --pages allow-list
Warnings: sources Shopify documents as unredirectable by prefix (e.g. /shop*),
which are moved to the test file so they are tried on their own first.

Writes <outdir>/redirects_00_test.csv (the --test sources, to import first)
and redirects_01.csv, _02.csv ... of --chunk rows each with the header
"Redirect from,Redirect to".

Usage (from the workspace root):
    python3 -u Tools/redirects/validate_redirects.py \
        --map Reports/redirects/redirect_map_final.csv \
        --products Reports/redirects/shopify_products_<date>.csv \
        --collections Reports/redirects/shopify_collections_api_<date>.csv \
        --pages contact,help,special-orders \
        --test /shop1,/contact,/product/<slug>,... \
        --outdir Reports/redirects/import
"""

import argparse
import csv
from collections import Counter
from pathlib import Path

MAX_LEN = 255
HEADER = ["Redirect from", "Redirect to"]

# Live Shopify routes: a redirect only fires when the path 404s, so a source
# under one of these would never fire.
# "/blogs" alone 404s (blogs live at /blogs/<handle>), so only sub-paths clash
# for the directory-style routes.
LIVE_DIRS = ("/products/", "/collections/", "/pages/", "/blogs/", "/policies/")
LIVE_ROUTES = ("/products", "/collections", "/search", "/cart", "/account", "/checkout")
# Prefixes Shopify's help centre says can't be redirected (string prefixes).
REFUSED_PREFIXES = ("/apps", "/application", "/cart", "/carts", "/orders",
                    "/services", "/shop", "/a/", "/community/", "/tools/")


def read_csv(path):
    with open(path, newline="", encoding="utf-8-sig") as fh:
        return list(csv.DictReader(fh))


def is_live_route(path):
    """True if Shopify serves this path itself, so a redirect would never fire."""
    return path.startswith(LIVE_DIRS) or any(
        path == r or path.startswith(r + "/") for r in LIVE_ROUTES)


def check(rows, status, sizes, pages):
    errors, warnings = [], []
    seen = {}
    sources = {r["source"] for r in rows}
    for r in rows:
        src, tgt = r["source"], r["target"]
        bad = lambda msg: errors.append(f"{msg}: {src} -> {tgt}")  # noqa: E731
        if not src.startswith("/") or (src != "/" and src.endswith("/")):
            bad("source not a bare path / trailing slash")
        if "?" in src or any(c.isspace() for c in src + tgt):
            bad("query string or whitespace")
        if not (src + tgt).isascii():
            bad("non-ASCII")
        if len(src) > MAX_LEN or len(tgt) > MAX_LEN:
            bad("too long")
        key = src.lower()
        if key in seen:
            bad("duplicate source")
        seen[key] = tgt
        if is_live_route(src):
            bad("source is a live Shopify route")
        if any(src.startswith(p) for p in REFUSED_PREFIXES):
            warnings.append(f"Shopify may refuse this source (reserved prefix): {src}")
        if src == tgt:
            bad("loop")
        if tgt.split("?")[0].rstrip("/") in sources and tgt != "/":
            bad("chain (target is also a source)")
        if tgt.startswith("/products/"):
            h = tgt[len("/products/"):]
            if status.get(h) != "ACTIVE":
                bad(f"product target is {status.get(h, 'missing')}")
        elif tgt.startswith("/collections/"):
            h = tgt[len("/collections/"):]
            if h not in sizes:
                bad("collection missing")
            elif sizes[h] == 0:
                bad("collection empty")
        elif tgt.startswith("/pages/"):
            if tgt[len("/pages/"):] not in pages:
                bad("page not in --pages allow-list")
        elif not (tgt == "/" or tgt.startswith(("/search?q=", "/policies/"))):
            bad("unrecognised target")
    return errors, warnings


def write_chunks(rows, outdir, chunk, test_sources):
    outdir.mkdir(parents=True, exist_ok=True)
    for old in outdir.glob("redirects_*.csv"):
        old.unlink()
    test = [r for r in rows if r["source"] in test_sources]
    bulk = [r for r in rows if r["source"] not in test_sources]
    files = [("redirects_00_test.csv", test)] + [
        (f"redirects_{i // chunk + 1:02d}.csv", bulk[i:i + chunk]) for i in range(0, len(bulk), chunk)]
    for name, part in files:
        with open(outdir / name, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(HEADER)
            w.writerows([r["source"], r["target"]] for r in part)
        size = (outdir / name).stat().st_size
        print(f"  {name}: {len(part)} rows, {size / 1024:.0f} KB")
    missing = test_sources - {r["source"] for r in test}
    if missing:
        print(f"  WARNING: test sources not in map: {sorted(missing)}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--map", type=Path, required=True)
    ap.add_argument("--products", type=Path, required=True)
    ap.add_argument("--collections", type=Path, required=True)
    ap.add_argument("--pages", default="contact,help,special-orders",
                    help="comma-separated page handles known to exist")
    ap.add_argument("--test", default="", help="comma-separated sources for the test file")
    ap.add_argument("--chunk", type=int, default=10000)
    ap.add_argument("--outdir", type=Path, required=True)
    ap.add_argument("--force", action="store_true", help="export even if errors are found")
    args = ap.parse_args()

    rows = read_csv(args.map)
    status = {r["handle"]: r["status"] for r in read_csv(args.products)}
    sizes = {r["handle"]: int(r["products"] or 0) for r in read_csv(args.collections)}
    pages = {p.strip() for p in args.pages.split(",") if p.strip()}

    errors, warnings = check(rows, status, sizes, pages)
    print(f"Rows: {len(rows)}")
    print("Targets by type:")
    for t, n in Counter(r["target_type"] for r in rows).most_common():
        print(f"  {n:6}  {t}")
    for w in warnings:
        print(f"WARNING {w}")
    print(f"Errors: {len(errors)}")
    for e in errors[:50]:
        print(f"  {e}")
    if errors and not args.force:
        raise SystemExit("Not exporting: fix the errors above (or pass --force).")

    test_sources = {s.strip() for s in args.test.split(",") if s.strip()}
    test_sources |= {r["source"] for r in rows if r["source"].startswith(REFUSED_PREFIXES)}
    print(f"Writing import files to {args.outdir}:")
    write_chunks(rows, args.outdir, args.chunk, test_sources)


if __name__ == "__main__":
    main()
