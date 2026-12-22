"""Display DNS names and their configuration sources from a NetBird snapshot."""
import argparse
from collections import defaultdict
import json
import sys
from ipaddress import ip_address, ip_network


def policy_ports(rule):
    ports = [str(port) for port in rule.get("ports") or []]
    ports.extend(f"{r['start']}-{r['end']}" for r in rule.get("port_ranges") or [])
    return ports


def qualify(label, domain):
    label = label.rstrip(".")
    domain = domain.rstrip(".")
    if label in ("", "@"):
        return domain
    if not domain or label.lower() == domain.lower() or label.lower().endswith("." + domain.lower()):
        return label
    return label + "." + domain


def group_names(data):
    groups = {g["id"]: g["name"] for g in data.get("groups") or []}

    def names(values):
        result = []
        for value in values or []:
            if isinstance(value, dict):
                value = value.get("name") or value.get("id")
            if value:
                result.append(groups.get(value, value))
        return sorted(result)

    return names


def distribution_groups(doc, args):
    data = doc["data"]
    names = group_names(data)
    disabled = set(names((data.get("dns_settings") or {}).get("disabled_management_groups")))
    eligible = set()
    for peer in data.get("peers") or []:
        if args.peer and peer["name"].casefold() != args.peer.casefold():
            continue
        memberships = set(names(peer.get("groups")))
        if not disabled.intersection(memberships):
            eligible.update(memberships)
    result = {}
    for zone in data.get("dns_zones") or []:
        if not zone.get("enabled", True):
            continue
        if zone.get("records") is None:
            doc["errors"].append({"endpoint": zone["domain"], "error": "Zone records missing"})
            continue
        hosts = {qualify(r["name"], zone["domain"]).lower() for r in zone["records"]
                 if r.get("enabled", True)}
        hosts = {host for host in hosts if args.filter.lower() in host}
        for group in eligible.intersection(names(zone.get("distribution_groups"))):
            if hosts and (not args.group or args.group.casefold() == group.casefold()):
                result.setdefault(group, set()).update(hosts)
    return {group: sorted(result[group]) for group in sorted(result, key=str.casefold)}


def inventory(doc):
    data = doc["data"]
    names = group_names(data)
    rows = []

    def add(kind, name, obj, detail, memberships=None, enabled=None):
        if name:
            rows.append(dict(kind=kind, name=name.rstrip("."), detail=detail,
                             groups=names(memberships), enabled=enabled if enabled is not None
                             else obj.get("enabled")))

    accounts = data.get("accounts") or []
    settings = accounts[0].get("settings", {}) if accounts else {}
    for peer in data.get("peers") or []:
        label = peer.get("dns_label") or ""
        suffix = label.rstrip(".").partition(".")[2] or settings.get("dns_domain") or ""
        detail = peer.get("ip", "") + (" online" if peer.get("connected") else " offline")
        if label:
            add("peer", qualify(label, suffix), peer, detail, peer.get("groups"))
        for alias in peer.get("extra_dns_labels") or []:
            add("alias", qualify(alias, suffix), peer, detail, peer.get("groups"))

    def grants(target, memberships):
        for policy in data.get("policies") or []:
            if not policy.get("enabled"):
                continue
            for rule in policy.get("rules") or []:
                if not rule.get("enabled") or rule.get("action") != "accept":
                    continue
                sources = names(rule.get("sources"))
                destinations = names(rule.get("destinations"))
                direct = (rule.get("destinationResource") or {}).get("id")
                reverse = (rule.get("sourceResource") or {}).get("id")
                allowed = set()
                if memberships.intersection(destinations) or (direct and direct == target.get("id")):
                    allowed.update(sources)
                if rule.get("bidirectional") and (memberships.intersection(sources)
                                                  or (reverse and reverse == target.get("id"))):
                    allowed.update(destinations)
                if not allowed:
                    continue
                ports = policy_ports(rule)
                yield dict(policy=policy["name"], rule=rule["name"], sources=sorted(allowed),
                           conditional=bool(policy.get("source_posture_checks")), protocol=rule.get("protocol"), ports=ports)

    def has_router(network):
        return network.get("enabled", True) and any(r.get("enabled") for r in network.get("routers_details") or [])

    def paths(address):
        for peer in data.get("peers") or []:
            if str(address) in (peer.get("ip"), peer.get("ipv6")):
                yield dict(kind="peer", target=peer["name"], connected=peer.get("connected"),
                           grants=list(grants(peer, set(names(peer.get("groups"))))))
        for network in data.get("networks") or []:
            active = has_router(network)
            for resource in network.get("resources_details") or []:
                if not resource.get("enabled") or resource.get("type") == "domain":
                    continue
                try:
                    prefix = ip_network(resource["address"], strict=False)
                except ValueError:
                    continue
                if address in prefix:
                    yield dict(kind="host" if prefix.num_addresses == 1 else "subnet",
                               target=network["name"] + "/" + resource["name"], prefix=str(prefix),
                               router_enabled=active, grants=list(grants(resource, set(names(resource.get("groups"))))))

    # A domain resource targets its configured name directly, even without a zone.
    for network in data.get("networks") or []:
        active = has_router(network)
        for resource in network.get("resources_details") or []:
            if resource.get("type") == "domain" and resource.get("address"):
                add("resource", resource["address"], resource, network["name"], resource.get("groups"))
                rows[-1]["paths"] = [dict(kind="domain", target=network["name"] + "/" + resource["name"],
                                          router_enabled=active, grants=list(grants(resource, set(rows[-1]["groups"]))))]

    for zone in data.get("dns_zones") or []:
        domain = zone["domain"]
        scope = zone.get("distribution_groups")
        add("zone", domain, zone, zone.get("name", ""), scope)
        if zone.get("records") is None:
            doc["errors"].append({"endpoint": domain, "error": "Zone records missing from snapshot"})
        for record in zone.get("records") or []:
            state = zone.get("enabled", True) and record.get("enabled", True)
            add("record", qualify(record["name"], domain), record, record["type"], scope, state)
            row = rows[-1]
            row.update(zone=domain, type=record["type"], content=record.get("content", ""), ttl=record.get("ttl"))
            if state and record["type"] in ("A", "AAAA"):
                try:
                    row["paths"] = list(paths(ip_address(row["content"])))
                except ValueError:
                    row["paths"] = []
                    row["findings"] = ["invalid IP address"]
    for ns in data.get("dns_nameservers") or []:
        targets = ", ".join(f"{v.get('ip')}:{v.get('port', 53)}" for v in ns.get("nameservers") or [])
        for domain in (["*"] if ns.get("primary") else ns.get("domains") or []):
            add("forward", domain, ns, targets, ns.get("groups"))
    for route in data.get("routes") or []:
        for domain in route.get("domains") or []:
            add("route", domain, route, route.get("network_id", ""), route.get("groups"))
    for service in data.get("reverse_proxies_services") or []:
        add("proxy", service.get("domain"), service, service.get("name", ""))
    disabled = names((data.get("dns_settings") or {}).get("disabled_management_groups"))
    for row in rows:
        if row["kind"] != "resource":
            continue
        row["policy_sources"] = {}
        path = row["paths"][0]
        if row["enabled"] and path["router_enabled"]:
            for grant in path["grants"]:
                row["policy_sources"][grant["policy"] + "/" + grant["rule"]] = grant["sources"]
    primary = {g for r in rows if r["kind"] == "forward" and r["name"] == "*" and r["enabled"]
               for g in r["groups"]}
    owners = {}
    for row in rows:
        findings = row.setdefault("findings", [])
        if row["kind"] in ("zone", "record", "forward"):
            scope = set(row["groups"])
            row["recipients"] = sorted(p["name"] for p in data.get("peers") or []
                                       if row["enabled"] and scope.intersection(names(p.get("groups")))
                                       and not set(disabled).intersection(names(p.get("groups"))))
            if row["kind"] == "zone" and row["enabled"]:
                if scope - primary:
                    findings.append("Outside primary resolver groups: " + ", ".join(sorted(scope - primary)))
                if not row["recipients"]:
                    findings.append("No eligible peers")
        if row["kind"] == "resource":
            findings.append("Legacy domain resource" if row["enabled"] else "Disabled domain resource")
        if row["kind"] == "record" and row["enabled"]:
            owners.setdefault(row["name"].lower(), []).append(row)
        if row["kind"] == "record" and "paths" in row:
            active = [p for p in row["paths"] if p.get("router_enabled", True)]
            if not row["paths"]:
                findings.append("No matching peer or enabled network resource")
            elif not active:
                findings.append("No enabled router")
            elif not any(p["grants"] for p in active):
                findings.append("No matching enabled allow rule")
            if any(p.get("connected") is False for p in active):
                findings.append("Destination peer offline")
    for entries in owners.values():
        if len(entries) > 1 and any(r["type"] == "CNAME" for r in entries):
            for row in entries:
                row["findings"].append("CNAME conflicts with another record")
    return sorted(rows, key=lambda row: (row["kind"] != "record", row["kind"], row["name"].lower())), disabled


def access_catalogue(doc, args):
    """Map configured transport grants to DNS names independently of DNS distribution."""
    data = doc["data"]
    names = group_names(data)
    peer = None
    if args.peer:
        matches = [p for p in data.get("peers") or [] if p["name"].casefold() == args.peer.casefold()]
        if len(matches) != 1:
            raise ValueError("Expected exactly one matching peer")
        peer = matches[0]
        memberships = set(names(peer.get("groups")))
    if data.get("policies") is None:
        doc["errors"].append(dict(endpoint="policies", error="Missing policies"))
    rows = inventory(doc)[0]
    targets = defaultdict(list)
    aliases = defaultdict(set)
    addresses = defaultdict(set)
    record_names = set()
    for row in rows:
        if row["kind"] not in ("record", "resource") or not row["enabled"]:
            continue
        name = row["name"].lower()
        targets[name].extend(row.get("paths", []))
        if row.get("type") == "CNAME":
            aliases[name].add(row["content"].rstrip(".").lower())
        if row.get("type") in ("A", "AAAA"):
            addresses[row["content"]].add(name)
            record_names.add(name)

    def resolve(name):
        seen = set()
        while name not in seen:
            seen.add(name)
            if name in aliases and (len(aliases[name]) != 1 or name in record_names):
                return
            yield from targets.get(name, [])
            if name not in aliases:
                return
            name, = aliases[name]

    result = {}
    unresolved = {}
    for name in sorted(targets):
        if args.filter.casefold() not in name:
            continue
        paths = list(resolve(name))
        if not paths:
            unresolved[name] = "no matching peer, enabled resource or resolvable alias"
            continue
        active = [path for path in paths if path.get("router_enabled", True)]
        if not active:
            unresolved[name] = "no enabled router"
            continue
        for path in active:
            for grant in path["grants"]:
                for source in grant["sources"]:
                    if args.group and source.casefold() != args.group.casefold():
                        continue
                    if peer and source not in memberships:
                        continue
                    label = peer["name"] if peer else source
                    details = result.setdefault(label, {}).setdefault(name, [])
                    detail = dict(source=source, policy=grant["policy"], rule=grant["rule"],
                                  protocol=grant["protocol"], ports=grant["ports"],
                                  conditional=grant["conditional"], kind=path["kind"], target=path["target"])
                    if detail not in details:
                        details.append(detail)
    shared = [sorted(hosts) for hosts in addresses.values() if len(hosts) > 1]
    return {g: result[g] for g in sorted(result, key=str.casefold)}, unresolved, sorted(shared)


def show_access(doc, args):
    access, unresolved, shared = access_catalogue(doc, args)
    groups = {label: list(items) for label, items in access.items()}
    complete = doc["complete"] and not doc["errors"]
    if args.json:
        report = dict(groups=groups, unresolved=unresolved, shared_addresses=shared,
                      complete=complete, errors=doc["errors"])
        if args.access:
            report["access"] = access
        print(json.dumps(report))
    else:
        for label, items in access.items():
            print(f"[{label}]")
            for name, grants in items.items():
                print("  " + name)
                if args.access:
                    for grant in grants:
                        ports = ",".join(grant["ports"]) or "any"
                        condition = " (posture conditional)" if grant["conditional"] else ""
                        print(f"    {grant['protocol']} {ports}  {grant['policy']}/{grant['rule']}"
                              f"  <- {grant['source']}  via {grant['kind']} {grant['target']}{condition}")
        if not groups:
            print("No matching configured grants.", file=sys.stderr)
        for name, reason in unresolved.items():
            print(f"Unresolved: {name} ({reason})", file=sys.stderr)
        listed = {name for items in groups.values() for name in items}
        for hosts in shared:
            if listed.intersection(hosts):
                print("Shared IP, application access unverified: " + ", ".join(hosts), file=sys.stderr)
    if not complete:
        print("Partial snapshot. Check --json for errors.", file=sys.stderr)
        sys.exit(2)


def add_options(parser):
    parser.add_argument("--file", metavar="PATH")
    parser.add_argument("--access", action="store_true", help="show matching enabled group-based allow rules")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--audit", action="store_true", help="show entries with findings")
    parser.add_argument("--distribution", action="store_true", help="list eligible peers by zone and resolver")
    parser.add_argument("--peer", help="filter by peer name (union of memberships for --list)")
    parser.add_argument("--group", help="filter source group for --list or DNS distribution group otherwise")
    parser.add_argument("--trace", metavar="FQDN", help="show configured paths and allow rules")
    parser.add_argument("--list", action="store_true", help="list configured policy grants by source group")
    parser.add_argument("--names", action="store_true", help="print unique configured host names")
    parser.add_argument("--kind", choices="resource peer alias zone record forward route proxy".split())
    parser.add_argument("filter", nargs="?", default="", help="case-insensitive substring of name")


def display(args, collect=None):
    if args.list and (args.audit or args.trace or args.names or args.kind or (args.access and args.distribution)):
        raise ValueError("Use --list with --access or --distribution, --group, --peer, --file, --json or a name filter")
    if collect and args.file is None:
        doc = collect()
    else:
        try:
            if args.file in (None, "-"):
                doc = json.load(sys.stdin)
            else:
                with open(args.file, encoding="utf-8") as stream:
                    doc = json.load(stream)
        except ValueError:
            raise ValueError("Missing or invalid NetBird snapshot") from None
        version = doc.get("schema_version") if isinstance(doc, dict) else None
        if not isinstance(version, int) or isinstance(version, bool) or version != 1:
            raise ValueError("Expected snapshot schema version 1")
    if doc.get("simulated"):
        print("Simulated snapshot", file=sys.stderr)
    if args.list:
        if not args.distribution:
            return show_access(doc, args)
        groups = distribution_groups(doc, args)
        complete = doc["complete"] and not doc["errors"]
        if args.json:
            print(json.dumps(dict(groups=groups, complete=complete, errors=doc["errors"])))
        else:
            for group, hosts in groups.items():
                print(f"[{group}]")
                for host in hosts:
                    print("  " + host)
        if not complete:
            print("Partial snapshot. Check --json for errors.", file=sys.stderr)
            sys.exit(2)
        return
    rows, disabled = inventory(doc)
    rows = [r for r in rows if (not args.kind or r["kind"] == args.kind)
            and args.filter.lower() in r["name"].lower()]
    if args.trace:
        args.access = True
        rows = [r for r in rows if r["name"].lower() == args.trace.lower().rstrip(".")]
    if args.distribution:
        rows = [r for r in rows if r["kind"] in ("zone", "forward")]
    if args.peer:
        rows = [r for r in rows if args.peer.lower() in [n.lower() for n in r.get("recipients", [])]]
    if args.group:
        rows = [r for r in rows if "recipients" in r and args.group.lower() in [g.lower() for g in r["groups"]]]
    if args.audit:
        rows = [r for r in rows if r["findings"]]
    complete = doc["complete"] and not doc["errors"]
    if args.json:
        print(json.dumps(dict(complete=complete, errors=doc["errors"], rows=rows,
                              disabled_management_groups=disabled, finished_at=doc["finished_at"]), indent=2))
    elif args.names:
        for name in sorted({r["name"].lower() for r in rows if r["kind"] not in ("forward", "zone")
                            and r["enabled"] is not False}):
            print(name)
    else:
        print(f"{'KIND':9} {'NAME':40} {'ENABLED':8} {'DETAIL':28} GROUPS")
        for row in rows:
            state = {True: "yes", False: "no", None: "-"}[row["enabled"]]
            if row["kind"] == "record":
                print(f"{'record':9} {row['name']:40} {state:8} {row['type']} {row['content']}  TTL={row['ttl']}  zone={row['zone']}")
                if args.access:
                    print("    DNS groups: " + ", ".join(row["groups"]))
                    for path in row.get("paths", []):
                        print(f"    {path['kind']} {path['target']} {path.get('prefix', '')}")
                        if not path.get("router_enabled", True):
                            print("      No enabled router")
                            continue
                        for grant in path["grants"]:
                            ports = ",".join(grant["ports"]) or "any"
                            print(f"      {grant['policy']}/{grant['rule']}  {grant['protocol']} {ports}  <- {', '.join(grant['sources'])}")
            else:
                print(f"{row['kind']:9} {row['name']:40} {state:8} {row['detail']:28} {', '.join(row['groups'])}")
            if args.distribution:
                print(f"    {len(row['recipients'])} eligible peers: {', '.join(row['recipients'])}")
            if args.audit or args.trace:
                for finding in row["findings"]:
                    print("    Review: " + finding)
            if args.access:
                for rule, sources in row.get("policy_sources", {}).items():
                    print(f"    {rule} <- {', '.join(sources)}")
        print(f"{len(rows)} entries at {doc['finished_at']}")
        if disabled:
            print("DNS management disabled for " + ", ".join(disabled))
    if not complete:
        print("Partial snapshot. Check --json for errors.", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    add_options(parser)
    display(parser.parse_args())
