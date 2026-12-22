"""Synthetic controller with offline peers, overlapping groups and partial writes."""
from contextlib import ExitStack, redirect_stdout, redirect_stderr
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import netbird_auth as auth
from netbird_bulk import bounds
from netbird_cli import dispatch


class Bulk(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(TemporaryDirectory())).resolve()
        self.versions = root / "netbird-ansible" / "versions"
        stack.enter_context(patch.dict(os.environ, XDG_STATE_HOME=str(root),
                                       NB_CONFIG_DIR=str(root / "config")))
        self.output = stack.enter_context(redirect_stdout(StringIO()))
        stack.enter_context(redirect_stderr(StringIO()))
        stack.enter_context(patch.object(auth, "current", auth.Credentials("https://example.test", "synthetic")))
        self.login = stack.enter_context(patch.object(auth, "authenticate"))
        self.prompt = stack.enter_context(patch("builtins.input", return_value="APPLY"))
        self.account = dict(id="test", settings=dict(network_range="192.0.2.0/24"))
        self.peers = {key: dict(id=key, name=key, ip=f"192.0.2.{ip}", connected=False,
                                ssh_enabled=False, login_expiration_enabled=True,
                                inactivity_expiration_enabled=True)
                      for key, ip in (("c", 105), ("a", 103), ("b", 22), ("d", 21))}
        self.groups = {key: dict(name=key, id=key, peers=list(ids),
                                 resources=[dict(id="r1", type="host")])
                       for key, ids in (("Lab", "abc"), ("Fixed", "cd"), ("Servers", "d"))}
        self.writes = []
        self.fail = None
        stack.enter_context(patch("netbird_inventory.build_opener")).return_value.open.side_effect = self.request
        for module in ("netbird_inventory", "netbird_bulk"):
            stack.enter_context(patch(module + ".fetch", side_effect=self.fetch))

    def fetch(self, kind):
        return {"accounts": [self.account], "peers": list(self.peers.values()),
                "groups": list(self.groups.values())}[kind]

    def request(self, req, timeout):
        _empty, _prefix, kind, key = req.selector.split("/")
        item = getattr(self, kind)[key]
        if req.get_method() == "PUT":
            self.writes.append(key)
            if self.fail == key:
                raise OSError("simulated interruption")
            item.update(json.loads(req.data))
        return BytesIO(json.dumps(item).encode())

    def change(self, *extra):
        return dispatch(["peers", "--group", "Lab", "set", "--addresses=192.0.2.20..40", *extra])

    def history(self):
        return [json.loads(p.read_bytes()) for p in self.versions.glob("*/history.json")]

    def test_ranges(self):
        for value in ("20..192.0.2.23", "20..23"):
            lo, hi = bounds("192.0.2." + value, "192.0.2.0/24")
            self.assertEqual(hi - lo, 3)
        for value in ("20..19", "0..3", "20..255", "10..192.0.3.1", "10", "10.."):
            with self.assertRaises(ValueError):
                bounds("192.0.2." + value, "192.0.2.0/24")

    def test_preview_and_noninteractive(self):
        self.change("--check")
        self.assertIn("192.0.2.23", self.output.getvalue())
        dispatch("--non-interactive peers --group Lab set --group Servers --check".split())
        dispatch("peers --id a set --rename renamed --check".split())
        with self.assertRaises(ValueError):
            dispatch("--non-interactive peers --group Lab set --group Servers".split())
        self.prompt.assert_not_called()
        self.assertFalse(self.writes or self.history())

    def test_allocation_and_repeat(self):
        self.change()
        self.change()
        self.assertEqual(self.writes, ["a", "c"])
        self.assertEqual([self.peers[k]["ip"] for k in "abcd"],
                         ["192.0.2." + str(n) for n in (20, 22, 23, 21)])
        self.prompt.assert_called_once()
        self.assertEqual(len(self.history()), 1)

    def test_exclusion(self):
        dispatch("peers --group Lab --exclude Fixed".split())
        self.assertNotIn("192.0.2.105", self.output.getvalue())
        dispatch("peers --group Lab --exclude Fixed set --login-expiration=false".split())
        self.assertEqual(self.writes, ["b", "a"])
        self.assertTrue(self.peers["c"]["login_expiration_enabled"])

    def test_reject_ambiguous_commands(self):
        for args in ("--group Lab set --rename=x", "--group Lab set --address=192.0.2.20",
                     "--exclude Fixed set --group Servers", "--id a set --addresses=192.0.2.20..40",
                     "set --group Servers", "--group Lab -a 192.0.2.22 set --group Servers"):
            with self.assertRaises(SystemExit):
                dispatch(["peers", *args.split()])
        self.login.assert_not_called()

    def test_capacity_and_missing_network(self):
        with self.assertRaisesRegex(ValueError, "Insufficient"):
            dispatch("peers --group Lab set --addresses=192.0.2.20..22".split())
        self.account["settings"].clear()
        with self.assertRaisesRegex(ValueError, "network_range"):
            self.change()
        self.prompt.assert_not_called()
        self.assertFalse(self.writes)

    def test_cancel_and_drift(self):
        self.prompt.return_value = ""
        with self.assertRaisesRegex(ValueError, "Cancelled"):
            self.change()

        def race(prompt):
            self.peers["d"]["ip"] = "192.0.2.20"
            return "APPLY"
        self.prompt.side_effect = race
        with self.assertRaisesRegex(ValueError, "changed"):
            self.change()
        self.assertFalse(self.writes or self.history())

    def test_combined_restore(self):
        self.change("--login-expiration=false", "--group", "Servers")
        self.assertEqual(self.writes, ["b", "a", "c", "Servers"])
        self.assertEqual(self.groups["Servers"]["peers"], list("abcd"))
        self.assertEqual(self.groups["Servers"]["resources"][0]["id"], "r1")
        self.assertTrue(self.peers["a"]["inactivity_expiration_enabled"])
        version = self.history()[0]["id"]
        self.login.reset_mock()
        dispatch(["restore", version])
        with self.assertRaises(ValueError):
            dispatch(["restore", version, "--write"])
        self.login.assert_not_called()
        self.prompt.return_value = "RESTORE"
        dispatch(["restore", version, "--live"])
        self.assertEqual(self.groups["Servers"]["peers"], ["d"])
        self.assertEqual(self.peers["a"]["ip"], "192.0.2.103")
        self.assertTrue(self.peers["b"]["login_expiration_enabled"])
        self.assertEqual(len(self.history()), 2)

    def test_partial_and_conflict(self):
        self.fail = "c"
        with self.assertRaises(OSError):
            self.change()
        row, = self.history()
        self.assertEqual((row["status"], row["attempted"], row["verified"]), ("interrupted", 2, 1))
        restore = ["restore", row["id"], "--live"]
        self.prompt.return_value = "RESTORE"
        self.account["id"] = "other"
        with self.assertRaisesRegex(ValueError, "Wrong"):
            dispatch(restore)
        self.account["id"] = "test"
        self.peers["d"]["ip"] = "192.0.2.103"
        with self.assertRaisesRegex(ValueError, "in use"):
            dispatch(restore)
        self.peers["d"]["ip"] = "192.0.2.21"
        dispatch(restore)
        self.assertEqual(self.writes, ["a", "c", "a"])

    def test_response_lost_after_write(self):
        def lost(req, timeout):
            response = self.request(req, timeout)
            if req.get_method() == "PUT":
                raise OSError("response lost")
            return response

        with patch("netbird_inventory.build_opener") as opener:
            opener.return_value.open.side_effect = lost
            with self.assertRaises(OSError):
                self.change()
        row, = self.history()
        self.assertEqual(row["verified"], 0)
        self.assertEqual(self.peers["a"]["ip"], "192.0.2.20")
        self.prompt.return_value = "RESTORE"
        dispatch(["restore", row["id"], "--live"])
        self.assertEqual(self.peers["a"]["ip"], "192.0.2.103")

    def test_verification_stops_next_write(self):
        def unexpected(req, timeout):
            response = self.request(req, timeout)
            if req.get_method() == "PUT":
                self.peers["a"]["name"] = "unexpected"
            return response

        with patch("netbird_inventory.build_opener") as opener:
            opener.return_value.open.side_effect = unexpected
            with self.assertRaisesRegex(ValueError, "unverified"):
                self.change()
        row, = self.history()
        self.assertEqual(row["verified"], 0)
        with self.assertRaisesRegex(ValueError, "changed object"):
            dispatch(["restore", row["id"], "--live"])
        self.assertEqual(self.writes, ["a"])

    def test_no_live_yaml_restore(self):
        self.change()
        with self.assertRaisesRegex(ValueError, "interactive"):
            dispatch(["--non-interactive", "restore", self.history()[0]["id"], "--live"])
        self.assertEqual(self.writes, ["a", "c"])

    def test_membership_drift(self):
        def exclude(prompt):
            self.groups["Lab"]["peers"].remove("b")
            return "APPLY"
        self.prompt.side_effect = exclude
        with self.assertRaisesRegex(ValueError, "plan changed"):
            self.change()
        self.assertFalse(self.writes)

    def test_concurrent_group_edit_during_journal(self):
        from netbird_store import Store
        finish = Store.finish

        def concurrent_edit(store, folder, status, **details):
            finish(store, folder, status, **details)
            if status == "started":
                self.groups["Servers"]["peers"].append("external")

        with patch.object(Store, "finish", concurrent_edit):
            with self.assertRaisesRegex(ValueError, "changed before write"):
                dispatch("peers --group Lab set --group Servers".split())
        self.assertFalse(self.writes)
        row, = self.history()
        self.assertEqual((row["attempted"], row["verified"], row["status"]), (0, 0, "interrupted"))
        self.assertIn("external", self.groups["Servers"]["peers"])

    def test_bulk_and_restore_block_single_writer(self):
        def concurrent_write(prompt):
            with self.assertRaises(OSError):
                dispatch("peers --id a set --group Servers".split())
            return "RESTORE" if "RESTORE" in prompt else "APPLY"

        self.prompt.side_effect = concurrent_write
        dispatch("peers --group Lab set --group Servers".split())
        dispatch(["restore", self.history()[0]["id"], "--live"])
        self.assertEqual(self.writes, ["Servers", "Servers"])
        self.assertEqual(self.groups["Servers"]["peers"], ["d"])
