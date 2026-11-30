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
