"""Compare desired resources with export data without network or file access."""

# Hosts may export these memberships and inventory rows in a different order.
UNORDERED = {"source_posture_checks", "groups", "peer_groups", "sources", "destinations", "auto_groups",
             "ports", "routers", "resources", "records", "distribution_groups", "ipv6_enabled_groups",
             "peer_expose_groups", "extra_network_traffic_logs_groups",
             "netbird_dns_disabled_management_groups"}


def matches(wanted, current, field=None):
    if field == "authorized_groups" and isinstance(wanted, dict):
        # An explicit map replaces all grants. User order does not affect access.
        return isinstance(current, dict) and wanted.keys() == current.keys() and all(
            sorted(users or []) == sorted(current[group] or []) for group, users in wanted.items()
        )
    if isinstance(wanted, dict):
        return isinstance(current, dict) and all(
            key in current and matches(value, current[key], key)
            for key, value in wanted.items() if key != "state" or value != "present"
        )
    if isinstance(wanted, list):
        if field == "domains" and isinstance(current, list) and all(isinstance(v, str) for v in wanted + current):
            return set(wanted) == set(current)
        if not isinstance(current, list) or len(wanted) != len(current):
            return False
        if field == "ports" and all(type(v) in (int, str) for v in wanted + current):
            return sorted(map(str, wanted)) == sorted(map(str, current))
        if field not in UNORDERED:
            return all(matches(a, b) for a, b in zip(wanted, current))
        remaining = list(current)
        for item in wanted:
            for index, existing in enumerate(remaining):
                if matches(item, existing):
                    remaining.pop(index)
                    break
            else:
                return False
        return True
    return type(wanted) is type(current) and wanted == current


def identity(item, section=None):
    if not isinstance(item, dict):
        raise ValueError("expected a resource mapping")
    if section == "resources":
        name = (item.get("name") or "").strip()
        return ("name", name) if name else ("address", item.get("address"))
    if section in ("netbird_services", "netbird_service_domains"):
        if not item.get("domain"):
            raise ValueError(f"{section}: missing domain")
        return item["domain"]
    for field in ("name", "domain", "network_id"):
        if item.get(field):
            return item[field]
    raise ValueError("resource has no supported name, domain or network_id")


def indexed(items, section=None):
    result = {}
    for item in items:
        key = identity(item, section)
        if key in result:
            raise ValueError(f"ambiguous resource identity: {key}")
        result[key] = item
    return result


def difference(section, wanted, current):
    if isinstance(wanted, dict):
        if not isinstance(current, dict):
            raise ValueError(f"{section}: expected exported settings")
        patch = {k: v for k, v in wanted.items() if k not in current or not matches(v, current[k], k)}
        return patch, list(patch)
    if not isinstance(wanted, list) or not isinstance(current, list):
        raise ValueError(f"{section}: expected a list")
    if section == "netbird_dns_disabled_management_groups":
        return wanted, [] if matches(wanted, current, section) else ["group selection"]
    live = indexed(current, section)
    changes, labels = [], []
    for key, item in indexed(wanted, section).items():
        if item.get("state") == "absent":
            action = "remove" if key in live else None
        elif key not in live:
            action = "create"
        else:
            action = None if matches(item, live[key]) else "update"
        if action:
            changes.append(item)
            fields = []
            if action == "update":
                fields = [k for k, v in item.items() if k != "state" and
                          (k not in live[key] or not matches(v, live[key][k], k))]
            detail = " (" + ", ".join(fields) + ")" if fields else ""
            labels.append(f"{action} {key}{detail}")
    return changes, labels
