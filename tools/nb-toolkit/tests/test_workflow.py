"""Offline workflows. No remote credentials, HTTP calls or live playbooks."""
import copy
import io
import json
from pathlib import Path
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import netbird_auth as auth
from netbird_cli import arguments, run
from netbird_deploy import apply, preview
from netbird_edit import edit
from netbird_live import read_sections
from netbird_store import Store, files, sections, yaml

GROUP = "netbird_groups"
PATH = "access_control/groups.yml"
ITEM = {"name": "Readers", "state": "present"}
EMPTY = {GROUP: []}
LIVE = {GROUP: [{"name": "Readers", "id": "example"}]}


class Workflow(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.store = Store(root / "config", root / "state")
        self.store.root.mkdir()
        self.config = {PATH: json.dumps({GROUP: [ITEM]})}
        self.store.write(self.config, self.config)
        env = patch.object(auth, "current", auth.Credentials("https://management.example.test", "synthetic"))
        env.start()
        self.addCleanup(env.stop)
        out = redirect_stdout(io.StringIO())
        out.__enter__()
        self.addCleanup(out.__exit__, None, None, None)

    def command(self, *argv):
        return run(arguments(argv), self.store)

    def history(self):
        return [json.loads(p.read_bytes()) for p in self.store.versions.glob("*/history.json")]

    def test_local_restore_version_and_integrity(self):
        self.command("edit", "group", "Readers", "--remove")
        key = self.history()[0]["id"]
        self.command("restore", key)
        self.assertNotEqual(files(self.store.root), self.config)
        with patch("builtins.input", return_value="RESTORE"):
            self.command("restore", key, "--write")
        self.assertEqual(files(self.store.root), self.config)
        (self.store.versions / key / "snapshot.json").write_text("{}")
        with self.assertRaises(ValueError):
            self.store.load(key)

    def test_edit_batch(self):
        ops = [
            dict(kind="group", name="Guests"),
            dict(kind="zone", name="Test", set=dict(domain="example.test", distribution_groups=["Guests"])),
            dict(kind="record", name="www", parent="Test", set=dict(type="A", content="192.0.2.1")),
            dict(kind="resolver", name="Primary", from_zone="Test"),
            dict(kind="network", name="Test", set=dict(resources=[])),
            dict(kind="resource", parent="Test", name="Web", set=dict(address="www.example.test")),
            dict(kind="policy", name="Read", set=dict(rules=[])),
            dict(kind="rule", parent="Read", name="Access", set=dict(sources=["Guests"]))]
        batch = self.store.state / "ops.yml"
        batch.write_text(json.dumps(ops))
        self.command("edit", "--batch", str(batch))
        after = files(self.store.root)
        self.assertEqual(len(self.history()), 1)
        data = sections(after)[0]
        self.assertEqual(data["netbird_dns_nameserver_groups"][0]["groups"], ["Guests"])
        self.assertEqual(data["netbird_policies"][0]["rules"][0]["sources"], ["Guests"])
        self.assertEqual(edit(after, ops), after)
        with self.assertRaises(KeyError):
            edit(after, [ops[0], dict(kind="resource", parent="missing", name="x", remove=True)])
        self.assertEqual(files(self.store.root), after)

    def test_interrupted_batch(self):
        after = edit(self.config, [dict(kind="group", name="Other")])
        original = self.store.write

        def interrupt(snapshot, names):
            original(snapshot, names)
            if snapshot == after:
                raise OSError("interrupted")

        with patch.object(self.store, "write", side_effect=interrupt), self.assertRaises(OSError):
            self.store.commit("edit", self.config, after)
        self.assertEqual(files(self.store.root), self.config)
        self.assertEqual(self.history()[0]["status"], "rolled-back")

    def test_git_guard(self):
        (self.store.root / ".git").mkdir()
        with self.assertRaises(ValueError):
            Store(self.store.root, self.store.state)

    def test_preview_cache(self):
        with patch("netbird_deploy.read_sections", side_effect=[EMPTY, LIVE, EMPTY]) as read:
            self.assertTrue(preview(self.store, False, False)["pending"])
            self.assertTrue(preview(self.store, False, False)["cached"])
            self.assertFalse(preview(self.store, True, False)["pending"])
            self.command("edit", "group", "Other")
            self.assertEqual(preview(self.store, False, False)["count"], 2)
            self.assertEqual(read.call_count, 3)

    def test_approval_invalidated(self):
        changed = {GROUP: [{"name": "Readers", "enabled": False}]}
        self.command("edit", "group", "Readers", "--set", '{"enabled":true}')
        with patch("netbird_deploy.read_sections", side_effect=[EMPTY, changed, changed]), \
                patch("builtins.input", side_effect=["APPLY", "no"]) as ask, \
                patch("netbird_deploy.playbook") as write:
            self.assertEqual(apply(self.store), 1)
            self.assertEqual(ask.call_count, 2)
            write.assert_not_called()

    def test_noop(self):
        with patch("netbird_deploy.read_sections", return_value=LIVE), patch("builtins.input") as ask:
            self.assertEqual(apply(self.store), 0)
            ask.assert_not_called()

    def deploy(self, rc, final, expected):
        with patch("netbird_deploy.read_sections", side_effect=[EMPTY, EMPTY, final]), \
                patch("builtins.input", return_value="APPLY"), \
                patch("netbird_deploy.playbook", return_value=rc) as write:
            self.assertEqual(apply(self.store), int(expected != "verified"))
            write.assert_called_once()
            self.assertFalse(write.call_args.args[1]["strict"])
        row = self.history()[0]
        self.assertEqual(row["status"], expected)
        self.assertEqual(self.store.load(row["id"]), self.config)

    def test_verified(self):
        self.deploy(0, LIVE, "verified")

    def test_drift(self):
        self.deploy(0, EMPTY, "drift")

    def test_failed_playbook(self):
        self.deploy(2, LIVE, "apply-failed")

    def test_dns_read(self):
        responses = {"groups": [{"id": "1", "name": "Readers"}],
                     "dns/zones": [{"id": "z", "distribution_groups": ["1"]}],
                     "dns/zones/z/records": []}
        data = read_sections({"netbird_dns_zones": []}, lambda path: copy.deepcopy(responses[path]))
        self.assertEqual(data["netbird_dns_zones"][0]["distribution_groups"], ["Readers"])

    @unittest.skipIf(yaml is None, "Requires PyYAML")
    def test_block_yaml(self):
        data = {PATH: "---\nnetbird_groups:\n  - name: Readers\n"}
        result = edit(data, [dict(kind="group", name="Readers", remove=True)])
        self.assertEqual(sections(result)[0][GROUP][0]["state"], "absent")

    def test_verify_error(self):
        with patch("netbird_deploy.read_sections", side_effect=[EMPTY, EMPTY, OSError("offline")]), \
                patch("builtins.input", return_value="APPLY"), \
                patch("netbird_deploy.playbook", return_value=0), self.assertRaises(OSError):
            apply(self.store)
        self.assertEqual(self.history()[0]["status"], "verification-error")

    def test_local_change_invalidates_approval(self):
        def approve(prompt):
            self.store.write({PATH: json.dumps({GROUP: [{"name": "Other"}]})}, [PATH])
            return "APPLY"

        with patch("netbird_deploy.read_sections", side_effect=[EMPTY, {GROUP: [{"name": "Other"}]}]), \
                patch("builtins.input", side_effect=approve), patch("netbird_deploy.playbook") as write:
            self.assertEqual(apply(self.store), 0)
            write.assert_not_called()

    def test_full_export_and_cache(self):
        def export(name, options, log):
            self.assertEqual(name, "export_netbird_config")
            root = Path(options["export_dir"])
            (root / PATH).parent.mkdir()
            (root / PATH).write_text(json.dumps(LIVE))
            (root / "raw").mkdir()
            (root / "raw/groups_raw.yml").write_text(json.dumps(LIVE[GROUP]))
            (root / "raw/peers_reference.yml").write_text(json.dumps(EMPTY))
            return 0
        with patch("netbird_deploy.playbook", side_effect=export):
            result = preview(self.store, False, True)
        self.assertFalse(result["pending"])
        self.assertEqual(result["source"], "export")
        self.assertFalse((self.store.state / "preview.json").exists())

    def test_fallback_reports_drift_even_if_raw_matches(self):
        key = "netbird_posture_checks"
        path = "access_control/posture_checks.yml"
        desired = {key: [{"name": "Example check"}]}
        (self.store.root / path).write_text(json.dumps(desired))

        def export(name, options, log):
            root = Path(options["export_dir"])
            (root / "access_control").mkdir()
            (root / PATH).write_text(json.dumps(LIVE))
            (root / path).write_text(json.dumps({key: []}))
            (root / "raw").mkdir()
            (root / "raw/posture_checks_raw.yml").write_text(json.dumps(desired[key]))
            return 0
        with patch("netbird_deploy.playbook", side_effect=export):
            result = preview(self.store, True, False)
        self.assertEqual(result["source"], "export")
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["changes"][0]["section"], key)

    def test_full_export_rejects_duplicate_sections(self):
        def export(name, options, log):
            for filename in ("groups.yml", "other.yaml"):
                (Path(options["export_dir"]) / filename).write_text(json.dumps(LIVE))
            return 0
        with patch("netbird_deploy.playbook", side_effect=export):
            with self.assertRaisesRegex(ValueError, "Duplicate exported section"):
                preview(self.store, False, True)

    def test_full_export_rejects_list_outside_raw(self):
        def export(name, options, log):
            (Path(options["export_dir"]) / "groups.yml").write_text(json.dumps(LIVE[GROUP]))
            return 0
        with patch("netbird_deploy.playbook", side_effect=export):
            with self.assertRaisesRegex(ValueError, "Expected mapping in groups.yml"):
                preview(self.store, False, True)

    def test_json_plan(self):
        with patch("netbird_deploy.read_sections", return_value=EMPTY), redirect_stdout(io.StringIO()) as out:
            self.command("plan", "--json")
        result = json.loads(out.getvalue())
        self.assertEqual(result["changes"][0]["action"], "create")
        self.assertNotIn("synthetic", out.getvalue())

    def test_settings_redaction(self):
        from netbird_deploy import public_plan
        plan = {"changes": [dict(section="netbird_settings", name="api_secret",
                                 before="old", desired="new")]}
        self.assertEqual(public_plan(plan)["changes"][0]["desired"], "[redacted]")

    def test_empty_dns_selection(self):
        empty = {"netbird_dns_disabled_management_groups": []}
        self.store.write({"dns/settings.yml": json.dumps(empty)}, ["dns/settings.yml"])
        with patch("netbird_deploy.read_sections",
                   return_value=dict(LIVE, netbird_dns_disabled_management_groups=["Readers"])):
            result = preview(self.store, True, False)
        self.assertEqual(result["changes"][0]["desired"], [])
