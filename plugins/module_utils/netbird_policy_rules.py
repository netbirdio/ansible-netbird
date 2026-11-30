# -*- coding: utf-8 -*-
# Copyright: (c) 2024-2026, NetBird and contributors
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)

"""How a policy's rules are prepared and compared.

Shared by ``netbird_policy``, which uses it to decide whether a policy needs
an update, and by the preview diff, which has to reach the same answer.
"""

from __future__ import absolute_import, division, print_function
__metaclass__ = type

from ansible_collections.community.ansible_netbird.plugins.module_utils.netbird_api import (
    extract_ids,
)


def carry_over_authorized_groups(desired_rules, current_rules):
    """Keep ``authorized_groups`` on netbird-ssh rules that do not state it.

    The API replaces a policy's rules on PUT, so a rule sent without
    ``authorized_groups`` loses it. Each desired rule is paired with the
    existing rule of the same name (the n-th rule of a name with the n-th
    existing rule of that name) and takes its value when it states none.
    A rule without a name pairs with an existing unnamed rule.
    """
    if not desired_rules:
        return desired_rules
    by_name = {}
    for rule in current_rules or []:
        by_name.setdefault(rule.get('name') or '', []).append(rule)
    for rule in desired_rules:
        candidates = by_name.get(rule.get('name') or '')
        if not candidates:
            continue
        current = candidates.pop(0)
        if 'authorized_groups' in rule or rule.get('protocol') != 'netbird-ssh':
            continue
        if current.get('authorized_groups'):
            rule['authorized_groups'] = current['authorized_groups']
    return desired_rules


def _normalize_authorized_groups(rule):
    """Normalize ``authorized_groups`` into a sorted, comparable form.

    The API keeps the map only on netbird-ssh rules and treats each user
    list as a set, so it is compared only there and without regard to order.
    """
    if rule.get('protocol', 'all') != 'netbird-ssh':
        return None
    return sorted(
        (group_id, sorted(users or []))
        for group_id, users in (rule.get('authorized_groups') or {}).items()
    )


def _normalize_port_ranges(rule):
    """Normalize port_ranges into a sorted, comparable form.

    Reads both the config key ``port_ranges`` and the API key ``portRanges``
    so a config rule and the live API rule compare equal when unchanged.
    """
    prs = rule.get('port_ranges')
    if prs is None:
        prs = rule.get('portRanges')
    return sorted(
        (pr.get('start'), pr.get('end')) for pr in (prs or []) if isinstance(pr, dict)
    )


def _normalize_resource_ref(rule, snake_key, camel_key):
    """Normalize a source/destination resource ref to a (id_or_name, type) tuple.

    Reads both the config key (e.g. ``source_resource``) and the API key
    (e.g. ``sourceResource``); returns None when absent.
    """
    res = rule.get(snake_key)
    if res is None:
        res = rule.get(camel_key)
    if not res:
        return None
    if isinstance(res, dict):
        return (res.get('id') or res.get('name'), res.get('type'))
    return res


def normalize_rule(rule):
    """Normalize a rule for comparison, extracting IDs from any dict references.

    Covers every field that ``build_rule_data`` sends to the API — including
    ``port_ranges`` and source/destination resource refs — so that changing
    only those fields is detected as an update instead of being silently
    treated as a no-op.
    """
    return {
        'name': rule.get('name', ''),
        'description': rule.get('description', ''),
        'enabled': rule.get('enabled', True),
        'sources': sorted(extract_ids(rule.get('sources') or [])),
        'destinations': sorted(extract_ids(rule.get('destinations') or [])),
        'bidirectional': rule.get('bidirectional', True),
        'protocol': rule.get('protocol', 'all'),
        'ports': sorted(rule.get('ports') or []),
        'port_ranges': _normalize_port_ranges(rule),
        'source_resource': _normalize_resource_ref(rule, 'source_resource', 'sourceResource'),
        'destination_resource': _normalize_resource_ref(rule, 'destination_resource', 'destinationResource'),
        'action': rule.get('action', 'accept'),
        'authorized_groups': _normalize_authorized_groups(rule),
    }
