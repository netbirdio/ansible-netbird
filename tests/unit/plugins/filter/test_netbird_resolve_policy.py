# -*- coding: utf-8 -*-
# Copyright: (c) 2024-2026, NetBird and contributors
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Unit tests for policy rule resolution in netbird_resolve.

Run via:
    ansible-test units --docker default

A policy rule targets either groups (``sources``/``destinations``) or a
single resource (``source_resource``/``destination_resource``) — the API
rejects a rule that carries both, even when one side is an empty list.
_resolve_policy therefore must not inject ``sources: []`` or
``destinations: []`` into rules that only define the resource form.
"""

from __future__ import absolute_import, division, print_function
__metaclass__ = type

import pytest

from ansible.errors import AnsibleFilterError

from ansible_collections.community.ansible_netbird.plugins.filter.netbird_resolve import (
    netbird_resolve_ids,
    netbird_missing_refs,
)

GROUP_IDS = {
    'All': 'd919v4e0tggg008irqbg',
    'developers': 'grp-dev-001',
}

PEER_IDS = {
    'server-1': 'peer-0001',
}


def resolve_one(policy, **kwargs):
    kwargs.setdefault('group_ids', GROUP_IDS)
    kwargs.setdefault('peer_ids', PEER_IDS)
    return netbird_resolve_ids([policy], 'policy', **kwargs)[0]


class TestResourceTargetedRules:

    def test_destination_resource_rule_gets_no_destinations_key(self):
        policy = {
            'name': 'TUI Traffic',
            'rules': [{
                'name': 'TUI SSH Traffic',
                'sources': ['All'],
                'destination_resource': {'id': 'd9ntt0e0tggg00au8b70', 'type': 'host'},
                'protocol': 'tcp',
                'ports': ['22'],
                'action': 'accept',
            }],
        }
        rule = resolve_one(policy)['rules'][0]
        assert 'destinations' not in rule
        assert rule['sources'] == ['d919v4e0tggg008irqbg']
        assert rule['destination_resource'] == {'id': 'd9ntt0e0tggg00au8b70', 'type': 'host'}

    def test_source_resource_rule_gets_no_sources_key(self):
        policy = {
            'name': 'peer-sourced',
            'rules': [{
                'name': 'r1',
                'source_resource': {'name': 'server-1', 'type': 'peer'},
                'destinations': ['developers'],
                'action': 'accept',
            }],
        }
        rule = resolve_one(policy)['rules'][0]
        assert 'sources' not in rule
        assert rule['source_resource'] == {'id': 'peer-0001', 'type': 'peer'}
        assert rule['destinations'] == ['grp-dev-001']

    def test_explicit_empty_destinations_is_dropped(self):
        policy = {
            'name': 'explicit-empty',
            'rules': [{
                'name': 'r1',
                'sources': ['All'],
                'destinations': [],
                'destination_resource': {'id': 'res-1', 'type': 'host'},
                'action': 'accept',
            }],
        }
        rule = resolve_one(policy)['rules'][0]
        assert 'destinations' not in rule

    def test_explicit_empty_or_null_sources_is_dropped(self):
        policy = {
            'name': 'explicit-empty',
            'rules': [{
                'name': 'r1',
                'sources': None,
                'source_resource': {'id': 'res-1', 'type': 'host'},
                'destinations': ['All'],
                'action': 'accept',
            }],
        }
        rule = resolve_one(policy)['rules'][0]
        assert 'sources' not in rule

    def test_non_peer_resource_ref_passes_through(self):
        policy = {
            'name': 'host-target',
            'rules': [{
                'name': 'r1',
                'sources': ['developers'],
                'destination_resource': {'id': 'res-123', 'type': 'domain'},
                'action': 'accept',
            }],
        }
        rule = resolve_one(policy)['rules'][0]
        assert rule['destination_resource'] == {'id': 'res-123', 'type': 'domain'}


class TestGroupTargetedRules:

    def test_group_rules_still_resolve_both_sides(self):
        policy = {
            'name': 'group-to-group',
            'rules': [{
                'name': 'r1',
                'sources': ['All'],
                'destinations': ['developers'],
                'action': 'accept',
            }],
        }
        rule = resolve_one(policy)['rules'][0]
        assert rule['sources'] == ['d919v4e0tggg008irqbg']
        assert rule['destinations'] == ['grp-dev-001']

    def test_unknown_group_name_still_raises(self):
        policy = {
            'name': 'typo',
            'rules': [{'name': 'r1', 'sources': ['no-such-group'], 'destinations': ['All'], 'action': 'accept'}],
        }
        with pytest.raises(AnsibleFilterError):
            netbird_resolve_ids([policy], 'policy', group_ids=GROUP_IDS)

    def test_unknown_group_name_still_collected_by_missing_refs(self):
        policy = {
            'name': 'typo',
            'rules': [{'name': 'r1', 'sources': ['no-such-group'], 'destinations': ['All'], 'action': 'accept'}],
        }
        missing = netbird_missing_refs([policy], 'policy', group_ids=GROUP_IDS)
        assert [m['name'] for m in missing] == ['no-such-group']


class TestAuthorizedGroups:
    """The keys of a netbird-ssh rule's authorized_groups are group references."""

    def policy(self, authorized_groups):
        return {
            'name': 'ssh',
            'rules': [{
                'name': 'r1',
                'sources': ['developers'],
                'destinations': ['All'],
                'protocol': 'netbird-ssh',
                'authorized_groups': authorized_groups,
            }],
        }

    def test_group_names_become_ids(self):
        rule = resolve_one(self.policy({'developers': ['root', 'deploy']}))['rules'][0]
        assert rule['authorized_groups'] == {'grp-dev-001': ['root', 'deploy']}

    def test_a_group_id_passes_through(self):
        rule = resolve_one(self.policy({'grp-dev-001': ['root']}))['rules'][0]
        assert rule['authorized_groups'] == {'grp-dev-001': ['root']}

    def test_an_empty_map_stays_empty(self):
        rule = resolve_one(self.policy({}))['rules'][0]
        assert rule['authorized_groups'] == {}

    def test_a_rule_without_the_option_gets_none(self):
        policy = self.policy({})
        del policy['rules'][0]['authorized_groups']
        assert 'authorized_groups' not in resolve_one(policy)['rules'][0]

    def test_an_unknown_group_name_raises(self):
        with pytest.raises(AnsibleFilterError) as error:
            resolve_one(self.policy({'no-such-group': ['root']}))
        assert "policy 'ssh' rule 'r1' authorized_groups" in str(error.value)

    def test_an_unknown_group_name_is_collected_by_missing_refs(self):
        missing = netbird_missing_refs(
            [self.policy({'no-such-group': ['root']})], 'policy', group_ids=GROUP_IDS)
        assert missing == [{
            'kind': 'group', 'name': 'no-such-group',
            'context': "policy 'ssh' rule 'r1' authorized_groups"}]

    def test_one_group_keyed_by_name_and_by_id_is_refused(self):
        policy = self.policy({'developers': ['root'], 'grp-dev-001': ['deploy']})
        with pytest.raises(AnsibleFilterError) as error:
            resolve_one(policy)
        assert 'more than once' in str(error.value)
        with pytest.raises(AnsibleFilterError):
            netbird_missing_refs([policy], 'policy', group_ids=GROUP_IDS)

    def test_a_key_that_is_one_groups_name_and_anothers_id_is_refused(self):
        # 'grp-dev-001' is the ID of 'developers' and the name of another group.
        group_ids = dict(GROUP_IDS, **{'grp-dev-001': 'grp-other'})
        policy = self.policy({'grp-dev-001': ['root']})
        with pytest.raises(AnsibleFilterError) as error:
            resolve_one(policy, group_ids=group_ids)
        assert 'the name of one group and the ID of another' in str(error.value)
        with pytest.raises(AnsibleFilterError):
            netbird_missing_refs([policy], 'policy', group_ids=group_ids)

    def test_a_group_named_like_its_own_id_is_fine(self):
        group_ids = dict(GROUP_IDS, **{'grp-self': 'grp-self'})
        rule = resolve_one(self.policy({'grp-self': ['root']}), group_ids=group_ids)['rules'][0]
        assert rule['authorized_groups'] == {'grp-self': ['root']}
