---
sidebar_position: 1
---

# What syncs to the website

A quick reference for what BookKeeper does and doesn't send to Shopify.

---

## What appears on the website

A product is synced if it meets **all four** of these conditions in Bookscan:

1. It is on the web list (WEBLIST) and not marked inactive there
2. Its status code is not a not-for-web code (`STATUS_EXCLUDE` in `bookscan_sync.py`, 19 codes following Bookscan's own NOWEB flag)
3. Its department is not a non-web department (`DEPARTMENT_EXCLUDE`)
4. It has a title

Not-for-web status codes: OP Out of Print · RP Reprinting · RUC Reprint Under Consideration · OSI Out of Stock Indefinitely · NOR No Rights in NZ · PBA Publication Abandoned · ASC Awaiting Supplier Confirm · NLA No Longer Available · PBD Publication Delayed · PDR Publisher Cannot Be Found · ORD Order Direct · NLD No Longer Distributed NZ · PUA Publication Cancelled · CHP Check Price Each Time · OLD Old Edition · INT Internet Only Purchase · NOT No Listing Found · WFC Waiting for Confirmation · AD Not To Web.

Non-web departments: AAA, FRE, GFS (Gifts – non web), SPE, XXX, MAG, AUD, CDS, EXP, FUN, KIT, MON, POS, STK, YOG, and blank.

---

## When a product is visible vs hidden

| Condition | Status on website |
|---|---|
| Passes all four checks, price > $0 | **Active**: visible to customers |
| Passes all four checks, price = $0 | **Draft**: hidden until a price is added |
| Stock = 0 | Stays **Active**, shown as available to order |
| Was synced before, now fails a check (not-for-web status or department, off the web list, no title, or deleted from Bookscan) | Set to **Draft** at the next hourly sync. Never deleted. BookKeeper lists it under **Hidden** with the reason. |
| Comes back (passes all four checks again) after the sync hid it | Treated like a new book: **Active** if priced, **Draft** if $0 |
| Set to Draft by hand in Shopify | Stays Draft. The sync doesn't change the status of existing books, apart from the two rules above. |

Once a hidden product gets its missing information (price) or comes back onto the web list in Bookscan, the next hourly sync makes it visible. No action needed in Shopify.

### Safety limit

If more than 50 books drop out in one run (`MAX_AUTO_HIDE`), none are hidden. BookKeeper shows "Hiding paused" and the list is written to `hide_preview.csv` next to the script. This guards against a damaged or half-copied Bookscan file hiding live books. After checking the list, run once with `python bookscan_sync.py --once --hide-backlog`. `--dry-run` writes the same list without changing anything.

---

## What fields sync

Every time a product is created or updated, BookKeeper sends:

| Website field | Where it comes from in Bookscan |
|---|---|
| Title | MASTER.DBF → TITLE |
| Author | MASTER.DBF → AUTHOR |
| Publisher | PUBLISHER.DBF → PUBLISHER |
| Price | MASTER.DBF → SELL_PRICE |
| Stock count | MASTER.DBF → ONHAND |
| Format (Paperback, Hardback, etc.) | MASTER.DBF → BINDING |
| Description / blurb | PUBLISHER.DBF → BLURB |
| Categories / genre tags | WEBMAINCAT + WEBSUBCAT |
| Cover image | Image folder on shop machine (best available resolution) |

---

## What doesn't sync

- Customer orders — these must be entered manually in Bookscan (see Louisa's Guide for the process)
- Shopify-specific content (banners, promotional text, collection images) — managed directly in Shopify
- Manually curated collections (Staff Picks, NZ Authors) — managed directly in Shopify

---

## How often

Every hour, automatically. Only products that have changed since the last run are processed (delta sync). A full sync of all products (about 40,000) only happens if forced manually.
