"""Plan and verify group-selected peer writes using private version history."""
from ipaddress import IPv4Address, IPv4Network
import json

import netbird_auth as auth
from netbird_inventory import (GROUP_WARNING, check_membership, desired_peer, group_body, object_request, peer_body,
                               read_group, selected_ids)
from netbird_live import fetch


def account(offline=None):
    accounts = (offline or fetch)("accounts")
    if len(accounts) != 1 or not accounts[0].get("id"):
        raise ValueError("Expected one identifiable NetBird account")
    return accounts[0]


def bounds(spec, network):
    start, sep, end = spec.partition("..")
    if not sep or not end:
        raise ValueError("Use START..END, for example 192.0.2.20..40")
    if "." not in end:
        end = start.rsplit(".", 1)[0] + "." + end
    first, last = IPv4Address(start), IPv4Address(end)
    if not isinstance(network, str) or "/" not in network:
        raise ValueError("Account settings lack an IPv4 network_range")
    subnet = IPv4Network(network)
    if not subnet.network_address < first <= last < subnet.broadcast_address:
        raise ValueError(f"Use an ascending host range inside {subnet}")
    return int(first), int(last)


def allocate(spec, network, peers, selected):
    low, high = bounds(spec, network)
    occupied = {int(IPv4Address(p["ip"])) for p in peers}
    if len(occupied) != len(peers):
        raise ValueError("Duplicate IP in peer inventory")
    free = (ip for ip in range(low, high + 1) if ip not in occupied)
    result = {}
    for peer in selected:
        if low <= int(IPv4Address(peer["ip"])) <= high:
            continue
        target = next(free, None)
        if target is None:
            raise ValueError("Insufficient free addresses for the selection")
        result[peer["id"]] = str(IPv4Address(target))
    capacity = high - low + 1
    available = capacity - sum(low <= ip <= high for ip in occupied)
    return result, dict(capacity=capacity, remaining=available - len(result))


def plan(args, offline=None):
    source = account(offline)
    if offline and args.id:
        check_membership(args, args.id, offline)
        members = {args.id}
    else:
        members = selected_ids(args, offline)
    peers = (offline or fetch)("peers")
    selected = sorted((p for p in peers if p["id"] in members),
                      key=lambda p: (IPv4Address(p["ip"]), p["id"]))
    if not members or len(selected) != len(members) or len({p["id"] for p in peers}) != len(peers):
        raise ValueError("Empty, incomplete or ambiguous peer selection")
    addresses, allocation = {}, None
    if args.addresses:
        network = source.get("settings", {}).get("network_range")
        addresses, allocation = allocate(args.addresses, network, peers, selected)
    steps = []
    for peer in selected:
        pid = peer["id"]
        before = peer_body(peer)
        if offline and args.id:
            after, _ = desired_peer(args, peer, offline)
            if args.ip:
                bounds(args.ip + ".." + args.ip, source.get("settings", {}).get("network_range"))
        else:
            after = dict(before, ip=addresses.get(pid, before["ip"]))
        if args.login_expiration is not None:
            after["login_expiration_enabled"] = args.login_expiration == "true"
        if before != after:
            steps.append(dict(kind="peers", id=pid, before=before, after=after))
    if args.group:
        gid, before = read_group(args.group, offline)
        additions = members.difference(before["peers"])
        if additions:
            after = dict(before, peers=sorted(before["peers"] + list(additions)))
            steps.append(dict(kind="groups", id=gid, before=before, after=after))
    kept = {p["id"]: p["ip"] for p in selected if args.addresses and p["id"] not in addresses}
    return dict(url=str(offline.path) if offline else auth.current.url, account=source["id"], selected=sorted(members),
                kept=kept, allocation=allocation, steps=steps)


def show(batch, offline=False):
    print("Snapshot account" if offline else "Live account", batch["account"], "on", batch["url"])
    print("Selected peers:", len(batch["selected"]), "Simulated changes:" if offline else "API writes:", len(batch["steps"]))
    if batch["allocation"]:
        stats = batch["allocation"]
        print("Range size:", stats["capacity"], "Already in range:", len(batch["kept"]),
              "Free after allocation:", stats["remaining"])
    for pid, ip in batch["kept"].items():
        print("Keep address", pid, ip)
    for step in batch["steps"]:
        old, new = step["before"], step["after"]
        print(step["kind"], step["id"], old["name"])
        if step["kind"] == "groups":
            if not offline:
                print(GROUP_WARNING)
            for pid in sorted(set(old["peers"]) ^ set(new["peers"])):
                print("  Add" if pid in new["peers"] else "  Remove", pid)
        else:
            for key in sorted(old):
                if old[key] != new[key]:
                    print(" ", key, old[key], "->", new[key])
    if not batch["steps"]:
        print("No changes")


def current(step):
    if step["kind"] == "groups":
        return group_body(step["id"])
    return peer_body(object_request("peers", step["id"]))


def execute(store, batch, kind):
    folder = store.save(kind, None, bulk=batch)
    print("History version", folder.name, flush=True)
    verified = attempted = 0
    total = len(batch["steps"])

    def record(status, count):
        store.finish(folder, status, count=total, attempted=count, verified=verified,
                     target=batch["url"])

    try:
        for step in batch["steps"]:
            # Persist the possible write before the final read. On a failed
            # precondition, interrupted history excludes this unsent request.
            record("started", attempted + 1)
            if current(step) != step["before"]:
                raise ValueError("Object changed before write: " + step["id"])
            attempted += 1
            object_request(step["kind"], step["id"], step["after"])
            if current(step) != step["after"]:
                raise ValueError("Write unverified: " + step["id"])
            verified += 1
            record("started", attempted)
            print("Verified", step["kind"], step["id"])
    except (Exception, KeyboardInterrupt):
        record("interrupted", attempted)
        print("Stopped. Verified", verified, "of", total, "writes. Check history before retrying.")
        raise
    record("completed", attempted)
    return 0


def bulk(args, store):
    batch = plan(args)
    show(batch)
    if args.check or not batch["steps"]:
        return 0
    if input("Separate live writes. Type APPLY to proceed: ") != "APPLY":
        raise ValueError("Cancelled")
    if plan(args) != batch:
        raise ValueError("Bulk plan changed. Review again.")
    return execute(store, batch, "peer-update")


def restore_bulk(args, store, saved):
    if args.write:
        raise ValueError("--write is YAML only. Use --live to review a peer reversal.")
    row = json.loads((store.versions / args.id / "history.json").read_bytes())
    attempted = saved["steps"][:row.get("attempted", 0)]
    reverse = dict(saved, kept={}, allocation=None, steps=[dict(step, before=step["after"], after=step["before"])
                                 for step in reversed(attempted)])
    if not args.live:
        print("Offline reversal preview for attempted writes. Live state is unchecked.")
        show(reverse)
        return 0
    auth.authenticate(args.non_interactive, args.vault_password_file)

    def review():
        if auth.current.url != saved["url"] or account()["id"] != saved["account"]:
            raise ValueError("Wrong NetBird account for this version")
        peers = fetch("peers")
        occupied = {p["ip"] for p in peers}
        active = []
        for step in reverse["steps"]:
            actual = current(step)
            if actual == step["after"]:
                continue
            if actual != step["before"]:
                raise ValueError("Cannot reverse changed object: " + step["id"])
            if step["kind"] == "peers":
                ip = step["after"]["ip"]
                if ip != actual["ip"] and ip in occupied:
                    raise ValueError("Previous address in use: " + ip)
            active.append(step)
        return dict(reverse, steps=active)

    batch = review()
    show(batch)
    if not batch["steps"]:
        return 0
    if input("Type RESTORE to reverse these live writes: ") != "RESTORE":
        raise ValueError("Cancelled")
    if review() != batch:
        raise ValueError("Reversal changed. Review again.")
    return execute(store, batch, "peer-restore")
