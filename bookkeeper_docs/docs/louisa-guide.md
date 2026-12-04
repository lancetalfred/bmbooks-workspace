---
sidebar_position: 2
---

# Louisa's Guide

Everything you need to know about how BookKeeper works and what — if anything — you need to do.

---

## The short version

BookKeeper runs quietly in the background on the shop computer. Every hour it reads the Bookscan database and updates the Shopify website automatically. You don't need to do anything for it to work.

---

## What it does for you

| What changes in Bookscan | What happens on the website |
|---|---|
| You add a new book with a title and a price | It appears on the website within 1 hour, set to **Active** |
| A book sells in-store | The stock count on the website updates within 1 hour |
| You change a price | The new price shows on the website within 1 hour |
| You change a book's status to a not-for-web code, such as **OP** (Out of Print) or **AD** (Not To Web) | It disappears from the website within 1 hour. BookKeeper lists it under **Hidden** with the reason |
| You take a book off the web list, or move it to a non-web department such as **GFS** (Gifts – non web) | It disappears from the website within 1 hour, listed the same way |
| You change a book back to **ACT** (active) or put it back on the web list | It reappears on the website within 1 hour (if it has a price) |

---

## When a new book appears on the website

A new book will appear on the website as **Active** (visible to customers) automatically — but only once it has **both** a title and a price greater than $0.

If a book is missing its title, or the price hasn't been entered yet, it will stay in **Draft** (hidden from customers) until both are filled in. Once you add the missing information in Bookscan, the next hourly sync will automatically make it active.

You don't need to do anything in Shopify — it happens on its own.

---

## Hiding a book from the website

- **For good, or for a while:** change it in Bookscan (status, web list or department). Bookscan stays the master record, and the book comes back on its own when you change it back.
- **Straight away:** set it to **Draft** in Shopify. It stays hidden until you set it back to **Active** in Shopify. Changes in Bookscan won't switch it back on.
- Books are never deleted from the website, only hidden.

If lots of books drop off the website list at once (more than 50), BookKeeper turns orange and shows **Hiding paused** instead of hiding them. Let Lance know, so he can check nothing has gone wrong in Bookscan first.

---

## What customers see for out-of-stock books

If a book has no copies on the shelf, it doesn't disappear from the website. Instead, it shows as **"Available to order"** — customers can still buy it, and you'll order it in when the order comes through.

---

## Seeing which books BookKeeper has hidden

Every book BookKeeper hides is labelled with tags in Shopify, so you can see them all in one list. Customers don't see these tags.

1. In Shopify admin, go to **Products**
2. In the search box, type `tag:bookkeeper-hidden` (or use **Filter → Tagged with** and enter `bookkeeper-hidden`)
3. Save it as a view called **Hidden by BookKeeper**, so it's one click next time

To narrow the list, search for a reason tag instead:

| Tag | Why it was hidden |
|---|---|
| `hidden-op` | Out of print |
| `hidden-ad` | Not to web |
| `hidden-off-weblist` | Taken off the web list |
| `hidden-not-in-bookscan` | No longer in Bookscan |
| `hidden-dept-gfs` | In the GFS (Gifts – non web) department |
| `hidden-no-title` | No title in Bookscan |

Other not-for-web status codes and departments follow the same pattern, for example `hidden-dept-` plus the department code.

Each book also has a tag for the month it was hidden, for example `hidden-2026-12`.

- Books you hid yourself in Shopify, and $0 books, aren't in this list
- When a book comes back onto the website, its tags are removed automatically
- The same search works in the Shopify app on your phone

---

## The 1-hour window

The website updates every hour, not in real time. There's a short window where, for example, a book sold in-store might still show as "in stock" online. In practice this is rarely a problem, but it's worth knowing.

If you need to update the website straight away, click **Sync Now** in the BookKeeper window, or right-click the dot next to the clock and choose **Sync Now**.

---

## The BookKeeper window

BookKeeper shows a coloured dot next to the clock. Click it, or the BookKeeper shortcut on the desktop, to open the window.

| Colour | Headline | What to do |
|---|---|---|
| 🟢 Green | **All good** | Nothing |
| 🔵 Blue | **Syncing…** | Nothing. Leave it to finish |
| 🟠 Orange | **Needs attention** | Fix the books listed in Bookscan |
| 🔴 Red | **Not working** | Contact Lance |

Click **Created**, **Updated**, **Hidden**, **Warnings** or **Errors** to see which books were affected.

Closing the window doesn't stop BookKeeper. It keeps going next to the clock.

See [Using the BookKeeper window](./bookkeeper-window.md) for what each colour and count means, and the pop-ups you'll see.

---|---|
| 🟢 **Running** | A sync is in progress — leave it to finish |
| ⚫ **Idle** | No sync running — everything is up to date |
| 🟡 **Warning** | Sync ran but skipped some books — contact Lance if this persists |
| 🔴 **Idle** (red dot) | Last sync failed — contact Lance |
| **Last sync:** date/time | When the most recent sync ran |
| **Mode: Delta sync** | Only changed products were processed (normal) |
| **Created: 9** | New books added to the website this sync |
| **Updated: 28** | Existing books updated (price, stock, etc.) |
| **Errors: 0** | Problems during sync — click to see which books |

You can click **Created**, **Updated**, or **Errors** to see a list of exactly which books were affected.

Close the window when you're done — BookKeeper continues running in the background automatically.

---

## What you don't need to do

- ❌ You don't need to log into Shopify to update stock
- ❌ You don't need to add products to Shopify manually
- ❌ You don't need to update prices in two places
- ❌ You don't need to restart anything or press any buttons

Bookscan remains your one source of truth. Whatever is in Bookscan is what appears on the website.

---

## What you do still need to do in Shopify

A small number of things still need to be managed directly in Shopify:

| Task | Where in Shopify | How often |
|---|---|---|
| Process online orders | Orders | Daily |
| Mark orders as fulfilled / shipped | Orders | As needed |
| Update opening hours or store info | Online Store → Pages | When hours change |
| Run promotions or discount codes | Discounts | As needed |
| Review abandoned checkouts | Marketing → Automations | Weekly |

---

## Online orders and stock

When a customer buys online, Shopify records the order. At the moment, you'll need to manually enter the order as a **web sale** in Bookscan — customer name, delivery address, and each line item. This is the same process you use today with WooCommerce orders.

**When you get an online order:**
1. Open the order in Shopify Admin (Orders)
2. Enter it as a web sale in Bookscan — customer details, delivery address, and each line item (ISBN, title, quantity, price)
3. Bookscan will deduct the stock and record the sale correctly
4. Back in Shopify, mark the order as **Fulfilled** — and add a tracking number if you're posting it

---

## If something looks wrong on the website

If a book is showing the wrong price, wrong stock, or isn't appearing at all:

1. Check it looks correct in Bookscan first. The website always matches Bookscan
2. If the book has gone from the website, click **Hidden** in BookKeeper to see why
3. If Bookscan looks right, wait for the next sync (up to 1 hour)
4. If it still looks wrong after that, contact Lance

---

## If the sync stops working

Signs that something might be wrong:
- The dot next to the clock is red (**Not working**)
- A pop-up says **Sync failed** and gives a reason
- You haven't seen a sync pop-up for a couple of hours
- Stock levels on the website haven't changed after in-store sales
- A book you added to Bookscan yesterday still isn't on the website

If the reason is **Bookscan files changed**, a Bookscan update changed something the sync relies on. The sync stops on purpose so wrong details don't reach the website.

**What to do:** Contact Lance. You don't need to do anything technical yourself.

---

## Questions?

Contact Lance.
