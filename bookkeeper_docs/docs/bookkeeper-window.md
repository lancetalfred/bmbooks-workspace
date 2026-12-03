---
title: Using the BookKeeper window
---

# Using the BookKeeper window

## Where to find it

- **The dot next to the clock** (bottom right of the screen). Its colour matches the window. Hover over it to see the status and the time of the last sync. Click it to open the window. Right-click for **Open BookKeeper**, **Sync Now** and **Quit**.
- **The BookKeeper shortcut** on the desktop. If BookKeeper is already open, this brings up the same window.

Closing the window doesn't stop BookKeeper. It keeps going next to the clock.

## What the colours mean

| Colour | Headline | What it means | What to do |
|---|---|---|---|
| 🟢 Green | **All good** | The last sync worked and there's nothing to fix. | Nothing. |
| 🔵 Blue | **Syncing…** | A sync is running now. | Nothing. Leave it to finish. |
| 🟠 Orange | **Needs attention** | Some books need fixing, for example no price or no author. The line below says how many. If it says **Hiding paused**, lots of books dropped off the web list at once, so none were hidden. | Fix the books in Bookscan. They clear at the next sync. For **Hiding paused**, check Bookscan, then contact Lance. |
| 🔴 Red | **Not working** | Something stopped the sync. The line below gives the reason. | Contact Lance. |

The reason under a red **Not working** is one of these:

- **Sync stopped partway**
- **No sync recorded yet**
- **No sync since** *time*: no sync has finished for over 2 hours
- ***N* books failed to sync**
- Why the last sync failed, for example **No internet, or Shopify unreachable** or **Bookscan files changed**

Next to the headline, **Last sync** shows the time of the last finished sync, with the date if it wasn't today.

## How BookKeeper picks the colour

BookKeeper asks these questions in order and stops at the first **Yes**.

```mermaid
flowchart TD
    A{"Is a sync running now?"} -->|Yes| B(["🔵 Syncing…"])
    A -->|"It stopped partway"| R1(["🔴 Not working:<br/>Sync stopped partway"])
    A -->|No| C{"Did the last sync fail?"}
    C -->|Yes| R2(["🔴 Not working:<br/>the reason it failed"])
    C -->|No| D{"No finished sync<br/>in the last 2 hours?"}
    D -->|Yes| R3(["🔴 Not working:<br/>No sync since…"])
    D -->|No| E{"Did any books fail to sync?"}
    E -->|Yes| R4(["🔴 Not working:<br/>N books failed to sync"])
    E -->|No| F{"Books to fix in Bookscan,<br/>or hiding paused?"}
    F -->|Yes| O(["🟠 Needs attention"])
    F -->|No| G(["🟢 All good"])
```

## The counts

These show what happened in the last sync. Click any count to see the list of books.

| Count | What it shows | What to do |
|---|---|---|
| **Created** | New books added to the website. | Nothing. |
| **Updated** | Books whose price, stock or details changed. | Nothing. |
| **Hidden** | Books taken off the website because Bookscan marks them not for the web. Each one shows the reason. They're set to Draft, not deleted. | Nothing. To bring one back, change it in Bookscan. |
| **Warnings** | Books with something missing in Bookscan, for example no price or no author. **Hiding paused** is listed here too. | Fix them in Bookscan. |
| **Errors** | Books that couldn't go through to the website. | Note which books, and contact Lance. |

The **?** button in the window shows a short version of this page.

## Pop-ups

After every sync, one pop-up appears in the corner of the screen.

**When the sync finished**, the pop-up always starts the same way:

> **Bookscan ↔ Shopify sync successful — 2 new, 15 updated**

If there's anything to look at, it's added on the end, for example:

> **Bookscan ↔ Shopify sync successful — 2 new, 15 updated · 4 hidden · 3 books to fix · hiding paused · 2 books failed**

| Added on the end | What to do |
|---|---|
| ***N* hidden** | Nothing, unless a book shouldn't have been hidden. Then change it in Bookscan. |
| ***N* books to fix** | Fix the books under **Warnings** in Bookscan. |
| **hiding paused** | Check Bookscan, then contact Lance. |
| ***N* books failed** | Contact Lance. |

The pop-up title has a ⚠ when there are books to fix, hiding is paused, or books failed.

**When hiding is first paused**, you'll also see a separate pop-up: **Hiding paused: *N* books dropped out at once**. Check Bookscan, then contact Lance.

**When the sync failed**, the pop-up says:

> **Sync failed — *reason*. Contact Lance.**

If no pop-up has appeared for a couple of hours, the dot turns red. Contact Lance.

## Sync Now

To update the website straight away, click **Sync Now** in the window, or right-click the dot next to the clock and choose **Sync Now**. The button is greyed out while a sync is running.
