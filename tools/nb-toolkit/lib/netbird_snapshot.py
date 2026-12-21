import json
import netbird_auth as auth
import sys
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, build_opener

from netbird_live import AGENT_FIELDS, NoRedirect


def collect(mode="full"):
    server = auth.current.url.rstrip("/")
    client = build_opener(NoRedirect)
    errors = []
    data = {}
    started = datetime.now(timezone.utc).isoformat()


    def fetch(path, expected=list):
        request = Request(server + "/api/" + path, headers={
            "Authorization": "Token " + auth.current.token,
            "Accept": "application/json",
        })
        try:
            with client.open(request, timeout=30) as response:
                value = json.load(response)
                if path == "agent-network/settings" and value is None:
                    value = {}
                if response.status == 200 and 'rel="next"' not in response.headers.get("Link", "") and isinstance(value, expected) and (
                    expected is dict or all(isinstance(item, dict) for item in value)
                ):
                    return value
                reason = "Unexpected response shape"
        except HTTPError as error:
            error.close()
            if path == "agent-network/settings" and error.code == 404:
                return {}
            reason = f"HTTP {error.code}"
        except (OSError, URLError, ValueError) as error:
            reason = type(error).__name__
        errors.append({"endpoint": path, "error": reason})
        print(f"{path}: {reason}", file=sys.stderr)
        return None


    for endpoint in ("accounts", "groups", "policies", "networks", "peers", "users",
                     "setup-keys", "routes", "dns/settings", "dns/nameservers",
                     "dns/zones", "posture-checks", "reverse-proxies/services"):
        if mode == "dns-access" and endpoint not in ("groups", "policies", "networks", "peers", "dns/zones"):
            continue
        if mode == "dns-list" and endpoint not in ("groups", "peers", "dns/settings", "dns/zones"):
            continue
        if mode == "dns" and endpoint in ("users", "setup-keys", "posture-checks"):
            continue
        name = endpoint.replace("-", "_").replace("/", "_")
        data[name] = fetch(endpoint, dict if endpoint == "dns/settings" else list)

    if mode == "full":
        # Match the live planner's unconfigured state and omit bootstrap credentials.
        settings = fetch("agent-network/settings", dict)
        if settings is not None:
            data["agent_network_settings"] = {
                k: v for k, v in settings.items() if k == "created_at" or k in AGENT_FIELDS
            }

    for network in data.get("networks") or []:
        identifier = network.get("id")
        if not isinstance(identifier, str) or not identifier or identifier in (".", ".."):
            errors.append({"endpoint": "networks", "error": "Missing or invalid network ID"})
            continue
        for child in ("routers", "resources"):
            network[child + "_details"] = fetch(
                "networks/" + quote(identifier, safe="") + "/" + child
            )

    for zone in data["dns_zones"] or []:
        identifier = zone.get("id")
        if not isinstance(identifier, str) or not identifier or identifier in (".", ".."):
            errors.append({"endpoint": "dns/zones", "error": "Invalid zone ID"})
            continue
        if isinstance(zone.get("records"), list):
            continue
        zone["records"] = fetch("dns/zones/" + quote(identifier, safe="") + "/records")

    # Retain enrollment metadata without exporting reusable credentials.
    for key in data.get("setup_keys") or []:
        key.pop("key", None)
    for service in data.get("reverse_proxies_services") or []:
        service.pop("auth", None)

    def scrub(value):
        if isinstance(value, list):
            return [scrub(item) for item in value]
        if isinstance(value, dict):
            return {k: scrub(v) for k, v in value.items()
                    if k.lower() not in {"password", "token", "secret", "private_key",
                                         "api_key", "setup_key", "access_token",
                                         "client_secret", "authorization"}}
        return value

    document = {
        "schema_version": 1,
        "server": server,
        "started_at": started,
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "complete": not errors,
        "errors": errors,
        "data": scrub(data),
    }
    return document
