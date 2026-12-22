"""Exercise the CLI boundary with no controller credentials or network."""
from contextlib import ExitStack, redirect_stdout, redirect_stderr
from io import StringIO
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from netbird_cli import dispatch


class Offline(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.config = self.root / "config"
        self.config.mkdir()
        self.source = self.root / "original.json"
        self.result = self.root / "simulation.json"
        self.original = (Path(__file__).resolve().parents[1] / "examples/snapshot.json").read_bytes()
        self.source.write_bytes(self.original)
        self.doc = json.loads(self.original)
        self.data = self.doc["data"]
        stack.enter_context(patch.dict(os.environ, NB_CONFIG_DIR=str(self.config),
                                       XDG_STATE_HOME=str(self.root / "state")))
        for method in ("netbird_auth.authenticate", "netbird_deploy.playbook", "netbird_inventory.object_request",
                       "netbird_inventory.fetch", "netbird_bulk.fetch", "netbird_live.build_opener",
                       "netbird_snapshot.build_opener", "builtins.input"):
            stack.enter_context(patch(method, side_effect=AssertionError(method)))
        stack.enter_context(redirect_stderr(StringIO()))

    def command(self, cmd, *options, source=None):
        with redirect_stdout(StringIO()) as output:
            self.assertIn(dispatch([cmd, "--file", str(source or self.source), *map(str, options)]), (0, None))
        return output.getvalue()

    def save(self):
        self.source.write_text(json.dumps(self.doc))

    def test_inspection(self):
        for cmd, text in (("peers", "client"), ("groups", "Services"), ("networks", "ROUTER_ID"),
                          ("policies", "Readers"), ("audit", "sections: 0"), ("dns", "app.example.test")):
            with self.subTest(cmd=cmd):
                self.assertIn(text, self.command(cmd))
        self.assertIn("client", self.command("peers", "-a", "192.0.2.1"))
        self.assertIn("server", self.command("peer", "server"))
        self.assertFalse((self.root / "state").exists())

    def test_network_children(self):
        self.data["networks"] = [dict(id="n/1", name="Lab", routers_details=[], resources_details=[
            dict(id="r", name="Server", type="host", address="192.0.2.1", enabled=True, groups=["group-b"])])]
        self.save()
        self.assertIn("Services", self.command("networks"))
        del self.data["networks"][0]["resources_details"]
        self.save()
        with self.assertRaisesRegex(ValueError, "resources"):
            self.command("networks")

    def test_plan_drift_and_no_cache(self):
        config = self.config / "groups.yml"
        config.write_text(json.dumps({"netbird_groups": [{"name": "Readers"}]}))
        baseline = json.loads(self.command("plan", "--json"))
        self.assertFalse(baseline["pending"])
        self.assertFalse(baseline["cached"])
        self.assertEqual(baseline["source"], "snapshot")
        config.write_text(json.dumps({"netbird_groups": [{"name": "New"}]}))
        self.assertIn("create", self.command("plan"))
        self.assertFalse((self.root / "state").exists())

    def test_no_export_fallback(self):
        (self.config / "checks.yml").write_text(json.dumps({"netbird_posture_checks": [{"name": "Check"}]}))
        with self.assertRaisesRegex(ValueError, "Additional sections"):
            self.command("plan")

    def test_missing_or_partial(self):
        for key, value in (("complete", False), ("errors", ["failed"]), ("schema_version", 2), ("data", {})):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.source.write_text(json.dumps(dict(self.doc, **{key: value})))
                self.command("groups")

    def test_forbid_live_and_ambiguous_operations(self):
        for cmd in ("apply --file x", "plan --file x --full", "plan --file x --fresh",
                    "peers --id client set --rename Test --save-as new.json",
                    "peers --file x --group Readers set --group Services",
                    "peers --file x --id client set --rename Test --check --save-as new.json"):
            with self.subTest(cmd=cmd), self.assertRaises(SystemExit):
                dispatch(cmd.split())

    def test_peer_collision_and_exclusion(self):
        with self.assertRaisesRegex(ValueError, "already in use"):
            self.command("peers", "--id", "client", "set", "--address", "192.0.2.2", "--check")
        with self.assertRaisesRegex(ValueError, "Empty"):
            self.command("peers", "--group", "Readers", "--exclude", "Readers", "set",
                         "--addresses=192.0.2.10..20", "--check")

    def test_simulation_chain_and_rollback(self):
        args = "--group Readers set --addresses=192.0.2.2..8 --login-expiration=false --group Services".split()
        self.assertIn("192.0.2.3", self.command("peers", *args, "--check"))
        self.command("peers", *args, "--save-as", self.result)
        self.assertTrue(json.loads(self.result.read_bytes())["simulated"])
        self.assertEqual(self.result.stat().st_mode & 0o077, 0)
        self.assertIn("No changes", self.command("peers", *args, "--check", source=self.result))
        self.assertIn("client", self.command("peers", "--group", "Services", source=self.result))
        next_file = self.root / "renamed.json"
        self.command("peers", "--id", "client", "set", "--rename", "new-client",
                     "--save-as", next_file, source=self.result)
        self.assertIn("new-client", self.command("groups", source=next_file))
        self.assertNotIn("new-client", self.command("groups", source=self.result))
        self.assertNotIn("client", self.command("peers", "--group", "Services"))
        with self.assertRaises(FileExistsError):
            self.command("peers", *args, "--save-as", self.source)
        self.assertEqual(self.source.read_bytes(), self.original)
        self.assertFalse((self.root / "state").exists())

    def test_reject_state_destination_and_pending_yaml(self):
        state = self.root / "state/netbird-ansible"
        state.mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, "deployment state"):
            self.command("peers", "--id", "client", "set", "--rename", "x", "--save-as", state / "preview.json")
        self.assertFalse((state / "preview.json").exists())
        (state / "pending.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "Interrupted"):
            self.command("plan")

    def test_simulated_group_changes_dns_access(self):
        self.assertNotIn("app.example.test", self.command("dns", "--list", "--peer", "server"))
        self.command("peers", "--id", "server", "set", "--group", "Readers", "--save-as", self.result)
        self.assertIn("app.example.test", self.command("dns", "--list", "--peer", "server", source=self.result))

    def test_policy_grant_drift(self):
        rule = self.data["policies"][0]["rules"][0]
        rule["authorized_groups"] = {"group-a": ["one", "two"]}
        self.save()
        desired = dict(rule, authorized_groups={"Readers": ["two", "one"]}, sources=["Readers"],
                       destinations=["Services"])
        config = self.config / "policies.yml"
        for users, pending in [(["two", "one"], False), (["one"], True)]:
            desired["authorized_groups"]["Readers"] = users
            config.write_text(json.dumps({"netbird_policies": [dict(name="Web", rules=[desired])]}))
            self.assertEqual(json.loads(self.command("plan", "--json"))["pending"], pending)

    def test_schema_version_requires_an_integer(self):
        for version in (True, 1.0, "1"):
            self.doc["schema_version"] = version
            self.save()
            for cmd in ("groups", "dns"):
                with self.subTest(version=version, cmd=cmd), self.assertRaisesRegex(ValueError, "schema"):
                    self.command(cmd)

    def test_policy_ports_and_ranges(self):
        rule = self.data["policies"][0]["rules"][0]
        ranges = [{"start": 8000, "end": 8010}, {"start": 9000, "end": 9001}]
        for ports, intervals, expected in [
                ([], ranges, "8000-8010, 9000-9001"), (["443", 8443], [], "443, 8443"),
                ([443], ranges[:1], "443, 8000-8010"), ([], [], "ANY")]:
            rule.update(ports=ports, port_ranges=intervals)
            self.save()
            with self.subTest(expected=expected):
                self.assertIn(expected, self.command("policies"))

    def test_offline_agent_settings(self):
        config = self.config / "agent_network.yml"
        config.write_text(json.dumps({"netbird_an_settings": {"redact_pii": True}}))
        with self.assertRaisesRegex(ValueError, "fresh dump"):
            self.command("plan")
        for actual in (True, False):
            self.data["agent_network_settings"] = dict(created_at="now", redact_pii=actual)
            self.save()
            self.assertEqual(json.loads(self.command("plan", "--json"))["count"], int(not actual))
