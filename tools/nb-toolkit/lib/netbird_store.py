"""Private local YAML versions and recoverable multi-file writes."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import uuid

try:
    import yaml
except ImportError:
    yaml = None


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encode(value):
    return json.dumps(value, sort_keys=True, allow_nan=False).encode()


def parse(text):
    if yaml is None:
        def unique(pairs):
            obj = dict(pairs)
            if len(obj) != len(pairs):
                raise ValueError("Duplicate JSON key")
            return obj

        try:
            return json.loads(text, object_pairs_hook=unique)
        except json.JSONDecodeError:
            raise ValueError("Install PyYAML for non-JSON YAML files") from None

    class Loader(yaml.SafeLoader):
        def construct_mapping(self, node, deep=False):
            value = super().construct_mapping(node, deep)
            if len(value) != len(node.value) or not all(isinstance(k, str) for k in value):
                raise ValueError("Duplicate or non-string YAML key")
            return value
    try:
        return yaml.load(text, Loader=Loader)
    except yaml.YAMLError:
        raise ValueError("Invalid YAML") from None


def render(value):
    if yaml is None:
        return json.dumps(value, indent=2) + "\n"
    return yaml.safe_dump(value, sort_keys=False, explicit_start=True)


def sync_directory(directory):
    if os.name == "posix":
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def mkdir(directory):
    if directory.exists():
        if not directory.is_dir():
            raise NotADirectoryError(directory)
    else:
        mkdir(directory.parent)
        directory.mkdir(mode=0o700, exist_ok=True)
        sync_directory(directory.parent)


def atomic(path, data):
    mkdir(path.parent)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            f.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        tmp.replace(path)
        sync_directory(path.parent)
    finally:
        tmp.unlink(missing_ok=True)


def files(root):
    if not root.is_dir():
        raise ValueError(f"Missing configuration directory {root}")
    result = {}
    for p in sorted(root.rglob("*")):
        if p.name == ".git":
            raise ValueError("Nested Git repository in configuration")
        if p.is_symlink():
            raise ValueError("Configuration symlinks are unsupported")
        if p.suffix in (".yml", ".yaml") and p.is_file():
            result[p.relative_to(root).as_posix()] = p.read_text(encoding="utf-8")
    return result


def sections(snapshot):
    values, paths = {}, {}
    for path, text in snapshot.items():
        doc = parse(text)
        if doc is None:
            continue
        if not isinstance(doc, dict):
            raise ValueError(f"Expected mapping in {path}")
        for key, value in doc.items():
            if key in paths or not key.startswith("netbird_"):
                raise ValueError(f"Duplicate or invalid section in {path}")
            paths[key] = path
            if value not in ([], {}) or key == "netbird_dns_disabled_management_groups":
                if not isinstance(value, (dict, list)):
                    raise ValueError(f"Invalid section {key}")
                values[key] = value
    return values, paths


def outside_git(path):
    if not path.is_absolute():
        raise ValueError("Use absolute paths")
    path = path.resolve()
    if any((p / ".git").exists() or p.name == ".git" for p in (path, *path.parents)):
        raise ValueError("Keep configuration and deployment state outside Git")
    return path


class Store:
    def __init__(self, root, state):
        self.root, self.state = outside_git(root), outside_git(state)
        if self.root == self.state or self.root in self.state.parents or self.state in self.root.parents:
            raise ValueError("Use separate configuration and state directories")
        mkdir(self.state)
        if os.name == "posix":
            if self.state.stat().st_uid != os.getuid():
                raise ValueError("State directory must belong to the current user")
            self.state.chmod(0o700)
        self.versions = self.state / "versions"
        self.journal = self.state / "pending.json"

    def save(self, kind, snapshot, **metadata):
        key = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + uuid.uuid4().hex[:10]
        folder = self.versions / key
        mkdir(self.versions)
        folder.mkdir(mode=0o700)
        sync_directory(self.versions)
        data = encode(dict(config=snapshot, root=str(self.root), **metadata))
        atomic(folder / "snapshot.json", data)
        atomic(folder / "history.json", encode(dict(id=key, kind=kind, status="started",
                                                    sha256=digest(data))))
        return folder

    def finish(self, folder, status, **details):
        path = folder / "history.json"
        row = json.loads(path.read_bytes())
        atomic(path, encode(dict(row, status=status, **details)))

    def snapshot(self, key):
        if not re.fullmatch(r"\d{8}T\d{6}Z-[0-9a-f]{10}", key):
            raise ValueError("Invalid version ID")
        folder = self.versions / key
        data = (folder / "snapshot.json").read_bytes()
        if digest(data) != json.loads((folder / "history.json").read_bytes())["sha256"]:
            raise ValueError("Version integrity check failed")
        value = json.loads(data)
        if value["root"] != str(self.root):
            raise ValueError("Version belongs to a different configuration directory")
        return value

    def load(self, key):
        value = self.snapshot(key)
        if "bulk" in value:
            raise ValueError("Expected a YAML version")
        return value["config"]

    def write(self, snapshot, names):
        for name in names:
            path = self.root / name
            if path.resolve() != path or self.root not in path.resolve().parents or path.suffix not in (".yaml", ".yml"):
                raise ValueError("Unsafe version path")
            if name in snapshot:
                atomic(path, snapshot[name].encode())
            else:
                if path.exists():
                    path.unlink()
                    sync_directory(path.parent)

    def recover(self):
        if self.journal.exists():
            pending = json.loads(self.journal.read_bytes())
            old = self.load(pending["id"])
            current = files(self.root)
            for name, expected in pending["changes"].items():
                if current.get(name) != old.get(name) and digest(encode(current.get(name))) != expected:
                    raise ValueError("Manual edit during interrupted write. Inspect pending.json")
            self.write(old, pending["changes"])
            self.finish(self.versions / pending["id"], "rolled-back")
            self.journal.unlink()
            sync_directory(self.state)

    def commit(self, kind, before, after):
        sections(after)
        changes = {p: digest(encode(after.get(p))) for p in set(before) | set(after)
                   if before.get(p) != after.get(p)}
        if not changes:
            return None
        if files(self.root) != before:
            raise ValueError("Configuration changed during editing")
        folder = self.save(kind, before)
        atomic(self.journal, encode(dict(id=folder.name, changes=changes)))
        try:
            self.write(after, changes)
            if files(self.root) != after:
                raise ValueError("Write verification failed")
            self.finish(folder, "saved")
            self.journal.unlink()
            sync_directory(self.state)
        except BaseException as original:
            try:
                self.recover()
            except BaseException as recovery:
                original.recovery_error = recovery
            raise
        return folder.name
