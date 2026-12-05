"""Export every Shopify product's handle, title, status and SKU (ISBN) to CSV.

Read-only: pages through products 250 at a time (bulk operations aren't
available to this app's token type), pausing when the rate limit runs low. Used to build the WordPress -> Shopify redirect map.

Usage (from the workspace root):
    python3 -u Tools/redirects/fetch_shopify_handles.py Reports/redirects/shopify_products.csv \
        [Reports/redirects/shopify_collections_api.csv]

The optional second path also exports every collection's handle and product
count (handle,title,products), which build_final_map.py and
validate_redirects.py use to check collection targets.
"""

import csv
import json
import sys
import time
import urllib.request
from pathlib import Path

API_VERSION = "2025-10"
ENV_FILE = Path(__file__).resolve().parents[2] / ".env"

PAGE_QUERY = """
query($after: String) {
  products(first: 250, after: $after) {
    pageInfo { hasNextPage endCursor }
    edges { node { handle title status variants(first: 1) { edges { node { sku } } } } }
  }
}
"""


def load_env(path):
    """Read KEY=VALUE pairs without printing them."""
    env = {}
    for line in path.read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def graphql(store, token, query, variables=None):
    req = urllib.request.Request(
        f"https://{store}/admin/api/{API_VERSION}/graphql.json",
        data=json.dumps({"query": query, "variables": variables or {}}).encode(),
        headers={"X-Shopify-Access-Token": token, "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=60) as r:
        body = json.load(r)
    if body.get("errors"):
        raise SystemExit(f"GraphQL error: {body['errors']}")
    return body


def fetch_all(store, token):
    """Page through all products, pausing when the rate-limit bucket runs low."""
    rows, after, page = [], None, 0
    while True:
        body = graphql(store, token, PAGE_QUERY, {"after": after})
        data = body["data"]["products"]
        for e in data["edges"]:
            n = e["node"]
            v = n["variants"]["edges"]
            rows.append({"handle": n["handle"], "title": n["title"], "status": n["status"],
                         "sku": ((v[0]["node"]["sku"] or "").strip() if v else "")})
        page += 1
        if page % 20 == 0:
            print(f"  {len(rows)} products so far")
        if not data["pageInfo"]["hasNextPage"]:
            return rows
        after = data["pageInfo"]["endCursor"]
        throttle = body.get("extensions", {}).get("cost", {}).get("throttleStatus", {})
        if throttle.get("currentlyAvailable", 1000) < 600:
            time.sleep(4)


COLLECTIONS_QUERY = """
query($after: String) {
  collections(first: 250, after: $after) {
    pageInfo { hasNextPage endCursor }
    nodes { handle title productsCount { count } }
  }
}
"""


def fetch_collections(store, token):
    """All collections with their product counts (Draft products included)."""
    rows, after = [], None
    while True:
        data = graphql(store, token, COLLECTIONS_QUERY, {"after": after})["data"]["collections"]
        rows += [{"handle": n["handle"], "title": n["title"], "products": n["productsCount"]["count"]}
                 for n in data["nodes"]]
        if not data["pageInfo"]["hasNextPage"]:
            return rows
        after = data["pageInfo"]["endCursor"]


def write_csv(rows, out_path, fieldnames=("handle", "title", "status", "sku")):
    with open(out_path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(fieldnames))
        w.writeheader()
        w.writerows(rows)
    print(f"Wrote {len(rows)} rows to {out_path}")


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3):
        raise SystemExit(__doc__)
    env = load_env(ENV_FILE)
    store, token = env["SHOPIFY_STORE_URL"], env["SHOPIFY_ACCESS_TOKEN"]
    write_csv(fetch_all(store, token), sys.argv[1])
    if len(sys.argv) == 3:
        write_csv(fetch_collections(store, token), sys.argv[2], ("handle", "title", "products"))
