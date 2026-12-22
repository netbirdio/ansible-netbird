"""Replay a dump with the same readers as live inventory, without credentials."""
from copy import deepcopy
import json
import os
import sys
from urllib.parse import unquote

import netbird_bulk as bulk
import netbird_deploy as deploy
from netbird_inventory import inventory
from netbird_store import files, outside_git


class Snapshot:
    def __init__(self, path):
        self.path = path
        self.doc = json.loads(path.read_bytes())
        version = self.doc.get("schema_version") if isinstance(self.doc, dict) else None
        if (not isinstance(version, int) or isinstance(version, bool) or version != 1
                or self.doc.get("complete") is not True or self.doc.get("errors") != []
                or not isinstance(self.doc.get("data"), dict)):
            raise ValueError("Expected a complete schema 1 dump without errors")
        self.data = self.doc["data"]

    def one(self, kind, identifier):
        rows = [row for row in self.data[kind] if row["id"] == identifier]
        if len(rows) != 1:
            raise ValueError(f"Expected one {kind} entry for {identifier}")
        return rows[0]

    def __call__(self, path):
        # read_sections normalizes its inputs in place. Keep the dump in API form.
        parts = path.split("/")
        if len(parts) == 3 and parts[0] == "networks":
            network = self.one("networks", unquote(parts[1]))
            value = network.get(parts[2] + "_details")
        else:
            value = self.data.get(path.replace("/", "_").replace("-", "_"))
        if path == "agent-network/settings" and "agent_network_settings" not in self.data:
            raise ValueError("Missing agent-network/settings. Capture a fresh dump with nb-toolkit 0.0.8.2 or later")
        if path in ("dns/settings", "agent-network/settings"):
            valid = isinstance(value, dict)
        else:
            valid = isinstance(value, list) and all(isinstance(v, dict) for v in value)
        if not valid:
            raise ValueError(f"Missing or invalid snapshot endpoint: {path}")
        return deepcopy(value)

    def save(self, steps, path):
        if path.suffix != ".json":
            raise ValueError("Use a new .json file outside Git")
        outside_git(path.absolute())
        for step in steps:
            row = self.one(step["kind"], step["id"])
            if step["kind"] == "peers":
                row.update(step["after"])
                for group in self.data["groups"]:
                    for member in group.get("peers") or []:
                        if isinstance(member, dict) and member["id"] == row["id"]:
                            member.update(name=row["name"], ip=row["ip"])
            else:
                added = set(step["after"]["peers"]) - set(step["before"]["peers"])
                members = list(row.get("peers") or [])
                for pid in sorted(added):
                    peer = self.one("peers", pid)
                    members.append(dict(id=pid, name=peer["name"], ip=peer["ip"]))
                    groups = peer.get("groups") or []
                    if not any((g.get("id") if isinstance(g, dict) else g) == row["id"] for g in groups):
                        groups.append(dict(id=row["id"], name=row["name"]))
                    peer["groups"] = groups
                row.update(peers=members, peers_count=len(members))
        self.doc["simulated"] = True
        payload = json.dumps(self.doc, indent=2, allow_nan=False)
        with open(path, "x", encoding="utf-8", opener=lambda name, flags: os.open(name, flags, 0o600)) as output:
            output.write(payload + "\n")


def simulate(args, config, state):
    snapshot = Snapshot(args.file)
    if snapshot.doc.get("simulated"):
        print("Simulated snapshot", file=sys.stderr)
    try:
        if args.command == "plan":
            if (state / "pending.json").exists():
                raise ValueError("Interrupted local edit. Check the YAML before planning")
            result = deploy.plan(None, files(outside_git(config)), offline=snapshot)[0]
            result.update(cached=False, age_seconds=0)
            if args.json:
                print(json.dumps(deploy.public_plan(result)))
            else:
                deploy.show(result)
        elif args.command in ("bulk-peers", "set-peer"):
            batch = bulk.plan(args, snapshot)
            bulk.show(batch, offline=True)
            if args.save_as:
                if state.resolve() in args.save_as.resolve().parents:
                    raise ValueError("Save simulations outside deployment state")
                snapshot.save(batch["steps"], args.save_as)
                print("Saved simulated snapshot", args.save_as)
        elif args.command in ("peers", "peer", "groups", "networks", "policies", "audit"):
            if args.command == "audit":
                for endpoint in ("accounts", "policies", "peers", "users", "setup-keys"):
                    snapshot(endpoint)
            return inventory(args, snapshot)
        else:
            raise ValueError("Command unavailable offline")
    except (KeyError, AttributeError, TypeError, IndexError) as error:
        raise ValueError(f"Incomplete or malformed snapshot or YAML: {error}") from None
    return 0
