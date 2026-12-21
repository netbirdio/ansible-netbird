"""Resolve export discrepancies against the live API."""
from urllib.parse import quote
from functools import lru_cache

from netbird_live import fetch, references
from netbird_compare import identity, indexed, matches


@lru_cache(maxsize=None)
def api_list(endpoint):
    return fetch(endpoint)


def live_children(exported, rows, fields):
    previous = indexed(exported)
    result = []
    for row in rows:
        entry = dict(previous.get(identity(row), {}))
        for field in fields:
            if field in row:
                value = row[field]
                if field in ("sources", "destinations", "groups") and isinstance(value, list):
                    names = {g["id"]: g["name"] for g in api_list("groups")}
                    value = references(value, names)
                entry[field] = value
        result.append(entry)
    return result


def verify_export(section, wanted, current):
    # Only query the API for a discrepancy in a field the export may render differently.
    if section == "netbird_settings":
        field = "ipv6_enabled_groups"
        if field in wanted and (field not in current or not matches(wanted[field], current[field], field)):
            accounts = api_list("accounts")
            if len(accounts) != 1:
                raise ValueError("cannot determine account for IPv6 settings")
            settings = accounts[0]["settings"]
            if field in settings:
                current = dict(current)
                value = settings[field]
                if value and isinstance(value, list):
                    names = {g["id"]: g["name"] for g in api_list("groups")}
                    value = [names.get(v, v) if isinstance(v, str) else v for v in value]
                current[field] = value
        return current
    if section not in ("netbird_networks", "netbird_policies"):
        return current
    network = section == "netbird_networks"
    endpoint, field = ("networks", "resources") if network else ("policies", "rules")
    actual = indexed(current)
    for item in wanted:
        name = identity(item)
        old = actual.get(name)
        if old is None or field not in item or matches(item[field], old.get(field), field):
            continue
        parent = indexed(api_list(endpoint)).get(name)
        if parent is None:
            raise ValueError(f"{endpoint}: {name} disappeared since the export; rerun nb-toolkit plan")
        if network:
            rows = api_list("networks/" + quote(parent["id"], safe="") + "/resources")
            fields = ("name", "groups", "description", "enabled", "address", "type")
        else:
            rows = parent["rules"]
            fields = ("name", "sources", "destinations", "enabled", "description", "ports",
                      "port_ranges", "action", "protocol", "bidirectional")
        actual[name] = dict(old)
        actual[name][field] = live_children(old.get(field) or [], rows, fields)
    return list(actual.values())
