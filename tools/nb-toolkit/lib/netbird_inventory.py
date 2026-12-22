"""Inventory, audit and peer administration using the controller's Python."""
from collections import Counter
from ipaddress import IPv4Address
import json
import os
import netbird_auth as auth
from pathlib import Path
import tempfile
from urllib.request import Request, build_opener

from netbird_deploy import playbook
from netbird_dns import policy_ports
from netbird_live import NoRedirect, object_path, fetch, read_sections
from netbird_snapshot import collect
from netbird_store import outside_git


def names(values):
    return ", ".join(str(v.get("name", v.get("id"))) if isinstance(v, dict) else str(v)
                     for v in values or [])


def table(header, rows):
    text = [header.split()] + [[str(x).replace("\n", " ") for x in row] for row in rows]
    widths = [max(map(len, col)) for col in zip(*text)]
    for row in text:
        print("  ".join(x.ljust(w) for w, x in zip(widths, row)).rstrip())


def audit(data):
    for account in data.get("accounts") or []:
        settings = account["settings"]
        for flag, risk in [("local_mfa_enabled", False), ("peer_expose_enabled", True),
                           ("groups_propagation_enabled", True)]:
            if settings.get(flag) is risk:
                print("Review account", flag, risk)
    for policy in data.get("policies") or []:
        for rule in policy.get("rules") or []:
            if not policy.get("enabled") or not rule.get("enabled"):
                continue
            protocol = rule.get("protocol")
            any_group = any("All" in names(rule.get(k)).split(", ") for k in ("sources", "destinations"))
            if any_group or protocol == "all" or (protocol in ("tcp", "udp") and
                                                  not rule.get("ports") and not rule.get("port_ranges")):
                print("Review broad access", policy["name"], rule["name"])
    peers = data.get("peers") or []
    for ip, count in Counter(p.get("ip") for p in peers).items():
        if ip and count > 1:
            print("Duplicate address", ip)
    for peer in peers:
        flags = peer.get("local_flags") or {}
        if peer.get("ssh_enabled") or any(flags.get(k) for k in (
                "disable_firewall", "remote_jobs_allowed", "server_ssh_allowed", "server_vnc_allowed")):
            print("Review access and firewall", peer["name"])
    for user in data.get("users") or []:
        if user.get("role") in ("admin", "owner") or user.get("auto_groups"):
            print("Review user", user["id"], user.get("role"))
    for key in data.get("setup_keys") or []:
        if key.get("valid"):
            print("Review valid setup key", key["name"])


def object_request(kind, identifier, body=None):
    path = object_path(kind, {"id": identifier})
    req = Request(auth.current.url + "/api/" + path,
                  headers={"Authorization": "Token " + auth.current.token,
                           "Content-Type": "application/json"},
                  data=None if body is None else json.dumps(body).encode(),
                  method="GET" if body is None else "PUT")
    with build_opener(NoRedirect).open(req, timeout=15) as response:
        result = json.load(response)
        if result["id"] != identifier:
            raise ValueError("Unexpected object ID")
        return result


def unique_id(kind, field, value, offline=None):
    matches = [item["id"] for item in (offline or fetch)(kind) if item[field] == value]
    if len(matches) != 1:
        raise ValueError(f"Expected exactly one match in {kind} for {field}={value}")
    return matches[0]


GROUP_WARNING = ("Group writes replace the full membership and resources. "
                 "Pause other writers until verification finishes.")


def group_body(identifier, offline=None):
    group = offline.one("groups", identifier) if offline else object_request("groups", identifier)
    body = {"name": group["name"]}
    for key in ("peers", "resources"):
        items = group.get(key) or []
        count = group.get(key + "_count")
        if (key not in group and count != 0) or (count is not None and count != len(items)):
            raise ValueError("Incomplete group membership or resources")
        if key == "peers":
            body[key] = sorted(p["id"] if isinstance(p, dict) else p for p in items)
        else:
            body[key] = sorted(({"id": r["id"], "type": r["type"]} for r in items),
                               key=lambda r: (r["id"], r["type"]))
    return body


def read_group(name, offline=None):
    gid = unique_id("groups", "name", name, offline)
    group = group_body(gid, offline)
    if group["name"] != name:
        raise ValueError("Group changed")
    return gid, group


def selected_ids(args, offline=None):
    members = set(read_group(args.filter_group, offline)[1]["peers"])
    if args.exclude:
        members.difference_update(read_group(args.exclude, offline)[1]["peers"])
    return members


def check_membership(args, identifier, offline=None):
    name = getattr(args, "filter_group", None)
    if name and identifier not in selected_ids(args, offline):
        raise ValueError("Peer does not match group filter")


def peer_command(args, offline=None):
    address = getattr(args, "a", None)
    identifier = unique_id("peers", "ip", str(IPv4Address(address)), offline) if address else args.id
    check_membership(args, identifier, offline)
    current = offline.one("peers", identifier) if offline else object_request("peers", identifier)
    if address and current["ip"] != address:
        raise ValueError("Peer address changed")
    if args.command == "set-peer" and offline is None:
        current = update_peer(args, current)
    print(json.dumps(current, indent=2))
    return 0


def peer_body(current):
    keys = ("name", "ip", "ssh_enabled", "login_expiration_enabled", "inactivity_expiration_enabled")
    return {key: current[key] for key in keys}


def desired_peer(args, current, offline=None):
    body = peer_body(current)
    if args.ip is not None:
        body["ip"] = str(IPv4Address(args.ip))
    if args.name is not None:
        body["name"] = args.name
    if getattr(args, "login_expiration", None) is not None:
        body["login_expiration_enabled"] = args.login_expiration == "true"
    changes = [key for key in body if current[key] != body[key]]
    unique = {"ip", "name"}.intersection(changes)
    if unique and any(p["id"] != args.id and any(p[k] == body[k] for k in unique)
                      for p in (offline or fetch)("peers")):
        raise ValueError("Peer name or IP already in use")

    return body, changes


def update_peer(args, current):
    body, changes = desired_peer(args, current)
    group = getattr(args, "group", None)
    add = False
    if group:
        gid, before = read_group(group)
        add = args.id not in before["peers"]
    if not changes and not add:
        print("No changes")
        return current

    print("Live peer", args.id, current["name"], current["ip"], "on", auth.current.url)
    for key in changes:
        print(key, current[key], "->", body[key])
    if add:
        print("Add to group", group, gid)
        print(GROUP_WARNING)
        if changes:
            print("Separate writes. Peer settings may persist if group addition fails.")
    if getattr(args, "check", False):
        return current
    if input("Type APPLY to change this peer: ") != "APPLY":
        raise ValueError("Cancelled")
    check_membership(args, args.id)
    if object_request("peers", args.id) != current or (group and group_body(gid) != before):
        raise ValueError("Peer or group changed")
    if changes:
        object_request("peers", args.id, body)
        current = object_request("peers", args.id)
        if any(current.get(k) != v for k, v in body.items()):
            raise ValueError("Peer update unverified")
        print("Peer settings verified")
    if add:
        if changes and group_body(gid) != before:
            raise ValueError("Group changed after peer update")
        desired = dict(before, peers=sorted(before["peers"] + [args.id]))
        object_request("groups", gid, desired)
        if group_body(gid) != desired:
            raise ValueError("Group update unverified")
        print("Group matches the requested membership and resources on reread.")
        current = object_request("peers", args.id)
    return current


def inventory(args, offline=None):
    cmd = args.command
    if cmd in ("peer", "set-peer"):
        return peer_command(args, offline)
    if cmd in ("dump", "audit"):
        doc = offline.doc if offline else collect("full" if cmd == "dump" else "audit")
        if cmd == "dump":
            print(json.dumps(doc, indent=2, allow_nan=False))
        else:
            audit(doc["data"])
            for failure in doc["errors"]:
                print("UNVERIFIED:", failure["endpoint"], failure["error"])
            print("Failed or unverified sections:", len(doc["errors"]))
        return 0 if doc["complete"] else 2
    if cmd == "export":
        base = Path(os.getenv("XDG_STATE_HOME") or Path.home() / ".local/state")
        root = outside_git(base / "netbird-ansible" / "backups")
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        folder = Path(tempfile.mkdtemp(prefix="export-", dir=root))
        print(folder)
        return playbook("export_netbird_config", {"export_dir": str(folder)},
                        root / (folder.name + ".log"))
    if cmd == "peers":
        members = selected_ids(args, offline) if args.filter_group else None
        table("IP_ADDRESS PEER_NAME CONNECTED PEER_ID GROUPS",
              [(p["ip"], p["name"], p["connected"], p["id"], names(p.get("groups")))
               for p in sorted((offline or fetch)(cmd), key=lambda p: IPv4Address(p["ip"])) if members is None or p["id"] in members])
    elif cmd == "groups":
        table("GROUP_NAME GROUP_ID PEERS RESOURCES MEMBERS",
              [(g["name"], g["id"], g.get("peers_count", len(g.get("peers") or [])),
                g.get("resources_count", len(g.get("resources") or [])), names(g.get("peers")))
               for g in (offline or fetch)(cmd)])
    elif cmd == "policies":
        rows = read_sections({"netbird_policies": []}, get=offline or fetch)["netbird_policies"]
        table("POLICY POLICY_ID RULE ACTIVE SOURCE DESTINATION PROTO PORTS DIR ACTION",
              [(p["name"], p["id"], r["name"], p["enabled"] and r["enabled"], names(r.get("sources")),
                names(r.get("destinations")), r["protocol"], ", ".join(policy_ports(r)) or "ANY",
                "<->" if r.get("bidirectional") else "->", r["action"]) for p in rows for r in p["rules"]])
    elif cmd == "networks":
        rows = read_sections({"netbird_networks": []}, get=offline or fetch, all_networks=True)["netbird_networks"]
        table("NETWORK NETWORK_ID ROUTERS RESOURCES",
              [(n["name"], n["id"], len(n["routers"]), len(n["resources"])) for n in rows])
        table("NETWORK ROUTER_ID ENABLED MASQUERADE METRIC PEER PEER_GROUPS",
              [(n["name"], r["id"], r["enabled"], r["masquerade"], r["metric"], r.get("peer") or "-",
                names(r.get("peer_groups"))) for n in rows for r in n["routers"]])
        table("NETWORK RESOURCE RESOURCE_ID ADDRESS TYPE ENABLED GROUPS",
              [(n["name"], r["name"], r["id"], r["address"], r["type"], r["enabled"], names(r.get("groups")))
               for n in rows for r in n["resources"]])
    return 0
