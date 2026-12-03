# ─────────────────────────────────────────────────────────────────────────────
# BMBooks — Bookscan DBF → Shopify Sync Script
# Reads Bookscan product database and syncs to Shopify Admin API
# Runs on a 1-hour schedule
#
# Usage:
#   python bookscan_sync.py              — delta sync (only changed products)
#   python bookscan_sync.py --full       — full sync (all web-listed products)
#   python bookscan_sync.py --dry-run    — show what would sync, no API calls
#
# DBF files required (from Z:\bookscan on shop machine — mapped drive):
#   MASTER.DBF + MASTER.FPT    — product catalog (title, author, price, stock)
#   PUBLISHER.DBF              — pub details (publisher, pages, date, weight, blurb)
#   WEBLIST.DBF                — web filter (which products are listed on website)
#
# Last updated: June 15, 2026
# ─────────────────────────────────────────────────────────────────────────────

import sys
import os
import time
import base64
import csv
import hashlib
import logging
import schedule
import re
import requests
import json
from datetime import datetime
from pathlib import Path
from dbfread import DBF


# ─────────────────────────────────────────────────────────────────────────────
# CONFIGURATION
# Fill these in before running. Keep this file off GitHub.
# ─────────────────────────────────────────────────────────────────────────────

SHOPIFY_STORE_URL    = os.environ.get("SHOPIFY_STORE_URL", "bruce-mckenzie-booksellers.myshopify.com")
SHOPIFY_ACCESS_TOKEN = os.environ.get("SHOPIFY_ACCESS_TOKEN", "")   # checked at run time, so a missing token is recorded as a failed run

# DBF file paths — Z:\bookscan on the shop machine, confirmed via dry-run 2026-05-12.
# Mapped drive — actual location may be a network share or local subfolder.
# The script lives in C:\BookKeeper\ on the shop machine but reads data from Z:\.
# When running locally for testing, falls back to SABSSAVE/ next to this script.
_SHOP_DBF_PATH  = r"\\Server\c\bookscan"
_LOCAL_DBF_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "SABSSAVE")
DBF_BASE_PATH   = _SHOP_DBF_PATH if os.path.exists(_SHOP_DBF_PATH) else _LOCAL_DBF_PATH
DBF_MASTER_PATH    = os.path.join(DBF_BASE_PATH, "MASTER.DBF")
DBF_PUBLISH_PATH   = os.path.join(DBF_BASE_PATH, "PUBLISHER.DBF")
DBF_WEBLIST_PATH   = os.path.join(DBF_BASE_PATH, "WEBLIST.DBF")
DBF_MAINCAT_PATH   = os.path.join(DBF_BASE_PATH, "WEBMAINCAT.DBF")
DBF_SUBCAT_PATH    = os.path.join(DBF_BASE_PATH, "WEBSUBCAT.DBF")

# Cover image folders — on the shop machine (Z: drive).
# Cascade: LargeImages (257×400) → MediumImages (128×200) → catalog (64×100 thumbnail).
# Set paths to None when running locally for testing.
LARGE_IMAGE_PATH   = r"\\Server\c\bookscan\Catalog\LargeImages"
MEDIUM_IMAGE_PATH  = r"\\Server\c\bookscan\Catalog\MediumImages"
CATALOG_IMAGE_PATH = r"\\Server\c\bookscan\Catalog"

# Cover image fallback — WooCommerce upload directory
# Used when CATALOG_IMAGE_PATH is None or image not found in catalog folder.
# Safe to use until WordPress is shut down. Confirm exact filenames in catalog
# during Chrome Remote Desktop session before switching to catalog-only.
WOOCOMMERCE_IMAGE_BASE = "https://bmbooks.co.nz/wp-content/uploads"  # kept for download_images.sh only

# Placeholder image — shown when no cover art is found in catalog or WooCommerce.
# Point at the local no_cover.jpg for now. Once uploaded to Shopify Files,
# replace with PLACEHOLDER_IMAGE_URL (Shopify CDN URL) instead.
PLACEHOLDER_IMAGE_PATH = None  # no longer needed — using Shopify CDN URL below
PLACEHOLDER_IMAGE_URL  = "https://cdn.shopify.com/s/files/1/0766/8708/1661/files/no_cover.jpg?v=1777572301"

# State file — tracks which products have been synced and their last-known hash.
# Enables delta sync: only changed products are pushed on subsequent runs.
_BASE_DIR  = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.path.join(_BASE_DIR, "sync_state.json")

# CSTATUS codes that should never sync — expanded to full NOWEB=True set.
# Confirmed by Louisa 2026-06-08: follow Bookscan's own NOWEB flag.
# Original 3 (OP/RP/RUC) plus all remaining NOWEB=True codes from status table.
STATUS_EXCLUDE = {
    "OP",   # Out of Print
    "RP",   # Reprinting
    "RUC",  # Reprint Under Consideration
    "OSI",  # Out of Stock Indefinitely
    "NOR",  # No Rights in NZ
    "PBA",  # Publication Abandoned
    "ASC",  # Awaiting Supplier Confirm
    "NLA",  # No Longer Available
    "PBD",  # Publication Delayed
    "PDR",  # Publisher Cannot Be Found
    "ORD",  # Order Direct
    "NLD",  # No Longer Distributed NZ
    "PUA",  # Publication Cancelled
    "CHP",  # Check Price Each Time
    "OLD",  # Old Edition — New Available
    "INT",  # Internet Only Purchase
    "NOT",  # No Listing Found
    "WFC",  # Waiting for Confirmation
    "AD",   # Not To Web (explicit NOWEB flag)
}

# Department codes to never sync — confirmed with Louisa 2026-06-08.
# TOK and VOU removed from exclude — industry book tokens and vouchers to show on site.
DEPARTMENT_EXCLUDE = {
    "AAA",  # Dept To Be Assigned (uncategorised)
    "FRE",  # Freight (Shopify handles at checkout)
    "GFS",  # Gifts - non web (Louisa: "doesn't go on website")
    "SPE",  # Specials
    "XXX",  # Unnamed/default Bookscan code
    "MAG",  # Magazines (old unused code)
    "AUD",  # Audio
    "CDS",  # CDs / musical recordings
    "EXP",  # Expenses
    "FUN",  # Fun
    "KIT",  # Kit
    "MON",  # Mon
    "POS",  # POS
    "STK",  # Stocktake
    "YOG",  # Yoga (no longer used)
    "",     # Blank dept (no department set)
}

# When True: new products with price > 0 are published (Active) immediately on create.
# Also auto-publishes when a zero-price draft gets a price on the next sync.
# Keep False before go-live bulk-activate. Flip to True after bulk-activate is done.
AUTO_PUBLISH = True

# Books the sync handled before that have now dropped out in Bookscan (off the web list,
# not-for-web status or department, no title, or gone) are set to Draft in Shopify — never
# deleted. If more than this many drop out in one run, none are hidden and BookKeeper warns
# instead: a guard against a damaged or half-copied Bookscan file hiding live books.
# After checking the list (--dry-run shows it), run once with --hide-backlog to lift the limit.
MAX_AUTO_HIDE = 50

# Sync settings
SYNC_INTERVAL_HOURS = 1
LOG_FILE            = os.path.join(_BASE_DIR, "bookscan_sync.log")
DRY_RUN             = "--dry-run" in sys.argv
FULL_SYNC           = "--full"    in sys.argv
ONCE                = "--once"    in sys.argv
MAX_PRODUCTS        = None   # limit for testing — set to None for full production sync
ISBN_FILTER         = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--isbn=")), None)
HIDE_BACKLOG        = "--hide-backlog" in sys.argv   # lift MAX_AUTO_HIDE for one reviewed run
HIDE_PREVIEW_FILE   = os.path.join(_BASE_DIR, "hide_preview.csv")
LOCK_FILE           = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sync.lock")


# ─────────────────────────────────────────────────────────────────────────────
# BINDING CODE → HUMAN READABLE
# Confirmed from MASTER.DBF inspection (April 2026)
# ─────────────────────────────────────────────────────────────────────────────

BINDING_MAP = {
    "PB": "Paperback",
    "HB": "Hardback",
    "TP": "Trade Paperback",
    "BO": "Boxed",
    "PF": "Picture Flat",
    "BB": "Board Book",
    "PT": "Picture Trade",
    "ST": "Stapled",
    "CD": "CD",
    "MP": "Map",
    "SP": "Spiral",
    "BC": "Box Set",
    "CL": "Calendar",
    "VI": "Video",
    "BM": "Bookmark",
    "FC": "Flash Cards",
    "PS": "Poster",
    "SI": "Single Item",
    "TY": "Toy/Plush",
    "VO": "Voucher",
    "**": "Token",
}


# ─────────────────────────────────────────────────────────────────────────────
# NOTIFICATIONS
# ─────────────────────────────────────────────────────────────────────────────

def _notify(title, message):
    """Send a Windows toast notification. Silent no-op on non-Windows or if winotify is absent."""
    try:
        from winotify import Notification
        icon = os.path.join(_BASE_DIR, "bookkeeper.ico")
        toast = Notification(
            app_id="BookKeeper",
            title=title,
            msg=message,
            icon=icon if os.path.exists(icon) else "",
        )
        toast.show()
    except Exception:
        pass


# ─────────────────────────────────────────────────────────────────────────────
# LOGGING
# ─────────────────────────────────────────────────────────────────────────────

# Windows defaults to the cp1252 code page, which can't write "→" (stock
# changes) and garbles "—", so BookKeeper misread the log. Write the log as
# UTF-8 (bookkeeper_gui.py reads it as UTF-8), and never let the console
# (or no console, under Task Scheduler) raise on a character it can't show.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(LOG_FILE, encoding="utf-8"),
        logging.StreamHandler()
    ]
)
log = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# SHOPIFY API
# ─────────────────────────────────────────────────────────────────────────────

class ShopifyAPI:
    """Thin wrapper around Shopify Admin REST API."""

    def __init__(self, store_url, access_token):
        self.base = f"https://{store_url}/admin/api/2024-01"
        self.headers = {
            "X-Shopify-Access-Token": access_token,
            "Content-Type": "application/json"
        }

    def _request(self, method, endpoint, data=None):
        url = f"{self.base}/{endpoint}"
        response = requests.request(method, url, headers=self.headers, json=data, timeout=HTTP_TIMEOUT)
        time.sleep(0.6)   # ~1.6 req/sec — safely under Shopify Basic plan limit
        response.raise_for_status()
        return response.json()

    def _graphql(self, query, variables=None):
        """Send a GraphQL admin API request. Raises on transport or GraphQL errors."""
        url = f"{self.base}/graphql.json"
        payload = {"query": query, "variables": variables or {}}
        response = requests.post(url, headers=self.headers, json=payload, timeout=HTTP_TIMEOUT)
        time.sleep(0.6)
        response.raise_for_status()
        result = response.json()
        if "errors" in result:
            raise RuntimeError(f"GraphQL error: {result['errors']}")
        return result

    def get_location_id(self):
        result = self._request("GET", "locations.json")
        return result["locations"][0]["id"]

    def find_by_sku(self, sku):
        """
        Look up a Shopify product variant by exact SKU using GraphQL.
        Returns (product_id, variant_id, inventory_item_id) or None.

        GraphQL's `query:` argument filters server-side reliably. The previous
        REST /variants.json?sku= approach didn't actually filter on the server —
        it returned a page of most-recent variants and filtered locally, which
        silently missed older products in stores with >50 variants and caused
        duplicate-product creation on every full-sync restart.
        """
        query = """
        query findBySku($q: String!) {
          productVariants(first: 1, query: $q) {
            edges {
              node {
                id
                product { id }
                inventoryItem { id }
              }
            }
          }
        }
        """
        result = self._graphql(query, {"q": f'sku:"{sku}"'})
        edges = result.get("data", {}).get("productVariants", {}).get("edges", [])
        if not edges:
            return None
        node = edges[0]["node"]
        # GraphQL IDs come as "gid://shopify/ProductVariant/1234" — REST endpoints need the numeric portion
        variant_id        = int(node["id"].rsplit("/", 1)[-1])
        product_id        = int(node["product"]["id"].rsplit("/", 1)[-1])
        inventory_item_id = int(node["inventoryItem"]["id"].rsplit("/", 1)[-1])
        return product_id, variant_id, inventory_item_id

    def find_products_by_sku(self, sku):
        """
        Return every product with a variant of this exact SKU as [(product_id, status, title)],
        status lower-case ("active", "draft", "archived"). Looks at up to 5 matches so a
        duplicate product left over from the old duplicate-creation bug is hidden too.
        """
        query = """
        query findProductsBySku($q: String!) {
          productVariants(first: 5, query: $q) {
            edges { node { product { id status title } } }
          }
        }
        """
        result = self._graphql(query, {"q": f'sku:"{sku}"'})
        edges = result.get("data", {}).get("productVariants", {}).get("edges", [])
        found = {}
        for e in edges:
            prod = e["node"]["product"]
            found[int(prod["id"].rsplit("/", 1)[-1])] = (prod["status"].lower(), prod.get("title") or "")
        return [(pid, status, title) for pid, (status, title) in found.items()]

    def add_tags(self, product_id, tags):
        """Add tags without touching the product's other tags (GraphQL tagsAdd)."""
        query = """
        mutation addTags($id: ID!, $tags: [String!]!) {
          tagsAdd(id: $id, tags: $tags) { userErrors { field message } }
        }
        """
        result = self._graphql(query, {"id": f"gid://shopify/Product/{product_id}", "tags": list(tags)})
        errors = result.get("data", {}).get("tagsAdd", {}).get("userErrors") or []
        if errors:
            raise RuntimeError(f"tagsAdd errors: {errors}")

    def set_product_status(self, product_id, status):
        """Change only a product's status ("active" / "draft")."""
        return self.update_product(product_id, {"id": product_id, "status": status})

    def create_product(self, product_data):
        result = self._request("POST", "products.json", {"product": product_data})
        return result["product"]

    def update_product(self, product_id, product_data):
        result = self._request("PUT", f"products/{product_id}.json", {"product": product_data})
        return result["product"]

    def get_product_tags(self, product_id):
        """Return current tags for a product as a list."""
        result = self._request("GET", f"products/{product_id}.json?fields=tags")
        raw = result.get("product", {}).get("tags", "")
        return [t.strip() for t in raw.split(",") if t.strip()]

    def set_inventory(self, inventory_item_id, location_id, quantity):
        """
        Set on-hand stock level via GraphQL inventorySetOnHandQuantities.

        REST /inventory_levels/set.json and /connect.json both return 404 on
        this store (BMBooks live, 2026-05-12) despite the inventory item and
        location both existing. GraphQL inventory mutations work reliably.

        If the inventory item isn't yet active at the location, the mutation
        returns a userError; we then call inventoryActivate and retry.
        """
        location_gid       = f"gid://shopify/Location/{location_id}"
        inventory_item_gid = f"gid://shopify/InventoryItem/{inventory_item_id}"

        set_mutation = """
        mutation setOnHand($input: InventorySetOnHandQuantitiesInput!) {
          inventorySetOnHandQuantities(input: $input) {
            userErrors { field message }
          }
        }
        """
        set_variables = {
            "input": {
                "reason": "correction",
                "setQuantities": [{
                    "inventoryItemId": inventory_item_gid,
                    "locationId":      location_gid,
                    "quantity":        quantity
                }]
            }
        }

        def _try_set():
            result = self._graphql(set_mutation, set_variables)
            return result.get("data", {}).get("inventorySetOnHandQuantities", {}).get("userErrors", [])

        errors = _try_set()
        if not errors:
            return

        # If inventory item isn't stocked/active at this location, activate then retry
        needs_activate = any(
            kw in (e.get("message") or "").lower()
            for e in errors
            for kw in ("not stocked", "not active", "activate", "tracked")
        )
        if not needs_activate:
            raise RuntimeError(f"inventorySetOnHandQuantities errors: {errors}")

        activate_mutation = """
        mutation activate($inventoryItemId: ID!, $locationId: ID!) {
          inventoryActivate(inventoryItemId: $inventoryItemId, locationId: $locationId) {
            userErrors { field message }
          }
        }
        """
        self._graphql(activate_mutation, {
            "inventoryItemId": inventory_item_gid,
            "locationId":      location_gid
        })

        errors = _try_set()
        if errors:
            raise RuntimeError(f"inventorySetOnHandQuantities errors after activate: {errors}")


# ─────────────────────────────────────────────────────────────────────────────
# COVER IMAGE RESOLUTION
# ─────────────────────────────────────────────────────────────────────────────

def resolve_image(isbn):
    r"""
    Return (image_dict, source_label) for this ISBN, or (None, None).

    Resolution order:
      1. LargeImages\ (257×400) — highest res, near-full catalog coverage.
      2. MediumImages\ (128×200) — fallback for titles missing from LargeImages.
      3. catalog\ (64×100) — original thumbnail folder populated by Ebility.
      4. Placeholder (Shopify CDN) — no_cover.jpg for books with no local image.
    """
    folders = [
        (LARGE_IMAGE_PATH,   "LargeImages"),
        (MEDIUM_IMAGE_PATH,  "MediumImages"),
        (CATALOG_IMAGE_PATH, "catalog"),
    ]
    for folder, label in folders:
        if folder:
            path = os.path.join(folder, f"{isbn}.jpg")
            if os.path.exists(path):
                with open(path, "rb") as f:
                    return (
                        {"attachment": base64.b64encode(f.read()).decode("utf-8"), "filename": f"{isbn}.jpg"},
                        label,
                    )

    if PLACEHOLDER_IMAGE_URL:
        return {"src": PLACEHOLDER_IMAGE_URL}, "placeholder"
    if PLACEHOLDER_IMAGE_PATH and os.path.exists(PLACEHOLDER_IMAGE_PATH):
        with open(PLACEHOLDER_IMAGE_PATH, "rb") as f:
            return {"attachment": base64.b64encode(f.read()).decode("utf-8")}, "placeholder"

    return None, None


# ─────────────────────────────────────────────────────────────────────────────
# STATE FILE — delta sync tracking
# ─────────────────────────────────────────────────────────────────────────────

def load_state():
    """Load sync state from disk. Returns dict with 'hashes', 'fields', 'last_run', and 'bookscan_tags'."""
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r") as f:
            data = json.load(f)
        data.setdefault("fields", {})
        data.setdefault("bookscan_tags", {})
        # "open_issues" is left absent in older state files on purpose: its absence
        # is what triggers the one-off seed in initial_open_issues().
        return data
    return {"last_run": None, "hashes": {}, "fields": {}, "bookscan_tags": {}, "open_issues": {}}


def _write_json_atomic(path, data, **dump_kwargs):
    """Write JSON to a temp file, then swap it in. A power cut mid-write leaves
    the old file intact instead of a half-written one that breaks the next run."""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, **dump_kwargs)
        f.flush()
        os.fsync(f.fileno())
    # On Windows the swap is refused while another process (BookKeeper) has the
    # file open for a moment, so retry briefly before giving up.
    for attempt in range(10):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == 9:
                raise
            time.sleep(0.2)


def save_state(state):
    _write_json_atomic(STATE_FILE, state, indent=2)   # ensure_ascii default: file stays plain ASCII


def build_state(hashes, fields, bookscan_tags, hide_paused, open_issues):
    """The sync state to save. Every save_state() call goes through here, so a
    mid-run save can't drop a key that the end-of-run save writes."""
    return {
        "last_run":      datetime.now().isoformat(),
        "hashes":        hashes,
        "fields":        fields,
        "bookscan_tags": bookscan_tags,
        "hide_paused":   hide_paused,
        "open_issues":   open_issues,
    }


def _field_snapshot(p):
    """Return the subset of product fields used for diffing."""
    return {
        "title":         p.get("title", ""),
        "author":        p.get("author", ""),
        "publisher":     p.get("publisher", ""),
        "price":         p.get("price", 0),
        "stock":         p.get("stock", 0),
        "binding":       p.get("binding", ""),
        "pages":         p.get("pages", 0),
        "dim_length":    p.get("dim_length", ""),
        "dim_width":     p.get("dim_width", ""),
        "dim_thickness": p.get("dim_thickness", ""),
        "tags":          ",".join(p.get("tags", [])),
    }


def _format_diff(prev, curr):
    """Return a pipe-separated string of fields that changed, with before → after values."""
    LABELS = {
        "title": "Title", "author": "Author", "publisher": "Publisher",
        "price": "Price", "stock": "Stock", "binding": "Binding",
        "pages": "Pages", "dim_length": "Length", "dim_width": "Width",
        "dim_thickness": "Thickness", "tags": "Tags",
    }
    parts = []
    for key, label in LABELS.items():
        old = prev.get(key, "")
        new = curr.get(key, "")
        if str(old) != str(new):
            old_fmt = f"${old:.2f}" if key == "price" and isinstance(old, float) else old
            new_fmt = f"${new:.2f}" if key == "price" and isinstance(new, float) else new
            parts.append(f"{label}: {old_fmt} → {new_fmt}")
    return " | ".join(parts) if parts else "no field changes detected"


def _format_created_detail(p):
    """Return a pipe-separated summary of all key fields for a newly created product."""
    parts = []
    if p.get("author"):    parts.append(f"Author: {p['author']}")
    if p.get("publisher"): parts.append(f"Publisher: {p['publisher']}")
    if p.get("binding"):   parts.append(f"Binding: {p['binding']}")
    parts.append(f"Price: ${p.get('price', 0):.2f}")
    parts.append(f"Stock: {p.get('stock', 0)}")
    if p.get("pages"):     parts.append(f"Pages: {p['pages']}")
    return " | ".join(parts)


def _check_warnings(p):
    """Return a list of data quality issues for this product."""
    issues = []
    if p.get("price", 0) == 0:
        issues.append("No price — synced as Draft")
    if not p.get("author", "").strip():
        issues.append("Missing author")
    bc = p.get("binding_code", "")
    if bc and bc not in BINDING_MAP:
        issues.append(f"Unknown binding: {bc}")
    return issues


# ── Open issues: books to fix in Bookscan, remembered until they're fixed ─────
# Delta sync only looks at books whose details changed, so a warning used to be
# shown once and then vanish while the book was still unfixed (e.g. a $0 book).
# state["open_issues"] = {isbn: {"title", "issues": [...], "since": "YYYY-MM-DD"}}
# A book's entry is replaced each time the sync processes it (removed if it has
# no issues any more) and kept as it is while the book is unchanged.
# A "Price changed a lot" issue clears the next time the book is processed
# without a jump: its next price change, stock change (a sale) or any edit.

PRICE_JUMP_FACTOR = 2      # new price over 2x, or under half, the old one


def price_jump_issue(old_price, new_price):
    """Issue text if the price moved by more than PRICE_JUMP_FACTOR either way, else None.
    $0 on either side is not a jump: 0 -> price is "just priced", price -> 0 is "No price"."""
    try:
        old, new = float(old_price or 0), float(new_price or 0)
    except (TypeError, ValueError):
        return None
    if old <= 0 or new <= 0:
        return None
    if new > old * PRICE_JUMP_FACTOR or new * PRICE_JUMP_FACTOR < old:
        return f"Price changed a lot: ${old:.2f} → ${new:.2f} — check in Bookscan"
    return None


def book_issues(p, prev_snapshot=None):
    """All issues for a processed book: data checks plus a big price change since
    the last sync (prev_snapshot is its fields entry from the last sync, if any)."""
    issues = _check_warnings(p)
    jump = price_jump_issue((prev_snapshot or {}).get("price"), p.get("price"))
    if jump:
        issues.append(jump)
    return issues


# Only problems that cost sales or money stay on the to-fix list until fixed.
# Others (missing author, unknown binding) still show for the run they happen,
# but don't keep BookKeeper orange: they're common on non-book stock and would
# swamp the list (~1,100 of ~1,230 seeded books on 4 Dec). Decided by Lance 4 Dec.
PERSISTENT_ISSUE_PREFIXES = ("No price", "Price changed a lot")


def persistent_issues(issues):
    return [i for i in issues if i.startswith(PERSISTENT_ISSUE_PREFIXES)]


def record_issues(open_issues, isbn, title, issues, today):
    """Add/refresh a processed book's open issues (keeping the first 'since'), or clear them.
    Only persistent issues (see PERSISTENT_ISSUE_PREFIXES) are kept."""
    issues = persistent_issues(issues)
    if issues:
        since = (open_issues.get(isbn) or {}).get("since") or today
        open_issues[isbn] = {"title": title, "issues": list(issues), "since": since}
    else:
        open_issues.pop(isbn, None)


def forget_issues(open_issues, isbns):
    """Drop books that have left the sync: they're no longer books to fix."""
    for isbn in isbns:
        open_issues.pop(isbn, None)


def seed_open_issues(products, today):
    """Open issues for every current book, from the local data checks only (no
    Shopify calls). Used once, when the state has no open_issues yet, so books
    that were already unfixed before this feature (unchanged, so not processed)
    are listed too. No price-jump check: there's no 'before' to compare with."""
    seeded = {}
    for p in products:
        record_issues(seeded, p["isbn"], p["title"], _check_warnings(p), today)
    return seeded


def initial_open_issues(state, products, today):
    """(open_issues, seeded) for this run: the saved list, or a seed if there is none yet."""
    if "open_issues" in state:
        return dict(state.get("open_issues") or {}), False
    return seed_open_issues(products, today), True


def open_issue_items(open_issues):
    """BookKeeper rows [isbn, title, "issue | issue", since], oldest first."""
    rows = sorted(open_issues.items(), key=lambda kv: (kv[1].get("since", ""), kv[0]))
    return [[isbn, e.get("title", ""), " | ".join(e.get("issues", [])), e.get("since", "")]
            for isbn, e in rows]


def product_hash(p):
    """
    Compute a hash of the fields we care about for change detection.
    If any of these change in Bookscan, we push an update to Shopify.
    """
    key = "|".join([
        p.get("title",     ""),
        p.get("author",    ""),
        p.get("publisher", ""),
        str(p.get("price",  0)),
        str(p.get("stock",  0)),
        p.get("binding",   ""),
        str(p.get("pages",  0)),
        p.get("dim_length",    ""),
        p.get("dim_width",     ""),
        p.get("dim_thickness", ""),
        ",".join(p.get("tags", [])),
    ])
    return hashlib.md5(key.encode()).hexdigest()


# ─────────────────────────────────────────────────────────────────────────────
# DBF SCHEMA VALIDATION
# Checks required files and fields exist before any processing begins.
# Franz Technologies acquired BookScan (formerly Shanti) — future releases
# may rename fields or change file structure without notice. This catches
# schema changes early and fails loudly rather than silently corrupting data.
# ─────────────────────────────────────────────────────────────────────────────

DBF_SCHEMA = {
    DBF_MASTER_PATH:  {"ISBN", "TITLE", "AUTHOR", "SELL_PRICE", "ONHAND", "BINDING", "CSTATUS", "DEPARTMENT"},
    DBF_PUBLISH_PATH: {"ISBN", "PUBLISHER", "PAGES", "PUB_DATE", "WEIGHT", "BLURB"},
    DBF_WEBLIST_PATH: {"ISBN", "MAINCAT", "SUBCAT", "INACTIVE"},
    DBF_MAINCAT_PATH: {"MAINCAT", "CATNAME"},
    DBF_SUBCAT_PATH:  {"SUBCAT", "CATNAME", "MAINCAT"},
}

def validate_dbf_schema():
    """
    Verify each required DBF file exists and contains the expected fields.
    Raises RuntimeError with a clear message if anything is wrong, so the
    sync fails immediately rather than silently producing bad Shopify data.
    """
    errors = []
    for path, required_fields in DBF_SCHEMA.items():
        if not os.path.exists(path):
            errors.append(f"MISSING FILE: {path}")
            continue
        try:
            db = DBF(path, ignore_missing_memofile=True)
            actual_fields = {f.name for f in db.fields}
            missing = required_fields - actual_fields
            if missing:
                errors.append(
                    f"SCHEMA CHANGE in {os.path.basename(path)}: "
                    f"missing fields {sorted(missing)} — "
                    f"Franz may have renamed or removed these. "
                    f"Update field mappings in bookscan_sync.py before re-running."
                )
        except Exception as e:
            errors.append(f"CANNOT READ {os.path.basename(path)}: {e}")

    if errors:
        msg = "DBF schema validation failed — halting before any Shopify changes:\n" + \
              "\n".join(f"  • {e}" for e in errors)
        raise RuntimeError(msg)

    log.info("DBF schema validation passed (%d files, all required fields present)", len(DBF_SCHEMA))


# ─────────────────────────────────────────────────────────────────────────────
# BOOKSCAN READER
# Reads MASTER.DBF, PUBLISHER.DBF, and WEBLIST.DBF
# Joins on ISBN to build a complete product record
# ─────────────────────────────────────────────────────────────────────────────

def load_publisher_map():
    """
    Load PUBLISHER.DBF into a dict keyed by stripped ISBN.
    PUBLISHER.DBF holds: publisher name, pages, publication date,
    weight, dimensions, and blurb.
    """
    log.info(f"Loading publisher data from {DBF_PUBLISH_PATH}")
    pub_map = {}
    for r in DBF(DBF_PUBLISH_PATH, ignore_missing_memofile=True):
        isbn = str(r["ISBN"]).strip()
        if isbn:
            pub_map[isbn] = r
    log.info(f"  {len(pub_map):,} publisher records loaded")
    return pub_map


def load_category_maps():
    """
    Load WEBMAINCAT.DBF and WEBSUBCAT.DBF into lookup dicts.
    Returns (maincat_map, subcat_map) keyed by numeric category ID.
    e.g. maincat_map[1] = "Fiction", subcat_map[2] = "Crime Fiction"
    """
    maincat_map = {}
    for r in DBF(DBF_MAINCAT_PATH, ignore_missing_memofile=True):
        maincat_map[r["MAINCAT"]] = str(r["CATNAME"]).strip()

    subcat_map = {}
    for r in DBF(DBF_SUBCAT_PATH, ignore_missing_memofile=True):
        subcat_map[r["SUBCAT"]] = str(r["CATNAME"]).strip()

    return maincat_map, subcat_map


def load_weblist():
    """
    Load WEBLIST.DBF — the list of ISBNs that Bookscan exports to the website.
    Returns a dict of {isbn: (maincat_id, subcat_id)} where INACTIVE is False.
    """
    log.info(f"Loading web list from {DBF_WEBLIST_PATH}")
    web_isbns = {}
    for r in DBF(DBF_WEBLIST_PATH, ignore_missing_memofile=True):
        isbn = str(r["ISBN"]).strip()
        if isbn and not r["INACTIVE"]:
            web_isbns[isbn] = (r["MAINCAT"], r["SUBCAT"])
    log.info(f"  {len(web_isbns):,} active web ISBNs")
    return web_isbns


def _format_dimension(value, unit):
    """Format a dimension value with its unit. Returns empty string if zero/None."""
    v = float(value or 0)
    if v == 0:
        return ""
    u = str(unit or "").strip().lower()
    return f"{v:.0f} {u}".strip() if u else f"{v:.0f}"


def _format_author(raw):
    """
    Bookscan stores authors as "LASTNAME FIRSTNAME" (all caps, single space).
    Convert to "Firstname Lastname" for display.
    Single-word names (e.g. "ANONYMOUS") are returned as-is after title-casing.
    Names with commas (e.g. "WELLS, MARTHA") are handled as an alternative delimiter.
    """
    if not raw:
        return ""
    # Handle comma-separated "LAST, FIRST" format if present
    if "," in raw:
        parts = [p.strip().title() for p in raw.split(",", 1)]
        return f"{parts[1]} {parts[0]}".strip() if len(parts) == 2 else raw.title()
    # Default: space-separated "LAST FIRST" — split on last space to handle "DE VRIES JAN"
    parts = raw.split()
    if len(parts) == 1:
        return parts[0].title()
    # Last token is first name; everything before is the last name
    first = parts[-1].title()
    last  = " ".join(p.title() for p in parts[:-1])
    return f"{first} {last}"


def read_products(reasons_out=None, watch=None):
    """
    Read all web-listed products from MASTER.DBF, joined with PUBLISHER.DBF.
    Only includes ISBNs present in WEBLIST with INACTIVE=False.
    Returns a list of normalised product dicts.

    reasons_out: optional dict, filled with {isbn: plain-English reason} for each
    skipped MASTER record whose ISBN is in `watch` (all ISBNs if watch is None).
    Used to tell Louisa why a book was hidden from the website.
    """
    def _skip(isbn, reason):
        if reasons_out is not None and (watch is None or isbn in watch):
            reasons_out[isbn] = reason

    pub_map          = load_publisher_map()
    web_isbns        = load_weblist()        # {isbn: (maincat_id, subcat_id)}
    maincat_map, subcat_map = load_category_maps()

    log.info(f"Reading products from {DBF_MASTER_PATH}")
    products = []
    status_skipped = 0
    dept_skipped = 0

    for r in DBF(DBF_MASTER_PATH, ignore_missing_memofile=True):
        isbn = str(r["ISBN"]).strip()

        # Only sync products listed on the website
        if isbn not in web_isbns:
            _skip(isbn, "Not on the Bookscan web list (or marked inactive there)")
            continue

        cstatus = (r.get("CSTATUS") or "").strip()
        if cstatus in STATUS_EXCLUDE:
            status_skipped += 1
            _skip(isbn, f"Bookscan status {cstatus} is not for the web")
            continue

        department = (r.get("DEPARTMENT") or "").strip()
        if department in DEPARTMENT_EXCLUDE:
            dept_skipped += 1
            _skip(isbn, f"Bookscan department {department or '(blank)'} is not for the web")
            continue

        title = str(r["TITLE"]).strip()
        if not title or not isbn:
            _skip(isbn, "No title in Bookscan")
            continue

        # Pull enriched fields from PUBLISHER.DBF
        pub = pub_map.get(isbn, {})

        # Description: prefer PUBLISHER.BLURB, fall back to MASTER.MTABSTRACT
        blurb = pub.get("BLURB") or r.get("MTABSTRACT")
        description = str(blurb).strip() if blurb else ""

        # Publication date: PUBLISHER.PUB_DATE is a proper date object
        pub_date = pub.get("PUB_DATE")
        pub_date_str = pub_date.strftime("%d/%m/%Y") if pub_date else ""

        # Publisher name from PUBLISHER.DBF
        publisher = str(pub.get("PUBLISHER") or "").strip()

        # Pages: PUBLISHER tends to have better data than MASTER
        pages = int(pub.get("PAGES") or 0)
        if pages == 0:
            pages = int(r.get("PAGES") or 0)

        # Weight in grams from PUBLISHER.DBF
        weight_g = float(pub.get("WEIGHT") or 0)

        # Dimensions from PUBLISHER.DBF (LENGTH/WIDTH/THICKNESS + unit fields)
        dim_length    = _format_dimension(pub.get("LENGTH"),    pub.get("LMEASURE"))
        dim_width     = _format_dimension(pub.get("WIDTH"),     pub.get("WMEASURE"))
        dim_thickness = _format_dimension(pub.get("THICKNESS"), pub.get("TMEASURE"))

        # Binding: map 2-char code to human-readable label
        binding_code = str(r.get("BINDING") or "").strip()
        binding = BINDING_MAP.get(binding_code, binding_code)

        # Category tags from WEBLIST → WEBMAINCAT / WEBSUBCAT
        maincat_id, subcat_id = web_isbns[isbn]
        tags = []
        if maincat_id and maincat_id in maincat_map:
            tags.append(maincat_map[maincat_id])
        if subcat_id and subcat_id in subcat_map:
            tags.append(subcat_map[subcat_id])

        # Hidden Bookscan metadata tags — `_` prefix is suppressed from customer-facing
        # display by most themes (including Horizon), but remain searchable and
        # filterable in the Shopify admin product list. Lets Louisa point-and-click
        # filter by status/department for post-launch cleanup without exposing
        # internal codes to shoppers.
        if cstatus:
            tags.append(f"_cstatus-{cstatus}")
        if department:
            tags.append(f"_dept-{department}")

        products.append({
            "isbn":         isbn,
            "title":        title,
            "author":       _format_author(str(r["AUTHOR"]).strip()),
            "price":        float(r.get("SELL_PRICE") or 0),
            "stock":        int(r.get("ONHAND") or 0),
            "binding":      binding,
            "binding_code": binding_code,
            "publisher":    publisher,
            "pub_date":   pub_date_str,
            "pages":      pages,
            "weight_g":     weight_g,
            "dim_length":   dim_length,
            "dim_width":    dim_width,
            "dim_thickness": dim_thickness,
            "body_html":  description,
            "tags":       tags,
            "cstatus":    cstatus,
            "department": department,
        })

    log.info(f"  {len(products):,} web products read")
    if status_skipped:
        log.info(f"  {status_skipped:,} skipped via CSTATUS exclude ({', '.join(sorted(STATUS_EXCLUDE))})")
    if dept_skipped:
        log.info(f"  {dept_skipped:,} skipped via DEPARTMENT exclude ({', '.join(sorted(DEPARTMENT_EXCLUDE))})")

    # Deduplicate by ISBN — Bookscan occasionally has 2–3 records for the same ISBN
    # (slightly different titles, one with real stock, one with None).
    # Keep the record with the highest stock value; break ties by preferring non-zero price.
    seen = {}
    for p in products:
        key = p["isbn"]
        if key not in seen:
            seen[key] = p
        else:
            existing = seen[key]
            # Prefer real stock over None/0
            if p["stock"] > existing["stock"]:
                seen[key] = p
            # Same stock — prefer non-zero price
            elif p["stock"] == existing["stock"] and p["price"] > existing["price"]:
                seen[key] = p

    deduped = list(seen.values())
    if len(deduped) < len(products):
        log.info(f"  Deduped {len(products) - len(deduped)} duplicate ISBN record(s) -> {len(deduped):,} unique products")

    return deduped


# ─────────────────────────────────────────────────────────────────────────────
# FIELD MAPPING — Bookscan product dict → Shopify product payload
# ─────────────────────────────────────────────────────────────────────────────

def _merge_tags(new_bookscan_tags, prev_bookscan_tags, current_shopify_tags, is_new):
    """
    Merge Bookscan-generated tags with any externally-added tags on the Shopify product.

    Strategy: tags previously set by Bookscan are tracked in sync state. On update,
    remove those tracked tags from the current Shopify set, then add the new Bookscan
    tags. Any tag not in the previous Bookscan set (e.g. 'Romance' added by the genre
    enrichment script) is treated as external and preserved.

    New products get only the Bookscan tags — no prior Shopify state to merge with.
    """
    if is_new or not current_shopify_tags:
        return new_bookscan_tags
    prev_managed = set(prev_bookscan_tags or [])
    # A book being synced is back in Bookscan's web list, so any "hidden by
    # BookKeeper" labels from an earlier hide no longer apply.
    preserved = [t for t in current_shopify_tags if t not in prev_managed and not is_hide_tag(t)]
    return preserved + new_bookscan_tags


def to_shopify_product(p, image=None, is_new=False, variant_id=None, prev_bookscan_tags=None, current_shopify_tags=None, force_status=None):
    metafields = [
        {
            "namespace": "bookscan",
            "key":       "isbn",
            "value":     p["isbn"],
            "type":      "single_line_text_field"
        },
    ]

    if p["author"]:
        metafields.append({
            "namespace": "bookscan",
            "key":       "author",
            "value":     p["author"],
            "type":      "single_line_text_field"
        })

    if p["pages"]:
        metafields.append({
            "namespace": "bookscan",
            "key":       "pages",
            "value":     str(p["pages"]),
            "type":      "single_line_text_field"
        })

    if p["pub_date"]:
        metafields.append({
            "namespace": "bookscan",
            "key":       "publication_date",
            "value":     p["pub_date"],
            "type":      "single_line_text_field"
        })

    for dim_key, dim_val in [("length", p.get("dim_length")), ("width", p.get("dim_width")), ("depth", p.get("dim_thickness"))]:
        if dim_val:
            metafields.append({
                "namespace": "bookscan",
                "key":       dim_key,
                "value":     dim_val,
                "type":      "single_line_text_field"
            })

    if p.get("cstatus"):
        metafields.append({
            "namespace": "bookscan",
            "key":       "cstatus",
            "value":     p["cstatus"],
            "type":      "single_line_text_field"
        })

    if p.get("department"):
        metafields.append({
            "namespace": "bookscan",
            "key":       "department",
            "value":     p["department"],
            "type":      "single_line_text_field"
        })

    payload = {
        "title":        p["title"],
        "vendor":       p["publisher"],
        "product_type": p["binding"],
        "body_html":    p["body_html"],
        "tags":         ", ".join(_merge_tags(p["tags"], prev_bookscan_tags, current_shopify_tags, is_new)),
        "published_scope": "web",            # publish to Online Store (not POS-only)
        "variants": [{
            **({"id": variant_id} if variant_id else {}),
            "sku":                  p["isbn"],
            "price":                f"{p['price']:.2f}",
            "inventory_management": "shopify",
            "inventory_quantity":   p["stock"],
            "inventory_policy":     "continue",   # "Available to order" when stock = 0
            "weight":               p["weight_g"],
            "weight_unit":          "g",
            "requires_shipping":    True,
            "taxable":              True,
        }],
        "metafields": metafields,
    }

    if force_status:
        payload["status"] = force_status          # zero-price hide or 0→>0 auto-publish
    elif is_new:
        ready_to_publish = AUTO_PUBLISH and p["price"] > 0 and bool(p["title"].strip())
        payload["status"] = "active" if ready_to_publish else "draft"

    if image:
        payload["images"] = [image]

    return payload


# ─────────────────────────────────────────────────────────────────────────────
# SYNC JOB
# ─────────────────────────────────────────────────────────────────────────────

# ─────────────────────────────────────────────────────────────────────────────
# DROPPED BOOKS — hide books that are no longer for the web in Bookscan
# ─────────────────────────────────────────────────────────────────────────────

UNKNOWN_TITLE = "(title unknown)"


def find_dropped(known, products, reasons, prev_fields):
    """
    Books the sync handled before (`known`) that are not in this run's web products.
    Returns {isbn: (title, reason)}, reason in plain English for Louisa.
    """
    current = {p["isbn"] for p in products}
    return {
        isbn: (prev_fields.get(isbn, {}).get("title") or UNKNOWN_TITLE,
               reasons.get(isbn, "No longer in Bookscan"))
        for isbn in sorted(known - current)
    }


def write_hide_preview(dropped):
    """Write the dropped books to a CSV so they can be reviewed before hiding."""
    with open(HIDE_PREVIEW_FILE, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["ISBN", "Title", "Reason"])
        for isbn, (title, reason) in dropped.items():
            w.writerow([isbn, title, reason])
    log.info(f"  List of {len(dropped):,} dropped book(s) written to {HIDE_PREVIEW_FILE}")


# ── Labels on hidden books ────────────────────────────────────────────────────
# A book the sync hides gets tags, so Shopify can show "Hidden by BookKeeper"
# (and why, and since when) and a later tidy-up can tell these apart from $0
# books or Drafts Louisa set by hand. The tags come off if the book comes back.

HIDDEN_TAG        = "bookkeeper-hidden"
HIDDEN_TAG_PREFIX = "hidden-"


def is_hide_tag(tag):
    return tag == HIDDEN_TAG or tag.startswith(HIDDEN_TAG_PREFIX)


def _reason_slug(reason):
    """'Bookscan status OP is not for the web' -> 'op'; department GFS -> 'dept-gfs'."""
    m = re.match(r"Bookscan status (\S+)", reason or "")
    if m:
        return re.sub(r"[^a-z0-9]+", "-", m.group(1).lower()).strip("-")
    m = re.match(r"Bookscan department (\S+)", reason or "")
    if m:
        dept = m.group(1).lower()
        return "dept-" + ("blank" if dept == "(blank)" else re.sub(r"[^a-z0-9]+", "-", dept).strip("-"))
    text = (reason or "").lower()
    if "web list" in text:
        return "off-weblist"
    if "no longer in bookscan" in text:
        return "not-in-bookscan"
    if "no title" in text:
        return "no-title"
    return "other"


def hide_tags(reason, when=None):
    """Tags for a book hidden for `reason`: who, why and the month it was hidden."""
    month = (when or datetime.now()).strftime("%Y-%m")
    return [HIDDEN_TAG, HIDDEN_TAG_PREFIX + _reason_slug(reason), HIDDEN_TAG_PREFIX + month]


def hide_dropped_book(shopify, isbn, reason=""):
    """
    Set every Active Shopify copy of a dropped book to Draft, labelled with
    hide_tags(reason). Never deletes. Tags go on first, so if the status change
    fails the book is retried next run rather than left Draft without a label.
    Returns (action, shopify_title). action is "hidden" (at least one copy set to
    Draft), "left" (in Shopify but not Active, e.g. Louisa already hid it, so it is
    left alone) or "absent". shopify_title is "" when absent.
    """
    matches = shopify.find_products_by_sku(isbn)
    if not matches:
        return "absent", ""
    active = [pid for pid, status, _ in matches if status == "active"]
    for pid in active:
        shopify.add_tags(pid, hide_tags(reason))
        shopify.set_product_status(pid, "draft")
    return ("hidden" if active else "left"), matches[0][2]


def process_dropped(shopify, dropped, new_hashes, new_fields):
    """
    Hide each dropped book, then forget its hash so it is handled only once.

    - hidden / absent: hash and field snapshot removed. If the book comes back in
      Bookscan it is treated like a new book: Active if priced, Draft if $0.
    - left: only the hash is removed. Its field snapshot stays, so if it comes back
      its Shopify status is left as it is (a Draft Louisa set herself stays Draft).
    - bookscan_tags are kept, so a returning book's old category/status tags are
      replaced rather than kept alongside the new ones.
    - On an API error the hash is kept, so the next run tries again.

    Returns (hidden_items, error_items) in BookKeeper's [isbn, title, text] shape.
    """
    hidden_items, error_items = [], []
    for n, (isbn, (title, reason)) in enumerate(dropped.items(), 1):
        if n % 25 == 0:
            heartbeat()                       # a big hide run can take ~45 min
        try:
            action, shopify_title = hide_dropped_book(shopify, isbn, reason)
        except Exception as e:
            log.error(f"Error    [{isbn}] {title} — could not hide from website: {e}")
            error_items.append([isbn, title, f"Could not hide from website: {e}"])
            continue
        if title == UNKNOWN_TITLE and shopify_title:
            title = shopify_title          # older sync state has no title; Shopify does
        new_hashes.pop(isbn, None)
        if action != "left":
            new_fields.pop(isbn, None)
        if action == "hidden":
            issue = f"Hidden from website — {reason}"
            log.info(f"WARN     [{isbn}] {title} ||| {issue}")
            hidden_items.append([isbn, title, issue])
        else:
            note = "already hidden in Shopify, left as it is" if action == "left" else "not in Shopify"
            log.info(f"Dropped  [{isbn}] {title} — {reason} ({note})")
    return hidden_items, error_items


# ─────────────────────────────────────────────────────────────────────────────
# RUN HEALTH — lock + heartbeat, run outcome, plain-English failure reasons
# ─────────────────────────────────────────────────────────────────────────────
# sync.lock holds the PID of the running sync and is touched as it works (the
# heartbeat). A lock untouched for LOCK_STALE_SECONDS belongs to a run that
# died (power cut, killed), so the next run takes it over.
# last_run_summary.json records the outcome of every real run, ok or failed,
# so BookKeeper can tell "working" from "broken".

SUMMARY_FILE       = os.path.join(_BASE_DIR, "last_run_summary.json")
LOCK_STALE_SECONDS = 15 * 60
HTTP_TIMEOUT       = (10, 60)   # connect, read seconds: a hung call fails instead of stalling the heartbeat
RECORDED_KINDS     = {"delta", "full", "backlog"}   # dry runs and --isbn runs don't change what BookKeeper shows


class MissingTokenError(RuntimeError):
    pass


def _pid_alive(pid):
    """True if a process with this PID is running."""
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes
        k32 = ctypes.windll.kernel32
        handle = k32.OpenProcess(0x1000, False, pid)       # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong()
        k32.GetExitCodeProcess(handle, ctypes.byref(code))
        k32.CloseHandle(handle)
        return code.value == 259                           # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _lock_owner(path):
    try:
        with open(path, "r") as f:
            return int(f.read().strip() or 0)
    except (OSError, ValueError):
        return 0


def acquire_lock(path=None, stale_after=LOCK_STALE_SECONDS, now=None):
    """Return True if this run now holds the lock, False if another run has it.

    A lock with no heartbeat for `stale_after` seconds is taken over only if the
    process that wrote it has gone (power cut, killed). If that process is still
    alive but silent, it's stuck: leave it, so two runs never write at once.
    BookKeeper shows "Sync stopped partway" until someone looks.
    """
    path = path or LOCK_FILE
    for _ in range(2):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                age = (time.time() if now is None else now) - os.path.getmtime(path)
            except FileNotFoundError:
                continue                      # released in between: try again
            if age < stale_after:
                return False
            owner = _lock_owner(path)
            if _pid_alive(owner):
                log.warning(f"Sync process {owner} has the lock but no heartbeat for {int(age // 60)} min — leaving it")
                return False
            log.warning(f"Taking over a stale lock (no heartbeat for {int(age // 60)} min, process gone)")
            try:
                os.remove(path)
            except FileNotFoundError:
                pass
            continue
        with os.fdopen(fd, "w") as f:
            f.write(str(os.getpid()))
        return True
    return False


def release_lock(path=None):
    """Remove the lock, but only if this process still owns it."""
    path = path or LOCK_FILE
    if _lock_owner(path) == os.getpid():
        Path(path).unlink(missing_ok=True)


def heartbeat(path=None):
    """Mark the running sync as alive (refreshes the lock's modified time)."""
    try:
        os.utime(path or LOCK_FILE, None)
    except OSError:
        pass


def run_kind():
    if DRY_RUN:
        return "dry"
    if ISBN_FILTER:
        return "isbn"
    if HIDE_BACKLOG:
        return "backlog"
    return "full" if FULL_SYNC else "delta"


def failure_reason(exc):
    """Map an exception to a short reason Louisa can read. Details go to the log."""
    if isinstance(exc, MissingTokenError):
        return "Shopify login failed"
    if isinstance(exc, requests.HTTPError):    # check requests errors before OSError: they subclass it
        code = exc.response.status_code if exc.response is not None else None
        return "Shopify login failed" if code in (401, 403) else "Shopify had a problem"
    if isinstance(exc, (requests.ConnectionError, requests.Timeout)):
        return "No internet, or Shopify unreachable"
    if "DBF schema validation failed" in str(exc):
        return "Bookscan files changed"
    if isinstance(exc, json.JSONDecodeError):
        return "Sync record damaged"
    if isinstance(exc, OSError):
        return "Can't read the Bookscan files"
    return "Unexpected problem"


def _n(count, word):
    return f"{count} {word}{'' if count == 1 else 's'}"


def success_toast(created, updated, hidden, to_fix, errors, hide_paused):
    """(title, message) for the pop-up after a finished run."""
    extras = []
    if hidden:
        extras.append(f"{hidden} hidden")
    if to_fix:
        extras.append(f"{_n(to_fix, 'book')} to fix")
    if hide_paused:
        extras.append("hiding paused")
    if errors:
        extras.append(f"{_n(errors, 'book')} failed")
    message = f"Bookscan ↔ Shopify sync successful — {created} new, {updated} updated"
    if extras:
        message += " · " + " · ".join(extras)
    title = "BookKeeper ⚠" if (errors or to_fix or hide_paused) else "BookKeeper ✓"
    return title, message


def write_summary(status, kind, **fields):
    """Record a run's outcome for BookKeeper. `finished_utc` is epoch seconds (immune to daylight saving)."""
    data = {
        "status":       status,
        "kind":         kind,
        "completed":    datetime.now().strftime("%Y-%m-%d %H:%M"),
        "finished_utc": int(time.time()),
        "created": 0, "updated": 0, "errors": 0, "warnings": 0, "hidden": 0,
        "created_items": [], "updated_items": [], "warning_items": [], "error_items": [],
    }
    data.update(fields)
    _write_json_atomic(SUMMARY_FILE, data, indent=2, ensure_ascii=False)


def run_sync():
    if not acquire_lock():
        log.info("Another sync is already running — skipping this one")
        return
    kind = run_kind()
    try:
        _run_sync_inner()
    except Exception as e:
        reason = failure_reason(e)
        log.exception(f"Sync failed — {reason}")
        if kind in RECORDED_KINDS:
            try:
                write_summary("failed", kind, reason=reason)
            except Exception:
                log.exception("Could not record the failed run")
        _notify("BookKeeper ✖", f"Sync failed — {reason}. Contact Lance.")
        if ONCE:
            raise                              # non-zero exit, so Task Scheduler shows the failure too
    finally:
        release_lock()


def _run_sync_inner():
    log.info("=" * 60)
    log.info("BMBooks Bookscan -> Shopify sync")
    log.info(f"Started: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    mode_label = "DRY RUN — " if DRY_RUN else ""
    sync_label = "FULL sync" if FULL_SYNC else "delta sync"
    log.info(f"Mode: {mode_label}{sync_label}")
    validate_dbf_schema()
    log.info("=" * 60)

    if DRY_RUN:
        log.info("DRY RUN — no Shopify API calls will be made")

    state = load_state()
    prev_hashes       = state.get("hashes", {})
    prev_fields       = state.get("fields", {})
    prev_bookscan_tags = state.get("bookscan_tags", {})

    # Books handled before that have dropped out in Bookscan (worked out before any --isbn filter)
    known        = set(prev_hashes)
    skip_reasons = {}
    products     = read_products(reasons_out=skip_reasons, watch=known)
    heartbeat()
    dropped      = find_dropped(known, products, skip_reasons, prev_fields)
    if dropped:
        log.info(f"Dropped out of the sync since last run: {len(dropped):,} book(s)")
    today = datetime.now().strftime("%Y-%m-%d")
    open_issues, seeded = initial_open_issues(state, products, today)   # before any --isbn filter
    if seeded:
        log.info(f"Open issues: first run with this list — {len(open_issues):,} book(s) to fix "
                 "found by checking all current books")

    # ISBN filter: --isbn=<isbn> restricts sync to a single product (useful for dry-run inspection)
    if ISBN_FILTER:
        products = [p for p in products if p["isbn"] == ISBN_FILTER]
        if not products:
            log.warning(f"ISBN filter: {ISBN_FILTER} not found in web-listed products")
            return
        log.info(f"ISBN filter: {ISBN_FILTER} — {len(products)} product")

    # Delta filter: skip products whose key fields haven't changed since last run
    if not FULL_SYNC and prev_hashes:
        to_process = []
        skipped = 0
        for p in products:
            h = product_hash(p)
            if prev_hashes.get(p["isbn"]) != h:
                to_process.append(p)
            else:
                skipped += 1
        log.info(f"Delta: {len(to_process):,} changed, {skipped:,} unchanged — skipping unchanged")
    else:
        to_process = products
        log.info(f"Processing all {len(to_process):,} products")

    # Apply MAX_PRODUCTS cap (for testing — set to None for full production sync)
    # When capping, sort so standard book ISBNs (978/979) come first — better test data
    if MAX_PRODUCTS and len(to_process) > MAX_PRODUCTS:
        to_process.sort(key=lambda p: (0 if p["isbn"].startswith(("978", "979")) else 1))
        log.info(f"MAX_PRODUCTS={MAX_PRODUCTS} — capping to first {MAX_PRODUCTS} products (remove cap for full sync)")
        to_process = to_process[:MAX_PRODUCTS]

    if DRY_RUN:
        if ISBN_FILTER and len(to_process) == 1:
            p = to_process[0]
            log.info(f"DRY RUN — full detail for {ISBN_FILTER}:")
            log.info(f"  Title:     {p['title']}")
            log.info(f"  Author:    {p['author']}")
            log.info(f"  Publisher: {p['publisher']}")
            log.info(f"  Binding:   {p['binding']}")
            log.info(f"  Price:     ${p['price']:.2f}")
            log.info(f"  Stock:     {p['stock']}")
            log.info(f"  Pages:     {p['pages']}")
            log.info(f"  Pub date:  {p['pub_date']}")
            log.info(f"  Weight:    {p['weight_g']}g")
            log.info(f"  Length:    {p.get('dim_length') or '—'}")
            log.info(f"  Width:     {p.get('dim_width') or '—'}")
            log.info(f"  Thickness: {p.get('dim_thickness') or '—'}")
            log.info(f"  Tags:      {', '.join(p['tags'])}")
            log.info(f"  Hash:      {product_hash(p)}")
            prev_hash = prev_hashes.get(p['isbn'])
            if prev_hash == product_hash(p):
                log.info("  Status:    UNCHANGED (would be skipped in delta sync)")
            else:
                log.info(f"  Status:    CHANGED — would {'create' if not prev_hash else 'update'}")
        else:
            log.info(f"DRY RUN — showing first {min(20, len(to_process))} products that would be synced:")
            for p in to_process[:20]:
                log.info(f"  [{p['isbn']}] {p['title']} — ${p['price']:.2f} — stock: {p['stock']}")
            if len(to_process) > 20:
                log.info(f"  ... and {len(to_process) - 20} more")
        if dropped and not ISBN_FILTER:
            log.info(f"DRY RUN — {len(dropped):,} dropped book(s) would be set to Draft if Active in Shopify")
            write_hide_preview(dropped)
            if len(dropped) > MAX_AUTO_HIDE and not HIDE_BACKLOG:
                log.info(f"  More than {MAX_AUTO_HIDE}: a normal run would pause hiding. "
                         "Review the list, then run once with --once --hide-backlog.")
        log.info(f"DRY RUN — {len(open_issues):,} book(s) to fix in Bookscan before this run's changes"
                 f"{' (seeded from all current books)' if seeded else ''}")
        for isbn, title, text, since in open_issue_items(open_issues)[:20]:
            log.info(f"  [{isbn}] {title} — {text} (since {since})")
        log.info("Set DRY_RUN = False (or remove --dry-run) to push to Shopify")
        return

    if not SHOPIFY_ACCESS_TOKEN:
        raise MissingTokenError("SHOPIFY_ACCESS_TOKEN is not set for this Windows account")
    shopify     = ShopifyAPI(SHOPIFY_STORE_URL, SHOPIFY_ACCESS_TOKEN)
    location_id = shopify.get_location_id()

    created = updated = errors = warnings = 0
    warning_list = []
    error_list   = []
    updated_list = []
    created_list = []
    new_hashes        = dict(prev_hashes)       # carry forward unchanged hashes
    new_fields        = dict(prev_fields)        # carry forward unchanged field snapshots
    new_bookscan_tags = dict(prev_bookscan_tags) # carry forward unchanged bookscan tag records

    # Hide books that dropped out (before the main loop, so a returning book is
    # handled by the normal create/update path on a later run).
    hidden_list = []
    hide_paused = 0
    if dropped and not ISBN_FILTER:
        if len(dropped) > MAX_AUTO_HIDE and not HIDE_BACKLOG:
            hide_paused = len(dropped)
            msg = (f"{hide_paused} books dropped out of the web list at once, so none were hidden. "
                   "Check Bookscan, then ask Lance to review the list.")
            log.info(f"WARN     [—] Hiding paused ||| {msg}")
            warning_list.append(["—", "Hiding paused", msg])
            write_hide_preview(dropped)
            if hide_paused != state.get("hide_paused", 0):   # notify once per new count, not every hour
                _notify("BookKeeper ⚠", f"Hiding paused: {hide_paused} books dropped out at once")
        else:
            hidden_list, hide_errors = process_dropped(shopify, dropped, new_hashes, new_fields)
            forget_issues(open_issues, dropped)   # left the sync: not a book to fix (if paused, kept until handled)
            warning_list.extend(hidden_list)          # BookKeeper shows these under Hidden, not Warnings
            error_list.extend(hide_errors)
            errors += len(hide_errors)
            # Save now, so a crash later in the run doesn't make the next run
            # mistake these for books Louisa drafted herself.
            save_state(build_state(new_hashes, new_fields, new_bookscan_tags, hide_paused, open_issues))

    for i, p in enumerate(to_process, 1):
        isbn = p["isbn"]
        heartbeat()                               # every book: a full sync's creates can take ~10 s each

        if i % 100 == 0:
            log.info(f"  Progress: {i}/{len(to_process)} — Created: {created}  Updated: {updated}  Warnings: {warnings}  Errors: {errors}")
            heartbeat()
            save_state(build_state(new_hashes, new_fields, new_bookscan_tags, hide_paused, open_issues))

        try:
            existing = shopify.find_by_sku(isbn)

            # Determine status override for this product
            prev_price = prev_fields.get(isbn, {}).get("price", -1)
            prev_title = prev_fields.get(isbn, {}).get("title", "")
            was_ready  = prev_price > 0 and bool(prev_title.strip())
            is_ready   = p["price"] > 0 and bool(p["title"].strip())
            if p["price"] == 0:
                force_status = "draft"                    # always hide zero-price products
            elif AUTO_PUBLISH and existing and is_ready and not was_ready:
                force_status = "active"                   # just became publish-ready (price and/or title fixed since last sync)
            else:
                force_status = None                       # preserve existing Shopify status

            if existing:
                product_id, variant_id, inv_item_id = existing
                current_tags = shopify.get_product_tags(product_id)
                shopify.update_product(product_id, to_shopify_product(
                    p, is_new=False, variant_id=variant_id,
                    prev_bookscan_tags=prev_bookscan_tags.get(isbn, []),
                    current_shopify_tags=current_tags,
                    force_status=force_status,
                ))
                new_bookscan_tags[isbn] = p["tags"]
                updated += 1
                log.info(f"Updated  [{isbn}] {p['title']}")
                if isbn not in prev_fields and force_status == "active":
                    diff = "Back on the website — all details refreshed from Bookscan"
                else:
                    diff = _format_diff(prev_fields.get(isbn, {}), _field_snapshot(p))
                log.info(f"DETAIL_U [{isbn}] {diff}")
                updated_list.append([isbn, p["title"], diff])
                # Update inventory separately on existing products
                try:
                    shopify.set_inventory(inv_item_id, location_id, p["stock"])
                except Exception as inv_e:
                    log.warning(f"  Inventory update non-fatal: {inv_e}")
            else:
                image, img_source = resolve_image(isbn)
                log.info(f"  Image   [{isbn}] {img_source or 'not found'}")
                shopify.create_product(to_shopify_product(p, image=image, is_new=True, force_status=force_status))
                new_bookscan_tags[isbn] = p["tags"]
                created += 1
                log.info(f"Created  [{isbn}] {p['title']}")
                detail = _format_created_detail(p)
                log.info(f"DETAIL_C [{isbn}] {detail}")
                created_list.append([isbn, p["title"], detail])

            # Data quality warnings (+ a big price change), remembered until fixed
            issues = book_issues(p, prev_fields.get(isbn))
            if issues:
                log.info(f"WARN     [{isbn}] {p['title']} ||| {' | '.join(issues)}")
                warnings += 1
                warning_list.append([isbn, p["title"], " | ".join(issues)])
            record_issues(open_issues, isbn, p["title"], issues, today)

            # Record hash and field snapshot so next run can detect changes and diff them
            new_hashes[isbn] = product_hash(p)
            new_fields[isbn] = _field_snapshot(p)

        except Exception as e:
            log.error(f"Error    [{isbn}] {p['title']} — {e}")
            errors += 1
            error_list.append([isbn, p["title"], str(e)])

    # Persist state
    save_state(build_state(new_hashes, new_fields, new_bookscan_tags, hide_paused, open_issues))

    log.info("=" * 60)
    log.info(f"Sync complete — Created: {created}  Updated: {updated}  Hidden: {len(hidden_list)}  Warnings: {warnings}  Errors: {errors}")
    if not ONCE:
        log.info(f"Next run in {SYNC_INTERVAL_HOURS} hours")
    log.info("=" * 60)

    kind = run_kind()
    if kind in RECORDED_KINDS:
        write_summary(
            "ok", kind,
            created=created, updated=updated, errors=errors, warnings=warnings,
            hidden=len(hidden_list),
            created_items=created_list, updated_items=updated_list,
            warning_items=warning_list, error_items=error_list,
            open_issues=len(open_issues), open_issue_items=open_issue_items(open_issues),
        )

    # One pop-up per finished run. Louisa uses it as her sign the sync is working,
    # so it always says "successful", with anything to look at added after.
    _notify(*success_toast(created, updated, len(hidden_list), warnings, errors, hide_paused))


# ─────────────────────────────────────────────────────────────────────────────
# ENTRY POINT
# ─────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    if ONCE:
        run_sync()
    else:
        log.info("BMBooks Bookscan -> Shopify sync service starting")
        log.info(f"Store:    {SHOPIFY_STORE_URL}")
        log.info(f"Interval: every {SYNC_INTERVAL_HOURS} hours")

        # Run immediately on startup, then every 2 hours
        run_sync()
        schedule.every(SYNC_INTERVAL_HOURS).hours.do(run_sync)

        while True:
            schedule.run_pending()
            time.sleep(60)
