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
    netbird_resource_ids,
    netbird_resource_refs,
    netbird_value_problems,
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


RESOURCE_IDS = {
    'intranet': ['res-0001'],
    'office-lan': ['res-0002'],
}


def resource_policy(field='destination_resource', **ref):
    rule = {'name': 'r1', 'action': 'accept', field: ref}
    rule['sources' if field == 'destination_resource' else 'destinations'] = ['All']
    return {'name': 'to-resource', 'rules': [rule]}


class TestNetworkResourceByName:
    """A rule may name a network resource; the role sends its ID."""

    @pytest.mark.parametrize('field', ['destination_resource', 'source_resource'])
    @pytest.mark.parametrize('name, kind, resource_id', [
        ('intranet', 'host', 'res-0001'),
        ('intranet', 'domain', 'res-0001'),
        ('office-lan', 'subnet', 'res-0002'),
    ])
    def test_name_becomes_the_resource_id(self, field, name, kind, resource_id):
        policy = resource_policy(field, name=name, type=kind)
        rule = resolve_one(policy, resource_ids=RESOURCE_IDS)['rules'][0]
        assert rule[field] == {'id': resource_id, 'type': kind}

    def test_spaces_around_a_name_are_ignored(self):
        policy = resource_policy(name=' intranet ', type='host')
        rule = resolve_one(policy, resource_ids=RESOURCE_IDS)['rules'][0]
        assert rule['destination_resource'] == {'id': 'res-0001', 'type': 'host'}

    def test_id_reference_is_sent_as_given(self):
        policy = resource_policy(id='d9ntt0e0tggg00au8b70', type='host')
        rule = resolve_one(policy, resource_ids=RESOURCE_IDS)['rules'][0]
        assert rule['destination_resource'] == {'id': 'd9ntt0e0tggg00au8b70', 'type': 'host'}

    def test_id_wins_over_name(self):
        policy = resource_policy(id='res-0002', name='intranet', type='host')
        rule = resolve_one(policy, resource_ids=RESOURCE_IDS)['rules'][0]
        assert rule['destination_resource'] == {'id': 'res-0002', 'type': 'host'}

    def test_resource_id_written_as_name_is_unknown(self):
        # 'res-0002' is the ID of office-lan and no resource is named that.
        policy = resource_policy(name='res-0002', type='subnet')
        with pytest.raises(AnsibleFilterError) as err:
            resolve_one(policy, resource_ids=RESOURCE_IDS)
        assert "Unknown network resource 'res-0002'" in str(err.value)
        assert netbird_missing_refs(
            [policy], 'policy', group_ids=GROUP_IDS, resource_ids=RESOURCE_IDS)[0]['name'] == 'res-0002'

    def test_unknown_name_raises_naming_policy_rule_and_resource(self):
        policy = resource_policy(name='no-such', type='host')
        with pytest.raises(AnsibleFilterError) as err:
            resolve_one(policy, resource_ids=RESOURCE_IDS)
        message = str(err.value)
        assert "network resource 'no-such'" in message
        assert "policy 'to-resource' rule 'r1' destination_resource" in message

    def test_unknown_name_is_collected_by_pre_flight(self):
        policy = resource_policy('source_resource', name='no-such', type='domain')
        missing = netbird_missing_refs(
            [policy], 'policy', group_ids=GROUP_IDS, peer_ids=PEER_IDS, resource_ids=RESOURCE_IDS)
        assert missing == [{
            'kind': 'network resource',
            'name': 'no-such',
            'context': "policy 'to-resource' rule 'r1' source_resource",
        }]

    def test_known_name_is_not_reported_by_pre_flight(self):
        policy = resource_policy(name='intranet', type='host')
        assert netbird_missing_refs(
            [policy], 'policy', group_ids=GROUP_IDS, resource_ids=RESOURCE_IDS) == []

    @pytest.mark.parametrize('resolve', [netbird_resolve_ids, netbird_missing_refs])
    def test_name_carried_by_two_resources_is_refused(self, resolve):
        policy = resource_policy(name='intranet', type='host')
        with pytest.raises(AnsibleFilterError) as err:
            resolve([policy], 'policy', group_ids=GROUP_IDS,
                    resource_ids={'intranet': ['res-0001', 'res-0009']})
        message = str(err.value)
        assert "policy 'to-resource' rule 'r1' destination_resource" in message
        assert "'intranet'" in message
        assert "'id'" in message

    def test_peer_name_is_not_looked_up_among_network_resources(self):
        policy = resource_policy(name='intranet', type='peer')
        with pytest.raises(AnsibleFilterError) as err:
            resolve_one(policy, resource_ids=RESOURCE_IDS)
        assert "Unknown peer 'intranet'" in str(err.value)

    def test_host_name_is_not_looked_up_among_peers(self):
        policy = resource_policy(name='server-1', type='host')
        with pytest.raises(AnsibleFilterError) as err:
            resolve_one(policy, resource_ids=RESOURCE_IDS)
        assert "Unknown network resource 'server-1'" in str(err.value)


API_NETWORKS = [
    {'name': 'office', 'resources': [
        {'id': 'res-0001', 'name': 'intranet', 'type': 'host', 'address': '10.0.0.5/32'},
        {'id': 'res-0002', 'name': 'office-lan', 'type': 'subnet', 'address': '10.0.0.0/24'},
    ]},
    {'name': 'lab', 'resources': [
        {'id': 'res-0003', 'name': 'bench', 'type': 'host', 'address': '10.9.0.5/32'},
    ]},
    {'name': 'empty', 'resources': None},
]


class TestResourceNameMap:
    """netbird_resource_ids: the name -> IDs map the resolver reads."""

    def test_maps_each_name_to_its_id(self):
        assert netbird_resource_ids(API_NETWORKS) == {
            'intranet': ['res-0001'], 'office-lan': ['res-0002'], 'bench': ['res-0003']}

    def test_keeps_every_id_of_a_shared_name(self):
        networks = API_NETWORKS + [
            {'name': 'twin', 'resources': [{'id': 'res-0009', 'name': 'intranet', 'type': 'host'}]}]
        assert netbird_resource_ids(networks)['intranet'] == ['res-0001', 'res-0009']

    def test_resource_without_a_name_is_left_out(self):
        networks = [{'name': 'n', 'resources': [{'id': 'res-1', 'address': '10.0.0.1/32'},
                                                {'id': 'res-2', 'name': ''}]}]
        assert netbird_resource_ids(networks) == {}

    def test_declared_resource_that_does_not_exist_yet_is_a_known_name(self):
        config = [{'name': 'lab', 'resources': [
            {'name': 'bench', 'address': '10.9.0.5/32'},
            {'name': 'wiki', 'address': 'wiki.example.com'},
        ]}]
        ids = netbird_resource_ids(API_NETWORKS, declared=config)
        assert ids['bench'] == ['res-0003']
        assert sorted(ids) == ['bench', 'intranet', 'office-lan', 'wiki']
        policy = resource_policy(name='wiki', type='domain')
        assert netbird_missing_refs([policy], 'policy', group_ids=GROUP_IDS, resource_ids=ids) == []

    def test_resource_the_run_removes_from_its_network_is_not_a_known_name(self):
        # The config's list replaces the network's resources.
        config = [{'name': 'office', 'resources': [{'name': 'office-lan', 'address': '10.0.0.0/24'}]}]
        ids = netbird_resource_ids(API_NETWORKS, declared=config)
        assert 'intranet' not in ids
        assert ids['office-lan'] == ['res-0002']
        policy = resource_policy(name='intranet', type='host')
        assert netbird_missing_refs(
            [policy], 'policy', group_ids=GROUP_IDS, resource_ids=ids)[0]['name'] == 'intranet'

    def test_empty_resource_list_removes_every_resource_of_the_network(self):
        ids = netbird_resource_ids(API_NETWORKS, declared=[{'name': 'office', 'resources': []}])
        assert sorted(ids) == ['bench']

    def test_resources_of_a_network_being_removed_are_not_known_names(self):
        config = [{'name': 'office', 'state': 'absent', 'resources': [{'name': 'wiki'}]}]
        assert sorted(netbird_resource_ids(API_NETWORKS, declared=config)) == ['bench']

    @pytest.mark.parametrize('network', [
        {'name': 'office'},
        {'name': 'office', 'resources': None},
        {'name': 'office', 'description': 'routers only', 'routers': []},
    ])
    def test_network_declared_without_a_resource_list_keeps_its_resources(self, network):
        ids = netbird_resource_ids(API_NETWORKS, declared=[network])
        assert ids['intranet'] == ['res-0001']

    def test_without_a_config_nothing_is_expected_to_change(self):
        assert netbird_resource_ids(API_NETWORKS, declared=None) == netbird_resource_ids(API_NETWORKS)

    def test_for_the_preview_a_resource_to_be_created_has_no_id(self):
        # office is removed and 'intranet' is declared again under lab: the
        # rule will get a new ID, so the name must not stand for the old one.
        config = [
            {'name': 'office', 'state': 'absent'},
            {'name': 'lab', 'resources': [{'name': 'bench'}, {'name': 'intranet'}]},
        ]
        assert netbird_resource_ids(API_NETWORKS, declared=config, created=False) == {'bench': ['res-0003']}
        placeholder = netbird_resource_ids(API_NETWORKS, declared=config)['intranet']
        assert len(placeholder) == 1
        # Not the bare name: a rule whose current ID reads like the name must
        # still show as a change under check mode.
        assert placeholder[0] not in ('intranet', 'res-0001')

    def test_new_names_that_differ_only_in_spaces_cannot_be_told_apart(self):
        # Two networks may declare them, but a rule naming 'wiki' would match both.
        config = [
            {'name': 'office', 'resources': [{'name': 'intranet'}, {'name': 'office-lan'}, {'name': 'wiki'}]},
            {'name': 'lab', 'resources': [{'name': 'bench'}, {'name': 'wiki '}]},
        ]
        ids = netbird_resource_ids(API_NETWORKS, declared=config)
        assert len(ids['wiki']) == 2
        assert len(ids['bench']) == 1

    def test_new_name_that_differs_in_spaces_from_one_kept_in_another_network(self):
        # office keeps 'intranet'; lab gets a new 'intranet '. A rule naming
        # 'intranet' would match both once lab is applied.
        config = [{'name': 'lab', 'resources': [{'name': 'bench'}, {'name': 'intranet '}]}]
        ids = netbird_resource_ids(API_NETWORKS, declared=config)
        assert len(ids['intranet']) == 2
        assert ids['bench'] == ['res-0003']

    def test_a_declared_name_yaml_reads_as_a_number_is_a_name(self):
        # netbird_network creates `name: 0` as the resource '0'.
        config = [{'name': 'lab', 'resources': [{'name': 'bench'}, {'name': 0}]}]
        ids = netbird_resource_ids(API_NETWORKS, declared=config)
        assert len(ids['0']) == 1
        policy = resource_policy(name=0, type='host')
        assert netbird_missing_refs([policy], 'policy', group_ids=GROUP_IDS, resource_ids=ids) == []

    def test_resource_moved_to_another_network_is_one_planned_resource(self):
        config = [
            {'name': 'office', 'resources': [{'name': 'office-lan'}]},
            {'name': 'lab', 'resources': [{'name': 'bench'}, {'name': 'intranet'}]},
        ]
        assert len(netbird_resource_ids(API_NETWORKS, declared=config)['intranet']) == 1

    def test_strict_apply_removes_networks_the_config_does_not_declare(self):
        # office is declared, lab and empty are not: strict mode deletes them.
        config = [{'name': 'office'}]
        ids = netbird_resource_ids(API_NETWORKS, declared=config, strict=True)
        assert sorted(ids) == ['intranet', 'office-lan']
        assert 'bench' in netbird_resource_ids(API_NETWORKS, declared=config)
        policy = resource_policy(name='bench', type='host')
        assert netbird_missing_refs(
            [policy], 'policy', group_ids=GROUP_IDS, resource_ids=ids)[0]['name'] == 'bench'

    def test_declared_name_is_matched_the_way_the_network_module_matches_it(self):
        config = [{'name': 'office', 'resources': [{'name': ' intranet ', 'address': '10.0.0.5/32'}]}]
        assert netbird_resource_ids(API_NETWORKS, declared=config)['intranet'] == ['res-0001']


class TestResourceRefsInConfig:
    """netbird_resource_refs: the resource names a config's rules refer to."""

    def test_lists_names_of_non_peer_references_once(self):
        policies = [
            resource_policy(name='intranet', type='host'),
            resource_policy('source_resource', name='intranet', type='host'),
            resource_policy(name='wiki', type='domain'),
        ]
        assert netbird_resource_refs(policies) == ['intranet', 'wiki']

    def test_a_name_yaml_reads_as_a_number_is_still_a_reference(self):
        # `name: 0` reaches the filters as the number 0; the resolver looks
        # up '0', so the resources have to be fetched for it too.
        assert netbird_resource_refs([resource_policy(name=0, type='host')]) == [0]

    def test_peer_group_and_id_references_are_not_listed(self):
        policies = [
            resource_policy(name='server-1', type='peer'),
            resource_policy(id='res-0001', type='host'),
            resource_policy(id='res-0001', name='intranet', type='host'),
            {'name': 'groups', 'rules': [{'name': 'r', 'sources': ['All'], 'destinations': ['All']}]},
            {'name': 'no-rules'},
        ]
        assert netbird_resource_refs(policies) == []


class TestDuplicateDeclaredResourceNames:
    """The server refuses a second resource with a name, so pre-flight does too."""

    def test_same_name_in_two_networks_is_a_problem(self):
        networks = [
            {'name': 'office', 'resources': [{'name': 'intranet', 'address': '10.0.0.5/32'}]},
            {'name': 'lab', 'resources': [{'name': 'intranet', 'address': '10.9.0.5/32'}]},
        ]
        problems = netbird_value_problems([], networks=networks)
        assert len(problems) == 1
        assert "'intranet'" in problems[0]
        assert "'office'" in problems[0] and "'lab'" in problems[0]

    def test_same_name_twice_in_one_network_is_a_problem(self):
        networks = [{'name': 'office', 'resources': [
            {'name': 'intranet', 'address': '10.0.0.5/32'},
            {'name': 'intranet', 'address': '10.0.0.6/32'},
        ]}]
        assert len(netbird_value_problems([], networks=networks)) == 1

    def test_distinct_names_and_unnamed_resources_are_fine(self):
        networks = [
            {'name': 'office', 'resources': [
                {'name': 'intranet', 'address': '10.0.0.5/32'},
                {'address': '10.0.0.6/32'}, {'address': '10.0.0.7/32'}]},
            {'name': 'lab', 'resources': [{'name': 'wiki', 'address': 'wiki.example.com'}]},
            {'name': 'empty'},
        ]
        assert netbird_value_problems([], networks=networks) == []

    def test_network_being_removed_is_not_counted(self):
        networks = [
            {'name': 'office', 'resources': [{'name': 'intranet'}]},
            {'name': 'old', 'state': 'absent', 'resources': [{'name': 'intranet'}]},
        ]
        assert netbird_value_problems([], networks=networks) == []

    def test_names_that_differ_only_in_surrounding_spaces_are_one_name(self):
        # netbird_network matches a resource by its trimmed name.
        networks = [{'name': 'office', 'resources': [
            {'name': 'wiki', 'address': '10.0.0.5/32'},
            {'name': ' wiki ', 'address': '10.0.0.6/32'},
        ]}]
        problems = netbird_value_problems([], networks=networks)
        assert len(problems) == 1
        assert "'wiki'" in problems[0]

    @pytest.mark.parametrize('second', [
        {'name': 'lab', 'description': 'again'},
        {'name': 'lab', 'resources': []},
        {'name': 'lab', 'state': 'absent'},
    ])
    def test_a_network_declared_more_than_once_is_a_problem(self, second):
        networks = [{'name': 'lab', 'resources': [{'name': 'wiki'}]}, {'name': 'office'}, second]
        problems = netbird_value_problems([], networks=networks)
        assert len(problems) == 1
        assert "network 'lab' is declared 2 times" in problems[0]

    def test_in_two_networks_such_names_are_two_resources_to_the_server(self):
        # The server compares names as stored, so an account can hold both,
        # and its export has to pass.
        networks = [
            {'name': 'office', 'resources': [{'name': 'wiki'}]},
            {'name': 'lab', 'resources': [{'name': 'wiki '}]},
        ]
        assert netbird_value_problems([], networks=networks) == []


class TestPolicyBeingRemoved:
    """A policy declared absent is deleted by name; its rules are not needed."""

    def absent_policy(self):
        return dict(resource_policy(name='gone', type='host'), state='absent')

    def test_pre_flight_does_not_check_its_rule_targets(self):
        assert netbird_missing_refs(
            [self.absent_policy()], 'policy', group_ids={}, resource_ids={}) == []

    def test_it_is_resolved_without_its_rules(self):
        resolved = netbird_resolve_ids(
            [self.absent_policy()], 'policy', group_ids={}, resource_ids={})
        assert resolved == [{'name': 'to-resource', 'state': 'absent'}]

    def test_its_resource_names_do_not_count_as_references(self):
        assert netbird_resource_refs([self.absent_policy()]) == []

    def test_a_present_policy_is_still_checked(self):
        policy = dict(resource_policy(name='gone', type='host'), state='present')
        assert len(netbird_missing_refs([policy], 'policy', group_ids=GROUP_IDS, resource_ids={})) == 1


class TestValuesOfAPolicyBeingRemoved:

    def test_rule_values_of_an_absent_policy_are_not_checked(self):
        policy = {'name': 'old', 'state': 'absent',
                  'rules': [{'name': 'r', 'ports': [0], 'port_ranges': [{'start': 9, 'end': 1}]}]}
        assert netbird_value_problems([policy]) == []
        assert len(netbird_value_problems([dict(policy, state='present')])) == 2
