"""Regression tests for API, export, dependency and recovery review cases."""
import copy
from io import StringIO
from itertools import product
import os
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import netbird_auth as auth
from netbird_cli import entry, safe_error
from netbird_compare import difference
from netbird_delta import live_children, verify_export
from netbird_deploy import plan
from netbird_live import read_sections, references, router_aliases
from netbird_store import Store

GROUPS = [{"id": "g", "name": "Team"}, {"id": "h", "name": "Other"}]


class References(unittest.TestCase):
    def test_named_dict_is_not_an_id(self):
        names = {"id-a": "Team", "id-b": "id-a"}
        refs = [dict(id="id-b", name="id-a"), dict(name="id-a"), dict(id="id-a"), "id-a"]
        self.assertEqual(references(refs, names), ["id-a", "id-a", "Team", "Team"])
        self.assertEqual(references(refs, names, ["id-a"]), ["id-a", "id-a", "Team", "Team"])

    def test_settings_api_and_export(self):
        values = dict(ipv6_enabled_groups=["Team"], peer_expose_groups=["Other", "g"],
                      extra_network_traffic_logs_groups=["Team"])
        settings = dict(ipv6_enabled_groups=["g"], peer_expose_groups=["g", "h"],
                        extra=dict(network_traffic_logs_groups=["g"]))
        data = dict(groups=GROUPS, accounts=[dict(settings=settings)])
        section = "netbird_settings"
        live = read_sections({section: values}, data.__getitem__)[section]
        with patch("netbird_delta.api_list", side_effect=data.__getitem__):
            exported = verify_export(section, values, {})
        for current in (live, exported):
            self.assertEqual(difference(section, values, current), ({}, []))
            self.assertTrue(difference(section, dict(peer_expose_groups=["g"]), current)[1])

    def test_group_ids_per_rule(self):
        key = "netbird_policies"
        wanted = [dict(name="Office", rules=[dict(name="Allow", sources=["g"], destinations=["Team"])])]
        raw = [dict(name="Office", rules=[dict(name="Allow", sources=[dict(id="g", name="Team")],
                                               destinations=["g"])])]
        data = dict(groups=GROUPS, policies=raw)
        actual = read_sections({key: wanted}, lambda path: copy.deepcopy(data[path]))
        self.assertEqual(actual[key], wanted)
        with patch("netbird_delta.api_list", side_effect=data.__getitem__):
            old = [dict(name="Office", rules=[dict(name="Allow", sources=["Team"], destinations=["Team"])])]
            exported = verify_export(key, wanted, old)
        self.assertEqual(exported, wanted)

    def test_export_placeholder_requires_live_name(self):
        key = "netbird_policies"
        exported = [dict(name="Office", rules=[dict(name="rule-1", sources=["Team"])])]
        for group in ("g", "Team"):
            desired = [dict(name="Office", rules=[dict(name="rule-1", sources=[group])])]
            for named in (False, True):
                with self.subTest(group=group, named=named):
                    rule = dict(sources=["g"])
                    if named:
                        rule["name"] = "rule-1"
                    data = dict(groups=GROUPS, policies=[dict(name="Office", rules=[rule])])
                    with patch("netbird_delta.api_list", side_effect=data.__getitem__):
                        actual = verify_export(key, desired, exported)
                    self.assertEqual(bool(difference(key, desired, actual)[1]), not named)
                    self.assertEqual(exported[0]["rules"][0]["name"], "rule-1")

    def test_export_collision_on_converged_policy(self):
        key = "netbird_policies"
        desired = [dict(name="Office", rules=[dict(name="rule-1"), dict(name="rule-3"), {}])]
        exported = copy.deepcopy(desired)
        exported[0]["rules"][2]["name"] = "rule-3"
        with patch("netbird_delta.api_list", return_value=desired):
            actual = verify_export(key, desired, exported)
        self.assertEqual(actual, desired)
        self.assertFalse(difference(key, desired, actual)[1])
        self.assertEqual(exported[0]["rules"][2]["name"], "rule-3")

    def test_rule_name_combinations(self):
        # Each position has distinct export-only data. Never borrow it from a
        # different rule that happens to share a real or generated name.
        for names in product((None, "Allow", "rule-1", "rule-2", "rule-3"), repeat=3):
            with self.subTest(names=names):
                rows, exported, expected = [], [], []
                for index, name in enumerate(names, 1):
                    row = dict(name=name) if name else {}
                    extra = dict(authorized_groups={"Team": [f"user{index}"]})
                    rows.append(row)
                    exported.append(dict(extra, name=name or f"rule-{index}"))
                    expected.append(dict(extra, **row))
                actual = live_children(exported, rows, ["name"], section="rules")
                self.assertEqual(actual, expected)

    def test_reject_moved_positional_rules(self):
        resource = dict(name="Site", type="host")
        for name in (None, "", "SSH"):
            with self.subTest(name=name):
                rule = dict(destination_resource=resource)
                if name is not None:
                    rule["name"] = name
                desired = [dict(name="Office", rules=[rule, dict(name="Other"), rule])]
                exported = [dict(name="Office", rules=[
                    dict(name="Other"), dict(rule, name=name if name is not None else "rule-2"),
                    dict(rule, name=name if name is not None else "rule-3")])]
                live = copy.deepcopy(desired)
                for row in live[0]["rules"]:
                    if "destination_resource" in row:
                        del row["destination_resource"]
                        row["destinationResource"] = dict(id="r", type="host")
                with patch("netbird_delta.api_list", return_value=live), \
                        self.assertRaisesRegex(ValueError, "rerun nb-toolkit plan"):
                    verify_export("netbird_policies", desired, exported)

    def test_rule_count_changes_require_new_export(self):
        for old, new in (([], [{}]), ([{"name": "rule-1"}], [])):
            with self.assertRaisesRegex(ValueError, "rerun nb-toolkit plan --full"):
                live_children(old, new, ["name"], section="rules")

    def test_stable_positional_rules_preserve_resources(self):
        old = [dict(name="rule-1", source_resource=dict(name="Gateway", type="peer")),
               dict(name="SSH", destination_resource=dict(name="Site", type="host")),
               dict(name="SSH", destination_resource=dict(name="Other", type="host"))]
        rows = [{}, dict(name="SSH"), dict(name="SSH")]
        expected = copy.deepcopy(old)
        del expected[0]["name"]
        self.assertEqual(live_children(old, rows, ["name"], section="rules"), expected)

    def test_unique_rule_names_survive_reordering(self):
        exported = [dict(name="First", enabled=True), dict(name="Last", enabled=False)]
        rows = [dict(name="Last"), dict(name="First")]
        self.assertEqual(live_children(exported, rows, ["name"], section="rules"), exported[::-1])

    def test_unnamed_policy_rules(self):
        key = "netbird_policies"
        desired = [dict(name="Office", rules=[dict(sources=["g"]), dict(sources=["Team"])])]
        rows = [dict(name="First", sources=["g"]), dict(sources=["g"])]
        data = dict(groups=GROUPS, policies=[dict(name="Office", rules=rows)])
        old = [dict(name="Office", rules=[dict(name="First"), dict(name="rule-2")])]
        live = read_sections({key: desired}, lambda path: copy.deepcopy(data[path]))[key]
        with patch("netbird_delta.api_list", side_effect=data.__getitem__):
            exported = verify_export(key, desired, old)
        for actual in (live, exported):
            self.assertFalse(difference(key, desired, actual)[1])
            actual[0]["rules"][0]["sources"] = ["Other"]
            self.assertTrue(difference(key, desired, actual)[1])

    def test_dns_and_network_ids(self):
        desired = {"netbird_dns_zones": [dict(name="Zone", distribution_groups=["g"])],
                   "netbird_dns_nameserver_groups": [dict(name="Resolver", groups=["h"])],
                   "netbird_dns_disabled_management_groups": ["g"],
                   "netbird_networks": [dict(name="Site", routers=[dict(peer_groups=["h"])],
                                             resources=[dict(name="Web", groups=["g"])])]}
        data = {"groups": GROUPS, "dns/zones": [dict(name="Zone", distribution_groups=["g"], records=[])],
                "dns/nameservers": [dict(name="Resolver", groups=["h"])],
                "dns/settings": dict(disabled_management_groups=["g"]),
                "networks": [dict(name="Site", id="n")], "networks/n/routers": [dict(peer_groups=["h"])],
                "networks/n/resources": [dict(name="Web", groups=["g"])]}
        live = read_sections(desired, data.__getitem__)
        for key, value in desired.items():
            self.assertFalse(difference(key, value, live[key])[1])
        with patch("netbird_delta.api_list", side_effect=data.__getitem__):
            key = "netbird_dns_zones"
            self.assertEqual(verify_export(key, desired[key], [dict(name="Zone", distribution_groups=["Team"])]),
                             desired[key])

    def test_unnamed_resources_use_address_in_api_and_export(self):
        key = "netbird_networks"
        rows = [dict(address="192.0.2.1", groups=["g"]), dict(address="192.0.2.2", groups=["h"])]
        desired = [dict(name="Site", resources=[rows[0], dict(rows[1], groups=["Other"])])]
        data = {"groups": GROUPS, "networks": [dict(name="Site", id="n")],
                "networks/n/routers": [], "networks/n/resources": list(reversed(rows))}
        live = read_sections({key: desired}, lambda path: copy.deepcopy(data[path]))[key]
        with patch("netbird_delta.api_list", side_effect=data.__getitem__):
            exported = verify_export(key, desired, [dict(name="Site", resources=[])])
        for actual in (live, exported):
            self.assertFalse(difference(key, desired, actual)[1])

    def test_router_aliases(self):
        key = "netbird_networks"
        peers = [dict(id="p", name="Gateway", hostname="gateway-host")]
        data = {"groups": [], "peers": peers, "networks": [dict(name="Site", id="n")],
                "networks/n/routers": [dict(peer="gateway-host")], "networks/n/resources": []}
        for peer in ("Gateway", "p"):
            wanted = [dict(name="Site", routers=[dict(peer=peer)])]
            live = read_sections({key: wanted}, lambda path: copy.deepcopy(data[path]))
            self.assertFalse(difference(key, wanted, live[key])[1])
            with patch("netbird_delta.api_list", side_effect=data.__getitem__):
                old = [dict(name="Site", routers=[dict(peer="gateway-host")])]
                self.assertEqual(verify_export(key, wanted, old), wanted)
        peers.append(dict(id="q", name="Other", hostname="gateway-host"))
        self.assertNotIn("gateway-host", router_aliases(peers, {"Gateway"}))
        peers.append(dict(id="s", name="gateway-host"))
        self.assertEqual(router_aliases(peers, {"s"})["gateway-host"], "s")


class Dependencies(unittest.TestCase):
    def setUp(self):
        self.provider = dict(name="Provider", enabled=True)
        self.guard = dict(name="Guard", checks=[])
        self.policy = dict(name="Policy", destination_provider_ids=["Provider"], guardrail_ids=["Guard"])
        self.wanted = dict(netbird_an_providers=[self.provider, dict(name="Unused")],
                           netbird_an_guardrails=[self.guard], netbird_an_policies=[self.policy])
        self.live = dict(self.wanted, netbird_an_policies=[])

    def preview(self):
        with patch("netbird_deploy.observe", return_value=("export", self.live)), \
                patch.object(auth, "current", auth.Credentials("https://example.test", "synthetic")):
            result, delta, _observed = plan(None, {"an.yml": json.dumps(self.wanted)})
        return result, delta["agent_network.yml"]

    def test_only_required_dependencies(self):
        result, doc = self.preview()
        self.assertEqual(result["count"], 1)
        self.assertEqual([d["name"] for d in result["dependencies"]], ["Provider", "Guard"])
        self.assertEqual(doc["netbird_an_providers"], [self.provider])
        self.assertEqual(doc["netbird_an_guardrails"], [self.guard])
        self.live["netbird_an_providers"] = []
        result, doc = self.preview()
        self.assertEqual(doc["netbird_an_providers"].count(self.provider), 1)
        self.assertEqual([d["name"] for d in result["dependencies"]], ["Guard"])

    def test_missing_or_sensitive_dependency(self):
        self.provider["api_key"] = "synthetic"
        with self.assertRaisesRegex(ValueError, "sensitive"):
            self.preview()
        self.provider["state"] = "absent"
        with self.assertRaisesRegex(ValueError, "Missing active"):
            self.preview()


class Recovery(unittest.TestCase):
    def test_initial_state_parent_sync(self):
        with TemporaryDirectory() as tmp, patch("netbird_store.sync_directory") as sync:
            root = Path(tmp).resolve()
            Store(root / "config", root / "parent/state")
            self.assertEqual([c.args[0] for c in sync.call_args_list], [root, root / "parent"])

    def test_interrupted_write_reports_failed_recovery(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            store = Store(root / "config", root / "state")
            store.root.mkdir()

            def interrupt(argv):
                store.commit("edit", {}, {"test.yml": "{}"})

            with patch.object(store, "write", side_effect=KeyboardInterrupt), \
                    patch.object(store, "recover", side_effect=OSError("rollback failed")), \
                    patch("netbird_cli.dispatch", side_effect=interrupt), \
                    patch("netbird_cli.os.umask"), patch.dict(os.environ), \
                    patch.object(auth, "current", None), patch("sys.stderr", new_callable=StringIO) as err, \
                    self.assertRaises(SystemExit) as exit_code:
                entry()
            self.assertEqual(exit_code.exception.code, 130)
            self.assertIn("rollback failed", err.getvalue())
            self.assertIn("pending.json", err.getvalue())
            self.assertTrue(store.journal.exists())

    def test_double_failure(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            store = Store(root / "config", root / "state")
            store.root.mkdir()
            original = OSError("original failure")
            with patch.object(store, "write", side_effect=original), \
                    patch.object(store, "recover", side_effect=ValueError("recovery failure")), \
                    self.assertRaises(OSError) as caught:
                store.commit("edit", {}, {"test.yml": "{}"})
            self.assertIs(caught.exception, original)
            self.assertIn("recovery failure", safe_error(original))
            self.assertTrue(store.journal.exists())


class RulePermissions(unittest.TestCase):
    def compare(self, names, live_permissions, desired_permissions, groups=None):
        if groups is None:
            groups = GROUPS

        def policy(source, permissions):
            rules = []
            for name, grants in zip(names, permissions):
                row = dict(protocol="netbird-ssh", sources=[source])
                if name is not None:
                    row["name"] = name
                if grants is not None:
                    row["authorized_groups"] = grants
                rules.append(row)
            return [dict(name="Office", rules=rules)]

        section = "netbird_policies"
        wanted = policy("g", desired_permissions)
        exported = policy("Team", desired_permissions)
        for index, rule in enumerate(exported[0]["rules"], 1):
            rule.setdefault("name", f"rule-{index}")
        data = dict(groups=groups, policies=policy("g", live_permissions))
        direct = read_sections({section: wanted}, lambda path: copy.deepcopy(data[path]))[section]
        with patch("netbird_delta.api_list", side_effect=data.__getitem__):
            reconciled = verify_export(section, wanted, exported)
        self.assertEqual(reconciled, direct)
        return bool(difference(section, wanted, reconciled)[1])

    def test_explicit_empty_name(self):
        self.assertFalse(self.compare([""], [{"g": ["reader"]}], [{"Team": ["reader"]}]))
        self.assertEqual(live_children([{"name": "", "enabled": True}], [{"name": ""}],
                                       ["name"], section="rules"), [{"name": "", "enabled": True}])

    def test_reordered_permissions_are_detected(self):
        for names in (["SSH", "SSH"], [None, None], ["", ""], ["rule-2", None]):
            with self.subTest(names=names):
                self.assertTrue(self.compare(names, [{"g": ["writer"]}, {"g": ["reader"]}],
                                             [{"Team": ["reader"]}, {"Team": ["writer"]}]))

    def test_missing_live_grants_do_not_inherit_export(self):
        for value in (None, {}):
            self.assertTrue(self.compare(["SSH"], [value], [{"Team": ["reader"]}]))

    def test_omitted_map_and_explicit_clear(self):
        self.assertFalse(self.compare(["SSH"], [{"g": ["reader"]}], [None]))
        self.assertTrue(self.compare(["SSH"], [{"g": ["reader"]}], [{}]))
        self.assertFalse(self.compare(["SSH"], [None], [{}]))

    def test_identical_export_still_checks_live_grants(self):
        section = "netbird_policies"
        wanted = [dict(name="Office", rules=[dict(name="SSH", protocol="netbird-ssh",
                                                  authorized_groups={"Team": ["reader"]})])]
        data = dict(groups=GROUPS, policies=[dict(name="Office", rules=[
            dict(name="SSH", protocol="netbird-ssh", authorized_groups={"g": ["writer"]})])])
        with patch("netbird_delta.api_list", side_effect=data.__getitem__):
            current = verify_export(section, wanted, copy.deepcopy(wanted))
        self.assertTrue(difference(section, wanted, current)[1])

    def test_permission_ids_and_ambiguous_group_names(self):
        for groups in (GROUPS, GROUPS + [dict(id="other", name="Team")]):
            self.assertFalse(self.compare([None], [{"g": ["reader"]}], [{"g": ["reader"]}], groups))

    def test_permission_map_is_complete_and_user_order_is_irrelevant(self):
        self.assertTrue(self.compare(["SSH"], [{"g": ["reader"], "h": ["writer"]}], [{"Team": ["reader"]}]))
        self.assertFalse(self.compare(["SSH"], [{"g": ["writer", "reader"]}], [{"Team": ["reader", "writer"]}]))
