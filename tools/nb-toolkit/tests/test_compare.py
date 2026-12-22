"""Offline regression cases for the proposed upstream comparison logic."""
import unittest

from netbird_compare import difference, matches


class CompareTests(unittest.TestCase):
    def test_dns_order(self):
        for field in ("distribution_groups", "records"):
            values = ["a", "b"] if field == "distribution_groups" else [{"ttl": 60}, {"ttl": 120}]
            with self.subTest(field=field):
                self.assertTrue(matches(values, values[::-1], field))
                self.assertFalse(matches(values, values[:1], field))

    def test_changed_address(self):
        desired = [{"name": "network", "resources": [{"name": "app", "address": "192.0.2.2"}]}]
        live = [{"name": "network", "resources": [{"name": "app", "address": "192.0.2.3"}]}]
        patch, labels = difference("netbird_networks", desired, live)
        self.assertEqual(patch, desired)
        self.assertEqual(labels, ["update network (resources)"])

    def test_non_strict(self):
        self.assertEqual(difference("netbird_groups", [], [{"name": "other"}]), ([], []))

    def test_port_types(self):
        self.assertTrue(matches(["443"], [443], "ports"))
        self.assertFalse(matches(["443"], [80], "ports"))
