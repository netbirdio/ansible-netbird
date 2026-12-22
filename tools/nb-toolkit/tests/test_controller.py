"""Controller contract and synthetic inventory checks."""
import ast
from contextlib import redirect_stdout
import io
import json
import os
import subprocess
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import netbird_auth as auth
from netbird_cli import arguments
from netbird_deploy import playbook
from netbird_inventory import inventory
from netbird_snapshot import collect


class Controller(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "Linux command links")
    def test_inventory_shortcuts(self):
        root = Path(__file__).resolve().parents[1]
        toolkit = root / "bin/nb-toolkit"
        with tempfile.TemporaryDirectory() as tmp:
            for command in ("groups", "peers", "policies", "networks", "dns"):
                with self.subTest(command=command):
                    link = Path(tmp) / ("nb_" + command)
                    link.symlink_to(toolkit)
                    options = ["--help"]
                    if command == "dns":
                        options = ["--file", root / "examples/snapshot.json",
                                   "--trace", "app.example.test"]
                    expected = subprocess.check_output([sys.executable, toolkit, command, *options])
                    self.assertEqual(subprocess.check_output([sys.executable, link, *options]), expected)

    def test_dependencies(self):
        root = Path(__file__).resolve().parents[1]
        for path in [root / "bin/nb-toolkit", *(root / "lib").glob("*.py")]:
            tree = ast.parse(path.read_text(encoding="utf-8"), feature_version=(3, 9))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    modules = [node.module]
                elif isinstance(node, ast.Import):
                    modules = [a.name for a in node.names]
                else:
                    continue
                for module in modules:
                    name = module.split(".")[0]
                    if name not in ("yaml", "ansible") and not name.startswith("netbird_") and hasattr(sys, "stdlib_module_names"):
                        self.assertIn(name, sys.stdlib_module_names)

    @unittest.skipUnless(hasattr(os, "memfd_create"), "Linux controller")
    def test_writer(self):
        from ansible.parsing.vault import VaultLib, VaultSecret
        creds = auth.Credentials("https://example.test", "private-token")

        def check(command, **kwargs):
            self.assertEqual(command[0], "ansible-playbook")
            self.assertIn("community.ansible_netbird.configure_netbird", command)
            self.assertNotIn(creds.token, repr((command, kwargs)))
            password = Path(command[-1]).read_bytes()
            encrypted = Path(command[command.index("-e") + 1][1:]).read_bytes()
            self.assertNotIn(creds.token.encode(), encrypted)
            options = json.loads(VaultLib([("default", VaultSecret(password))]).decrypt(encrypted))
            self.assertEqual(options["ansible_python_interpreter"], sys.executable)
            self.assertEqual(options["netbird_api_token"], creds.token)
            self.assertTrue(options["netbird_validate_certs"])
            return subprocess.CompletedProcess(command, 0, stdout=creds.token.encode())

        with tempfile.TemporaryDirectory() as tmp, patch("subprocess.run", side_effect=check), \
                patch.object(auth, "current", creds):
            log = Path(tmp) / "log"
            playbook("configure_netbird", {"strict": False, "commit": True}, log)
            self.assertEqual(log.read_text(), "[redacted]")
            self.assertEqual(list(Path(tmp).iterdir()), [log])

    def test_inventory(self):
        with patch("netbird_inventory.fetch", return_value=[dict(name="Test", id="1", peers=[])]), \
                redirect_stdout(io.StringIO()) as output:
            self.assertEqual(inventory(arguments(["groups"])), 0)
        self.assertIn("Test", output.getvalue())

    def test_snapshot(self):
        class Response(io.BytesIO):
            status = 200
            headers = {}

        def get(request, timeout):
            if request.full_url.endswith("/setup-keys"):
                return Response(b'[{"name":"Sample","key":"never-print"}]')
            if request.full_url.endswith("/agent-network/settings"):
                return Response(b'{"created_at":"now","redact_pii":true,"proxy_address":"private"}')
            if request.full_url.endswith("/dns/settings"):
                return Response(b'{}')
            return Response(b'[]')

        with patch.object(auth, "current", auth.Credentials("https://example.test", "test")), \
                patch("netbird_snapshot.build_opener") as client:
            client.return_value.open.side_effect = get
            doc = collect()
        self.assertTrue(doc["complete"])
        self.assertNotIn("never-print", json.dumps(doc))
        self.assertEqual(doc["data"]["agent_network_settings"], {"created_at": "now", "redact_pii": True})

    def test_agent_settings_dump_failures(self):
        from urllib.error import HTTPError

        class Response(io.BytesIO):
            status = 200
            headers = {}

        def get(request, timeout):
            if request.full_url.endswith("/agent-network/settings"):
                if isinstance(reply, int):
                    raise HTTPError(request.full_url, reply, "synthetic", {}, io.BytesIO())
                return Response(reply)
            return Response(b"{}" if request.full_url.endswith("/dns/settings") else b"[]")

        with patch.object(auth, "current", auth.Credentials("https://example.test", "test")), \
                patch("netbird_snapshot.build_opener") as client:
            client.return_value.open.side_effect = get
            for reply in (404, b"null", 403, b"[]"):
                with self.subTest(reply=reply):
                    doc = collect()
                    if reply in (404, b"null"):
                        self.assertTrue(doc["complete"])
                        self.assertEqual(doc["data"]["agent_network_settings"], {})
                    else:
                        self.assertFalse(doc["complete"])
                        self.assertEqual(doc["errors"][0]["endpoint"], "agent-network/settings")
                        self.assertNotIn("agent_network_settings", doc["data"])
