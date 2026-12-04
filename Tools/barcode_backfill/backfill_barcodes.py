"""One-off backfill: set each variant's barcode to the EAN-13 derived from its SKU (issue #59).

The sync (Sync/bookscan_sync.py) now sends a barcode on every create/update, but
product_hash() leaves barcode out on purpose, so existing products only get one
when something else about them changes. This script fills the rest in one pass
using Shopify bulk operations (two API jobs, not ~20k individual calls).

Steps:
  1. bulkOperationRunQuery exports every variant (id, sku, barcode, product id) to JSONL.
  2. For each variant, to_ean13(sku) (same helper the sync uses) gives the wanted barcode.
     A change is planned only when that value is not None and differs from the current one.
     Variants whose SKU isn't a valid ISBN/EAN are left alone (never blanked).
  3. The plan is written to out/barcode_plan_<timestamp>.csv. Default is a dry run: stops here.
  4. With --apply: stagedUploadsCreate + upload a JSONL of variables, then
     bulkOperationRunMutation runs productVariantsBulkUpdate once per product.

Usage (from the workspace root, token in the environment — see README.md):
  python3 -u Tools/barcode_backfill/backfill_barcodes.py            # dry run
  python3 -u Tools/barcode_backfill/backfill_barcodes.py --apply    # write barcodes

API notes (checked against shopify.dev, Dec 2026 — see PR #61 for sources):
  - API_VERSION is pinned to 2026-10, the latest stable version (accessible until Oct 2027).
    2025-10 stopped being accessible on 16 Oct 2026; Shopify silently "falls forward" to the
    oldest accessible version, so Admin warns if the X-Shopify-API-Version header differs.
  - 2026-10 added ProductVariant.barcodes (up to 20 typed barcodes) and deprecated the single
    `barcode` field. `barcode` still works, with no removal date yet (at least one API version
    of notice promised): reading it returns the first entry of `barcodes`, and writing it via
    ProductVariantsBulkInput.barcode replaces only that first entry, leaving any others alone.
    That is exactly what we want here, so this script deliberately keeps `barcode`; `barcodes`
    would replace the whole set. Never send both in one variant input (Shopify rejects it).
  - The Dev Dashboard app must have BOTH "Bulk queries" and "Bulk mutations" enabled
    (Settings > Access requests); access lapses after 31 days without a bulk operation.
  - Bulk status is polled via node(id:), which works across versions
    (currentBulkOperation is deprecated from 2026-01).
"""

import argparse
import csv
import json
import os
import sys
import time
from collections import defaultdict
from datetime import datetime

import requests

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.abspath(os.path.join(_HERE, "..", ".."))
sys.path.insert(0, os.path.join(_ROOT, "Sync"))

from isbn import to_ean13  # noqa: E402

API_VERSION = "2026-10"
HTTP_TIMEOUT = 60
POLL_SECONDS = 10
OUT_DIR = os.path.join(_HERE, "out")

EXPORT_QUERY = """
{
  productVariants {
    edges { node { id sku barcode product { id } } }
  }
}
"""

UPDATE_MUTATION = """
mutation call($productId: ID!, $variants: [ProductVariantsBulkInput!]!) {
  productVariantsBulkUpdate(productId: $productId, variants: $variants) {
    productVariants { id barcode }
    userErrors { field message }
  }
}
"""


# ── Config ───────────────────────────────────────────────────────────────────

def _load_dotenv(path):
    """Fill os.environ from a KEY=VALUE .env file without overriding values already set.

    bookscan_sync.py reads SHOPIFY_STORE_URL / SHOPIFY_ACCESS_TOKEN from the
    environment; this only saves sourcing .env by hand. Values are never printed.
    """
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def load_config():
    _load_dotenv(os.path.join(_ROOT, ".env"))
    store = os.environ.get("SHOPIFY_STORE_URL", "bruce-mckenzie-booksellers.myshopify.com")
    token = os.environ.get("SHOPIFY_ACCESS_TOKEN", "")
    if not token:
        sys.exit("SHOPIFY_ACCESS_TOKEN is not set (environment or workspace .env).")
    return store, token


# ── Shopify GraphQL ──────────────────────────────────────────────────────────

class Admin:
    def __init__(self, store, token):
        self.url = f"https://{store}/admin/api/{API_VERSION}/graphql.json"
        self.headers = {"X-Shopify-Access-Token": token, "Content-Type": "application/json"}

    def gql(self, query, variables=None):
        resp = requests.post(self.url, headers=self.headers, json={"query": query, "variables": variables or {}},
                             timeout=HTTP_TIMEOUT)
        resp.raise_for_status()
        self._check_version(resp.headers.get("X-Shopify-API-Version"))
        body = resp.json()
        if body.get("errors"):
            raise RuntimeError(f"GraphQL error: {body['errors']}")
        return body["data"]

    _version_warned = False

    def _check_version(self, served):
        """Warn once if Shopify served a different version than API_VERSION (fall-forward)."""
        if served and served != API_VERSION and not self._version_warned:
            self._version_warned = True
            print(f"WARNING: asked for API {API_VERSION} but Shopify served {served} "
                  f"(version no longer accessible). Update API_VERSION.", flush=True)

    def wait_for(self, op_id):
        """Poll a bulk operation until it finishes. Returns the final BulkOperation fields."""
        query = """query($id: ID!) { node(id: $id) { ... on BulkOperation {
            id status errorCode objectCount url partialDataUrl } } }"""
        while True:
            op = self.gql(query, {"id": op_id})["node"]
            print(f"  {op['status']:<10} objects: {op['objectCount']}", flush=True)
            if op["status"] not in ("CREATED", "RUNNING", "CANCELING"):
                return op
            time.sleep(POLL_SECONDS)


def _user_errors(payload, label):
    errors = payload.get("userErrors") or []
    if errors:
        raise RuntimeError(f"{label} userErrors: {errors}")


# ── Step 1: export ───────────────────────────────────────────────────────────

def export_variants(admin):
    print("Starting variant export (bulkOperationRunQuery)…", flush=True)
    data = admin.gql(
        "mutation($q: String!) { bulkOperationRunQuery(query: $q) { bulkOperation { id status } "
        "userErrors { field message } } }",
        {"q": EXPORT_QUERY},
    )["bulkOperationRunQuery"]
    _user_errors(data, "bulkOperationRunQuery")
    op = admin.wait_for(data["bulkOperation"]["id"])
    if op["status"] != "COMPLETED":
        raise RuntimeError(f"Export ended {op['status']} ({op.get('errorCode')})")
    if not op["url"]:
        return []                                   # no variants at all
    resp = requests.get(op["url"], timeout=HTTP_TIMEOUT)
    resp.raise_for_status()
    variants = [json.loads(line) for line in resp.text.splitlines() if line.strip()]
    print(f"Exported {len(variants)} variants.", flush=True)
    return variants


# ── Step 2: plan (pure) ──────────────────────────────────────────────────────

def plan_changes(variants):
    """Return [{product_id, variant_id, sku, old_barcode, new_barcode}] for variants needing a change."""
    plan = []
    for v in variants:
        new = to_ean13(v.get("sku"))
        old = v.get("barcode") or ""
        if new is None or new == old:
            continue
        plan.append({
            "product_id": v["product"]["id"],
            "variant_id": v["id"],
            "sku": v.get("sku") or "",
            "old_barcode": old,
            "new_barcode": new,
        })
    return plan


def write_plan_csv(plan, path):
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["product_id", "variant_id", "sku", "old_barcode", "new_barcode"])
        writer.writeheader()
        writer.writerows(plan)


def to_jsonl_lines(plan):
    """One line of mutation variables per product (productVariantsBulkUpdate is per product)."""
    by_product = defaultdict(list)
    for row in plan:
        by_product[row["product_id"]].append({"id": row["variant_id"], "barcode": row["new_barcode"]})
    return [json.dumps({"productId": pid, "variants": vs}) for pid, vs in by_product.items()]


# ── Step 4: apply ────────────────────────────────────────────────────────────

def stage_upload(admin, jsonl_text):
    data = admin.gql("""mutation {
      stagedUploadsCreate(input: [{resource: BULK_MUTATION_VARIABLES, filename: "barcode_vars.jsonl",
                                   mimeType: "text/jsonl", httpMethod: POST}]) {
        stagedTargets { url parameters { name value } }
        userErrors { field message }
      } }""")["stagedUploadsCreate"]
    _user_errors(data, "stagedUploadsCreate")
    target = data["stagedTargets"][0]
    params = [(p["name"], (None, p["value"])) for p in target["parameters"]]
    files = params + [("file", ("barcode_vars.jsonl", jsonl_text.encode("utf-8"), "text/jsonl"))]   # file last
    resp = requests.post(target["url"], files=files, timeout=HTTP_TIMEOUT * 5)
    resp.raise_for_status()
    key = next(p["value"] for p in target["parameters"] if p["name"] == "key")
    return key


def run_bulk_update(admin, jsonl_lines, result_path):
    print(f"Uploading {len(jsonl_lines)} product updates…", flush=True)
    staged_path = stage_upload(admin, "\n".join(jsonl_lines) + "\n")
    data = admin.gql(
        "mutation($m: String!, $p: String!) { bulkOperationRunMutation(mutation: $m, stagedUploadPath: $p) "
        "{ bulkOperation { id status } userErrors { field message } } }",
        {"m": UPDATE_MUTATION, "p": staged_path},
    )["bulkOperationRunMutation"]
    _user_errors(data, "bulkOperationRunMutation")
    print("Running bulk update (productVariantsBulkUpdate)…", flush=True)
    op = admin.wait_for(data["bulkOperation"]["id"])
    result_url = op.get("url") or op.get("partialDataUrl")
    failed = 0
    if result_url:
        resp = requests.get(result_url, timeout=HTTP_TIMEOUT)
        resp.raise_for_status()
        with open(result_path, "w", encoding="utf-8") as f:
            f.write(resp.text)
        for line in resp.text.splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            result = (row.get("data") or {}).get("productVariantsBulkUpdate") or {}
            if row.get("errors") or result.get("userErrors"):
                failed += 1
    print(f"Bulk update ended {op['status']}. Products with errors: {failed}. "
          f"Per-line results: {result_path if result_url else 'none'}", flush=True)
    return op["status"] == "COMPLETED" and failed == 0


# ── Main ─────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Backfill variant barcodes from ISBN SKUs (issue #59).")
    parser.add_argument("--apply", action="store_true", help="write barcodes to Shopify (default: dry run)")
    args = parser.parse_args()

    store, token = load_config()
    admin = Admin(store, token)
    os.makedirs(OUT_DIR, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")

    variants = export_variants(admin)
    plan = plan_changes(variants)
    plan_path = os.path.join(OUT_DIR, f"barcode_plan_{stamp}.csv")
    write_plan_csv(plan, plan_path)

    skipped = sum(1 for v in variants if to_ean13(v.get("sku")) is None)
    print(f"\nVariants: {len(variants)}  to change: {len(plan)}  "
          f"already correct: {len(variants) - len(plan) - skipped}  "
          f"skipped (SKU not a valid ISBN/EAN): {skipped}", flush=True)
    print(f"Plan written to {plan_path}", flush=True)

    if not args.apply:
        print("Dry run — nothing changed. Re-run with --apply to write barcodes.", flush=True)
        return 0
    if not plan:
        print("Nothing to change.", flush=True)
        return 0

    ok = run_bulk_update(admin, to_jsonl_lines(plan), os.path.join(OUT_DIR, f"barcode_result_{stamp}.jsonl"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
