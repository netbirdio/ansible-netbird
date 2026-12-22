"""Synthetic regressions for planner and storage review findings."""
import copy
from io import BytesIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import netbird_auth as auth
from netbird_compare import difference, matches
from netbird_delta import live_children
from netbird_deploy import apply, plan
from netbird_live import Unsupported, agent_settings, fetch, read_sections
from netbird_store import Store, atomic, files, parse


class ReviewTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.store = Store(root / "config", root / "state")
        self.store.root.mkdir()
        creds = patch.object(auth, "current", auth.Credentials("https://example.test", "synthetic"))
        creds.start()
        self.addCleanup(creds.stop)

    def test_resolver_order(self):
        self.assertTrue(matches(["a.test", "b.test"], ["b.test", "a.test"], "domains"))
        self.assertFalse(matches(["a.test"], ["b.test"], "domains"))
        self.assertTrue(matches(["a.test"], ["a.test", "a.test"], "domains"))
        self.assertFalse(matches([], None, "domains"))

    def test_service_removal_by_domain(self):
        for section in ("netbird_services", "netbird_service_domains"):
            item = dict(domain="app.example.test", state="absent")
            current = dict(domain=item["domain"], name="Portal")
            with patch("netbird_deploy.observe", return_value=("export", {section: [current]})):
                review, delta, _observed = plan(self.store, {"other.yml": json.dumps({section: [item]})})
            change, = review["changes"]
            self.assertEqual((change["action"], change["name"], change["before"]),
                             ("remove", item["domain"], current))
            self.assertEqual(delta["services.yml"][section], [item])
        _changes, labels = difference("netbird_dns_zones", [dict(name="Office", domain="new.test")],
                                      [dict(name="Office", domain="old.test")])
        self.assertEqual(labels, ["update Office (domain)"])

    def test_group_only_apply_layout(self):
        desired = {"netbird_groups": [{"name": "Readers"}]}
        (self.store.root / "other.yml").write_text(json.dumps(desired))
        empty = {"netbird_groups": []}

        def configure(name, options, log):
            self.assertEqual(name, "configure_netbird")
            docs = {p: parse(t) for p, t in files(Path(options["config_dir"])).items()}
            self.assertEqual(docs, {"settings.yml": {}, "networks.yml": {}, "dns/settings.yml": {},
                                    "access_control/groups.yml": desired})
            return 0

        with patch("netbird_deploy.read_sections", side_effect=[empty, empty, desired]), \
                patch("builtins.input", return_value="APPLY"), patch("builtins.print"), \
                patch("netbird_deploy.playbook", side_effect=configure):
            self.assertEqual(apply(self.store), 0)
        self.assertEqual(list(files(self.store.root)), ["other.yml"])

    def test_json_duplicates(self):
        with patch("netbird_store.yaml", None):
            for doc in ('{"x":1,"x":2}', '{"a":[{"x":1,"x":2}]}'):
                with self.assertRaisesRegex(ValueError, "Duplicate"):
                    parse(doc)
            self.assertEqual(parse('{"x":1}'), {"x": 1})

    @unittest.skipUnless(os.name == "posix", "POSIX directory synchronization")
    def test_sync_after_rename_and_unlink(self):
        with patch("netbird_store.sync_directory") as sync:
            atomic(self.store.root / "old.yml", b"{}")
            sync.assert_called_once_with(self.store.root)
            sync.reset_mock()
            self.store.commit("edit", files(self.store.root), {})
            self.assertIn((self.store.root,), [c.args for c in sync.call_args_list])
            self.assertEqual(sync.call_args.args, (self.store.state,))
            self.assertFalse(self.store.journal.exists())

    def test_uninitialized_agent(self):
        wanted = {"redact_pii": True}
        self.assertEqual(agent_settings(wanted, lambda _: wanted), wanted)
        for response in (None, [], {}, {"redact_pii": False}):
            with self.assertRaises(Unsupported):
                agent_settings(wanted, lambda _: response)
        for status in (404, 403):
            def error(path):
                response = HTTPError(path, status, "synthetic", {}, BytesIO())
                self.addCleanup(response.close)
                raise response
            with self.assertRaises(Unsupported if status == 404 else HTTPError):
                agent_settings(wanted, error)
        self.assertEqual(agent_settings(wanted, lambda _: {"created_at": "now"}), {"created_at": "now"})

    def test_null_is_endpoint_specific(self):
        with patch("netbird_live.build_opener") as opener:
            for path in ("agent-network/settings", "dns/settings"):
                response = BytesIO(b"null")
                response.status, response.headers = 200, {}
                opener.return_value.open.return_value = response
                if path == "dns/settings":
                    with self.assertRaises(Unsupported):
                        fetch(path)
                else:
                    self.assertIsNone(fetch(path))

    def test_export_group_ids(self):
        with patch("netbird_delta.api_list", return_value=[dict(id="g", name="Team")]):
            for key in ("groups", "sources", "destinations"):
                for ref in ("g", {"id": "g"}, {"id": "g", "name": "Team"}):
                    row, = live_children([], [{"name": "item", key: [ref]}], [key])
                    self.assertEqual(row[key], ["Team"])

    def test_policy_and_router_references(self):
        data = {"groups": [dict(id="g", name="Team")],
                "networks": [dict(id="n", name="Office")],
                "networks/n/routers": [dict(peer="p")],
                "networks/n/resources": [dict(id="r", name="Site", groups=[])],
                "peers": [dict(id="p", name="Gateway")],
                "posture-checks": [dict(id="c", name="Managed")],
                "policies": [dict(name="Access", source_posture_checks=["c"], rules=[
                    dict(name="Rule", sourceResource=dict(id="p", type="peer"),
                         destinationResource=dict(id="r", type="host"), authorized_groups={"g": ["user"]})])]}
        rule = dict(name="Rule", source_resource=dict(name="Gateway", type="peer"),
                    destination_resource=dict(name="Site", type="host"), authorized_groups={"Team": ["user"]})
        desired = {"netbird_networks": [dict(name="Office", routers=[dict(peer="Gateway")])],
                   "netbird_policies": [dict(name="Access", source_posture_checks=["Managed"], rules=[rule])]}

        def read():
            return read_sections(desired, lambda path: copy.deepcopy(data[path]))
        current = read()
        for key in desired:
            self.assertEqual(difference(key, desired[key], current[key]), ([], []))
        desired["netbird_networks"][0]["routers"][0]["peer"] = "p"
        rule["destination_resource"] = dict(id="r", type="host")
        current = read()
        for key in desired:
            self.assertEqual(difference(key, desired[key], current[key]), ([], []))
        data["policies"][0]["rules"][0]["destinationResource"]["id"] = "other"
        self.assertFalse(matches(desired["netbird_policies"], read()["netbird_policies"]))

    def test_defaults_do_not_block_other_sections(self):
        desired = {"netbird_an_settings": {"redact_pii": False},
                   "netbird_groups": [{"name": "Readers"}]}
        responses = {"groups": [], "agent-network/settings": {"redact_pii": False}}
        live = read_sections(desired, responses.__getitem__)
        with patch("netbird_deploy.observe", return_value=("api", live)):
            review, delta, _observed = plan(self.store, {"config.yml": json.dumps(desired)})
        self.assertEqual(review["count"], 1)
        self.assertNotIn("agent_network.yml", delta)
        responses["agent-network/settings"] = None
        with self.assertRaisesRegex(Unsupported, "Bootstrap"):
            read_sections(desired, responses.__getitem__)

    def test_unknown_destination_stops_before_export(self):
        with patch("netbird_deploy.observe") as observe, self.assertRaisesRegex(ValueError, "destination"):
            plan(self.store, {"custom.yml": '{"netbird_unknown":[{"name":"example"}]}'})
        observe.assert_not_called()

    def test_policy_ambiguous_resource_names(self):
        rule = dict(name="Allow", destination_resource=dict(name="Site", type="host"))
        wanted = {"netbird_policies": [dict(name="Access", rules=[rule])]}
        data = {"groups": [], "networks": [dict(id="n", name="Office")],
                "networks/n/resources": [dict(id="r", name="Site"), dict(id="s", name=" Site ")],
                "policies": [dict(name="Access", rules=[
                    dict(name="Allow", destinationResource=dict(id="r", type="host"))])]}
        current = read_sections(wanted, data.__getitem__)
        self.assertEqual(current["netbird_policies"][0]["rules"][0]["destination_resource"],
                         dict(id="r", type="host"))
