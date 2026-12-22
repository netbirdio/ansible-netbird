"""Read the live sections used by the non-strict planner. No write operations."""
import json
from collections import Counter
from functools import lru_cache
from urllib.error import HTTPError
import netbird_auth as auth
from netbird_compare import identity, indexed
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, Request, build_opener


class Unsupported(ValueError):
    """Use the collection export when the API cannot represent the desired YAML."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


ENDPOINTS = {
    "netbird_settings": "accounts",
    "netbird_groups": "groups",
    "netbird_networks": "networks",
    "netbird_policies": "policies",
    "netbird_dns_disabled_management_groups": "dns/settings",
    "netbird_dns_nameserver_groups": "dns/nameservers",
    "netbird_dns_zones": "dns/zones",
    "netbird_an_settings": "agent-network/settings",
}


def fetch(endpoint):
    url = auth.current.url.rstrip("/") + "/api/" + endpoint
    request = Request(url, headers={
        "Authorization": "Token " + auth.current.token,
        "Accept": "application/json",
    })
    with build_opener(NoRedirect).open(request, timeout=15) as response:
        if response.status != 200 or 'rel="next"' in response.headers.get("Link", ""):
            raise Unsupported(f"Incomplete response from {endpoint}")
        value = json.load(response)
    if endpoint == "agent-network/settings" and value is None:
        return None
    if endpoint in ("dns/settings", "agent-network/settings"):
        if isinstance(value, dict):
            return value
    elif isinstance(value, list) and all(isinstance(row, dict) for row in value):
        return value
    raise Unsupported(f"Unexpected response from {endpoint}")


def object_path(parent, obj):
    identifier = obj.get("id")
    if not isinstance(identifier, str) or identifier in ("", ".", ".."):
        raise Unsupported(f"Missing ID in {parent}")
    return parent + "/" + quote(identifier, safe="")


def child_path(parent, obj, child):
    return object_path(parent, obj) + "/" + child


AGENT_FIELDS = {"enable_log_collection", "enable_prompt_collection", "redact_pii",
                "access_log_retention_days"}


def agent_settings(wanted, get):
    try:
        settings = get("agent-network/settings")
    except HTTPError as error:
        if error.code != 404:
            raise
        error.close()
        settings = None
    if settings is None:
        settings = {}
    if not isinstance(settings, dict):
        raise Unsupported("Invalid agent-network settings")
    # The configure role only forwards these mutable fields, never bootstrap arguments.
    if not isinstance(wanted, dict) or wanted.keys() - AGENT_FIELDS:
        raise Unsupported("Unsupported agent-network settings for configure")
    if "created_at" not in settings and any(settings.get(k) != v for k, v in wanted.items()):
        raise Unsupported("Bootstrap agent-network settings separately with proxy_address or endpoint")
    return settings


ACCOUNT_GROUPS = ("ipv6_enabled_groups", "peer_expose_groups", "extra_network_traffic_logs_groups")


def references(values, names, wanted=()):
    """Keep explicitly requested IDs. A supplied name is already resolved."""
    explicit = set(wanted or ()) - set(names.values()) if wanted else set()
    result = []
    for value in values or []:
        if isinstance(value, dict):
            if value.get("name") and value.get("id") not in explicit:
                result.append(value["name"])
                continue
            value = value["id"]
        result.append(value if value in explicit else names.get(value, value))
    return result


def authorized_groups(rule, target, groups, counts):
    """Use live grants, retaining IDs for ambiguous or explicitly requested groups."""
    grants = rule.get("authorized_groups")
    if grants is None:
        return {}
    if not isinstance(grants, dict):
        raise Unsupported("Invalid authorized groups")
    explicit = target.get("authorized_groups") or {}
    mapped = {}
    for gid, users in grants.items():
        name = groups.get(gid)
        if not name or counts[name] != 1 or name in groups or gid in explicit:
            name = gid
        if name in mapped:
            raise Unsupported("Ambiguous authorized group")
        mapped[name] = users or []
    return mapped


def router_aliases(peers, requested):
    # As in configure, a display name takes precedence over a hostname.
    ids = {peer["id"]: peer["id"] for peer in peers}
    for field in ("hostname", "name"):
        aliases = {}
        for peer in peers:
            alias = peer.get(field)
            if alias:
                aliases[alias] = peer["id"] if alias not in aliases else None
        ids.update(aliases)
    preferred = {}
    for ref in requested:
        pid = ids.get(ref)
        if pid:
            preferred[pid] = ref if pid not in preferred else None
    return {alias: preferred[pid] for alias, pid in ids.items() if preferred.get(pid)}


def unique_names(rows):
    names = {item["id"]: item["name"].strip() for item in rows if item.get("name")}
    counts = Counter(names.values())
    return {key: name for key, name in names.items() if name and counts[name] == 1}


def read_sections(desired, get=fetch, all_networks=False):
    unknown = set(desired) - ENDPOINTS.keys()
    if unknown:
        raise Unsupported("Additional sections: " + ", ".join(sorted(unknown)))
    endpoints = {ENDPOINTS[key] for key in desired} | {"groups"}

    def load(path):
        if path == "agent-network/settings":
            return agent_settings(desired["netbird_an_settings"], get)
        return get(path)

    with ThreadPoolExecutor(max_workers=6) as pool:
        tasks = {path: pool.submit(load, path) for path in sorted(endpoints)}
        raw = {path: task.result() for path, task in tasks.items()}
        children = []
        managed = {network["name"] for network in desired.get("netbird_networks", [])}
        for network in raw.get("networks", []):
            if all_networks or network["name"] in managed:
                for field in ("routers", "resources"):
                    path = child_path("networks", network, field)
                    children.append((network, field, pool.submit(get, path)))
        for zone in raw.get("dns/zones", []):
            if not isinstance(zone.get("records"), list):
                path = child_path("dns/zones", zone, "records")
                children.append((zone, "records", pool.submit(get, path)))
        for parent, field, task in children:
            parent[field] = task.result()

    groups = {g["id"]: g["name"] for g in raw["groups"]}

    group_counts = Counter(groups.values())

    def resolve(values, wanted=()):
        return references(values, groups, wanted)

    @lru_cache(maxsize=None)
    def targets(section):
        return {item["name"]: item for item in desired.get(section, [])}

    @lru_cache(maxsize=None)
    def peers():
        return get("peers")

    @lru_cache(maxsize=None)
    def lookup(kind):
        if kind == "resources":
            networks = raw["networks"] if "networks" in raw else get("networks")
            rows = []
            for network in networks:
                if network["name"] in managed or all_networks:
                    rows.extend(network["resources"])
                else:
                    rows.extend(get(child_path("networks", network, "resources")))
            return unique_names(rows)
        return unique_names(peers() if kind == "peers" else get(kind))

    current = {key: raw[ENDPOINTS[key]] for key in desired}
    if "accounts" in raw:
        if len(raw["accounts"]) != 1:
            raise Unsupported("Expected one account")
        settings = dict(raw["accounts"][0]["settings"])
        for key, value in (settings.get("extra") or {}).items():
            settings["extra_" + key] = value
        for key in ACCOUNT_GROUPS:
            if key in settings:
                settings[key] = resolve(settings[key], desired["netbird_settings"].get(key))
        current["netbird_settings"] = settings
    if "dns/settings" in raw:
        key = "netbird_dns_disabled_management_groups"
        current[key] = resolve(raw["dns/settings"]["disabled_management_groups"], desired[key])
    for ns in raw.get("dns/nameservers", []):
        wanted = targets("netbird_dns_nameserver_groups").get(ns.get("name"), {})
        ns["groups"] = resolve(ns["groups"], wanted.get("groups"))
        ns.setdefault("domains", [])
    for zone in raw.get("dns/zones", []):
        wanted = targets("netbird_dns_zones").get(zone.get("name"), {})
        zone["distribution_groups"] = resolve(zone["distribution_groups"], wanted.get("distribution_groups"))
    policies = targets("netbird_policies")
    for policy in raw.get("policies", []):
        wanted = policies.get(policy["name"], {})
        if policy.get("source_posture_checks") and "source_posture_checks" in wanted:
            checks = lookup("posture-checks")
            explicit_checks = wanted["source_posture_checks"]
            policy["source_posture_checks"] = references(
                policy["source_posture_checks"], {k: v for k, v in checks.items() if k not in explicit_checks})
        rules = wanted.get("rules") or []
        for index, rule in enumerate(policy["rules"]):
            target = rules[index] if index < len(rules) else {}
            if "authorized_groups" in rule or "authorized_groups" in target:
                rule["authorized_groups"] = authorized_groups(rule, target, groups, group_counts)
            for side in ("source", "destination"):
                key = side + "_resource"
                ref = rule.pop(side + "Resource", rule.get(key))
                if not ref:
                    continue
                ref = dict(ref)
                desired_ref = target.get(key) or {}
                if ref.get("id") and "name" in desired_ref and "id" not in desired_ref:
                    kind = "peers" if ref.get("type") == "peer" else "resources"
                    name = lookup(kind).get(ref["id"])
                    if name:
                        ref.pop("id")
                        ref["name"] = name
                    else:
                        ref.pop("name", None)
                rule[key] = ref
            for field in ("sources", "destinations"):
                if field in rule:
                    rule[field] = resolve(rule[field], target.get(field))
    for network in raw.get("networks", []):
        if all_networks or network["name"] in managed:
            wanted_network = targets("netbird_networks").get(network["name"], {})
            explicit = {r["peer"] for r in wanted_network.get("routers", []) if r.get("peer")}
            aliases = {}
            if explicit and any(r.get("peer") and r["peer"] not in explicit for r in network["routers"]):
                aliases = router_aliases(peers(), explicit)
            peer_groups = [g for r in wanted_network.get("routers", []) for g in r.get("peer_groups") or []]
            resources = indexed(wanted_network.get("resources") or [], "resources")
            for router in network["routers"]:
                peer = router.get("peer")
                if peer in aliases:
                    router["peer"] = aliases[peer]
                router["peer_groups"] = resolve(router.get("peer_groups"), peer_groups)
            for resource in network["resources"]:
                target = resources.get(identity(resource, "resources"), {})
                resource["groups"] = resolve(resource["groups"], target.get("groups"))
    return current
