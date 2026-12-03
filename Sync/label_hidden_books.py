"""
One-off: label (and optionally hide) books from a reviewed list.

Adds the same tags the sync now puts on books it hides (bookkeeper-hidden,
hidden-<reason>, hidden-<YYYY-MM>), so Shopify can filter "Hidden by
BookKeeper" and a later tidy-up can tell these apart from $0 books or Drafts
Louisa set by hand.

Two uses:
  1. Hide + label a reviewed list of live books (e.g. the 67 the sync never tracked):
       python label_hidden_books.py --csv list.csv --hide            (dry run)
       python label_hidden_books.py --csv list.csv --hide --apply
     Active copies get the tags, then are set to Draft. Never deletes.
  2. Back-label books already hidden (e.g. the 4 Dec backlog):
       python label_hidden_books.py --csv list.csv --require-col "Shopify status (28 Nov)" --require-value active --apply
     Only Draft copies are labelled; anything Active now (it came back) is skipped.

Only ISBNs in the CSV are touched. Writes label_hidden_<timestamp>.csv with each
product ID and what was done, so any change can be undone by hand.
Needs SHOPIFY_ACCESS_TOKEN in the environment.
"""

import argparse
import csv
import json
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bookscan_sync as bs  # noqa: E402

LOOKUP_BATCH = 40   # SKUs per search query
WRITE_BATCH  = 20   # products per mutation request (aliases)


def read_list(path, isbn_col, reason_col, require_col=None, require_value=None):
    """Return {isbn: reason} from the reviewed CSV (Excel-friendly encodings)."""
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        return {}
    def col(name_or_prefix):
        for c in rows[0]:
            if c == name_or_prefix or c.startswith(name_or_prefix):
                return c
        raise SystemExit(f"Column not found: {name_or_prefix!r} (have {list(rows[0])})")
    ic, rc = col(isbn_col), col(reason_col)
    qc = col(require_col) if require_col else None
    out = {}
    for r in rows:
        if qc and r[qc].strip().lower() != require_value.lower():
            continue
        isbn = r[ic].strip()
        if isbn:
            out[isbn] = r[rc].strip()
    return out


def lookup(shopify, isbns):
    """{isbn: [(product_id, status_lower, title, tags)]} for the given SKUs, batched."""
    query = """
    query find($q: String!) {
      productVariants(first: 250, query: $q) {
        nodes { sku product { id status title tags } }
      }
    }
    """
    found = {}
    isbns = list(isbns)
    for i in range(0, len(isbns), LOOKUP_BATCH):
        chunk = isbns[i:i + LOOKUP_BATCH]
        q = " OR ".join(f'sku:"{s}"' for s in chunk)
        res = shopify._graphql(query, {"q": q})
        for n in res.get("data", {}).get("productVariants", {}).get("nodes", []):
            sku = (n.get("sku") or "").strip()
            if sku not in chunk:
                continue
            p = n["product"]
            pid = int(p["id"].rsplit("/", 1)[-1])
            entry = (pid, p["status"].lower(), p.get("title") or "", p.get("tags") or [])
            if entry not in found.setdefault(sku, []):
                found[sku].append(entry)
        print(f"  looked up {min(i + LOOKUP_BATCH, len(isbns))}/{len(isbns)}", flush=True)
    return found


def plan(wanted, found, hide, month):
    """Pure: decide what to do per product. Returns a list of action dicts."""
    when = datetime.strptime(month, "%Y-%m") if month else None
    actions = []
    for isbn, reason in wanted.items():
        matches = found.get(isbn, [])
        if not matches:
            actions.append({"isbn": isbn, "product_id": "", "title": "", "reason": reason,
                            "action": "not in Shopify", "tags": []})
            continue
        for pid, status, title, current in matches:
            tags = bs.hide_tags(reason, when)
            missing = [t for t in tags if t not in current]
            if status == "active":
                action = "hide + label" if hide else "skip: live now"
            elif status == "draft":
                action = "label" if missing else "already labelled"
            else:
                action = f"skip: {status}"
            actions.append({"isbn": isbn, "product_id": pid, "title": title, "reason": reason,
                            "action": action, "tags": missing if action != "hide + label" else tags})
    return actions


def apply(shopify, actions):
    """Run the label / hide actions in batches of aliased mutations. Returns error count."""
    todo = [a for a in actions if a["action"] in ("hide + label", "label")]
    errors = 0
    for i in range(0, len(todo), WRITE_BATCH):
        chunk = todo[i:i + WRITE_BATCH]
        parts = []
        for k, a in enumerate(chunk):
            gid = json.dumps(f"gid://shopify/Product/{a['product_id']}")
            parts.append(f"t{k}: tagsAdd(id: {gid}, tags: {json.dumps(a['tags'])}) {{ userErrors {{ message }} }}")
            if a["action"] == "hide + label":
                parts.append(f"s{k}: productUpdate(input: {{id: {gid}, status: DRAFT}}) {{ userErrors {{ message }} }}")
        res = shopify._graphql("mutation {\n" + "\n".join(parts) + "\n}")
        data = res.get("data", {}) or {}
        for k, a in enumerate(chunk):
            errs = (data.get(f"t{k}") or {}).get("userErrors", []) + (data.get(f"s{k}") or {}).get("userErrors", [])
            if errs:
                a["action"] += " — FAILED: " + "; ".join(e["message"] for e in errs)
                errors += 1
            else:
                a["action"] += " — done"
        print(f"  applied {min(i + WRITE_BATCH, len(todo))}/{len(todo)}", flush=True)
    return errors


def write_report(actions, path):
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["ISBN", "Shopify product ID", "Title", "Reason", "Action", "Tags added"])
        for a in actions:
            w.writerow([a["isbn"], a["product_id"], a["title"], a["reason"], a["action"], " ".join(a["tags"])])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--csv", required=True)
    ap.add_argument("--isbn-col", default="ISBN")
    ap.add_argument("--reason-col", default="Why")
    ap.add_argument("--require-col")
    ap.add_argument("--require-value")
    ap.add_argument("--hide", action="store_true", help="also set Active copies to Draft")
    ap.add_argument("--month", help="month for the hidden-YYYY-MM tag (default: this month)")
    ap.add_argument("--apply", action="store_true", help="make the changes (default: dry run)")
    args = ap.parse_args(argv)

    if not bs.SHOPIFY_ACCESS_TOKEN:
        raise SystemExit("SHOPIFY_ACCESS_TOKEN is not set")
    wanted = read_list(args.csv, args.isbn_col, args.reason_col, args.require_col, args.require_value)
    print(f"{len(wanted)} ISBNs in the list")
    shopify = bs.ShopifyAPI(bs.SHOPIFY_STORE_URL, bs.SHOPIFY_ACCESS_TOKEN)
    actions = plan(wanted, lookup(shopify, wanted), args.hide, args.month)

    counts = {}
    for a in actions:
        counts[a["action"]] = counts.get(a["action"], 0) + 1
    for k, v in sorted(counts.items()):
        print(f"  {v:5}  {k}")

    errors = 0
    if args.apply:
        errors = apply(shopify, actions)
    else:
        print("Dry run: nothing changed. Add --apply to make these changes.")
    report = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          f"label_hidden_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv")
    write_report(actions, report)
    print(f"Report: {report}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
