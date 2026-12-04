---
sidebar_position: 0
title: How the sync works
---

# How the sync works

Bookscan is the master record. Every hour, BookKeeper reads it and brings the website into line. Nothing flows the other way automatically: online orders are entered into Bookscan by hand.

## The big picture

```mermaid
flowchart LR
    BS[("Bookscan<br/>shop server")]
    BK["BookKeeper<br/>shop computer, every hour"]
    SH["Shopify<br/>the website"]
    L(["Louisa"])

    BS -- "books, prices, stock,<br/>descriptions, categories" --> BK
    BK -- "adds, updates<br/>or hides books" --> SH
    SH -- "online order" --> L
    L -- "enters the web sale" --> BS
```

When an online order is entered as a web sale in Bookscan, the stock goes down there, and the next hourly sync updates the website.

## What happens to each book, every hour

```mermaid
flowchart TD
    A["Every hour: read Bookscan"] --> B{"Bookscan files<br/>look right?"}
    B -- No --> STOP["Stop. Nothing on the<br/>website is changed"]
    B -- Yes --> C{"On the web list,<br/>for-web status and department,<br/>and has a title?"}

    C -- "No, but it was<br/>on the website" --> H["Hidden from the website<br/>(set to Draft, never deleted)"]
    C -- "No, never was" --> SKIP["Left out"]
    C -- Yes --> D{"Changed since<br/>last hour?"}

    D -- No --> SAME["Nothing to do"]
    D -- Yes --> E{"Already on<br/>the website?"}

    E -- "No, it's new" --> F{"Price above $0?"}
    F -- Yes --> LIVE["Added and live<br/>(Active)"]
    F -- No --> WAIT["Added but hidden<br/>(Draft) until priced"]

    E -- Yes --> U["Price, stock and details<br/>updated"]
```

A few rules sit on top of this:

- **Out of stock stays on sale.** A book with no stock stays live as "Available to order".
- **A price of $0 hides a book**, and it goes live again once it has a price.
- **A book that comes back** (put back on the web list, or its status changed back) is treated like a new book.
- **A book hidden by hand in Shopify** (set to Draft) stays hidden. The sync doesn't switch it back on.
- **Hidden books are labelled in Shopify** with a `bookkeeper-hidden` tag and a reason tag, so they can all be found in one list. See [Seeing which books BookKeeper has hidden](../louisa-guide.md#seeing-which-books-bookkeeper-has-hidden).
- **Safety limit:** if more than 50 books would be hidden at once, BookKeeper hides none of them and shows "Hiding paused" instead. That usually means something went wrong reading Bookscan, so Lance checks it first.

Every book that's hidden is listed in BookKeeper with the reason, for example "Bookscan status OP is not for the web".

For the full list of codes and the fields that are sent, see [What syncs to the website](./outbound).

For what the BookKeeper window shows and what to do about it, see [Using the BookKeeper window](../bookkeeper-window.md).
