"""Synthetic Vault, session and unattended controller checks."""
from contextlib import redirect_stdout
import io
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

import netbird_auth as auth
from netbird_cli import dispatch, entry, safe_error
from netbird_deploy import playbook


class Authentication(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.vault = self.root / "nb-toolkit/credentials.vault"
        self.key = self.root / "password"
        self.key.write_text("synthetic-password\n")
        self.key.chmod(0o600)
        for ctx in (patch.dict(os.environ, XDG_CONFIG_HOME=tmp.name, NETBIRD_API_TOKEN="ignored",
                               NETBIRD_API_URL="https://ignored.test"),
                    patch.object(auth, "available", return_value=None),
                    patch.object(auth, "current", None), redirect_stdout(io.StringIO())):
            ctx.__enter__()
            self.addCleanup(ctx.__exit__, None, None, None)

    def create(self):
        with patch("builtins.input", return_value="https://management.example.test"), \
                patch("netbird_auth.hidden", side_effect=["private-token", "synthetic-password",
                                                          "synthetic-password"]):
            dispatch(["login", "--setup"])

    def test_vault(self):
        self.create()
        self.assertNotIn(b"private-token", self.vault.read_bytes())
        self.assertEqual(self.vault.stat().st_mode & 0o777, 0o600)
        with self.assertRaises(ValueError):
            self.create()
        with patch("netbird_auth.hidden", side_effect=AssertionError), \
                patch("netbird_inventory.fetch", return_value=[]):
            dispatch(["--non-interactive", "--vault-password-file", str(self.key), "groups"])
        self.assertEqual(auth.current.token, "private-token")
        self.assertNotIn("private-token", repr(auth.current))
        self.assertNotIn("private-token", safe_error(ValueError(auth.current.token)))

    def test_environment_rejected(self):
        with patch("netbird_auth.hidden", side_effect=AssertionError), patch("builtins.input", side_effect=AssertionError):
            for command in ("groups", "dns", "plan", "login", "apply"):
                with self.subTest(command=command), self.assertRaises(ValueError):
                    dispatch(["--non-interactive", command])

    def test_invalid_vault(self):
        self.create()
        with self.assertRaises(ValueError):
            auth.authenticate(True)
        self.key.chmod(0o644)
        with self.assertRaises(ValueError):
            auth.authenticate(True, self.key)
        self.key.chmod(0o600)
        self.key.write_text("incorrect")
        with self.assertRaisesRegex(ValueError, "Cannot unlock"):
            auth.authenticate(True, self.key)
        self.vault.write_text("api_token: private-token")
        with self.assertRaisesRegex(ValueError, "encrypted"):
            auth.authenticate(True, self.key)

    def test_separate_paths(self):
        self.create()
        with patch.dict(os.environ, NB_CONFIG_DIR=str(self.vault.parent)):
            with self.assertRaisesRegex(ValueError, "separate"):
                auth.authenticate(True, self.key)
        with patch.dict(os.environ, NB_CONFIG_DIR=str(self.root / "yaml")):
            dest = self.root / "yaml/password"
            dest.parent.mkdir()
            self.key.rename(dest)
            with self.assertRaisesRegex(ValueError, "separate"):
                auth.authenticate(True, dest)

    def test_failed_login(self):
        self.create()
        with patch("sys.argv", ["nb-toolkit", "login"]), \
                patch("netbird_auth.hidden", return_value="synthetic-password"), \
                patch("netbird_live.fetch", side_effect=OSError("denied private-token")), \
                patch("builtins.input", side_effect=AssertionError):
            with self.assertRaises(SystemExit) as failure:
                entry()
            self.assertNotIn("private-token", str(failure.exception))
            self.assertIsNone(auth.current)

    def test_login_reuse_and_logout(self):
        self.create()
        ring = Mock()
        auth.available.return_value = ring
        with patch("sys.argv", ["nb-toolkit", "login", "--idle-timeout", "10"]), \
                patch("netbird_auth.hidden", return_value="synthetic-password") as prompt, \
                patch("netbird_live.fetch", return_value=[]):
            self.assertEqual(entry(), 0)
            prompt.assert_called_once()
        data, timeout = ring.save.call_args.args
        self.assertEqual(timeout, 600)
        self.assertNotIn(b"synthetic-password", data)
        ring.read.return_value = (42, data)
        with patch("netbird_auth.hidden", side_effect=AssertionError), \
                redirect_stdout(io.StringIO()) as out:
            dispatch(["login", "--status"])
            self.assertIn("active", out.getvalue())
            self.assertNotIn("private-token", out.getvalue())
            ring.renew.assert_not_called()
            with self.assertRaises(ValueError):
                auth.authenticate(non_interactive=True)
            auth.authenticate()
            self.assertEqual(auth.current.token, "private-token")
            ring.renew.assert_called_once_with(42, 600)
            auth.current = None
            self.vault.write_bytes(self.vault.read_bytes() + b"\n")
            self.assertIsNone(auth.cached(ring, auth.profile()[0]))
            dispatch(["logout"])
            ring.clear.assert_called_once()

    def test_cache_write_denied(self):
        self.create()
        ring = Mock()
        ring.save.side_effect = OSError("denied")
        auth.available.return_value = ring
        with patch("netbird_auth.hidden", return_value="synthetic-password"), \
                patch("netbird_live.fetch", return_value=[]), patch("builtins.input", return_value="exit") as prompt:
            self.assertEqual(dispatch(["login"]), 0)
            prompt.assert_called_once()
            self.assertEqual(ring.save.call_args.args[1], 0)

    def test_explicit_shell(self):
        self.create()
        with patch("netbird_auth.hidden", return_value="synthetic-password"), \
                patch("netbird_live.fetch", return_value=[]), patch("builtins.input", return_value="exit"):
            self.assertEqual(dispatch(["login", "--shell"]), 0)
            auth.available.assert_not_called()

    def test_session(self):
        self.create()
        with patch("sys.argv", ["nb-toolkit", "login"]), \
                patch("netbird_auth.hidden", return_value="synthetic-password") as prompt, \
                patch("netbird_live.fetch", return_value=[]) as check, \
                patch("netbird_inventory.fetch", return_value=[]) as fetch, \
                patch("builtins.input", side_effect=["nb_groups", "peers", "exit"]):
            self.assertEqual(entry(), 0)
            check.assert_called_once_with("groups")
            self.assertEqual(fetch.call_count, 2)
            prompt.assert_called_once()
            self.assertIsNone(auth.current)

    def test_prompt(self):
        with patch("builtins.input", return_value="https://example.test"), \
                patch("netbird_auth.hidden", return_value="prompt-token"):
            auth.authenticate()
        self.assertEqual(auth.current.token, "prompt-token")
        self.assertFalse(self.vault.exists())

    @unittest.skipUnless(hasattr(os, "memfd_create"), "Linux Ansible controller")
    def test_local_ansible_transport(self):
        auth.current = auth.Credentials("https://example.test", "synthetic-token")
        fixture = self.root / "check.yml"
        fixture.write_text("""- hosts: localhost
  gather_facts: false
  tasks:
    - ansible.builtin.assert:
        that:
          - netbird_api_token == 'synthetic-token'
          - netbird_api_url == 'https://example.test'
      no_log: true
""")
        run = subprocess.run

        def local_only(command, check=False, **kwargs):
            command[command.index("community.ansible_netbird.synthetic")] = str(fixture)
            return run(command, check=check, **kwargs)

        log = self.root / "log"
        external_log = self.root / "external.log"
        with patch("subprocess.run", side_effect=local_only), \
                patch.dict(os.environ, ANSIBLE_LOG_PATH=str(external_log)):
            rc = playbook("synthetic", {}, log)
            self.assertEqual(rc, 0, log.read_text())
            self.assertNotIn("synthetic-token", log.read_text())
        self.assertFalse(external_log.exists())
