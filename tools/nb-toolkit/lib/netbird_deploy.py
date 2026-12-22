"""Plan from live reads, confirm a stable delta, apply once and verify independently."""
import json
import os
import netbird_auth as auth
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import time

from netbird_compare import difference, identity, indexed
from netbird_delta import api_list, verify_export
from netbird_live import ENDPOINTS, agent_settings, read_sections
from netbird_edit import KINDS
from netbird_store import atomic, digest, encode, files, parse, render, sections

LIB = Path(__file__).resolve().parent
SELECTION = "netbird_dns_disabled_management_groups"


def playbook(name, options, log):
    # Ansible resolves extra-vars paths, so use an encrypted file and pass
    # only its one-use password through an inherited Linux file descriptor.
    password = secrets.token_hex(32).encode()
    token = auth.current.token
    variables = dict(options, netbird_api_url=auth.current.url, netbird_api_token=token,
                     netbird_validate_certs=True, ansible_python_interpreter=sys.executable)
    with tempfile.TemporaryDirectory(dir=log.parent) as tmp:
        vault = Path(tmp) / "vars.vault"
        vault.write_bytes(auth.encrypt(variables, password))
        with os.fdopen(os.memfd_create("vault"), "wb") as key:
            os.fchmod(key.fileno(), 0o600)
            key.write(password)
            key.flush()
            command = ["ansible-playbook", "-i", "localhost,", "-c", "local",
                       "community.ansible_netbird." + name, "-e", "@" + str(vault),
                       "--vault-password-file", f"/proc/self/fd/{key.fileno()}"]
            # Older Ansible releases interpret an empty log path as the cwd.
            result = subprocess.run(command, pass_fds=(key.fileno(),), stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, env=dict(os.environ, ANSIBLE_LOG_PATH=os.devnull), check=False)
        log.write_bytes(result.stdout.replace(token.encode(), b"[redacted]"))
        return result.returncode


# configure loads these locations regardless of the user's source layout.
DESTINATIONS = dict(KINDS.values())
DESTINATIONS.update({
    "netbird_settings": "settings.yml",
    "netbird_posture_checks": "access_control/posture_checks.yml",
    SELECTION: "dns/settings.yml",
    "netbird_setup_keys": "setup_keys.yml",
    "netbird_services": "services.yml",
    "netbird_service_domains": "services.yml",
    **{"netbird_an_" + key: "agent_network.yml" for key in
       ("settings", "providers", "guardrails", "policies", "budget_rules")},
})


def observe(store, desired, full):
    if not full and desired.keys() <= ENDPOINTS.keys():
        return "api", read_sections(desired)
    with tempfile.TemporaryDirectory(dir=store.state) as tmp:
        root = Path(tmp)
        if playbook("export_netbird_config", {"export_dir": str(root)}, store.state / "export.log"):
            raise ValueError("Export failed. Check export.log in the state directory")
        exported = {}
        for path, text in files(root).items():
            # The collection also saves raw API responses for debugging.
            if path.startswith("raw/"):
                continue
            doc = parse(text)
            if doc is None:
                continue
            if not isinstance(doc, dict):
                raise ValueError(f"Expected mapping in {path}")
            if exported.keys() & doc.keys():
                raise ValueError("Duplicate exported section")
            exported.update(doc)
        api_list.cache_clear()
        if "netbird_an_settings" in desired:
            exported["netbird_an_settings"] = agent_settings(desired["netbird_an_settings"], api_list)
        return "export", {k: verify_export(k, v, exported[k]) for k, v in desired.items()}


def include_policy_dependencies(wanted, delta):
    """Configure preflight builds its agent-network maps from declarations only."""
    doc = delta.get("agent_network.yml", {})
    policies = doc.get("netbird_an_policies", [])
    included = []
    for field, section in (("destination_provider_ids", "netbird_an_providers"),
                           ("guardrail_ids", "netbird_an_guardrails")):
        required = {ref for policy in policies if policy.get("state") != "absent"
                    for ref in policy.get(field) or []}
        if not required:
            continue
        declared = indexed(wanted.get(section, []))
        pending = indexed(doc.get(section, []))
        for name in sorted(required):
            item = declared.get(name)
            if not item or item.get("state") == "absent":
                raise ValueError(f"Missing active declaration in {section}: {name}")
            if name in pending:
                continue
            if redact(item) != item or item.get("update_api_key"):
                raise ValueError(f"Manage sensitive dependency separately: {section} {name}")
            doc.setdefault(section, []).append(item)
            included.append(dict(section=section, name=name))
    return included


def plan(store, snapshot, full=False, *, offline=None):
    wanted, paths = sections(snapshot)
    if not wanted:
        raise ValueError("No managed configuration")
    unknown = wanted.keys() - DESTINATIONS.keys()
    if unknown:
        raise ValueError("No configure destination for " + ", ".join(sorted(unknown)))
    if offline is None:
        source, live = observe(store, wanted, full)
        target = auth.current.url
    else:
        source, live = "snapshot", read_sections(wanted, get=offline)
        target = str(offline.path)
    delta = {p: {} for p in ("settings.yml", "networks.yml", "access_control/groups.yml", "dns/settings.yml")}
    changes = []
    for key, value in wanted.items():
        current = live[key]
        patch, labels = difference(key, value, current)
        if not labels:
            continue
        delta.setdefault(DESTINATIONS[key], {})[key] = patch
        if key == SELECTION:
            pairs = [(key, current, value, "update")]
        elif isinstance(value, dict):
            pairs = [(k, current.get(k), v, "update") for k, v in patch.items()]
        else:
            existing = indexed(current, key)
            pairs = [(identity(item, key), existing.get(identity(item, key)), item, label.split()[0])
                     for item, label in zip(patch, labels)]
        for name, before, after, action in pairs:
            changes.append(dict(section=key, file=paths[key], action=action, name=name,
                                before=before, desired=after))
    dependencies = include_policy_dependencies(wanted, delta)
    return dict(schema=1, source=source, target=target, dependencies=dependencies,
                config_sha256=digest(encode(snapshot)), pending=bool(changes),
                count=len(changes), changes=changes), delta, live


def preview(store, fresh, full):
    snapshot = files(store.root)
    code = [digest(p.read_bytes()) for p in sorted(LIB.glob("netbird*")) if p.is_file()]
    key = digest(encode([code, snapshot, auth.current.url, auth.current.token]))
    cache = store.state / "preview.json"
    if fresh or full:
        cache.unlink(missing_ok=True)
    if cache.exists():
        saved = json.loads(cache.read_bytes())
        age = time.time() - saved["time"]
        if saved["key"] == key and 0 <= age < 300:
            return dict(saved["plan"], cached=True, age_seconds=int(age))
    result = plan(store, snapshot, full)[0]
    if not full:
        atomic(cache, encode(dict(key=key, time=time.time(), plan=result)))
    return dict(result, cached=False, age_seconds=0)


def sensitive(name):
    name = name.lower()
    return name == "key" or name.endswith("_key") or any(
        word in name for word in ("password", "secret", "token", "credential"))


def redact(value):
    if isinstance(value, dict):
        return {k: "[redacted]" if sensitive(k) else redact(v) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    return value


def public_plan(plan):
    changes = []
    for change in plan["changes"]:
        entry = redact(change)
        if change["section"].endswith("_settings") and sensitive(change["name"]):
            entry.update(before="[redacted]", desired="[redacted]")
        changes.append(entry)
    return dict(plan, changes=changes)


def show(result):
    result = public_plan(result)
    if result.get("cached"):
        print(f"Saved preview ({result['age_seconds']}s old)")
    print("Target", result["target"], "via", result["source"])
    for change in result["changes"]:
        print(change["file"], change["action"], json.dumps(change["name"]))
        before, after = change["before"], change["desired"]
        if isinstance(before, dict) and isinstance(after, dict) and change["action"] == "update":
            before = {k: before.get(k) for k in after if k != "state"}
        print("  snapshot" if result["source"] == "snapshot" else "  live", json.dumps(before))
        print("  desired", json.dumps(after))
    for dep in result.get("dependencies", []):
        print("Unchanged dependency", dep["section"], json.dumps(dep["name"]))
    print("Configuration changes pending:", "YES" if result["pending"] else "NO", result["count"])


def apply(store):
    cache = store.state / "preview.json"
    cache.unlink(missing_ok=True)
    while True:
        snapshot = files(store.root)
        review = plan(store, snapshot)[0]
        show(review)
        if not review["pending"]:
            return 0
        if any(a["desired"] != b["desired"] for a, b in
               zip(review["changes"], public_plan(review)["changes"])):
            raise ValueError("Plan contains redacted fields. Review and manage these separately.")
        if input("Type APPLY to approve these changes: ") != "APPLY":
            return 1
        if snapshot != files(store.root):
            print("YAML changed. Reviewing again.")
            continue
        checked, delta, live = plan(store, snapshot)
        if encode(checked) == encode(review) and files(store.root) == snapshot:
            break
        print("Live state or YAML changed. Reviewing again.")

    folder = store.save("apply", snapshot, plan=checked, live=live)
    print("Pre-apply version", folder.name, flush=True)
    status = "interrupted"
    try:
        for path, doc in delta.items():
            atomic(folder / "delta" / path, render(doc).encode())
        if files(store.root) != snapshot:
            status = "aborted"
            raise ValueError("Configuration changed before deployment")
        rc = playbook("configure_netbird", dict(config_dir=str(folder / "delta"),
                                                commit=True, strict=False), folder / "apply.log")
        status = "verification-error" if not rc else "apply-failed"
        post = plan(store, snapshot)[0]
        atomic(folder / "verification.json", encode(post))
        if rc or post["pending"] or files(store.root) != snapshot:
            if not rc:
                status = "drift" if post["pending"] else "local-change"
            show(post)
            print("Deployment incomplete", status, folder)
            return 1
        status = "verified"
        print("Verified. No managed changes remain.")
        return 0
    finally:
        store.finish(folder, status, target=checked["target"], count=checked["count"])
