"""Resolve export discrepancies against the live API."""
from collections import Counter
from urllib.parse import quote
from functools import lru_cache

from netbird_live import ACCOUNT_GROUPS, authorized_groups, fetch, references, router_aliases, unique_names
from netbird_compare import identity, indexed, matches


@lru_cache(maxsize=None)
def api_list(endpoint):
    return fetch(endpoint)


def live_children(exported, rows, fields, wanted=(), section=None):
    # Rule lists are compared positionally, and a rule may omit its name.
    # Network resources, in contrast, can arrive in any order.
    positional = section == "rules"
    targets = dict(enumerate(wanted)) if positional else indexed(wanted, section)
    if positional:
        # Export invents rule-N for unnamed rules, which can collide with real names.
        if len(rows) != len(exported):
            raise ValueError("Rule count changed since export; rerun nb-toolkit plan --full")
        counts = Counter(rule.get("name") for rule in exported)
        live_counts = Counter(rule.get("name") for rule in rows)
        previous = {r["name"]: r for r in exported if r.get("name")
                    and counts[r["name"]] == live_counts[r["name"]] == 1}
    else:
        previous = indexed(exported, section)

    @lru_cache(maxsize=1)
    def group_lookup():
        names = {g["id"]: g["name"] for g in api_list("groups")}
        return names, Counter(names.values())

    result = []
    for index, row in enumerate(rows):
        key = index if positional else identity(row, section)
        if not positional:
            entry = dict(previous.get(key, {}))
        elif row.get("name") in previous:
            entry = dict(previous[row["name"]])
        else:
            candidate = exported[index]
            expected = row.get("name", f"rule-{index + 1}")
            if candidate.get("name") != expected:
                raise ValueError(f"Rule at position {index + 1} changed since export; rerun nb-toolkit plan --full")
            entry = dict(candidate)
            entry.pop("name", None)
        target = targets.get(key, {})
        for field in fields:
            if field == "authorized_groups":
                # A positional export entry may belong to another rule.
                entry.pop(field, None)
                if field in row or field in target:
                    entry[field] = authorized_groups(row, target, *group_lookup())
            elif field in row:
                value = row[field]
                if field in ("sources", "destinations", "groups") and isinstance(value, list):
                    names = group_lookup()[0]
                    value = references(value, names, target.get(field))
                entry[field] = value
        result.append(entry)
    return result


def exported_groups(values, wanted):
    groups = api_list("groups")
    names = unique_names(groups)
    explicit = set(wanted or ()) - {g["name"] for g in groups}
    reverse = {name: gid for gid, name in names.items() if gid in explicit}
    return [reverse.get(value, value) for value in values or []]


def verify_export(section, wanted, current):
    # Only query the API for a discrepancy in a field the export may render differently.
    if section == "netbird_settings":
        current = dict(current)
        for field in ACCOUNT_GROUPS:
            if field not in wanted or matches(wanted[field], current.get(field), field):
                continue
            accounts = api_list("accounts")
            if len(accounts) != 1:
                raise ValueError("cannot determine account for group settings")
            settings = accounts[0]["settings"]
            if field == "extra_network_traffic_logs_groups":
                value = (settings.get("extra") or {}).get("network_traffic_logs_groups", settings.get(field))
            else:
                value = settings.get(field)
            if value is not None:
                names = {g["id"]: g["name"] for g in api_list("groups")}
                current[field] = references(value, names, wanted[field])
        return current
    if section == "netbird_dns_disabled_management_groups" and not matches(wanted, current, section):
        names = {g["id"]: g["name"] for g in api_list("groups")}
        return references(api_list("dns/settings")["disabled_management_groups"], names, wanted)
    if section in ("netbird_dns_zones", "netbird_dns_nameserver_groups"):
        field = "groups" if section == "netbird_dns_nameserver_groups" else "distribution_groups"
        actual = indexed(current)
        for item in wanted:
            old = actual.get(item["name"])
            if old and field in item and not matches(item[field], old.get(field), field):
                old[field] = exported_groups(old.get(field), item[field])
        return current
    if section not in ("netbird_networks", "netbird_policies"):
        return current
    network = section == "netbird_networks"
    endpoint, field = ("networks", "resources") if network else ("policies", "rules")
    actual = indexed(current)
    for item in wanted:
        name = identity(item)
        old = actual.get(name)
        if network and old and item.get("routers") and not matches(item["routers"], old.get("routers"), "routers"):
            requested = {r["peer"] for r in item["routers"] if r.get("peer")}
            groups = [g for r in item["routers"] for g in r.get("peer_groups") or []]
            aliases = router_aliases(api_list("peers"), requested) if requested else {}
            for router in old.get("routers") or []:
                if router.get("peer") in aliases:
                    router["peer"] = aliases[router["peer"]]
                if groups and router.get("peer_groups"):
                    router["peer_groups"] = exported_groups(router["peer_groups"], groups)
        if old is None or field not in item:
            continue
        # Export supplies rule-N for unnamed rules. Only the API can confirm
        # an explicitly requested name that looks like this placeholder.
        # Explicit permission maps also require a fresh view of live grants.
        check_rules = not network and any(
            "authorized_groups" in rule or rule.get("name") == f"rule-{index}"
            for index, rule in enumerate(item[field] or [], 1)
        )
        if not check_rules and matches(item[field], old.get(field), field):
            continue
        parent = indexed(api_list(endpoint)).get(name)
        if parent is None:
            raise ValueError(f"{endpoint}: {name} disappeared since the export; rerun nb-toolkit plan")
        if network:
            rows = api_list("networks/" + quote(parent["id"], safe="") + "/resources")
            fields = ("name", "groups", "description", "enabled", "address", "type")
        else:
            rows = parent["rules"]
            fields = ("name", "sources", "destinations", "authorized_groups", "enabled", "description", "ports",
                      "port_ranges", "action", "protocol", "bidirectional")
        actual[name] = dict(old)
        actual[name][field] = live_children(old.get(field) or [], rows, fields, item[field], field)
    return list(actual.values())
