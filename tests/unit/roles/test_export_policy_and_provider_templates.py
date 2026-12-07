# -*- coding: utf-8 -*-
# Copyright: (c) 2024-2026, NetBird and contributors
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Unit tests for what the export role writes for policies and AN providers.

Run via:
    ansible-test units --docker default

An export has to carry everything an apply needs to recreate the account
elsewhere: a netbird-ssh rule's ``authorized_groups``, keyed by group name
because group IDs differ between accounts, and a provider's ``extra_values``.

The templates are rendered with Ansible's own templar, so the filters are the
ones the export role uses. No request is made.
"""

from __future__ import absolute_import, division, print_function
__metaclass__ = type

import os

import pytest
import yaml

from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar

try:
    # ansible-core 2.19+ renders only template strings marked as trusted.
    from ansible.template import trust_as_template
except ImportError:
    def trust_as_template(value):
        return value

TEMPLATES = os.path.join(
    os.path.dirname(__file__), '..', '..', '..', 'roles', 'export', 'templates', 'export')

BASE = {
    'netbird_api_url': 'https://netbird.example.com',
    'ansible_date_time': {'date': '2026-01-01'},
}


def render(template, variables):
    with open(os.path.join(TEMPLATES, template), encoding='utf-8') as f:
        source = f.read()
    rendered = Templar(loader=DataLoader(), variables=dict(BASE, **variables)).template(
        trust_as_template(source))
    return yaml.safe_load(rendered)


def export_rule(**rule_fields):
    rule = {
        'id': 'rule-1',
        'name': 'ssh',
        'enabled': True,
        'action': 'accept',
        'bidirectional': False,
        'protocol': 'netbird-ssh',
        'sources': [{'id': 'g-devs', 'name': 'devs'}],
        'destinations': [{'id': 'g-servers', 'name': 'servers'}],
    }
    rule.update(rule_fields)
    policy = {'id': 'pol-1', 'name': 'ssh-access', 'description': '', 'enabled': True,
              'source_posture_checks': [], 'rules': [rule]}
    exported = render('access_control/policies.yml.j2', {
        'policies_data': {'data': [policy]},
        'group_id_map': {'g-devs': 'devs', 'g-servers': 'servers', 'g-ops': 'ops: on call',
                         'g-twin-a': 'twins', 'g-twin-b': 'twins',
                         'g-odd': 'g-devs'},
        'posture_check_id_map': {},
        'peer_id_map': {},
    })
    return exported['netbird_policies'][0]['rules'][0]


class TestPolicyAuthorizedGroups:

    def test_written_keyed_by_group_name(self):
        rule = export_rule(authorized_groups={'g-devs': ['root', 'deploy']})
        assert rule['authorized_groups'] == {'devs': ['root', 'deploy']}

    def test_a_group_name_that_needs_quoting(self):
        rule = export_rule(authorized_groups={'g-ops': ['root']})
        assert rule['authorized_groups'] == {'ops: on call': ['root']}

    def test_a_group_with_no_known_name_keeps_its_id(self):
        rule = export_rule(authorized_groups={'g-gone': ['root']})
        assert rule['authorized_groups'] == {'g-gone': ['root']}

    def test_groups_that_share_a_name_keep_their_ids(self):
        # A name two groups have cannot key the map: one entry would be lost.
        rule = export_rule(authorized_groups={
            'g-twin-a': ['root'], 'g-twin-b': ['deploy'], 'g-devs': ['dev']})
        assert rule['authorized_groups'] == {
            'g-twin-a': ['root'], 'g-twin-b': ['deploy'], 'devs': ['dev']}

    def test_a_group_named_like_another_groups_id_keeps_its_id(self):
        # Applied by name, 'g-devs' would resolve to the group with that ID.
        rule = export_rule(authorized_groups={'g-odd': ['root']})
        assert rule['authorized_groups'] == {'g-odd': ['root']}

    def test_a_group_with_no_users(self):
        rule = export_rule(authorized_groups={'g-devs': []})
        assert rule['authorized_groups'] == {'devs': []}

    def test_left_out_when_the_rule_has_none(self):
        assert 'authorized_groups' not in export_rule()
        assert 'authorized_groups' not in export_rule(authorized_groups={})
        assert 'authorized_groups' not in export_rule(authorized_groups=None)


def export_provider(**provider_fields):
    provider = {'id': 'p-1', 'name': 'openai', 'provider_id': 'openai',
                'upstream_url': 'https://api.openai.com', 'enabled': True, 'models': []}
    provider.update(provider_fields)
    exported = render('agent_network.yml.j2', {
        'an_settings_data': {'data': {}},
        'an_providers_data': {'data': [provider]},
        'an_guardrails_data': {'data': []},
        'an_policies_data': {'data': []},
        'an_budget_rules_data': {'data': []},
        'group_id_map': {},
    })
    return exported['netbird_an_providers'][0]


class TestProviderExtraValues:

    def test_written_when_the_provider_has_them(self):
        provider = export_provider(extra_values={'OpenAI-Organization': 'org-1', 'x: y': 'a "b"'})
        assert provider['extra_values'] == {'OpenAI-Organization': 'org-1', 'x: y': 'a "b"'}

    def test_left_out_when_the_provider_has_none(self):
        assert 'extra_values' not in export_provider()
        assert 'extra_values' not in export_provider(extra_values={})
        assert 'extra_values' not in export_provider(extra_values=None)


NETWORKS = [
    {'id': 'net-1', 'name': 'office', 'resources': [
        {'id': 'res-1', 'name': 'intranet', 'type': 'host', 'address': '10.0.0.5/32'},
        {'id': 'res-2', 'name': 'wiki: internal', 'type': 'domain', 'address': 'wiki.example.com'},
        {'id': 'res-3', 'name': 'twin', 'type': 'host', 'address': '10.0.0.6/32'},
        {'id': 'res-5', 'name': 'res-1', 'type': 'host', 'address': '10.0.0.8/32'},
    ]},
    {'id': 'net-2', 'name': 'lab', 'resources': [
        {'id': 'res-4', 'name': 'twin', 'type': 'host', 'address': '10.9.0.6/32'},
    ]},
    {'id': 'net-3', 'name': 'empty', 'resources': None},
]


def export_resource_rule(field, ref, **variables):
    rule = {
        'id': 'rule-1', 'name': 'web', 'enabled': True, 'action': 'accept',
        'bidirectional': False, 'protocol': 'tcp', 'ports': ['443'],
        'sources': [{'id': 'g-devs', 'name': 'devs'}],
        'destinations': [{'id': 'g-servers', 'name': 'servers'}],
    }
    rule['sources' if field == 'sourceResource' else 'destinations'] = None
    rule[field] = ref
    policy = {'id': 'pol-1', 'name': 'web-access', 'description': '', 'enabled': True,
              'source_posture_checks': [], 'rules': [rule]}
    values = {
        'policies_data': {'data': [policy]},
        'group_id_map': {'g-devs': 'devs', 'g-servers': 'servers'},
        'posture_check_id_map': {},
        'peer_id_map': {'peer-1': 'gateway'},
        'networks_enriched': NETWORKS,
    }
    values.update(variables)
    exported = render('access_control/policies.yml.j2', values)
    return exported['netbird_policies'][0]['rules'][0]


class TestPolicyNetworkResourceByName:
    """A rule's network resource is written by name: its ID differs between accounts."""

    def test_destination_resource_is_written_by_name(self):
        rule = export_resource_rule('destinationResource', {'id': 'res-1', 'type': 'host'})
        assert rule['destination_resource'] == {'name': 'intranet', 'type': 'host'}
        assert 'destinations' not in rule

    def test_source_resource_is_written_by_name(self):
        rule = export_resource_rule('sourceResource', {'id': 'res-1', 'type': 'host'})
        assert rule['source_resource'] == {'name': 'intranet', 'type': 'host'}

    def test_a_name_that_needs_quoting(self):
        rule = export_resource_rule('destinationResource', {'id': 'res-2', 'type': 'domain'})
        assert rule['destination_resource'] == {'name': 'wiki: internal', 'type': 'domain'}

    def test_a_resource_the_export_does_not_know_keeps_its_id(self):
        rule = export_resource_rule('destinationResource', {'id': 'res-gone', 'type': 'subnet'})
        assert rule['destination_resource'] == {'id': 'res-gone', 'type': 'subnet'}

    def test_resources_that_share_a_name_keep_their_ids(self):
        rule = export_resource_rule('destinationResource', {'id': 'res-4', 'type': 'host'})
        assert rule['destination_resource'] == {'id': 'res-4', 'type': 'host'}

    def test_a_resource_named_like_another_resources_id_is_written_by_name(self):
        # A name is only ever looked up among names, so 'res-1' means the
        # resource called that, not the one with that ID.
        rule = export_resource_rule('destinationResource', {'id': 'res-5', 'type': 'host'})
        assert rule['destination_resource'] == {'name': 'res-1', 'type': 'host'}

    @pytest.mark.parametrize('field, key', [
        ('destinationResource', 'destination_resource'), ('sourceResource', 'source_resource')])
    def test_a_name_outside_ascii_is_read_back_as_written(self, field, key):
        networks = [{'id': 'net-1', 'name': 'office', 'resources': [
            {'id': 'res-1', 'name': u'intranet \U0001F6DC caf\u00e9', 'type': 'host'}]}]
        rule = export_resource_rule(field, {'id': 'res-1', 'type': 'host'}, networks_enriched=networks)
        assert rule[key] == {'name': u'intranet \U0001F6DC caf\u00e9', 'type': 'host'}

    @pytest.mark.parametrize('name', [
        u'a\u0085b', u'a\u2028b', u'a\x7fb', u'tab\there', u'say "hi" \\ there', u'#not a comment',
        u'x' * 300, u'intranet \U0001F6DC',
    ])
    def test_any_name_is_read_back_exactly(self, name):
        networks = [{'id': 'net-1', 'name': 'office', 'resources': [
            {'id': 'res-1', 'name': name, 'type': 'host'}]}]
        rule = export_resource_rule('destinationResource', {'id': 'res-1', 'type': 'host'},
                                    networks_enriched=networks)
        assert rule['destination_resource'] == {'name': name, 'type': 'host'}

    def test_a_name_is_written_trimmed_as_the_apply_reads_it(self):
        networks = [{'id': 'net-1', 'name': 'office', 'resources': [
            {'id': 'res-1', 'name': ' intranet ', 'type': 'host'}]}]
        rule = export_resource_rule('destinationResource', {'id': 'res-1', 'type': 'host'},
                                    networks_enriched=networks)
        assert rule['destination_resource'] == {'name': 'intranet', 'type': 'host'}

    def test_a_name_of_only_spaces_keeps_the_id(self):
        networks = [{'id': 'net-1', 'name': 'office', 'resources': [
            {'id': 'res-1', 'name': '   ', 'type': 'host'}]}]
        rule = export_resource_rule('destinationResource', {'id': 'res-1', 'type': 'host'},
                                    networks_enriched=networks)
        assert rule['destination_resource'] == {'id': 'res-1', 'type': 'host'}

    def test_names_that_differ_only_in_surrounding_spaces_keep_their_ids(self):
        networks = [{'id': 'net-1', 'name': 'office', 'resources': [
            {'id': 'res-1', 'name': 'wiki', 'type': 'host'},
            {'id': 'res-2', 'name': ' wiki ', 'type': 'host'}]}]
        rule = export_resource_rule('destinationResource', {'id': 'res-2', 'type': 'host'},
                                    networks_enriched=networks)
        assert rule['destination_resource'] == {'id': 'res-2', 'type': 'host'}

    def test_an_account_with_no_networks(self):
        rule = export_resource_rule('destinationResource', {'id': 'res-1', 'type': 'host'},
                                    networks_enriched=[])
        assert rule['destination_resource'] == {'id': 'res-1', 'type': 'host'}

    def test_a_peer_is_still_written_by_peer_name(self):
        rule = export_resource_rule('destinationResource', {'id': 'peer-1', 'type': 'peer'})
        assert rule['destination_resource'] == {'name': 'gateway', 'type': 'peer'}
