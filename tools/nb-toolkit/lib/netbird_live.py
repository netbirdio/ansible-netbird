"""Read the live sections used by the non-strict planner. No write operations."""
import json
import netbird_auth as auth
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


def read_sections(desired, get=fetch, all_networks=False):
    unknown = set(desired) - ENDPOINTS.keys()
    if unknown:
        raise Unsupported("Additional sections: " + ", ".join(sorted(unknown)))
    endpoints = {ENDPOINTS[key] for key in desired} | {"groups"}
    with ThreadPoolExecutor(max_workers=6) as pool:
        tasks = {path: pool.submit(get, path) for path in sorted(endpoints)}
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

    def resolve(values):
        result = []
        for value in values or []:
            if isinstance(value, dict):
                value = value.get("name") or value["id"]
            result.append(groups.get(value, value))
        return result

    current = {key: raw[ENDPOINTS[key]] for key in desired}
    if "accounts" in raw:
        if len(raw["accounts"]) != 1:
            raise Unsupported("Expected one account")
        settings = dict(raw["accounts"][0]["settings"])
        for key, value in (settings.get("extra") or {}).items():
            settings["extra_" + key] = value
        if "ipv6_enabled_groups" in settings:
            settings["ipv6_enabled_groups"] = resolve(settings["ipv6_enabled_groups"])
        current["netbird_settings"] = settings
    if "dns/settings" in raw:
        current["netbird_dns_disabled_management_groups"] = resolve(raw["dns/settings"]["disabled_management_groups"])
    for ns in raw.get("dns/nameservers", []):
        ns["groups"] = resolve(ns["groups"])
        ns["domains"] = ns.get("domains") or []
    for zone in raw.get("dns/zones", []):
        zone["distribution_groups"] = resolve(zone["distribution_groups"])
    for policy in raw.get("policies", []):
        for rule in policy["rules"]:
            for field in ("sources", "destinations"):
                if field in rule:
                    rule[field] = resolve(rule[field])
    for network in raw.get("networks", []):
        if all_networks or network["name"] in managed:
            for router in network["routers"]:
                router["peer_groups"] = resolve(router.get("peer_groups"))
            for resource in network["resources"]:
                resource["groups"] = resolve(resource["groups"])
    return current
