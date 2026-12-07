# -*- coding: utf-8 -*-
# Copyright: (c) 2024, Community
# GNU General Public License v3.0+

"""Ansible filter plugins for resolving NetBird name references to API IDs."""

from __future__ import absolute_import, division, print_function
__metaclass__ = type

from ansible.errors import AnsibleFilterError


def _resolve_names(names, id_map, kind='group', context='', missing=None):
    """Resolve a list of names using an ID map.

    A value passes through unchanged if it is already a known API ID (i.e.
    appears as a value in id_map), which keeps YAML configs that reference
    groups/checks by raw ID working. An unknown value (neither a known name
    nor a known ID) raises AnsibleFilterError so that silent typos don't
    produce half-applied resources.

    When ``missing`` is a list, unresolved names are appended to it as
    ``{'kind', 'name', 'context'}`` dicts instead of raising. This is the
    pre-flight collection mode used by ``netbird_missing_refs`` -- it lets the
    configure role gather every bad reference up front and fail before any API
    mutation, rather than aborting mid-apply on the first one.
    """
    if not names:
        return []
    known_ids = set(id_map.values())
    resolved = []
    for name in names:
        if name in id_map:
            resolved.append(id_map[name])
        elif name in known_ids:
            resolved.append(name)
        elif missing is not None:
            missing.append({'kind': kind, 'name': name, 'context': context})
        else:
            raise AnsibleFilterError(
                "Unknown %s '%s'%s. It is neither a known %s name nor an "
                "existing %s ID. Check for typos or a missing %s definition."
                % (kind, name, (" in " + context) if context else '',
                   kind, kind, kind)
            )
    return resolved


def _resolve_setup_key(sk, group_ids, missing=None):
    """Resolve a single setup key's auto_groups."""
    result = dict(sk)
    if 'auto_groups' in sk:
        result['auto_groups'] = _resolve_names(
            sk['auto_groups'], group_ids,
            kind='group',
            context="setup key '%s' auto_groups" % sk.get('name', '<unnamed>'),
            missing=missing,
        )
    return result


def _resolve_resource_ref(resource, peer_ids, resource_ids=None, context='', missing=None):
    """Resolve a rule's ``{name, type}`` resource reference to ``{id, type}``.

    A peer name is looked up in ``peer_ids``, any other type (host, subnet,
    domain) in ``resource_ids``, which maps a network resource name to the
    IDs of the resources that carry it (see ``netbird_resource_ids``). A
    reference that states an ``id`` keeps it, and a ``name`` given beside it
    is dropped.

    Raises AnsibleFilterError if a name cannot be resolved to an ID, or
    appends to ``missing`` when collecting (see ``_resolve_names``). A name
    that several network resources carry always raises: picking one would
    point the rule at a resource the config did not choose.
    """
    if not isinstance(resource, dict) or 'name' not in resource:
        return resource
    ref = dict((key, value) for key, value in resource.items() if key != 'name')
    if resource.get('id'):
        return ref
    name = resource['name']
    if resource.get('type') == 'peer':
        kind = 'peer'
        # A peer may also be given by its ID in ``name``, as in other peer
        # references. A network resource may not: its ID goes in ``id``.
        ids = [peer_ids[name]] if name in peer_ids else (
            [name] if name in set(peer_ids.values()) else [])
    else:
        kind = 'network resource'
        # The map is keyed by the trimmed name, as netbird_network matches it.
        ids = (resource_ids or {}).get(str(name).strip()) or []
    if len(ids) > 1:
        raise AnsibleFilterError(
            "%s: %d network resources are named '%s', so the name does not "
            "say which one is meant. Refer to the resource by 'id' instead."
            % (context or 'resource reference', len(ids), name))
    if ids:
        return dict(ref, id=ids[0])
    if missing is not None:
        missing.append({'kind': kind, 'name': name, 'context': context})
        return resource
    where = (" in " + context) if context else ''
    if kind == 'peer':
        raise AnsibleFilterError(
            "Unknown peer '%s'%s. It is neither a known peer name nor an "
            "existing peer ID." % (name, where))
    raise AnsibleFilterError(
        "Unknown network resource '%s'%s. No network resource has that name, "
        "or the apply would remove the one that has. To refer to a resource "
        "by its ID, use 'id'." % (name, where))


def _resolve_peer_id(peer_ref, peer_ids, context='', missing=None):
    """Resolve a single peer name or ID to an ID. Raises on unknown."""
    if peer_ref is None:
        return peer_ref
    known_ids = set(peer_ids.values())
    if peer_ref in peer_ids:
        return peer_ids[peer_ref]
    if peer_ref in known_ids:
        return peer_ref
    if missing is not None:
        missing.append({'kind': 'peer', 'name': peer_ref, 'context': context})
        return peer_ref
    raise AnsibleFilterError(
        "Unknown peer '%s'%s. It is neither a known peer name nor an "
        "existing peer ID." % (peer_ref, (" in " + context) if context else '')
    )


def _resolve_policy(policy, group_ids, posture_check_ids, peer_ids=None, missing=None,
                    resource_ids=None):
    """Resolve a single policy's group, posture check, peer and network resource references."""
    peer_ids = peer_ids or {}
    result = dict(policy)
    policy_name = policy.get('name', '<unnamed>')

    # A policy being removed is deleted by its name. Its rules are not sent,
    # so what they refer to may already be gone.
    if policy.get('state') == 'absent':
        result.pop('rules', None)
        return result

    if 'source_posture_checks' in policy:
        result['source_posture_checks'] = _resolve_names(
            policy.get('source_posture_checks', []),
            posture_check_ids,
            kind='posture_check',
            context="policy '%s' source_posture_checks" % policy_name,
            missing=missing,
        )

    if 'rules' in policy:
        resolved_rules = []
        for rule in policy.get('rules', []):
            rule_name = rule.get('name', '<unnamed>')
            resolved_rule = dict(rule)
            # A rule targets either groups (sources/destinations) or a single
            # resource (source_resource/destination_resource); the API rejects
            # a rule carrying both, even when the group list is empty. Resolve
            # group references only when present, and drop explicitly empty
            # lists -- an empty group list is never valid to the API.
            if rule.get('sources'):
                resolved_rule['sources'] = _resolve_names(
                    rule.get('sources', []),
                    group_ids,
                    kind='group',
                    context="policy '%s' rule '%s' sources" % (policy_name, rule_name),
                    missing=missing,
                )
            else:
                resolved_rule.pop('sources', None)
            if rule.get('destinations'):
                resolved_rule['destinations'] = _resolve_names(
                    rule.get('destinations', []),
                    group_ids,
                    kind='group',
                    context="policy '%s' rule '%s' destinations" % (policy_name, rule_name),
                    missing=missing,
                )
            else:
                resolved_rule.pop('destinations', None)
            if rule.get('source_resource') is not None:
                resolved_rule['source_resource'] = _resolve_resource_ref(
                    rule['source_resource'], peer_ids, resource_ids,
                    context="policy '%s' rule '%s' source_resource" % (policy_name, rule_name),
                    missing=missing,
                )
            if rule.get('destination_resource') is not None:
                resolved_rule['destination_resource'] = _resolve_resource_ref(
                    rule['destination_resource'], peer_ids, resource_ids,
                    context="policy '%s' rule '%s' destination_resource" % (policy_name, rule_name),
                    missing=missing,
                )
            # authorized_groups maps a user group to the local users it may
            # log in as. Its keys are group references like sources.
            if isinstance(rule.get('authorized_groups'), dict):
                authorized = {}
                group_id_values = set(group_ids.values())
                for group, users in rule['authorized_groups'].items():
                    # A key that is one group's name and another group's ID
                    # cannot be told apart, and guessing would give the users
                    # access through the wrong group.
                    if group in group_ids and group in group_id_values and group_ids[group] != group:
                        raise AnsibleFilterError(
                            "policy '%s' rule '%s' authorized_groups: '%s' is the "
                            "name of one group and the ID of another, so it does "
                            "not say which group is meant. Rename the group "
                            "called '%s'." % (policy_name, rule_name, group, group))
                    resolved = _resolve_names(
                        [group],
                        group_ids,
                        kind='group',
                        context="policy '%s' rule '%s' authorized_groups" % (policy_name, rule_name),
                        missing=missing,
                    )
                    key = resolved[0] if resolved else group
                    if key in authorized:
                        raise AnsibleFilterError(
                            "policy '%s' rule '%s' authorized_groups names the "
                            "group '%s' more than once (by name and by ID). "
                            "Keep one entry for it." % (policy_name, rule_name, group))
                    authorized[key] = users
                resolved_rule['authorized_groups'] = authorized
            resolved_rules.append(resolved_rule)
        result['rules'] = resolved_rules

    return result


def _resolve_network(network, group_ids, peer_ids, missing=None):
    """Resolve a single network's group, peer, and peer_group references."""
    result = dict(network)
    network_name = network.get('name', '<unnamed>')

    if 'resources' in network:
        resolved_resources = []
        for resource in network.get('resources', []):
            resource_name = resource.get('name', resource.get('address', '<unnamed>'))
            resolved = dict(resource)
            if 'groups' in resource:
                resolved['groups'] = _resolve_names(
                    resource.get('groups', []),
                    group_ids,
                    kind='group',
                    context="network '%s' resource '%s' groups" % (network_name, resource_name),
                    missing=missing,
                )
            resolved_resources.append(resolved)
        result['resources'] = resolved_resources

    if 'routers' in network:
        resolved_routers = []
        for router in network.get('routers', []):
            resolved = dict(router)
            if 'peer' in router and router['peer'] is not None:
                resolved['peer'] = _resolve_peer_id(
                    router['peer'], peer_ids,
                    context="network '%s' router peer" % network_name,
                    missing=missing,
                )
            if 'peer_groups' in router:
                resolved['peer_groups'] = _resolve_names(
                    router.get('peer_groups', []),
                    group_ids,
                    kind='group',
                    context="network '%s' router peer_groups" % network_name,
                    missing=missing,
                )
            resolved_routers.append(resolved)
        result['routers'] = resolved_routers

    return result


def _resolve_dns_nameserver_group(ns, group_ids, missing=None):
    """Validate a single DNS nameserver group's group references."""
    result = dict(ns)
    if 'groups' in ns:
        result['groups'] = _resolve_names(
            ns.get('groups', []),
            group_ids,
            kind='group',
            context="DNS nameserver group '%s' groups" % ns.get('name', '<unnamed>'),
            missing=missing,
        )
    return result


def _resolve_dns_zone(zone, group_ids, missing=None):
    """Validate a single DNS zone's distribution_groups references."""
    result = dict(zone)
    if 'distribution_groups' in zone:
        result['distribution_groups'] = _resolve_names(
            zone.get('distribution_groups', []),
            group_ids,
            kind='group',
            context="DNS zone '%s' distribution_groups" % zone.get('name', '<unnamed>'),
            missing=missing,
        )
    return result


def _resolve_service(service, group_ids, missing=None):
    """Resolve a single service's access_groups and bearer_auth distribution_groups."""
    result = dict(service)
    if 'access_groups' in service:
        result['access_groups'] = _resolve_names(
            service.get('access_groups', []),
            group_ids,
            kind='group',
            context="service '%s' access_groups" % service.get('domain', '<unnamed>'),
            missing=missing,
        )
    auth = service.get('auth')
    if isinstance(auth, dict):
        bearer = auth.get('bearer_auth')
        if isinstance(bearer, dict) and 'distribution_groups' in bearer:
            result['auth'] = dict(auth, bearer_auth=dict(
                bearer,
                distribution_groups=_resolve_names(
                    bearer.get('distribution_groups', []),
                    group_ids,
                    kind='group',
                    context="service '%s' bearer_auth distribution_groups"
                            % service.get('domain', '<unnamed>'),
                    missing=missing,
                ),
            ))
    return result


def _resolve_an_policy(policy, group_ids, provider_ids=None, guardrail_ids=None, missing=None):
    """Resolve an agent-network policy's references."""
    result = dict(policy)
    policy_name = policy.get('name', '<unnamed>')
    if 'source_groups' in policy:
        result['source_groups'] = _resolve_names(
            policy.get('source_groups', []),
            group_ids,
            kind='group',
            context="AN policy '%s' source_groups" % policy_name,
            missing=missing,
        )
    if 'destination_provider_ids' in policy:
        result['destination_provider_ids'] = _resolve_names(
            policy.get('destination_provider_ids', []),
            provider_ids or {},
            kind='an_provider',
            context="AN policy '%s' destination_provider_ids" % policy_name,
            missing=missing,
        )
    if 'guardrail_ids' in policy:
        result['guardrail_ids'] = _resolve_names(
            policy.get('guardrail_ids', []),
            guardrail_ids or {},
            kind='an_guardrail',
            context="AN policy '%s' guardrail_ids" % policy_name,
            missing=missing,
        )
    return result


def _resolve_an_budget_rule(rule, group_ids, missing=None):
    """Resolve an agent-network budget rule's target_groups references."""
    result = dict(rule)
    if 'target_groups' in rule:
        result['target_groups'] = _resolve_names(
            rule.get('target_groups', []),
            group_ids,
            kind='group',
            context="AN budget rule '%s' target_groups" % rule.get('name', '<unnamed>'),
            missing=missing,
        )
    return result


def _dispatch_resolve(item, resource_type, group_ids, peer_ids, posture_check_ids,
                      missing=None, **kwargs):
    """Resolve one config item by resource_type, returning the resolved dict.

    Shared by ``netbird_resolve_ids`` (raise mode) and ``netbird_missing_refs``
    (collect mode, via the ``missing`` accumulator). Unknown resource types
    pass through unchanged.
    """
    if resource_type == 'setup_key':
        return _resolve_setup_key(item, group_ids, missing=missing)
    if resource_type == 'policy':
        return _resolve_policy(item, group_ids, posture_check_ids, peer_ids, missing=missing,
                               resource_ids=kwargs.get('resource_ids'))
    if resource_type == 'network':
        return _resolve_network(item, group_ids, peer_ids, missing=missing)
    if resource_type == 'dns_nameserver_group':
        return _resolve_dns_nameserver_group(item, group_ids, missing=missing)
    if resource_type == 'dns_zone':
        return _resolve_dns_zone(item, group_ids, missing=missing)
    if resource_type == 'service':
        return _resolve_service(item, group_ids, missing=missing)
    if resource_type == 'an_policy':
        return _resolve_an_policy(item, group_ids,
                                  kwargs.get('provider_ids'),
                                  kwargs.get('guardrail_ids'),
                                  missing=missing)
    if resource_type == 'an_budget_rule':
        return _resolve_an_budget_rule(item, group_ids, missing=missing)
    return item


def netbird_resolve_ids(resource_list, resource_type, **kwargs):
    """Resolve human-readable names to API IDs in resource definitions.

    Args:
        resource_list: list of resource dicts from YAML config
        resource_type: 'network', 'policy', or 'setup_key'
        **kwargs: group_ids, peer_ids, posture_check_ids

    Returns:
        list of resource dicts with names replaced by IDs.

    Raises:
        AnsibleFilterError: if any referenced group/posture-check/peer name
            cannot be resolved to an ID. This prevents silent half-applies
            where typos produce policies with dropped references.
    """
    if not isinstance(resource_list, list):
        return []

    group_ids = kwargs.get('group_ids') or {}
    peer_ids = kwargs.get('peer_ids') or {}
    posture_check_ids = kwargs.get('posture_check_ids') or {}
    provider_ids = kwargs.get('provider_ids') or {}
    guardrail_ids = kwargs.get('guardrail_ids') or {}
    resource_ids = kwargs.get('resource_ids') or {}

    result = []
    for item in resource_list:
        if not isinstance(item, dict):
            result.append(item)
            continue
        result.append(_dispatch_resolve(
            item, resource_type, group_ids, peer_ids, posture_check_ids,
            provider_ids=provider_ids, guardrail_ids=guardrail_ids,
            resource_ids=resource_ids))

    return result


def netbird_missing_refs(resource_list, resource_type, **kwargs):
    """Collect every unresolved name reference without raising.

    Pre-flight counterpart of ``netbird_resolve_ids``: instead of aborting on
    the first bad reference, it walks the whole resource list and returns a
    list of ``{'kind', 'name', 'context'}`` dicts for each group/posture-check/
    peer name that is neither a known control-plane resource nor present in the
    supplied id maps. An empty result means the apply is safe to proceed.

    Args:
        resource_list: list of resource dicts from YAML config
        resource_type: 'network', 'policy', 'setup_key', 'dns_nameserver_group',
            or 'dns_zone'
        **kwargs: group_ids, peer_ids, posture_check_ids
    """
    if not isinstance(resource_list, list):
        return []

    group_ids = kwargs.get('group_ids') or {}
    peer_ids = kwargs.get('peer_ids') or {}
    posture_check_ids = kwargs.get('posture_check_ids') or {}
    provider_ids = kwargs.get('provider_ids') or {}
    guardrail_ids = kwargs.get('guardrail_ids') or {}
    resource_ids = kwargs.get('resource_ids') or {}

    missing = []
    for item in resource_list:
        if not isinstance(item, dict):
            continue
        _dispatch_resolve(
            item, resource_type, group_ids, peer_ids, posture_check_ids, missing=missing,
            provider_ids=provider_ids, guardrail_ids=guardrail_ids,
            resource_ids=resource_ids)

    return missing


def netbird_resolve_names(name_list, id_map, kind='group', context=''):
    """Resolve a simple list of names to IDs.

    Used for inline resolution (e.g., DNS zone distribution_groups).

    Raises AnsibleFilterError if a name is neither a known key nor a known
    value (ID) in the map.
    """
    if not isinstance(name_list, list):
        return []
    if not isinstance(id_map, dict):
        return name_list
    return _resolve_names(name_list, id_map, kind=kind, context=context)


def netbird_missing_names(name_list, id_map, kind='group', context=''):
    """Collect unresolved names from a flat list without raising.

    Pre-flight counterpart of ``netbird_resolve_names`` (e.g. for
    ``disabled_management_groups``). Returns a list of
    ``{'kind', 'name', 'context'}`` dicts for names that resolve to neither a
    known key nor a known value (ID) in the map.
    """
    if not isinstance(name_list, list) or not isinstance(id_map, dict):
        return []
    missing = []
    _resolve_names(name_list, id_map, kind=kind, context=context, missing=missing)
    return missing


def _resource_name(resource):
    """A resource's name the way ``netbird_network`` matches it: trimmed."""
    if not isinstance(resource, dict):
        return ''
    return str(resource.get('name') or '').strip()


def _declared_resources(networks):
    """Yield ``(network name, resource name, name as written)`` for the named
    resources a config keeps.

    A network declared ``state: absent`` is removed by the apply, so its
    resources are not counted.
    """
    for network in networks or []:
        if not isinstance(network, dict) or network.get('state') == 'absent':
            continue
        for resource in network.get('resources') or []:
            if _resource_name(resource):
                yield network.get('name', '<unnamed>'), _resource_name(resource), resource.get('name')


def _final_networks(declared):
    """The config's networks by name, each as the apply leaves it.

    The entries are applied in order, so of a network declared more than once
    the last entry counts. One without a ``resources`` list leaves the
    resources alone: it keeps what an earlier entry declared, or nothing when
    that entry removed the network.
    """
    final = {}
    for network in declared or []:
        if not isinstance(network, dict):
            continue
        earlier = final.get(network.get('name'))
        if earlier is not None and not isinstance(network.get('resources'), list):
            network = dict(network, resources=(
                [] if earlier.get('state') == 'absent' else earlier.get('resources')))
        final[network.get('name')] = network
    return final


def netbird_resource_ids(networks, declared=None, created=True, strict=False):
    """Map each network resource name to the IDs of the resources that carry it.

    Args:
        networks: the account's networks, each ``{name, resources}`` with the
            resource dicts the API lists for it
        declared: the config's networks. When given, the map describes the
            account as it will be once they are applied, which is when the
            policies are resolved: a network declared ``state: absent`` loses
            its resources, a network declared with a ``resources`` list keeps
            only the resources that list names, and a resource declared under
            a name that does not exist yet is added with a placeholder that
            is no ID. Names two networks declare that differ only in
            surrounding spaces are two resources, so they get two entries.
        created: false leaves out the resources that do not exist yet. The
            preview needs that: a name with no ID yet has to read as a change.
        strict: true when the apply removes what the config does not declare.
            A network the config does not name then loses its resources too.

    Returns:
        dict of name -> list of IDs. The server keeps resource names unique in
        an account, so the list has one entry; more than one means the name
        cannot be used as a reference.
    """
    config = _final_networks(declared)
    ids = {}
    for network in networks or []:
        if not isinstance(network, dict):
            continue
        wanted = config.get(network.get('name'))
        if wanted is None and strict:
            continue
        wanted = wanted or {}
        if wanted.get('state') == 'absent':
            continue
        kept = None
        if isinstance(wanted.get('resources'), list):
            kept = set(_resource_name(resource) for resource in wanted['resources'])
        for resource in network.get('resources') or []:
            name = _resource_name(resource)
            if name and resource.get('id') and (kept is None or name in kept):
                ids.setdefault(name, []).append(resource['id'])
    if created:
        planned = {}
        for _network, name, written in _declared_resources(config.values()):
            planned.setdefault(name, set()).add(str(written))
        for name, written in planned.items():
            have = ids.setdefault(name, [])
            have.extend(['(new) %s' % name] * (len(written) - len(have)))
    return ids


def netbird_resource_refs(policies):
    """List the network resource names that policy rules refer to, each once.

    Peer references, references by ID and the rules of a policy declared
    ``state: absent`` are not listed. An empty result means the network
    resources do not have to be fetched to resolve the policies.
    """
    names = []
    for policy in policies or []:
        if not isinstance(policy, dict) or policy.get('state') == 'absent':
            continue
        for rule in policy.get('rules') or []:
            if not isinstance(rule, dict):
                continue
            for field in ('source_resource', 'destination_resource'):
                ref = rule.get(field)
                if (isinstance(ref, dict) and ref.get('name') and not ref.get('id')
                        and ref.get('type') != 'peer' and ref['name'] not in names):
                    names.append(ref['name'])
    return names


def _as_port_int(value):
    """Coerce a port value to int, or None if it isn't an integer."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _port_list(value):
    """Read a rule's ``ports`` the way ``netbird_policy`` does.

    The option is a list of strings, so Ansible turns a single number into a
    one-item list and splits a string on commas.
    """
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    if isinstance(value, str):
        return [part.strip() for part in value.split(',')]
    return [value]


def netbird_value_problems(policies, setup_keys=None, networks=None):
    """Collect structurally-invalid field VALUES without raising.

    A pre-flight companion to ``netbird_missing_refs`` for the small set of
    value checks that are unambiguous and stable regardless of NetBird API
    version (so they won't false-positive): policy rule ports / port ranges
    must be integers in 1-65535 with start <= end, and setup-key ``expires_in``
    must be a non-negative integer, where 0 means "never expires". Notably this
    catches inverted port ranges, which the NetBird API itself accepts silently.
    A network resource name may be declared once across ``networks``: the
    server refuses a second resource with a name, which would otherwise stop
    the apply partway. The server compares names as written, so two networks
    may hold names that differ only in surrounding spaces; inside one network
    netbird_network reads those as one name.

    CIDR / DNS-record / posture-check value validation is deliberately NOT done
    here: those rules are API-version-specific and reimplementing them risks
    rejecting configs the API would accept. Returns a list of human-readable
    problem strings ([] means OK).
    """
    problems = []
    for pol in policies or []:
        # A policy being removed is deleted by its name; its rules are not sent.
        if not isinstance(pol, dict) or pol.get('state') == 'absent':
            continue
        pname = pol.get('name', '<unnamed>')
        for rule in pol.get('rules') or []:
            if not isinstance(rule, dict):
                continue
            rname = rule.get('name', '<unnamed>')
            for port in _port_list(rule.get('ports')):
                # netbird_policy sends the port as text, so the text has to
                # be a whole number: 443.5 is not a port although int() reads it.
                text = '' if isinstance(port, (dict, bool)) else str(port).strip()
                pv = int(text) if text.isascii() and text.isdecimal() else None
                if pv is None or not (1 <= pv <= 65535):
                    problems.append(
                        "policy '%s' rule '%s': port %r is not an integer in 1-65535"
                        % (pname, rname, port))
            for pr in rule.get('port_ranges') or []:
                if not isinstance(pr, dict):
                    continue
                start, end = _as_port_int(pr.get('start')), _as_port_int(pr.get('end'))
                if (start is None or end is None
                        or not (1 <= start <= 65535) or not (1 <= end <= 65535)):
                    problems.append(
                        "policy '%s' rule '%s': port_range %r-%r is outside 1-65535"
                        % (pname, rname, pr.get('start'), pr.get('end')))
                elif start > end:
                    problems.append(
                        "policy '%s' rule '%s': port_range start > end (%d > %d)"
                        % (pname, rname, start, end))
    for sk in setup_keys or []:
        if not isinstance(sk, dict):
            continue
        if sk.get('expires_in') is not None:
            iv = _as_port_int(sk.get('expires_in'))
            if iv is None or iv < 0:
                problems.append(
                    "setup key '%s': expires_in must be a non-negative integer "
                    "(0 means never expires; got %r)"
                    % (sk.get('name', '<unnamed>'), sk.get('expires_in')))
    declared_in = {}
    for network, name, written in _declared_resources(_final_networks(networks).values()):
        declared_in.setdefault(name, []).append((network, written))
    for name, entries in declared_in.items():
        in_networks = [network for network, _written in entries]
        if (len(set(in_networks)) < len(entries)
                or len(set(str(written) for _network, written in entries)) < len(entries)):
            problems.append(
                "network resource '%s' is declared %d times (in %s); a resource "
                "name can be used once in an account"
                % (name, len(in_networks),
                   ', '.join("network '%s'" % network for network in in_networks)))
    return problems


class FilterModule(object):
    """NetBird name-to-ID resolution filter plugins."""

    def filters(self):
        return {
            'netbird_resolve_ids': netbird_resolve_ids,
            'netbird_resolve_names': netbird_resolve_names,
            'netbird_missing_refs': netbird_missing_refs,
            'netbird_missing_names': netbird_missing_names,
            'netbird_value_problems': netbird_value_problems,
            'netbird_resource_ids': netbird_resource_ids,
            'netbird_resource_refs': netbird_resource_refs,
        }
