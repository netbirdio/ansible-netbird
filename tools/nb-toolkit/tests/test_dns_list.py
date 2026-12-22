"""Group-level DNS distribution with synthetic peers and records."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import unittest
from unittest.mock import patch

from netbird_cli import arguments
from netbird_dns import display
import netbird_auth as auth
from netbird_snapshot import collect


class Listing(unittest.TestCase):
    def listing(self, *options):
        data = dict(
            groups=[dict(id="a", name="Readers"), dict(id="b", name="Authors")],
            peers=[dict(name="reader", groups=["a"]), dict(name="author", groups=[dict(id="b")]),
                   dict(name="excluded", groups=["c", "blocked"])],
            dns_settings=dict(disabled_management_groups=["blocked"]),
            dns_zones=[
                dict(domain="example.test", distribution_groups=["a", "b", "c", "empty"],
                     records=[dict(name="www"), dict(name="WWW.example.test."),
                              dict(name="@"), dict(name="disabled", enabled=False)]),
                dict(domain="other.test", distribution_groups=["a"], records=[dict(name="app")]),
                dict(domain="off.test", enabled=False, distribution_groups=["a"], records=[dict(name="@")])])
        with redirect_stdout(io.StringIO()) as out:
            display(arguments(["dns", "--list", "--distribution", *options]), lambda: dict(data=data, complete=True, errors=[]))
        return out.getvalue()

    def test_sorted_unique(self):
        self.assertEqual(self.listing(), """[Authors]
  example.test
  www.example.test
[Readers]
  app.other.test
  example.test
  www.example.test
""")

    def test_filters(self):
        self.assertEqual(self.listing("--group", "readers", "WWW"), "[Readers]\n  www.example.test\n")
        self.assertEqual(json.loads(self.listing("--json", "--peer", "author"))["groups"],
                         {"Authors": ["example.test", "www.example.test"]})
        self.assertEqual(self.listing("--group", "empty"), "")

    def test_list_requests(self):
        class Response(io.BytesIO):
            status = 200
            headers = {}

        paths = []

        def get(request, timeout):
            path = request.full_url.split("/api/")[1]
            paths.append(path)
            return Response(b"{}" if path == "dns/settings" else b"[]")

        with patch.object(auth, "current", auth.Credentials("https://example.test", "test")), \
                patch("netbird_snapshot.build_opener") as client:
            client.return_value.open.side_effect = get
            self.assertTrue(collect("dns-list")["complete"])
            self.assertEqual(paths, ["groups", "peers", "dns/settings", "dns/zones"])
            paths.clear()
            self.assertTrue(collect("dns-access")["complete"])
            self.assertEqual(paths, ["groups", "policies", "networks", "peers", "dns/zones"])


class AccessListing(unittest.TestCase):
    def setUp(self):
        self.rule = dict(enabled=True, action="accept", protocol="tcp", ports=["443"],
                         name="Web", sources=[{"id": "a"}], destinations=["sites"])
        self.policy = dict(enabled=True, name="Browse", rules=[self.rule])
        self.zone = dict(domain="example.test", distribution_groups=["a", "b"], records=[
            dict(name="app", type="A", content="192.0.2.1"),
            dict(name="private", type="A", content="192.0.2.2"),
            dict(name="alias", type="CNAME", content="APP.example.test."),
            dict(name="off", type="A", content="192.0.2.1", enabled=False)])
        self.network = dict(name="Office", routers_details=[dict(enabled=True)], resources_details=[
            dict(name="Site", id="host", address="192.0.2.1/32", enabled=True, groups=["sites"]),
            dict(name="Range", address="192.0.2.0/24", enabled=True, groups=["ops"])])
        self.data = dict(
            groups=[dict(id="a", name="Readers"), dict(id="b", name="Admins")],
            peers=[dict(name="client", groups=["a", {"id": "b"}]), dict(name="reader-only", groups=["a"])],
            dns_zones=[self.zone], networks=[self.network], policies=[
                self.policy,
                dict(name="Maintenance", enabled=True, rules=[
                    dict(self.rule, name="All", sources=["b"], destinations=["ops"], protocol="all", ports=[])])])

    def listing(self, *options):
        with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
            display(arguments(["dns", "--list", *options]), lambda: dict(data=self.data, complete=True, errors=[]))
        self.warnings = err.getvalue()
        return out.getvalue()

    def test_same_distribution_different_grants(self):
        self.assertEqual(self.listing(), """[Admins]
  alias.example.test
  app.example.test
  private.example.test
[Readers]
  alias.example.test
  app.example.test
""")
        self.assertNotIn("private.example.test", self.listing("--group", "readers", "--access"))
        self.assertIn("tcp 443  Browse/Web  <- Readers  via host Office/Site", self.listing("--access"))
        self.zone["distribution_groups"] = []
        self.assertIn("[Readers]", self.listing())
        self.assertEqual(self.listing("--distribution"), "")

    def test_peer_union_and_sources(self):
        report = json.loads(self.listing("--peer", "client", "--access", "--json"))
        self.assertEqual(len(report["groups"]["client"]), 3)
        self.assertEqual({g["source"] for g in report["access"]["client"]["app.example.test"]},
                         {"Admins", "Readers"})
        self.assertNotIn("private.example.test", self.listing("--peer", "reader-only"))
        with self.assertRaises(ValueError):
            self.listing("--peer", "absent")

    def test_disabled_rules_resources_and_routers(self):
        for obj, key, value in [(self.rule, "enabled", False), (self.rule, "action", "drop"),
                                (self.policy, "enabled", False), (self.zone, "enabled", False),
                                (self.network["resources_details"][0], "enabled", False)]:
            with patch.dict(obj, {key: value}):
                self.assertEqual(self.listing("--group", "Readers"), "")
        self.network["routers_details"][0]["enabled"] = False
        self.assertEqual(self.listing(), "")
        self.assertIn("no enabled router", self.warnings)

    def test_direct_resource_and_domain(self):
        self.rule.update(destinations=[], destinationResource=dict(id="host"), ports=[],
                         port_ranges=[dict(start=8000, end=8010)])
        self.assertIn("8000-8010", self.listing("--access"))
        self.network["resources_details"][0].update(type="domain", address="other.test")
        self.assertEqual(self.listing("--group", "Readers"), "[Readers]\n  other.test\n")

    def test_reverse_peer_and_ipv6(self):
        self.data["peers"].append(dict(name="server", ipv6="2001:db8::1", groups=["sites"]))
        self.zone["records"] = [dict(name="v6", type="AAAA", content="2001:db8::1")]
        self.rule.update(sources=["sites"], destinations=["a"])
        self.assertEqual(self.listing(), "")
        self.rule["bidirectional"] = True
        self.assertIn("v6.example.test", self.listing("--peer", "reader-only"))

    def test_unresolved_and_shared_address(self):
        self.zone["records"].extend([dict(name="loop", type="CNAME", content="loop.example.test"),
                                     dict(name="same", type="A", content="192.0.2.1")])
        result = json.loads(self.listing("--json"))
        self.assertIn("loop.example.test", result["unresolved"])
        self.assertEqual(result["shared_addresses"], [["app.example.test", "same.example.test"]])
        self.listing()
        self.assertIn("Shared IP", self.warnings)

    def test_partial(self):
        del self.data["policies"]
        with self.assertRaises(SystemExit) as error:
            self.listing("--json")
        self.assertEqual(error.exception.code, 2)
