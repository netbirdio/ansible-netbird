"""One in-memory edit engine for individual and batched YAML changes."""
from netbird_compare import indexed
from netbird_store import parse, render, sections

KINDS = {
    "group": ("netbird_groups", "access_control/groups.yml"),
    "policy": ("netbird_policies", "access_control/policies.yml"),
    "network": ("netbird_networks", "networks.yml"),
    "zone": ("netbird_dns_zones", "dns/zones.yml"),
    "resolver": ("netbird_dns_nameserver_groups", "dns/nameservers.yml"),
}
CHILDREN = {"resource": ("network", "resources"), "record": ("zone", "records"),
            "rule": ("policy", "rules")}


def edit(snapshot, operations):
    if not isinstance(operations, list) or not operations:
        raise ValueError("Expected a nonempty list of edits")
    paths = sections(snapshot)[1]
    docs = {}

    def rows(kind):
        section, default = KINDS[kind]
        path = paths.get(section, default)
        if path not in docs:
            docs[path] = parse(snapshot.get(path, "{}")) or {}
        items = docs[path].setdefault(section, [])
        if not isinstance(items, list):
            raise ValueError(f"Expected a list for {section}")
        return items

    for op in operations:
        if not isinstance(op, dict) or set(op) - {"kind", "name", "parent", "set", "remove", "from_zone", "match"}:
            raise ValueError("Invalid edit keys")
        kind, name = op["kind"], op["name"]
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Supply an object name")
        if kind in CHILDREN:
            parent, field = CHILDREN[kind]
            owner = indexed(rows(parent))[op["parent"]]
            if owner.get("state") == "absent":
                raise ValueError("Parent marked absent")
            items = owner.setdefault(field, [])
        elif kind in KINDS and not op.get("parent"):
            items = rows(kind)
        else:
            raise ValueError("Invalid kind or parent")
        remove = op.get("remove", False)
        data = op.get("set", {})
        selector = op.get("match", {})
        if not isinstance(selector, dict) or (selector and kind != "record"):
            raise ValueError("Use match only for DNS records")
        if (not isinstance(remove, bool) or not isinstance(data, dict) or
                {"name", "state", "id"} & (data.keys() | selector.keys())):
            raise ValueError("Invalid edit fields")
        if "from_zone" in op:
            if kind != "resolver" or "groups" in data:
                raise ValueError("Use from_zone on a resolver without groups")
            zone = indexed(rows("zone"))[op["from_zone"]]
            groups = zone["distribution_groups"]
            if zone.get("state") == "absent" or not isinstance(groups, list) or not groups:
                raise ValueError("Invalid source zone")
            data = dict(data, groups=groups.copy())
        if kind == "record":
            hits = [x for x in items if x["name"] == name and
                    all(x.get(k) == v for k, v in selector.items())]
            if len(hits) > 1:
                raise ValueError("Ambiguous record. Supply match fields")
            item = hits[0] if hits else None
        else:
            item = indexed(items).get(name)
        if remove:
            if item is None or data:
                raise ValueError("Remove needs an existing item and no set fields")
            if kind in CHILDREN:
                items.remove(item)
            else:
                item["state"] = "absent"
            continue
        if not data and kind != "group":
            raise ValueError("Supply fields to set")
        if item is None:
            item = dict(selector, name=name)
            items.append(item)
        if kind == "record" and not {"type", "content"} <= (item.keys() | data.keys()):
            raise ValueError("A DNS record requires type and content")
        item.update(data)
        if kind not in CHILDREN:
            item["state"] = "present"
    result = snapshot.copy()
    for path, doc in docs.items():
        if path not in snapshot or parse(snapshot[path]) != doc:
            result[path] = render(doc)
    sections(result)
    return result
