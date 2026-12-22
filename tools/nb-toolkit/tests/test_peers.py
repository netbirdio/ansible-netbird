"""Offline tests for single-peer selection and approved writes."""
from contextlib import ExitStack, redirect_stdout, redirect_stderr
from io import StringIO, BytesIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from netbird_cli import arguments, dispatch
import netbird_inventory as inv


class PeerTests(unittest.TestCase):
    def setUp(self):
        self.peer = dict(id="p1", ip="192.0.2.1", name="node", ssh_enabled=False,
                         login_expiration_enabled=True, inactivity_expiration_enabled=True,
                         groups=[dict(id="g0", name="Original")], connected=True)
        self.group = dict(id="g1", name="Servers", peers=[dict(id="p2")],
                          resources=[dict(id="r1", type="host")])
        self.writes = []
        contexts = ExitStack()
        self.addCleanup(contexts.close)
        root = Path(contexts.enter_context(TemporaryDirectory())).resolve()
        contexts.enter_context(patch.dict(os.environ, XDG_STATE_HOME=str(root),
                                          NB_CONFIG_DIR=str(root / "config")))
        self.output = StringIO()
        contexts.enter_context(redirect_stdout(self.output))
        contexts.enter_context(redirect_stderr(StringIO()))
        contexts.enter_context(patch.object(inv.auth, "current", SimpleNamespace(
            url="https://example.test", token="synthetic")))
        contexts.enter_context(patch.object(inv.auth, "authenticate"))
        contexts.enter_context(patch.object(inv, "build_opener")).return_value.open.side_effect = self.api
        self.fetch = contexts.enter_context(patch.object(
            inv, "fetch", side_effect=lambda kind: [self.group] if kind == "groups" else [self.peer]))
        self.approve = contexts.enter_context(patch("builtins.input", return_value="APPLY"))

    def api(self, req, timeout):
        obj = {"/api/peers/p1": self.peer, "/api/groups/g1": self.group}[req.selector]
        if req.get_method() == "PUT":
            data = json.loads(req.data)
            self.writes.append(data)
            obj.update(data)
        return BytesIO(json.dumps(obj).encode())

    def run_peers(self, *args):
        return dispatch(["peers", *args])

    def test_inspection(self):
        for selector in (["-a", self.peer["ip"]], ["--id=p1"]):
            self.assertEqual(self.run_peers(*selector), 0)
        self.assertIn('"id": "p1"', self.output.getvalue())
        self.fetch.side_effect = lambda kind: [self.peer, self.peer]
        with self.assertRaises(ValueError):
            self.run_peers("-a", self.peer["ip"])
        self.assertFalse(self.writes)

    def test_order_and_scope(self):
        for command in ("set --id=p1 --rename=x", "--id=p1 --rename=x set",
                        "--group Servers set --rename=x", "-a 192.0.2.1 set --rename=x",
                        "--id=p1 set", "--id=p1 --id=p2 set --rename=x"):
            with self.assertRaises(SystemExit):
                arguments(["peers", *command.split()])
        with self.assertRaises(ValueError):
            dispatch(["--non-interactive", "peers", "--id=p1", "set", "--rename=x"])

    def test_filter(self):
        self.run_peers("--group", "Servers")
        self.assertNotIn("node", self.output.getvalue())
        with self.assertRaisesRegex(ValueError, "filter"):
            self.run_peers("--group", "Servers", "--id=p1", "set", "--rename=x")
        self.assertFalse(self.writes)

    def test_combined_and_noop(self):
        args = ["--id=p1", "set", "--group", "Servers", "--login-expiration=false"]
        self.run_peers(*args)
        self.run_peers(*args)
        self.approve.assert_called_once()
        settings, group = self.writes
        self.assertFalse(settings["login_expiration_enabled"])
        self.assertTrue(settings["inactivity_expiration_enabled"])
        self.assertNotIn("groups", settings)
        self.assertEqual(group, dict(name="Servers", peers=["p1", "p2"],
                                     resources=[dict(id="r1", type="host")]))

    def test_address_and_rename(self):
        self.run_peers("--id=p1", "set", "--address=192.0.2.2", "--rename=new")
        self.assertEqual(self.peer["ip"], "192.0.2.2")
        self.assertEqual(self.peer["name"], "new")
        dispatch(["set-peer", "p1", "192.0.2.1"])
        self.assertEqual(self.peer["name"], "new")

    def test_group_changed_or_incomplete(self):
        def race(prompt):
            self.group["peers"].append(dict(id="p3"))
            return "APPLY"
        self.approve.side_effect = race
        for count in (None, 10):
            self.group["peers_count"] = count
            with self.assertRaises(ValueError):
                self.run_peers("--id=p1", "set", "--group=Servers")
        self.assertFalse(self.writes)

    def test_partial_failure(self):
        def race(req, timeout):
            if req.get_method() == "PUT":
                self.group["resources"] = []
            return self.api(req, timeout)
        inv.build_opener.return_value.open.side_effect = race
        with self.assertRaisesRegex(ValueError, "after peer update"):
            self.run_peers("--id=p1", "set", "--group=Servers", "--login-expiration=false")
        self.assertEqual(len(self.writes), 1)
        self.assertIn("Peer settings verified", self.output.getvalue())

    def test_validation_uses_peer_help(self):
        for argv in (["--id=p1", "set"], ["--id=p1", "set", "--rename="]):
            with redirect_stderr(StringIO()) as errors, self.assertRaises(SystemExit):
                self.run_peers(*argv)
            self.assertIn("nb-toolkit peers set", errors.getvalue())
            self.assertNotIn("nb-toolkit edit", errors.getvalue())

    def test_single_write_holds_shared_lock_during_approval(self):
        def competing_writer(prompt):
            for command in ("peers --id=p1 set --rename=other",
                            "set-peer p1 192.0.2.8",
                            "peers --group Servers set --login-expiration=false"):
                with self.assertRaises(OSError):
                    dispatch(command.split())
            return "APPLY"

        self.approve.side_effect = competing_writer
        self.run_peers("--id=p1", "set", "--group=Servers")
        self.assertEqual(len(self.writes), 1)
        self.assertIn("Pause other writers", self.output.getvalue())
