"""Controller credentials. Only explicit login can populate an isolated session keyring."""
from dataclasses import dataclass, field
import getpass
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import warnings

from netbird_keyring import available
from netbird_store import outside_git, parse


@dataclass(frozen=True)
class Credentials:
    url: str
    token: str = field(repr=False)

    def __post_init__(self):
        if not isinstance(self.url, str) or not re.fullmatch(r"https://[a-zA-Z0-9.-]+(:[0-9]+)?", self.url):
            raise ValueError("Use an HTTPS management origin without /api or a trailing slash")
        if not isinstance(self.token, str) or not re.fullmatch(r"[!-~]+", self.token):
            raise ValueError("Invalid or empty API token")


current = None


def directory():
    base = Path(os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config")
    root = outside_git(base / "nb-toolkit")
    check_location(root)
    return root


def check_location(root):
    base = Path(os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config")
    config = Path(os.getenv("NB_CONFIG_DIR") or base / "netbird-ansible").resolve()
    state = (Path(os.getenv("XDG_STATE_HOME") or Path.home() / ".local/state") / "netbird-ansible").resolve()
    for other in (config, state):
        if root == other or other in root.parents or root in other.parents:
            raise ValueError("Keep credentials separate from YAML and state")


def private(path):
    if path.is_symlink() or not path.is_absolute():
        raise ValueError("Use an absolute path to a private file without symlinks")
    check_location(path.resolve())
    info = outside_git(path).stat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError(f"Expected an owner-only regular file (0600) at {path}")
    return path.read_bytes()


def hidden(prompt):
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return getpass.getpass(prompt)
        except getpass.GetPassWarning:
            raise ValueError("A terminal with hidden input is required") from None


def encrypt(data, password):
    from ansible.parsing.vault import VaultLib, VaultSecret
    return VaultLib().encrypt(json.dumps(data).encode(), VaultSecret(password))


def setup():
    root = directory()
    path = root / "credentials.vault"
    if os.path.lexists(path):
        raise ValueError("Vault already exists. Use ansible-vault edit or move it aside first.")
    url = input("HTTPS management origin: ").strip().rstrip("/")
    creds = Credentials(url, hidden("NetBird API token: "))
    password = hidden("New Vault password: ")
    if not password or password != password.strip() or password != hidden("Confirm Vault password: "):
        raise ValueError("Vault passwords must match and have no leading or trailing spaces")
    data = encrypt(dict(api_url=creds.url, api_token=creds.token), password.encode())
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.stat().st_uid != os.getuid() or root.stat().st_mode & 0o077:
        raise ValueError(f"Expected a private credential directory (0700) at {root}")
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
        stream.write(data)
    print("Created", path)


def unlock(data, password):
    from ansible.parsing.vault import VaultLib, VaultSecret
    from ansible.errors import AnsibleError
    try:
        raw = VaultLib([("default", VaultSecret(password))]).decrypt(data)
        doc = parse(raw.decode())
        return Credentials(doc["api_url"], doc["api_token"])
    except (AnsibleError, ValueError, TypeError, KeyError):
        raise ValueError("Cannot unlock credentials. Check Vault password and encrypted fields.") from None


def profile():
    vault = directory() / "credentials.vault"
    data = private(vault) if os.path.lexists(vault) else b""
    if not data.startswith(b"$ANSIBLE_VAULT;") and os.path.lexists(vault):
        raise ValueError("Expected an Ansible Vault encrypted file")
    # Never reuse credentials after changing the Vault or controller profile.
    return hashlib.sha256(os.fsencode(vault) + b"\0" + data).hexdigest(), data


def cached(ring, fingerprint, refresh=False):
    if ring is None:
        return None
    try:
        item = ring.read()
        if item is None:
            return None
        key, data = item
        record = json.loads(data)
        if record["profile"] != fingerprint:
            return None
        creds = Credentials(record["url"], record["token"])
        seconds = record["idle"]
        if not isinstance(seconds, int) or not 0 <= seconds <= 4294967295:
            return None
        if seconds and refresh:
            ring.renew(key, seconds)
        return creds, seconds
    except (OSError, ValueError, TypeError, KeyError):
        return None


def remember(ring, fingerprint, seconds):
    data = dict(profile=fingerprint, url=current.url, token=current.token,
                idle=seconds)
    ring.save(json.dumps(data).encode(), seconds)


def status():
    ring = available()
    fingerprint, data = profile()
    saved = cached(ring, fingerprint)
    print("Linux session keyring:", "available" if ring else "unavailable (prompt fallback)")
    print("Vault:", "encrypted" if data else "not configured")
    print("Cached authentication:", "active" if saved else "inactive")
    if saved:
        print("Idle timeout:", f"{saved[1] // 60} minutes" if saved[1] else "disabled")


def authenticate(non_interactive=False, password_file=None, use_cache=True):
    global current
    if current is not None:
        return
    fingerprint, data = profile()
    if use_cache and not non_interactive and not password_file:
        saved = cached(available(), fingerprint, refresh=True)
        if saved:
            current = saved[0]
            return fingerprint
    if data:
        if password_file:
            if directory() in password_file.resolve().parents:
                raise ValueError("Keep the password file outside the credential directory")
            password = private(password_file).rstrip(b"\r\n")
        elif non_interactive:
            raise ValueError("Non-interactive access requires --vault-password-file")
        else:
            password = hidden("Vault password: ").encode()
        if not password.strip():
            raise ValueError("Empty Vault password")
        current = unlock(data, password)
    else:
        if non_interactive or password_file:
            raise ValueError("No encrypted credentials. Run nb_login --setup first.")
        url = input("HTTPS management origin: ").strip().rstrip("/")
        current = Credentials(url, hidden("NetBird API token: "))
    return fingerprint
