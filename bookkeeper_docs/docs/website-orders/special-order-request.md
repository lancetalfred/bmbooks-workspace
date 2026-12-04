---
title: A special order request has arrived
sidebar_position: 1
---

# A special order request has arrived

Customers use the **Special Orders** page on the website to ask for books that aren't on the website. Each request arrives as an email to the shop's books@ email.

## What the email looks like

It starts with:

> **Request type: Special order (book not on website)**

Then it lists:

- Book title
- Author
- ISBN (if the customer knows it)
- Copies
- Collect or deliver
- Name, email and phone
- Notes

Nothing has been paid. It's a request, not an order.

## What to do

1. Check suppliers for the book.
2. Email the customer a price and an expected date.
3. When they say yes, order it in Bookscan as usual.
4. When it arrives, let the customer know.
5. They collect it in store, or you deliver it, whichever they chose.

```mermaid
flowchart LR
    A["Request email"] --> B["Check suppliers"]
    B --> C["Email customer:<br/>price and date"]
    C -->|They say yes| D["Order in Bookscan"]
    D --> E["Book arrives:<br/>tell customer"]
    E --> F["Collect or deliver"]
```

:::note To confirm
- Lead times to quote
- When and how the customer pays
:::
