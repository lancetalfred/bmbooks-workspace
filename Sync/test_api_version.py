"""Tests for the pinned Shopify API version and the served-version log line (issue #64).

No network: requests and time.sleep are patched.
Usage (from the workspace root):  python3 Sync/test_api_version.py
"""

import json
import logging
import os
import sys
import unittest
from unittest import mock

os.environ.setdefault("SHOPIFY_ACCESS_TOKEN", "test-unused")   # import needs one; never used here
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bookscan_sync as bs  # noqa: E402


def _response(served_version, body):
    r = mock.Mock()
    r.headers = {"X-Shopify-API-Version": served_version} if served_version else {}
    r.json.return_value = body
    r.raise_for_status.return_value = None
    return r


class ServedVersionTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(bs.time, "sleep")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.api = bs.ShopifyAPI("example.myshopify.com", "dummy")

    def test_base_url_uses_the_pinned_version(self):
        self.assertTrue(self.api.base.endswith(f"/admin/api/{bs.SHOPIFY_API_VERSION}"))

    def test_logs_info_once_when_served_version_matches(self):
        resp = _response(bs.SHOPIFY_API_VERSION, {"locations": [{"id": 1}]})
        with mock.patch.object(bs.requests, "request", return_value=resp), \
             self.assertLogs(bs.log, level="INFO") as logs:
            self.api.get_location_id()
            self.api.get_location_id()
        version_lines = [r for r in logs.records if "Shopify API version" in r.getMessage()]
        self.assertEqual(len(version_lines), 1)
        self.assertEqual(version_lines[0].levelno, logging.INFO)

    def test_warns_when_shopify_serves_another_version(self):
        resp = _response("2026-01", {"data": {}})
        with mock.patch.object(bs.requests, "post", return_value=resp), \
             self.assertLogs(bs.log, level="WARNING") as logs:
            self.api._graphql("{ shop { name } }")
        self.assertIn("served 2026-01", logs.output[0])

    def test_warns_when_header_missing(self):
        resp = _response(None, {"data": {}})
        with mock.patch.object(bs.requests, "post", return_value=resp), \
             self.assertLogs(bs.log, level="WARNING") as logs:
            self.api._graphql("{ shop { name } }")
        self.assertIn("served unknown", logs.output[0])


class InventoryMutationTests(unittest.TestCase):
    """2026-04+ needs @idempotent keys and changeFromQuantity on inventory mutations."""

    def test_set_inventory_sends_idempotency_key_and_change_from_quantity(self):
        api = bs.ShopifyAPI("example.myshopify.com", "dummy")
        ok = {"data": {"inventorySetOnHandQuantities": {"userErrors": []}}}
        with mock.patch.object(api, "_graphql", return_value=ok) as gql:
            api.set_inventory(11, 22, 3)
        query, variables = gql.call_args[0]
        self.assertIn("@idempotent(key: $idempotencyKey)", query)
        self.assertTrue(variables["idempotencyKey"])
        item = variables["input"]["setQuantities"][0]
        self.assertIn("changeFromQuantity", item)
        self.assertIsNone(item["changeFromQuantity"])
        json.dumps(variables)   # serialises as null

    def test_activate_and_retry_use_fresh_keys(self):
        api = bs.ShopifyAPI("example.myshopify.com", "dummy")
        not_stocked = {"data": {"inventorySetOnHandQuantities": {
            "userErrors": [{"field": None, "message": "Item is not stocked at the location"}]}}}
        ok = {"data": {"inventorySetOnHandQuantities": {"userErrors": []}}}
        with mock.patch.object(api, "_graphql", side_effect=[not_stocked, {"data": {}}, ok]) as gql:
            api.set_inventory(11, 22, 3)
        keys = [c[0][1]["idempotencyKey"] for c in gql.call_args_list]
        self.assertIn("inventoryActivate", gql.call_args_list[1][0][0])
        self.assertIn("@idempotent", gql.call_args_list[1][0][0])
        self.assertEqual(len(set(keys)), 3)


if __name__ == "__main__":
    unittest.main()
