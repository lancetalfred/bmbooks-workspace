# Barcode backfill (issue #59)

One-off job that sets each Shopify variant's **barcode** to the EAN-13 derived from its SKU (the Bookscan ISBN), using the same `to_ean13()` helper as the sync (`Sync/isbn.py`). It's needed because `product_hash()` leaves barcode out on purpose, so the sync only adds barcodes to products it touches for other reasons.

- Valid EAN-13 → used as is. Valid ISBN-10 → converted to 978… ISBN-13.
- SKU that isn't a valid ISBN/EAN → skipped (barcode never blanked).
- Uses two Shopify bulk operations (export, then `productVariantsBulkUpdate` per product), not ~20k separate calls.

**When:** only after the current long sync run finishes and the updated sync (with `Sync/isbn.py`) is deployed to the shop machine.

## Run it (Mac, from the workspace root)

The token comes from `SHOPIFY_ACCESS_TOKEN` in the environment, or the workspace `.env` if not set. It is never printed.

1. Dry run (reads only, writes a plan CSV):

   ```
   python3 -u Tools/barcode_backfill/backfill_barcodes.py
   ```

   Check the counts and open `Tools/barcode_backfill/out/barcode_plan_<timestamp>.csv` to spot-check a few rows.

2. Apply:

   ```
   python3 -u Tools/barcode_backfill/backfill_barcodes.py --apply
   ```

   It re-exports, re-plans, then runs the bulk update and polls every 10 seconds. Per-line results are saved to `out/barcode_result_<timestamp>.jsonl`.

3. Re-run the dry run: "to change" should be 0.

`out/` is gitignored: it holds product data and must not be committed.
