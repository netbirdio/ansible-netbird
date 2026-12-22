"""Synthetic kernel checks in disposable child sessions only."""
import subprocess
import sys
import unittest
from unittest.mock import patch

import netbird_keyring as keys


class Keyring(unittest.TestCase):
    def test_optional_library(self):
        with patch("netbird_keyring.SessionRing", side_effect=OSError("unavailable")):
            self.assertIsNone(keys.available())

    def test_reject_shared_user_session(self):
        with patch("ctypes.CDLL") as lib:
            lib.return_value.keyctl_get_keyring_ID.return_value = 123
            self.assertIsNone(keys.available())
            lib.return_value.add_key.assert_not_called()

    @unittest.skipUnless(sys.platform == "linux", "Linux session keyrings")
    def test_real_login_keys(self):
        # A child joins a fresh, anonymous ring. Never modify the test runner's.
        code = """
import ctypes, subprocess, sys, time
from netbird_keyring import SessionRing
try:
    lib = ctypes.CDLL("libkeyutils.so.1")
    if lib.keyctl_join_session_keyring(None) < 0:
        sys.exit(77)
except (OSError, AttributeError):
    sys.exit(77)
ring = SessionRing()
assert ring.read() is None
ring.save(b'synthetic', 0)
child = '''
import ctypes
from netbird_keyring import SessionRing
assert SessionRing().read()[1] == b"synthetic"
assert ctypes.CDLL("libkeyutils.so.1").keyctl_join_session_keyring(None) > 0
assert SessionRing().read() is None
'''
subprocess.run([sys.executable, "-B", "-c", child], check=True)
assert ring.read()[1] == b'synthetic'
ring.clear()
assert ring.read() is None
ring.save(b'new', 1)
assert ring.read()[1] == b'new'
time.sleep(2)
assert ring.read() is None
"""
        result = subprocess.run([sys.executable, "-B", "-c", code], check=False)
        if result.returncode == 77:
            self.skipTest("Isolated kernel keyrings unavailable")
        self.assertEqual(result.returncode, 0)
