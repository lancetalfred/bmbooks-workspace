---
sidebar_position: 5
---

# Troubleshooting

Quick fixes for the most common problems. Start at the top — most issues are resolved in the first two sections.

---

## A book isn't showing up on the website

Work through these in order:

**1. Does it have a title and a price in Bookscan?**
Books without a title are not sent to the website at all. Books with a $0 price are held in Draft (hidden from customers). Once the title and price are filled in, the next hourly sync will make it active automatically.

**2. Is it on the web list in Bookscan?**
The book must be on the web list, with a for-web status and a for-web department, for it to sync.

**3. Has the sync run recently?**
If the book was just added, wait for the next sync (up to 1 hour). If it still isn't there after that, contact Lance.

**4. Does it have a valid barcode?**
A book with a blank or invalid barcode (ISBN) will be skipped.

---

## A book is showing the wrong price or stock

The sync runs every hour. If you just changed a price or stock count in Bookscan, wait up to 1 hour for it to appear on the website. If it's still wrong after that, check the value in Bookscan — the website always mirrors exactly what's in Bookscan.

---

## The sync stopped running

Signs something might be wrong:
- Stock levels on the website haven't changed after in-store sales
- A book added to Bookscan yesterday still isn't on the website
- The BookKeeper window shows a red dot

Contact Lance.

---

## DBF schema validation failed

If a sync fails with a message like:

```
RuntimeError: DBF schema validation failed — halting before any Shopify changes:
  • SCHEMA CHANGE in MASTER.DBF: missing fields ['SELL_PRICE']
```

This means Franz Technologies released a BookScan update that renamed or removed a field the sync depends on. The sync has stopped deliberately to prevent corrupt data reaching Shopify. Contact Lance — the script needs updating before it can run again.

---

## Shopify authentication error (401 Unauthorized)

The Shopify access token is missing or expired. This is a technical fix — contact Lance.

---

## The sync is running but nothing seems to update

This is usually normal. The sync only processes products that have changed since the last run (delta sync). If nothing changed in Bookscan, nothing gets sent to Shopify — which is correct behaviour.

If you think it has stopped, contact Lance.

---

## Something doesn't look right and I'm not sure what

Contact Lance. He can run a safe check (a "dry run") that reads all the Bookscan data without touching Shopify — it should find about 40,000 products.
