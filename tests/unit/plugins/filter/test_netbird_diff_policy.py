# -*- coding: utf-8 -*-
# Copyright: (c) 2026, NetBird and contributors
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Unit tests for how the preview diff compares a policy.

Run via:
    ansible-test units --docker default

``netbird_policy`` updates a policy when its description, enabled flag,
posture checks or any rule field differs. The preview has to report a change
in the same cases, and none where the module would leave the policy alone.

The filter is pure.
"""

from __future__ import absolute_import, division, print_function
__metaclass__ = type

import copy

import pytest

from ansible_collections.community.ansible_netbird.plugins.filter.netbird_diff import (
    netbird_diff,
)


GROUP_IDS = {'devs': 'g-devs', 'servers': 'g-servers', 'ops': 'g-ops'}
POSTURE_CHECK_IDS = {'os-version': 'pc-1', 'geo': 'pc-2'}
PEER_IDS = {'gateway': 'peer-1'}

API_RULE = {
    'id': 'rule-1',
    'name': 'web',
    'description': '',
    'enabled': True,
    'action': 'accept',
    'bidirectional': False,
    'protocol': 'tcp',
    'ports': ['80', '443'],
    'sources': [{'id': 'g-devs', 'name': 'devs', 'peers_count': 0}],
    'destinations': [{'id': 'g-servers', 'name': 'servers', 'peers_count': 0}],
}

CONFIG_RULE = {
    'name': 'web',
    'sources': ['devs'],
    'destinations': ['servers'],
    'bidirectional': False,
    'protocol': 'tcp',
    'ports': [443, 80],
    'action': 'accept',
}


def api_policy(rules=None, **fields):
    policy = {
        'id': 'pol-1',
        'name': 'web-access',
        'description': '',
        'enabled': True,
        'source_posture_checks': [],
        'rules': copy.deepcopy(rules if rules is not None else [API_RULE]),
    }
    policy.update(fields)
    return {'web-access': policy}


def config_policy(rules=None, **fields):
    policy = {
        'name': 'web-access',
        'enabled': True,
        'rules': copy.deepcopy(rules if rules is not None else [CONFIG_RULE]),
    }
    policy.update(fields)
    return [policy]


def diff(desired, current):
    return netbird_diff(desired, current, 'policy', group_ids=GROUP_IDS,
                        posture_check_ids=POSTURE_CHECK_IDS, peer_ids=PEER_IDS)


def changes(desired, current):
    result = diff(desired, current)
    assert result['unchanged'] == [], result
    return result['changed']['web-access']


class TestUnchanged:

    def test_names_in_config_and_ids_in_api(self):
        assert diff(config_policy(), api_policy())['unchanged'] == ['web-access']

    def test_rule_defaults_left_out_of_the_config(self):
        rule = {'name': 'any', 'sources': ['devs'], 'destinations': ['servers']}
        current = dict(API_RULE, name='any', bidirectional=True, protocol='all', ports=[])
        result = diff(config_policy([rule]), api_policy([current]))
        assert result['unchanged'] == ['web-access']

    def test_rules_in_another_order(self):
        second_api = dict(API_RULE, id='rule-2', name='db', ports=['5432'])
        second_cfg = dict(CONFIG_RULE, name='db', ports=['5432'])
        result = diff(config_policy([second_cfg, CONFIG_RULE]),
                      api_policy([API_RULE, second_api]))
        assert result['unchanged'] == ['web-access']

    def test_rules_left_out_of_the_config(self):
        desired = [{'name': 'web-access', 'enabled': True}]
        assert diff(desired, api_policy())['unchanged'] == ['web-access']

    def test_posture_checks_left_out_of_the_config(self):
        current = api_policy(source_posture_checks=['pc-1'])
        assert diff(config_policy(), current)['unchanged'] == ['web-access']

    def test_posture_checks_by_name_in_another_order(self):
        current = api_policy(source_posture_checks=['pc-2', 'pc-1'])
        desired = config_policy(source_posture_checks=['os-version', 'geo'])
        assert diff(desired, current)['unchanged'] == ['web-access']

    def test_a_rule_name_written_as_a_number(self):
        current = dict(API_RULE, name='443')
        rule = dict(CONFIG_RULE, name=443)
        result = diff(config_policy([rule]), api_policy([current]))
        assert result['unchanged'] == ['web-access']

    def test_port_ranges(self):
        current = dict(API_RULE, ports=[], port_ranges=[{'start': 8000, 'end': 8100}])
        rule = dict(CONFIG_RULE, port_ranges=[{'start': '8000', 'end': 8100}])
        del rule['ports']
        result = diff(config_policy([rule]), api_policy([current]))
        assert result['unchanged'] == ['web-access']

    def test_peer_resource_by_name(self):
        current = dict(API_RULE, sources=None,
                       sourceResource={'id': 'peer-1', 'type': 'peer'})
        rule = dict(CONFIG_RULE, source_resource={'name': 'gateway', 'type': 'peer'})
        del rule['sources']
        result = diff(config_policy([rule]), api_policy([current]))
        assert result['unchanged'] == ['web-access']

    def test_ssh_user_lists_in_another_order(self):
        current = dict(API_RULE, protocol='netbird-ssh', ports=[],
                       authorized_groups={'g-devs': ['root', 'deploy']})
        rule = dict(CONFIG_RULE, protocol='netbird-ssh',
                    authorized_groups={'g-devs': ['deploy', 'root']})
        del rule['ports']
        result = diff(config_policy([rule]), api_policy([current]))
        assert result['unchanged'] == ['web-access']

    def test_ssh_authorized_groups_left_out_of_the_config_are_kept(self):
        current = dict(API_RULE, protocol='netbird-ssh', ports=[],
                       authorized_groups={'g-devs': ['root']})
        rule = dict(CONFIG_RULE, protocol='netbird-ssh')
        del rule['ports']
        result = diff(config_policy([rule]), api_policy([current]))
        assert result['unchanged'] == ['web-access']


class TestRuleChanges:

    @pytest.mark.parametrize('field, value, expected', [
        ('protocol', 'udp', 'rule[web]: protocol: tcp → udp'),
        ('action', 'drop', 'rule[web]: action: accept → drop'),
        ('bidirectional', True, 'rule[web]: bidirectional: False → True'),
        ('enabled', False, 'rule[web]: enabled: True → False'),
        ('description', 'for the web team', 'rule[web]: description changed'),
        ('ports', [53], 'rule[web]: ports: 443, 80 → 53'),
        ('sources', ['ops'], 'rule[web]: sources changed'),
        ('destinations', ['servers', 'ops'], 'rule[web]: destinations changed'),
    ])
    def test_a_changed_field_is_named(self, field, value, expected):
        rule = dict(CONFIG_RULE, **{field: value})
        assert changes(config_policy([rule]), api_policy()) == [expected]

    def test_several_fields_changed_with_the_rule_count_the_same(self):
        rule = dict(CONFIG_RULE, protocol='udp', ports=['53'], action='drop')
        assert changes(config_policy([rule]), api_policy()) == [
            'rule[web]: action: accept → drop',
            'rule[web]: ports: 443, 80 → 53',
            'rule[web]: protocol: tcp → udp',
        ]

    def test_port_ranges(self):
        rule = dict(CONFIG_RULE, port_ranges=[{'start': 8000, 'end': 8100}])
        assert changes(config_policy([rule]), api_policy()) == [
            'rule[web]: port_ranges changed']

    def test_a_group_that_does_not_exist_yet(self):
        rule = dict(CONFIG_RULE, sources=['new-team'])
        assert changes(config_policy([rule]), api_policy()) == [
            'rule[web]: sources changed']

    def test_destination_resource(self):
        rule = dict(CONFIG_RULE, destination_resource={'id': 'res-1', 'type': 'host'})
        del rule['destinations']
        assert changes(config_policy([rule]), api_policy()) == [
            'rule[web]: destination_resource changed',
            'rule[web]: destinations changed',
        ]

    def test_ssh_authorized_groups(self):
        current = dict(API_RULE, protocol='netbird-ssh', ports=[],
                       authorized_groups={'g-devs': ['root']})
        rule = dict(CONFIG_RULE, protocol='netbird-ssh',
                    authorized_groups={'g-devs': ['deploy']})
        del rule['ports']
        assert changes(config_policy([rule]), api_policy([current])) == [
            'rule[web]: authorized_groups changed']

    def test_ssh_authorized_groups_removed_with_an_empty_map(self):
        current = dict(API_RULE, protocol='netbird-ssh', ports=[],
                       authorized_groups={'g-devs': ['root']})
        rule = dict(CONFIG_RULE, protocol='netbird-ssh', authorized_groups={})
        del rule['ports']
        assert changes(config_policy([rule]), api_policy([current])) == [
            'rule[web]: authorized_groups changed']

    def test_a_renamed_rule(self):
        rule = dict(CONFIG_RULE, name='website')
        assert changes(config_policy([rule]), api_policy()) == [
            'rule[web]: name: web → website']

    def test_rule_count(self):
        second = dict(CONFIG_RULE, name='db', ports=['5432'])
        assert changes(config_policy([CONFIG_RULE, second]), api_policy()) == [
            'rules: 1 → 2']


class TestPolicyChanges:

    def test_posture_checks_added(self):
        desired = config_policy(source_posture_checks=['os-version'])
        assert changes(desired, api_policy()) == ['source_posture_checks changed']

    def test_posture_checks_cleared(self):
        desired = config_policy(source_posture_checks=[])
        current = api_policy(source_posture_checks=['pc-1'])
        assert changes(desired, current) == ['source_posture_checks changed']

    def test_description_and_enabled_are_still_compared(self):
        desired = config_policy(description='new', enabled=False)
        assert changes(desired, api_policy()) == [
            'description changed', 'enabled: True → False']


class TestConfigValuesAsAnApplyReadsThem:
    """A config is plain YAML; the preview reads it the way the apply does."""

    def test_ports_written_as_one_string(self):
        rule = dict(CONFIG_RULE, ports='443, 80')
        assert diff(config_policy([rule]), api_policy())['unchanged'] == ['web-access']

    def test_a_port_written_as_a_number(self):
        current = dict(API_RULE, ports=['443'])
        rule = dict(CONFIG_RULE, ports=443)
        result = diff(config_policy([rule]), api_policy([current]))
        assert result['unchanged'] == ['web-access']

    def test_enabled_written_as_a_quoted_false(self):
        assert changes(config_policy(enabled='false'), api_policy()) == [
            'enabled: True \u2192 False']

    def test_enabled_written_as_a_quoted_true(self):
        assert diff(config_policy(enabled='yes'), api_policy())['unchanged'] == ['web-access']

    def test_posture_checks_present_but_null_are_cleared(self):
        desired = config_policy(source_posture_checks=None)
        current = api_policy(source_posture_checks=['pc-1'])
        assert changes(desired, current) == ['source_posture_checks changed']

    def test_a_renamed_ssh_rule_loses_authorized_groups_it_does_not_state(self):
        # netbird_policy keeps authorized_groups only for a rule of the same name.
        current = dict(API_RULE, protocol='netbird-ssh', ports=[],
                       authorized_groups={'g-devs': ['root']})
        rule = dict(CONFIG_RULE, name='website', protocol='netbird-ssh')
        del rule['ports']
        assert changes(config_policy([rule]), api_policy([current])) == [
            'rule[web]: authorized_groups changed',
            'rule[web]: name: web \u2192 website',
        ]


class TestAddedAndRemoved:

    def test_new_removed_and_orphaned_policies(self):
        desired = config_policy() + [
            {'name': 'brand-new', 'rules': [CONFIG_RULE]},
            {'name': 'old', 'state': 'absent'},
        ]
        current = api_policy()
        current['old'] = dict(current['web-access'], id='pol-2', name='old')
        current['stray'] = dict(current['web-access'], id='pol-3', name='stray')
        result = diff(desired, current)
        assert result['new'] == ['brand-new']
        assert result['remove'] == ['old']
        assert result['orphaned'] == ['stray']
        assert result['unchanged'] == ['web-access']


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
