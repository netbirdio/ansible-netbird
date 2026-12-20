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


def peer_command(args):
    path = object_path("peers", {"id": args.id})
    url = auth.current.url + "/api/" + path

    def request(body=None):
        req = Request(url, headers={"Authorization": "Token " + auth.current.token,
                                    "Content-Type": "application/json"},
                      method="GET" if body is None else "PUT",
                      data=None if body is None else json.dumps(body).encode())
        with build_opener(NoRedirect).open(req, timeout=15) as response:
            result = json.load(response)
            if result["id"] != args.id:
                raise ValueError("Unexpected peer ID")
            return result

    current = request()
    if args.command == "set-peer":
        ip, name = str(IPv4Address(args.ip)), args.name or current["name"]
        if any(p["id"] != args.id and (p["ip"] == ip or p["name"] == name) for p in fetch("peers")):
            raise ValueError("Peer name or IP already in use")
        body = {k: current[k] for k in ("ssh_enabled", "login_expiration_enabled",
                                         "inactivity_expiration_enabled")}
        body.update(name=name, ip=ip)
        print("Peer", args.id, "on", auth.current.url, "->", name, ip)
        if input("Type APPLY to change this peer: ") != "APPLY" or request() != current:
            raise ValueError("Cancelled or peer changed")
        request(body)
        current = request()
        if any(current.get(k) != v for k, v in body.items()):
            raise ValueError("Peer update unverified")
    print(json.dumps(current, indent=2))
    return 0


def inventory(args):
    cmd = args.command
    if cmd in ("peer", "set-peer"):
        return peer_command(args)
    if cmd in ("dump", "audit"):
        doc = collect()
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
        table("IP_ADDRESS PEER_NAME CONNECTED PEER_ID GROUPS",
              [(p["ip"], p["name"], p["connected"], p["id"], names(p.get("groups")))
               for p in sorted(fetch(cmd), key=lambda p: IPv4Address(p["ip"]))])
    elif cmd == "groups":
        table("GROUP_NAME GROUP_ID PEERS RESOURCES MEMBERS",
              [(g["name"], g["id"], g.get("peers_count", len(g.get("peers") or [])),
                g.get("resources_count", len(g.get("resources") or [])), names(g.get("peers")))
               for g in fetch(cmd)])
    elif cmd == "policies":
        rows = read_sections({"netbird_policies": []})["netbird_policies"]
        table("POLICY POLICY_ID RULE ACTIVE SOURCE DESTINATION PROTO PORTS DIR ACTION",
              [(p["name"], p["id"], r["name"], p["enabled"] and r["enabled"], names(r.get("sources")),
                names(r.get("destinations")), r["protocol"], names(r.get("ports") or r.get("port_ranges")) or "ANY",
                "<->" if r.get("bidirectional") else "->", r["action"]) for p in rows for r in p["rules"]])
    elif cmd == "networks":
        rows = read_sections({"netbird_networks": []}, all_networks=True)["netbird_networks"]
        table("NETWORK NETWORK_ID ROUTERS RESOURCES",
              [(n["name"], n["id"], len(n["routers"]), len(n["resources"])) for n in rows])
        table("NETWORK ROUTER_ID ENABLED MASQUERADE METRIC PEER PEER_GROUPS",
              [(n["name"], r["id"], r["enabled"], r["masquerade"], r["metric"], r.get("peer") or "-",
                names(r.get("peer_groups"))) for n in rows for r in n["routers"]])
        table("NETWORK RESOURCE RESOURCE_ID ADDRESS TYPE ENABLED GROUPS",
              [(n["name"], r["name"], r["id"], r["address"], r["type"], r["enabled"], names(r.get("groups")))
               for n in rows for r in n["resources"]])
    return 0
