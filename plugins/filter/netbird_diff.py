# -*- coding: utf-8 -*-
# Copyright: (c) 2024, Community
# GNU General Public License v3.0+

"""Ansible filter plugins for computing NetBird configuration diffs."""

from __future__ import absolute_import, division, print_function
__metaclass__ = type

from ansible.module_utils.common.validation import check_type_bool as _check_type_bool

from ansible_collections.community.ansible_netbird.plugins.module_utils.netbird_api import (
    extract_ids as _extract_ids,
)
from ansible_collections.community.ansible_netbird.plugins.module_utils.netbird_policy_rules import (
    carry_over_authorized_groups as _carry_over_authorized_groups,
    normalize_rule as _normalize_rule,
)


_SERVICE_SKIP = frozenset((
    'id', 'meta', 'proxy_cluster', 'port_auto_assigned', 'terminated', 'state'
))

_AN_SKIP = frozenset(('id', 'created_at', 'updated_at', 'state'))
_AN_PROVIDER_SKIP = frozenset(('id', 'api_key', 'update_api_key', 'created_at', 'updated_at', 'state'))
_TARGET_OPTIONS = ('direct_upstream', 'skip_tls_verify', 'path_rewrite',
                   'proxy_protocol')
_TARGET_BOOL_OPTIONS = frozenset(('direct_upstream', 'skip_tls_verify',
                                  'proxy_protocol'))
# What netbird_service sends for a target option the config leaves out.
# ``direct_upstream`` is not among them: left out, a target keeps the value
# it has, so there is nothing to compare.
_MODULE_TARGET_DEFAULTS = {'skip_tls_verify': False,
                           'proxy_protocol': False, 'enabled': True}
# The boolean target options a config can state.
_CONFIG_TARGET_BOOLS = _TARGET_BOOL_OPTIONS | frozenset(('enabled',))


def _normalize(value):
    """Recursively normalize a value for stable comparison.

    - dicts: sorted by key, None values dropped
    - lists of dicts: sorted by JSON repr (order-independent)
    - lists of scalars: sorted
    - strings/bools/ints: returned as-is
    """
    if isinstance(value, dict):
        return {k: _normalize(v) for k, v in sorted(value.items())
                if v is not None}
    if isinstance(value, list):
        normalized = [_normalize(v) for v in value]
        try:
            return sorted(normalized, key=repr)
        except TypeError:
            return normalized
    return value


def _deep_diff(current, desired, path=''):
    """Recursively compare two normalized structures.

    Returns a list of human-readable change descriptions.
    """
    diffs = []
    if isinstance(desired, dict) and isinstance(current, dict):
        all_keys = sorted(set(list(current.keys()) + list(desired.keys())))
        for key in all_keys:
            sub = '{0}.{1}'.format(path, key) if path else key
            if key not in current:
                diffs.append('{0}: + added'.format(sub))
            elif key not in desired:
                diffs.append('{0}: - removed'.format(sub))
            else:
                diffs.extend(
                    _deep_diff(current[key], desired[key], sub))
    elif isinstance(desired, list) and isinstance(current, list):
        if len(current) != len(desired):
            diffs.append('{0}: {1} \u2192 {2} items'.format(
                path or 'list', len(current), len(desired)))
        elif current != desired:
            diffs.append('{0}: changed'.format(path or 'list'))
    elif current != desired:
        diffs.append('{0}: {1} \u2192 {2}'.format(
            path or 'value', current, desired))
    return diffs


def _extract_peer_id(peer):
    """Extract peer ID from either a dict or plain string."""
    if isinstance(peer, dict):
        return peer.get('id', '')
    return peer or ''


def _effective_name(item):
    """The name the API will have stored for this config entry.

    A DNS zone's name follows its domain when omitted, so an entry may declare
    a domain alone. Reading ``name`` directly yields '' for those, which
    reports the entry as a new zone called '' and the real zone as orphaned.

    Falling back to ``domain`` is inert for every other resource type here --
    networks, policies, groups, setup keys and posture checks have no ``domain``
    key, and a nameserver group's is ``domains``, plural.
    """
    name = item.get('name') or ''
    if name:
        return name
    return item.get('domain') or ''


def _item_key(item, key_field=None):
    """Return the lookup key for a config item.

    When *key_field* is given (e.g. ``'domain'`` for services), use that
    field directly.  Otherwise fall back to :func:`_effective_name`.
    """
    if key_field:
        return item.get(key_field) or _effective_name(item)
    return _effective_name(item)


def _classify(desired_list, current_map, protected=None,
              key_field=None):
    """Classify resources into new/existing/remove/orphaned.

    Returns (present_names, remove_names, orphaned_names) where
    present_names includes both new and existing.
    """
    protected = protected or []
    present_names = []
    remove_names = []

    for item in desired_list:
        name = _item_key(item, key_field)
        state = item.get('state', 'present')
        if state == 'absent':
            if name in current_map:
                remove_names.append(name)
        else:
            present_names.append(name)

    current_names = set(current_map.keys())
    desired_names = set(
        _item_key(item, key_field) for item in desired_list)
    orphaned = sorted(current_names - desired_names - set(protected))

    return present_names, remove_names, orphaned


def _resolve_peer_name(peer_value, peer_ids, peer_id_name):
    """Resolve a peer field value (UUID or name) to a human-readable name.

    The API may store peer as a UUID or as a name (legacy data created
    before name-to-ID resolution was added). This handles both cases.
    """
    if not peer_value:
        return ''
    peer_id = _extract_peer_id(peer_value)
    # UUID → name via reverse map
    name = peer_id_name.get(peer_id, '')
    if name:
        return name
    # Already a name (exists as a key in name→ID map)
    if peer_id in peer_ids:
        return peer_id
    # Unknown — return as-is
    return peer_id


def _as_bool(value):
    """Read a config value the way a module's boolean option would.

    A config is plain YAML, so a boolean may arrive quoted. Anything a module
    would reject is returned as is, so it reads as a change.
    """
    if value is None or isinstance(value, bool):
        return value
    try:
        return _check_type_bool(value)
    except (TypeError, ValueError):
        return value


def _resource_key(resource):
    """Identify a network resource the way ``netbird_network`` matches one.

    By name when it has one, otherwise by address.
    """
    name = (resource.get('name') or '').strip()
    if name:
        return ('name', name)
    return ('address', resource.get('address'))


def _compare_network_resources(current_resources, desired_resources, group_ids):
    """Compare a network's resources on the fields ``netbird_network`` syncs."""
    current_resources = current_resources or []
    if any(not isinstance(r, dict) for r in current_resources):
        # The networks list carries resource IDs only. Without the resources
        # themselves nothing can be said, and saying nothing would read as
        # "unchanged".
        return ['resources: could not be compared (resource details were not fetched)']

    diffs = []
    current_by_key = {}
    for resource in current_resources:
        current_by_key.setdefault(_resource_key(resource), resource)

    seen = set()
    for desired in desired_resources:
        if not isinstance(desired, dict):
            continue
        key = _resource_key(desired)
        label = key[1]
        seen.add(key)
        current = current_by_key.get(key)
        if current is None:
            diffs.append('resource[{0}]: + NEW'.format(label))
            continue
        cur_address = current.get('address') or ''
        des_address = desired.get('address') or ''
        if cur_address != des_address:
            diffs.append('resource[{0}]: address {1} \u2192 {2}'.format(label, cur_address, des_address))
        if (current.get('description') or '') != (desired.get('description') or ''):
            diffs.append('resource[{0}]: description changed'.format(label))
        cur_enabled = current.get('enabled', True)
        des_enabled = _as_bool(desired.get('enabled', True))
        if cur_enabled != des_enabled:
            diffs.append('resource[{0}]: enabled {1} \u2192 {2}'.format(label, cur_enabled, des_enabled))
        cur_groups = set(_extract_ids(current.get('groups') or []))
        des_groups = set(_resolve_group_list(desired.get('groups') or [], group_ids))
        if cur_groups != des_groups:
            diffs.append('resource[{0}]: groups changed'.format(label))

    for resource in current_resources:
        key = _resource_key(resource)
        if key not in seen:
            diffs.append('resource[{0}]: - REMOVED'.format(key[1]))

    return diffs


def _description_changed(current, desired):
    """Whether an apply would change the description.

    The modules keep the current description when the config leaves it out,
    and the configure role passes a null description as left out. An empty
    string clears it.
    """
    if desired.get('description') is None:
        return False
    return (current.get('description') or '') != desired['description']


def _router_label(key, peer_ids, peer_id_name, group_ids):
    """Name a router by its key, the peer ID or the sorted peer group IDs ``netbird_network`` matches on."""
    peer, groups = key
    if peer or not groups:
        return _resolve_peer_name(peer, peer_ids, peer_id_name)
    names = dict((group_id, name) for name, group_id in group_ids.items())
    return 'peer_groups: ' + ', '.join(names.get(g, g) for g in groups)


def _compare_network(current, desired, peer_ids, peer_id_name, group_ids=None):
    """Compare a single network (including routers and resources) and return list of change descriptions."""
    diffs = []
    group_ids = group_ids or {}

    if _description_changed(current, desired):
        diffs.append('description: "{0}" \u2192 "{1}"'.format(
            current.get('description') or '', desired.get('description') or ''))

    # Routers, matched by peer ID or sorted peer group IDs as netbird_network matches them.
    current_routers = current.get('routers') or []
    desired_routers = desired.get('routers') or []
    # Routers are synced only when the config states them, so routers that
    # are left out are not removed.
    if desired.get('routers') is None:
        current_routers = []

    # The module refuses both keys on one router, whatever their values, and changes nothing.
    if any(isinstance(r, dict) and 'peer' in r and 'peer_groups' in r for r in desired_routers):
        return ['routers: refused by netbird_network: parameters are mutually exclusive: peer|peer_groups']

    cr_by_key = {}
    for cr in current_routers:
        key = (_extract_peer_id(cr.get('peer')), tuple(sorted(_extract_ids(cr.get('peer_groups') or []))))
        cr_by_key[key] = cr
    # The role resolves a name before an ID, and the module keeps the last router for a key.
    dr_by_key = {}
    for dr in desired_routers:
        groups = (str(group_ids.get(g, g)) for g in dr.get('peer_groups') or [])
        dr_by_key[(peer_ids.get(dr.get('peer'), dr.get('peer') or ''), tuple(sorted(groups)))] = dr

    for key, dr in dr_by_key.items():
        label = _router_label(key, peer_ids, peer_id_name, group_ids)
        if key in cr_by_key:
            cr = cr_by_key[key]

            cr_metric = int(cr.get('metric') or 9999)
            dr_metric = int(dr.get('metric') or 9999)
            if cr_metric != dr_metric:
                diffs.append('router[{0}]: metric {1} \u2192 {2}'.format(label, cr_metric, dr_metric))

            cr_masq = cr.get('masquerade')
            dr_masq = _as_bool(dr.get('masquerade', True))
            if cr_masq != dr_masq:
                diffs.append('router[{0}]: masquerade {1} \u2192 {2}'.format(label, cr_masq, dr_masq))

            cr_enabled = cr.get('enabled')
            dr_enabled = _as_bool(dr.get('enabled', True))
            if cr_enabled != dr_enabled:
                diffs.append('router[{0}]: enabled {1} \u2192 {2}'.format(label, cr_enabled, dr_enabled))
        else:
            diffs.append('router[{0}]: + NEW'.format(label))

    for key in cr_by_key:
        if key not in dr_by_key:
            diffs.append('router[{0}]: - REMOVED'.format(_router_label(key, peer_ids, peer_id_name, group_ids)))

    # Resources are synced only when the config states them.
    if isinstance(desired.get('resources'), list):
        diffs.extend(_compare_network_resources(
            current.get('resources'), desired['resources'], group_ids or {}))

    return diffs


def _nameserver_key(nameserver):
    """Identify a nameserver the way ``netbird_dns`` compares one.

    The module updates a nameserver group when ip, ns_type or port differs,
    reading a missing ns_type as udp and a missing port as 53.
    """
    port = nameserver.get('port', 53)
    if isinstance(port, str):
        # The module takes a port written as a string and sends a number.
        try:
            port = int(port)
        except ValueError:
            pass
    return (
        nameserver.get('ip', ''),
        nameserver.get('ns_type', 'udp'),
        port,
    )


def _sorted_nameserver_keys(nsgroup):
    """Return a nameserver group's nameserver keys in a stable order.

    Sorted on their text form, so a value the module would reject (a null
    port, say) is compared rather than raising.
    """
    keys = [_nameserver_key(ns) for ns in (nsgroup.get('nameservers') or [])]
    return sorted(keys, key=lambda key: [str(part) for part in key])


def _compare_dns(current, desired, group_ids):
    """Compare a single DNS nameserver group and return list of change descriptions."""
    diffs = []

    if _description_changed(current, desired):
        diffs.append('description changed')

    for field, default in (('enabled', True), ('primary', False)):
        cur_value = bool(current.get(field, default))
        des_value = _as_bool(desired.get(field))
        if des_value is None:
            des_value = default
        if cur_value != des_value:
            diffs.append('{0}: {1} \u2192 {2}'.format(field, cur_value, des_value))

    # netbird_dns keeps the current search_domains_enabled when the config
    # leaves it out.
    des_search = _as_bool(desired.get('search_domains_enabled'))
    cur_search = current.get('search_domains_enabled')
    if des_search is not None and cur_search != des_search:
        diffs.append('search_domains_enabled: {0} \u2192 {1}'.format(cur_search, des_search))

    cur_domains = sorted(current.get('domains') or [])
    des_domains = sorted(desired.get('domains') or [])
    if cur_domains != des_domains:
        diffs.append('domains changed')

    if _sorted_nameserver_keys(current) != _sorted_nameserver_keys(desired):
        diffs.append('nameservers changed')

    cur_groups = sorted(_extract_ids(current.get('groups') or []))
    des_groups = sorted(group_ids.get(g, g) for g in (desired.get('groups') or []))
    if cur_groups != des_groups:
        diffs.append('groups changed')

    return diffs


_RULE_VALUE_FIELDS = frozenset(('name', 'enabled', 'bidirectional', 'protocol', 'action'))


def _resolve_resource(resource, peer_ids, resource_ids):
    """Turn a config rule's ``{name, type}`` into the ``{id, type}`` an apply sends.

    A peer name is read from ``peer_ids``, any other type from
    ``resource_ids`` (network resource name -> the IDs that carry it). A
    resource name with no single ID is kept apart from every ID, so a
    reference to something that does not exist yet shows as a change even
    when the name reads like the ID the rule has now.
    """
    if not isinstance(resource, dict) or 'name' not in resource or resource.get('id'):
        return resource
    name = resource['name']
    if resource.get('type') == 'peer':
        return {'id': peer_ids.get(name, name), 'type': 'peer'}
    ids = resource_ids.get(str(name).strip()) or []
    return {'id': ids[0] if len(ids) == 1 else ('name', name), 'type': resource.get('type')}


def _desired_rule(rule, group_ids, peer_ids, resource_ids):
    """A config rule as ``netbird_policy`` receives it from the configure role.

    The role resolves group and peer names to IDs and drops empty group lists
    before the module runs, and the module turns ports into trimmed strings
    and port range bounds into numbers. A name that does not resolve
    is kept, so it reads as a change.
    """
    result = dict((k, v) for k, v in rule.items() if v is not None)
    for field in ('sources', 'destinations'):
        if result.get(field):
            result[field] = _resolve_group_list(result[field], group_ids)
        else:
            result.pop(field, None)
    for field in ('enabled', 'bidirectional'):
        if field in result:
            result[field] = _as_bool(result[field])
    if 'name' in result:
        result['name'] = str(result['name'])
    if 'ports' in result:
        # A list option takes a comma-separated string or a single number
        # too. The string is split as the argument parsing splits it, without
        # trimming spaces.
        ports = result['ports']
        if isinstance(ports, str):
            ports = ports.split(',')
        elif not isinstance(ports, list):
            ports = [ports]
        result['ports'] = [str(port).strip() for port in ports]
    if isinstance(result.get('port_ranges'), list):
        ranges = []
        for port_range in result['port_ranges']:
            if isinstance(port_range, dict):
                port_range = dict(port_range)
                for bound in ('start', 'end'):
                    try:
                        port_range[bound] = int(port_range.get(bound))
                    except (TypeError, ValueError):
                        pass
            ranges.append(port_range)
        result['port_ranges'] = ranges
    for field in ('source_resource', 'destination_resource'):
        if field in result:
            result[field] = _resolve_resource(result[field], peer_ids, resource_ids)
    if isinstance(result.get('authorized_groups'), dict):
        groups = list(result['authorized_groups'])
        result['authorized_groups'] = dict(zip(
            _resolve_group_list(groups, group_ids),
            (result['authorized_groups'][group] for group in groups)))
    return result


def _compare_rules(current_rules, desired_rules, group_ids, peer_ids, resource_ids):
    """Compare a policy's rules the way ``netbird_policy`` does.

    Rules are paired in name order and compared on the fields the module
    compares, with the module's own normalization.
    """
    current_rules = [r for r in (current_rules or []) if isinstance(r, dict)]
    desired_rules = [_desired_rule(r, group_ids, peer_ids, resource_ids)
                     for r in desired_rules if isinstance(r, dict)]
    if len(current_rules) != len(desired_rules):
        return ['rules: {0} \u2192 {1}'.format(len(current_rules), len(desired_rules))]

    # The module keeps a netbird-ssh rule's authorized_groups when the config
    # does not state them, taking them from the existing rule of the same name.
    desired_rules = _carry_over_authorized_groups(desired_rules, current_rules)

    diffs = []
    pairs = zip(sorted(current_rules, key=lambda r: r.get('name') or ''),
                sorted(desired_rules, key=lambda r: r.get('name') or ''))
    for current, desired in pairs:
        cur = _normalize_rule(current)
        des = _normalize_rule(desired)
        label = cur['name'] or des['name']
        for field in sorted(cur):
            if cur[field] == des[field]:
                continue
            if field in _RULE_VALUE_FIELDS:
                diffs.append('rule[{0}]: {1}: {2} \u2192 {3}'.format(label, field, cur[field], des[field]))
            elif field == 'ports':
                diffs.append('rule[{0}]: ports: {1} \u2192 {2}'.format(
                    label, ', '.join(cur[field]) or 'none', ', '.join(des[field]) or 'none'))
            else:
                diffs.append('rule[{0}]: {1} changed'.format(label, field))
    return diffs


def _compare_policy(current, desired, group_ids=None, posture_check_ids=None, peer_ids=None,
                    resource_ids=None):
    """Compare a single policy and return list of change descriptions.

    Follows what the configure role passes to ``netbird_policy``: enabled
    always; description, posture checks and rules only when the config states
    them.
    """
    group_ids = group_ids or {}
    posture_check_ids = posture_check_ids or {}
    peer_ids = peer_ids or {}
    resource_ids = resource_ids or {}
    diffs = []

    if _description_changed(current, desired):
        diffs.append('description changed')

    cur_enabled = bool(current.get('enabled', True))
    des_enabled = _as_bool(desired.get('enabled'))
    if des_enabled is None:
        des_enabled = True
    if cur_enabled != des_enabled:
        diffs.append('enabled: {0} \u2192 {1}'.format(cur_enabled, des_enabled))

    # A list that is present but null reaches the module as an empty list.
    des_posture = desired.get('source_posture_checks') if 'source_posture_checks' in desired else False
    if des_posture is None:
        des_posture = []
    if isinstance(des_posture, list):
        cur_checks = set(_extract_ids(current.get('source_posture_checks') or []))
        des_checks = set(posture_check_ids.get(check, check) for check in des_posture)
        if cur_checks != des_checks:
            diffs.append('source_posture_checks changed')

    if isinstance(desired.get('rules'), list):
        diffs.extend(_compare_rules(current.get('rules'), desired['rules'], group_ids, peer_ids,
                                    resource_ids))

    return diffs


def _compare_group(current, desired):
    """Compare a group on what the configure role passes to ``netbird_group``.

    That is its peers, and only when the config states them.
    """
    if not isinstance(desired.get('peers'), list):
        return []
    if set(_extract_ids(current.get('peers') or [])) != set(_extract_ids(desired['peers'])):
        return ['peers changed']
    return []


def _compare_posture_check(current, desired):
    """Compare a posture check the way ``netbird_posture_check`` does.

    A description left out of the config keeps its current value. Each check
    is compared as a whole, with null checks left out.
    """
    diffs = []
    if _description_changed(current, desired):
        diffs.append('description changed')

    if isinstance(desired.get('checks'), dict):
        cur_checks = dict((k, v) for k, v in (current.get('checks') or {}).items() if v is not None)
        des_checks = dict((k, v) for k, v in desired['checks'].items() if v is not None)
        for name in sorted(set(cur_checks) | set(des_checks)):
            if name not in cur_checks:
                diffs.append('checks.{0}: + added'.format(name))
            elif name not in des_checks:
                diffs.append('checks.{0}: - removed'.format(name))
            elif cur_checks[name] != des_checks[name]:
                diffs.append('checks.{0} changed'.format(name))
    return diffs


def _compare_setup_key(current, desired, group_ids):
    """Compare a setup key on the two things an existing key can have changed.

    The API lets an update set ``revoked`` and ``auto_groups`` and nothing
    else. The type, usage limit, ephemeral flag, extra DNS labels and expiry
    are fixed when the key is created, so they are left out here:
    ``netbird_setup_key`` does not change them either. At apply time it warns
    about a requested type, usage limit, ephemeral flag or extra DNS labels
    value that differs from the key's, unless the value is the option's
    default; it never compares the expiry. A revoked key stays revoked,
    because the API does not allow un-revoking one.
    """
    diffs = []
    cur_revoked = bool(current.get('revoked', False))
    des_revoked = _as_bool(desired.get('revoked', False))
    if des_revoked is None:
        des_revoked = False
    if not cur_revoked and cur_revoked != des_revoked:
        diffs.append('revoked: {0} \u2192 {1}'.format(cur_revoked, des_revoked))

    # A list that is present but null reaches the module as an empty list.
    des_auto_groups = desired.get('auto_groups') if 'auto_groups' in desired else False
    if des_auto_groups is None:
        des_auto_groups = []
    if isinstance(des_auto_groups, list):
        cur_groups = set(_extract_ids(current.get('auto_groups') or []))
        des_groups = set(_resolve_group_list(des_auto_groups, group_ids))
        if cur_groups != des_groups:
            diffs.append('auto_groups changed')
    return diffs


def _record_key(record):
    return (record.get('name') or '', record.get('type') or '')


def _record_ttl(record):
    ttl = record.get('ttl', 300)
    try:
        return int(ttl)
    except (TypeError, ValueError):
        return ttl


def _compare_dns_zone(current, desired, group_ids):
    """Compare a DNS zone on what the configure role passes to ``netbird_dns_zone``.

    The role fills in enabled (true), enable_search_domain (false) and
    distribution_groups (none) when the config leaves them out, so those are
    compared with the same defaults. The domain and the records are compared
    only when the config states them. Records are matched by name and type.
    """
    diffs = []
    if desired.get('domain') is not None and current.get('domain') != desired['domain']:
        diffs.append('domain: {0} \u2192 {1}'.format(current.get('domain'), desired['domain']))

    for field, default in (('enabled', True), ('enable_search_domain', False)):
        des_value = _as_bool(desired.get(field))
        if des_value is None:
            des_value = default
        if current.get(field) != des_value:
            diffs.append('{0}: {1} \u2192 {2}'.format(field, current.get(field), des_value))

    cur_groups = set(_extract_ids(current.get('distribution_groups') or []))
    des_groups = set(_resolve_group_list(desired.get('distribution_groups') or [], group_ids))
    if cur_groups != des_groups:
        diffs.append('distribution_groups changed')

    if isinstance(desired.get('records'), list):
        cur_records = dict((_record_key(r), r) for r in (current.get('records') or [])
                           if isinstance(r, dict))
        des_records = dict((_record_key(r), r) for r in desired['records'] if isinstance(r, dict))
        for key in sorted(set(cur_records) | set(des_records)):
            label = 'record[{0} {1}]'.format(*key)
            if key not in cur_records:
                diffs.append('{0}: + NEW'.format(label))
            elif key not in des_records:
                diffs.append('{0}: - REMOVED'.format(label))
            else:
                cur, des = cur_records[key], des_records[key]
                if cur.get('content', '') != des.get('content', ''):
                    diffs.append('{0}: content {1} \u2192 {2}'.format(
                        label, cur.get('content', ''), des.get('content', '')))
                if _record_ttl(cur) != _record_ttl(des):
                    diffs.append('{0}: ttl {1} \u2192 {2}'.format(label, _record_ttl(cur), _record_ttl(des)))
    return diffs


def _compare_service_domain(current, desired):
    """Compare a custom domain the way ``netbird_service_domain`` acts on one.

    A different target cluster means the domain is deleted and created again.
    Otherwise the only action is validating a domain that is not validated
    yet, when the config asks for it.
    """
    des_cluster = desired.get('target_cluster')
    if des_cluster is not None and current.get('target_cluster') != des_cluster:
        return ['target_cluster: {0} \u2192 {1} (delete and re-create)'.format(
            current.get('target_cluster'), des_cluster)]
    if _as_bool(desired.get('validate')) is True and not current.get('validated', False):
        return ['validate: will be validated']
    return []


def _flatten_target(target):
    """Flatten a target's nested ``options`` dict to top-level keys.

    The API returns targets with ``options: {direct_upstream: true, ...}``
    while the export template (and the module's input schema) writes these
    as top-level keys.  Normalizing to the flat shape lets the comparison
    work on either representation.

    Missing boolean options are filled in so both sides say what is really
    meant. An API target (one with ``options``; ``_compare_service`` gives
    every API target one) omits a boolean when it is false. A config target
    (``netbird_service`` input, which has no ``options`` key) gets the module's
    defaults for absent keys, because those are what an apply sends: a config
    that leaves out ``enabled`` applies it as true, which re-enables a
    disabled target, so the preview has to show that change rather than skip
    the key. An explicit null is left as is -- the module rejects it -- so it
    reads as a change. ``direct_upstream`` has no module default: left out or
    null, the target keeps the value it has, so the key is dropped and not
    compared.
    """
    flat = {k: v for k, v in target.items() if k != 'options'}
    if 'options' in target:
        options = target.get('options')
        if not isinstance(options, dict):
            options = {}
        for key in _TARGET_OPTIONS:
            if options.get(key) is not None:
                flat.setdefault(key, options[key])
            elif key in _TARGET_BOOL_OPTIONS:
                flat.setdefault(key, False)
        # The module reads a target without ``enabled`` as enabled.
        flat.setdefault('enabled', True)
    else:
        for key, default in _MODULE_TARGET_DEFAULTS.items():
            flat.setdefault(key, default)
        if flat.get('direct_upstream') is None:
            flat.pop('direct_upstream', None)
        for key in sorted(k for k in _CONFIG_TARGET_BOOLS if k in flat):
            # The module's argument parsing converts quoted and numeric
            # booleans ("off", "yes", 1, 0) with this same check; anything it
            # would reject is left as is, so it reads as a change rather than
            # as a valid value.
            if flat[key] is not None and not isinstance(flat[key], bool):
                try:
                    flat[key] = _check_type_bool(flat[key])
                except (TypeError, ValueError):
                    pass
    return flat


def _unsupported_nested_options(target):
    # A presence marker rather than the value: ``options: null`` is rejected
    # by the module too, and a None value would be dropped before comparing.
    flat = {k: v for k, v in target.items() if k != 'options'}
    flat['options (not a netbird_service target option)'] = True
    return flat


def _target_match_key(target):
    """Pair a desired target with its API counterpart.

    The export omits ``path`` when it is ``/``, and the API treats an unset
    path as ``/``, so both normalize to it. A subnet target's host is part of
    its identity (the API returns it as stored), as in ``netbird_service``;
    other types have their host rewritten by the API on read.
    """
    host = target.get('host') if (target.get('target_type') or 'subnet') == 'subnet' else None
    return (target.get('target_id'), host, target.get('port'),
            target.get('path') or '/')


def _take_match(candidates, target):
    """Pop the desired target matching ``target``, same enabled state first.

    A path may hold an enabled target and a disabled standby that share every
    key field; pairing them one-to-one keeps one from hiding the other.
    """
    pool = candidates.get(_target_match_key(target))
    if not pool:
        return None
    enabled = bool(target.get('enabled', True))
    protocol = target.get('protocol') or 'http'
    action = target.get('access_action') or 'inherit'

    # Same enabled state, protocol (module default http) and action first,
    # then the fewest other differences among the fields the config states:
    # standbys sharing a key are told apart by what they are, not by their
    # order in the list. An action only counts where the config states one.
    def rank(t):
        others = sum(1 for k, v in t.items()
                     if k not in ('enabled', 'protocol', 'access_action') and target.get(k) != v)
        return (bool(t.get('enabled', True)) != enabled,
                (t.get('protocol') or 'http') != protocol,
                'access_action' in t and t['access_action'] != action,
                others)
    match = min(pool, key=rank)
    pool.remove(match)
    return match


def _resolve_group_list(names, group_ids):
    """Resolve a list of group names to IDs using group_ids map.

    Values that are already known IDs pass through unchanged.
    """
    if not group_ids:
        return list(names)
    known_ids = set(group_ids.values())
    return [group_ids.get(n, n) if n not in known_ids else n
            for n in names]


def _compare_service(current, desired, group_ids=None):
    """Compare a single service using recursive normalized diff.

    Server-computed fields (id, meta, proxy_cluster, etc.) are excluded.
    Only fields present in the desired config are compared, so omitted
    optional fields do not trigger false positives.

    group_ids resolves exported group names back to IDs before comparison
    (access_groups and auth.bearer_auth.distribution_groups).

    Targets are flattened from the API's nested options shape to match the
    export's flat shape.

    Auth sub-dicts are filtered to only compare declared sub-keys (e.g.
    exported bearer_auth-only config does not report password_auth as
    removed).
    """
    group_ids = group_ids or {}

    # Read every API target as one: older servers leave ``options`` out
    # entirely when no option is set, which would otherwise look like a
    # config target and pick up the module's defaults.
    if isinstance(current.get('targets'), list):
        current = dict(current, targets=[
            dict(t, options=t.get('options') or {}) if isinstance(t, dict) else t
            for t in current['targets']])
    # A config target has no ``options`` (netbird_service rejects the key and
    # takes the options flat). Keep a nested one visible under a name that
    # says so, rather than read it as API data that happens to match.
    if isinstance(desired.get('targets'), list):
        desired = dict(desired, targets=[
            _unsupported_nested_options(t) if isinstance(t, dict) and 'options' in t else t
            for t in desired['targets']])

    cur = {k: _normalize(v) for k, v in current.items()
           if k not in _SERVICE_SKIP and v is not None}
    des = {k: _normalize(v) for k, v in desired.items()
           if k not in _SERVICE_SKIP and v is not None}

    # access_groups: normalize to sorted ID lists
    if 'access_groups' in cur:
        cur['access_groups'] = sorted(
            _extract_ids(current.get('access_groups') or []))
    if 'access_groups' in des:
        des['access_groups'] = sorted(
            _resolve_group_list(desired.get('access_groups') or [], group_ids))

    # targets: flatten nested options to top-level keys, then filter each
    # API target to only the keys its matched desired target declares (the
    # export omits defaults like path='/' and path_rewrite='preserve', and
    # different targets may declare different optional keys). The path is part
    # of the match: path-routed targets usually share one resource and port,
    # and without it they collapse onto a single desired target, so one
    # target's declared keys (path, access_action) leak onto the others.
    if 'targets' in des:
        des_flat = [_flatten_target(t)
                    for t in (desired.get('targets') or [])]
        des_by_key = {}
        for t in des_flat:
            # access_action: null is unset for the module, which then keeps the
            # current action, so it is not a declaration to compare.
            if 'access_action' in t and t['access_action'] is None:
                del t['access_action']
            if 'path' in t:
                t['path'] = t['path'] or '/'
            des_by_key.setdefault(_target_match_key(t), []).append(t)
        des['targets'] = _normalize(des_flat)
        if 'targets' in cur:
            filtered_cur_targets = []
            for t in (current.get('targets') or []):
                flat = _flatten_target(t)
                match = _take_match(des_by_key, flat)
                if match is not None:
                    # A server without per-target actions applies the
                    # service's authentication everywhere, which is what
                    # inherit means.
                    if 'access_action' in match:
                        flat.setdefault('access_action', 'inherit')
                    # The API may leave out a root path the config states.
                    if 'path' in match:
                        flat['path'] = flat.get('path') or '/'
                    flat = {k: v for k, v in flat.items() if k in match}
                filtered_cur_targets.append(flat)
            cur['targets'] = _normalize(filtered_cur_targets)
    elif 'targets' in cur:
        cur['targets'] = _normalize([
            _flatten_target(t) for t in (current.get('targets') or [])])

    # auth: resolve distribution_groups and filter to declared sub-keys
    cur_auth = current.get('auth')
    des_auth = desired.get('auth')
    if isinstance(des_auth, dict) and isinstance(cur_auth, dict):
        filtered_auth_cur = {}
        filtered_auth_des = {}
        for scheme in des_auth:
            if scheme in cur_auth:
                cur_scheme = dict(cur_auth[scheme] or {})
                des_scheme = dict(des_auth[scheme] or {})
                # resolve bearer distribution_groups names → IDs
                if scheme == 'bearer_auth':
                    if 'distribution_groups' in cur_scheme:
                        cur_scheme['distribution_groups'] = sorted(
                            _extract_ids(
                                cur_scheme.get('distribution_groups') or []))
                    if 'distribution_groups' in des_scheme:
                        des_scheme['distribution_groups'] = sorted(
                            _resolve_group_list(
                                des_scheme.get('distribution_groups') or [],
                                group_ids))
                filtered_auth_cur[scheme] = _normalize(cur_scheme)
                filtered_auth_des[scheme] = _normalize(des_scheme)
            else:
                filtered_auth_des[scheme] = _normalize(des_auth[scheme])
        cur['auth'] = filtered_auth_cur
        des['auth'] = filtered_auth_des
    elif 'auth' in des and des_auth is None:
        des.pop('auth', None)

    # compare only keys the desired config declares
    filtered_cur = {k: cur.get(k) for k in des if k in cur}
    return _deep_diff(filtered_cur, des)


def _compare_an_provider(current, desired):
    """Compare an agent-network provider, skipping sealed api_key.

    The API returns ``provider_id`` for the catalog type, but the module
    config uses ``catalog_provider_id``.  Normalize so comparison works.
    """
    cur = {k: _normalize(v) for k, v in current.items() if k not in _AN_PROVIDER_SKIP}
    if 'provider_id' in cur and 'catalog_provider_id' not in cur:
        cur['catalog_provider_id'] = cur.pop('provider_id')
    des = {k: _normalize(v) for k, v in desired.items() if k not in _AN_PROVIDER_SKIP}
    filtered_cur = {k: cur.get(k) for k in des if k in cur}
    return _deep_diff(filtered_cur, des)


def _compare_an_resource(current, desired, group_ids=None,
                         provider_ids=None, guardrail_ids=None):
    """Compare a generic AN resource (policy, guardrail, budget rule)."""
    group_ids = group_ids or {}
    provider_ids = provider_ids or {}
    guardrail_ids = guardrail_ids or {}
    cur = {k: _normalize(v) for k, v in current.items() if k not in _AN_SKIP}
    des = {k: _normalize(v) for k, v in desired.items() if k not in _AN_SKIP}

    for field in ('source_groups', 'target_groups'):
        if field in cur:
            cur[field] = sorted(_extract_ids(current.get(field) or []))
        if field in des:
            des[field] = sorted(
                group_ids.get(g, g) for g in (desired.get(field) or []))

    if 'destination_provider_ids' in cur:
        cur['destination_provider_ids'] = sorted(
            _extract_ids(current.get('destination_provider_ids') or []))
    if 'destination_provider_ids' in des:
        des['destination_provider_ids'] = sorted(
            provider_ids.get(n, n)
            for n in (desired.get('destination_provider_ids') or []))

    if 'guardrail_ids' in cur:
        cur['guardrail_ids'] = sorted(
            _extract_ids(current.get('guardrail_ids') or []))
    if 'guardrail_ids' in des:
        des['guardrail_ids'] = sorted(
            guardrail_ids.get(n, n)
            for n in (desired.get('guardrail_ids') or []))

    filtered_cur = {k: cur.get(k) for k in des if k in cur}
    return _deep_diff(filtered_cur, des)


def netbird_diff(desired_list, current_map, resource_type='simple', **kwargs):
    """Compute diff between desired config and current API state.

    Args:
        desired_list: list of desired resource dicts from YAML config
        current_map: dict mapping resource names to current API state
        resource_type: 'network', 'dns', 'policy', 'service', 'group',
            'posture_check', 'setup_key', 'dns_zone', 'service_domain', an
            agent-network type, or 'simple'. Each named type is compared on
            the fields the configure role applies. 'simple' only tells
            whether an item exists.
        **kwargs: peer_ids, peer_id_name, group_ids, posture_check_ids, resource_ids,
            protected, key_field

    Returns:
        dict with: new, changed (dict of name: [changes]), unchanged, remove, orphaned
    """
    if not isinstance(desired_list, list):
        desired_list = []
    if not isinstance(current_map, dict):
        current_map = {}

    peer_ids = kwargs.get('peer_ids') or {}
    peer_id_name = kwargs.get('peer_id_name') or {}
    group_ids = kwargs.get('group_ids') or {}
    posture_check_ids = kwargs.get('posture_check_ids') or {}
    provider_ids = kwargs.get('provider_ids') or {}
    guardrail_ids = kwargs.get('guardrail_ids') or {}
    resource_ids = kwargs.get('resource_ids') or {}
    protected = kwargs.get('protected') or []
    key_field = kwargs.get('key_field')

    present_names, remove_names, orphaned = _classify(
        desired_list, current_map, protected, key_field=key_field)

    new_names = []
    changed = {}
    unchanged = []

    desired_by_name = {_item_key(item, key_field): item
                       for item in desired_list
                       if _item_key(item, key_field)}

    for name in present_names:
        if name not in current_map:
            new_names.append(name)
            continue

        current = current_map[name]
        desired = desired_by_name.get(name, {})

        if resource_type == 'network':
            diffs = _compare_network(current, desired, peer_ids, peer_id_name, group_ids)
        elif resource_type == 'dns':
            diffs = _compare_dns(current, desired, group_ids)
        elif resource_type == 'policy':
            diffs = _compare_policy(current, desired, group_ids, posture_check_ids, peer_ids,
                                    resource_ids)
        elif resource_type == 'group':
            diffs = _compare_group(current, desired)
        elif resource_type == 'posture_check':
            diffs = _compare_posture_check(current, desired)
        elif resource_type == 'setup_key':
            diffs = _compare_setup_key(current, desired, group_ids)
        elif resource_type == 'dns_zone':
            diffs = _compare_dns_zone(current, desired, group_ids)
        elif resource_type == 'service_domain':
            diffs = _compare_service_domain(current, desired)
        elif resource_type == 'service':
            diffs = _compare_service(current, desired, group_ids)
        elif resource_type == 'an_provider':
            diffs = _compare_an_provider(current, desired)
        elif resource_type in ('an_policy', 'an_guardrail', 'an_budget_rule'):
            diffs = _compare_an_resource(current, desired, group_ids,
                                         provider_ids, guardrail_ids)
        else:
            diffs = []

        if diffs:
            changed[name] = diffs
        else:
            unchanged.append(name)

    return {
        'new': new_names,
        'changed': changed,
        'unchanged': unchanged,
        'remove': remove_names,
        'orphaned': orphaned,
    }


def netbird_format_diff(diff_result, title, pad=60):
    """Format a diff result dict into display lines.

    Args:
        diff_result: output from netbird_diff filter
        title: section title (e.g. "Networks", "Groups")
        pad: total width of the title bar

    Returns:
        list of formatted strings
    """
    if not isinstance(diff_result, dict):
        return ['── {0} ──'.format(title), '  (error: invalid diff data)']

    separator = '── {0} '.format(title).ljust(pad, '─')
    lines = [separator]

    new = diff_result.get('new', [])
    changed = diff_result.get('changed', {})
    unchanged = diff_result.get('unchanged', [])
    remove = diff_result.get('remove', [])
    orphaned = diff_result.get('orphaned', [])

    has_content = any([new, changed, unchanged, remove, orphaned])

    if not has_content:
        lines.append('  (not configured \u2014 skipped)')
        return lines

    if not any([new, changed, remove, orphaned]) and unchanged:
        # Only unchanged resources
        for name in unchanged:
            lines.append('  = OK:      "{0}"'.format(name))
        return lines

    for name in new:
        lines.append('  + ADD:     "{0}"'.format(name))
    for name in remove:
        lines.append('  - REMOVE:  "{0}"'.format(name))
    for name in orphaned:
        lines.append('  - ORPHAN:  "{0}" (not in config)'.format(name))
    for name, changes in changed.items():
        lines.append('  ~ CHANGED: "{0}"'.format(name))
        for change in changes:
            lines.append('      {0}'.format(change))
    for name in unchanged:
        lines.append('  = OK:      "{0}"'.format(name))

    return lines


class FilterModule(object):
    """NetBird diff filter plugins."""

    def filters(self):
        return {
            'netbird_diff': netbird_diff,
            'netbird_format_diff': netbird_format_diff,
        }
