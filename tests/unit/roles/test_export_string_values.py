# -*- coding: utf-8 -*-
# Copyright: (c) 2024-2026, NetBird and contributors
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Unit tests for how the export role writes text the server returns.

Run via:
    ansible-test units --docker default

A name, a description or any other text the server accepts has to be read back
from the exported file exactly as it was, whatever characters it holds: a
double quote, a backslash, a line break, or text that plain YAML would read as
something other than a string.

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

TEXTS = [
    'Office "VPN"',
    'back\\slash',
    'C:\\new\\table',
    "it's",
    'first line\nsecond line',
    'tab\there',
    ' padded ',
    'key: value',
    '# not a comment',
    '- dash',
    '[a, b]',
    '{a: b}',
    '*star',
    '&anchor',
    '!tag',
    '%percent',
    '@at',
    'yes',
    'null',
    '~',
    '123',
    '1.5',
    'B\u00fcro',
    'party \U0001F389',
]


def render(template, variables):
    with open(os.path.join(TEMPLATES, template), encoding='utf-8') as f:
        source = f.read()
    rendered = Templar(loader=DataLoader(), variables=dict(BASE, **variables)).template(
        trust_as_template(source))
    return yaml.safe_load(rendered)


def groups(text):
    exported = render('access_control/groups.yml.j2', {
        'groups_data': {'data': [{'id': 'g-1', 'name': text, 'issued': 'api'}]},
    })
    return [exported['netbird_groups'][0]['name']]


def setup_keys(text):
    exported = render('setup_keys.yml.j2', {
        'setup_keys_data': {'data': [{'name': text, 'type': 'reusable', 'auto_groups': ['g-1']}]},
        'group_id_map': {'g-1': text},
    })
    key = exported['netbird_setup_keys'][0]
    return [key['name']] + key['auto_groups']


def networks(text):
    exported = render('networks.yml.j2', {
        'networks_enriched': [{
            'name': text,
            'description': text,
            'routers': [{'peer': 'p-1', 'peer_groups': ['g-1'], 'enabled': True}],
            'resources': [{'address': '10.0.0.0/24', 'name': text, 'description': text,
                           'groups': [{'id': 'g-1'}, 'g-1']}],
        }],
        'group_id_map': {'g-1': text},
        'peer_id_map': {'p-1': text},
    })
    network = exported['netbird_networks'][0]
    router = network['routers'][0]
    resource = network['resources'][0]
    return ([network['name'], network['description'], router['peer']] + router['peer_groups']
            + [resource['name'], resource['description']] + resource['groups'])


def routes(text):
    exported = render('routes.yml.j2', {
        'routes_data': {'data': [{
            'network_id': text, 'description': text, 'network': '10.1.0.0/16', 'peer': 'p-1',
            'peer_groups': ['g-1'], 'groups': ['g-1'], 'access_control_groups': ['g-1'],
        }]},
        'group_id_map': {'g-1': text},
        'peer_id_map': {'p-1': text},
    })
    route = exported['netbird_routes'][0]
    return ([route['network_id'], route['description'], route['peer']] + route['peer_groups']
            + route['groups'] + route['access_control_groups'])


def posture_checks(text):
    exported = render('access_control/posture_checks.yml.j2', {
        'posture_checks_data': {'data': [{'name': text, 'description': text, 'checks': {}}]},
    })
    check = exported['netbird_posture_checks'][0]
    return [check['name'], check['description']]


def policies(text):
    def policy(name, **rule_fields):
        rule = {'name': text, 'description': text, 'enabled': True, 'action': 'accept',
                'bidirectional': True, 'protocol': 'all'}
        rule.update(rule_fields)
        return {'name': name, 'description': text, 'enabled': True, 'rules': [rule],
                'source_posture_checks': [{'id': 'pc-1', 'name': text}, 'pc-1']}

    exported = render('access_control/policies.yml.j2', {
        'policies_data': {'data': [
            policy('a', sources=[{'id': 'g-1', 'name': text}, 'g-1'],
                   destinations=[{'id': 'g-1', 'name': text}, 'g-1']),
            policy('b', sources=[], source_resource={'id': 'p-1', 'type': 'peer'},
                   destinations=[], destination_resource={'id': 'p-1', 'type': 'peer'}),
            policy(text, sources=['g-1'], destinations=['g-1'], protocol='netbird-ssh',
                   authorized_groups={'g-1': ['root']}),
        ]},
        'group_id_map': {'g-1': text},
        'posture_check_id_map': {'pc-1': text},
        'peer_id_map': {'p-1': text},
    })
    by_name = dict((p['name'], p) for p in exported['netbird_policies'])
    groups_rule = by_name['a']['rules'][0]
    peers_rule = by_name['b']['rules'][0]
    ssh_rule = by_name[text]['rules'][0] if text in by_name else {}
    return ([text if text in by_name else None, by_name['a']['description']]
            + list(ssh_rule.get('authorized_groups', {None: []}))
            + by_name['a']['source_posture_checks']
            + [groups_rule['name'], groups_rule['description']]
            + groups_rule['sources'] + groups_rule['destinations']
            + [peers_rule['source_resource']['name'], peers_rule['destination_resource']['name']])


def dns_zones(text):
    exported = render('dns/zones.yml.j2', {
        'dns_zones_data': {'data': [{
            'name': text, 'domain': 'example.com', 'distribution_groups': ['g-1'],
            'records': [{'name': text, 'type': 'TXT', 'content': text, 'ttl': 300}],
        }]},
        'group_id_map': {'g-1': text},
    })
    zone = exported['netbird_dns_zones'][0]
    record = zone['records'][0]
    return [zone['name'], record['name'], record['content']] + zone['distribution_groups']


def dns_nameservers(text):
    exported = render('dns/nameservers.yml.j2', {
        'dns_nameservers_data': {'data': [{
            'name': text, 'description': text, 'groups': ['g-1'], 'domains': ['example.com'],
            'nameservers': [{'ip': '1.1.1.1', 'ns_type': 'udp', 'port': 53}],
        }]},
        'group_id_map': {'g-1': text},
    })
    group = exported['netbird_dns_nameserver_groups'][0]
    return [group['name'], group['description']] + group['groups']


def dns_settings(text):
    exported = render('dns/settings.yml.j2', {
        'dns_settings_data': {'data': {'disabled_management_groups': ['g-1']}},
        'group_id_map': {'g-1': text},
    })
    return exported['netbird_dns_disabled_management_groups']


def settings(text):
    exported = render('settings.yml.j2', {
        'accounts_data': {'data': [{'settings': {
            'jwt_groups_claim_name': text,
            'jwt_allow_groups': [text],
            'ipv6_enabled_groups': ['g-1'],
            'peer_expose_groups': ['g-1'],
            'extra': {'network_traffic_logs_groups': ['g-1']},
        }}]},
        'group_id_map': {'g-1': text},
    })
    written = exported['netbird_settings']
    return ([written['jwt_groups_claim_name']] + written['jwt_allow_groups']
            + written['ipv6_enabled_groups'] + written['peer_expose_groups']
            + written['extra_network_traffic_logs_groups'])


def services(text):
    exported = render('services.yml.j2', {
        'services_data': {'data': [{
            'domain': 'app.example.com', 'name': text, 'access_groups': [{'id': 'g-1'}, 'g-1'],
            'targets': [{'host': '10.0.0.5', 'port': 80, 'target_id': 'p-1', 'path': text}],
            'auth': {'bearer_auth': {'enabled': True, 'distribution_groups': ['g-1']}},
        }]},
        'service_domains_data': {'data': []},
        'group_id_map': {'g-1': text},
    })
    service = exported['netbird_services'][0]
    return ([service['name'], service['targets'][0]['path']] + service['access_groups']
            + service['auth']['bearer_auth']['distribution_groups'])


def agent_network(text):
    exported = render('agent_network.yml.j2', {
        'an_settings_data': {'data': {}},
        'an_providers_data': {'data': [{
            'id': 'p-1', 'name': text, 'provider_id': 'openai',
            'upstream_url': 'https://api.openai.com', 'enabled': True, 'models': []}]},
        'an_guardrails_data': {'data': [{'id': 'gr-1', 'name': text, 'description': text}]},
        'an_policies_data': {'data': [{'id': 'pol-1', 'name': text, 'description': text,
                                       'source_groups': ['g-1']}]},
        'an_budget_rules_data': {'data': [{'id': 'br-1', 'name': text, 'target_groups': ['g-1']}]},
        'group_id_map': {'g-1': text},
        'an_provider_id_map': {},
        'an_guardrail_id_map': {},
    })
    guardrail = exported['netbird_an_guardrails'][0]
    policy = exported['netbird_an_policies'][0]
    rule = exported['netbird_an_budget_rules'][0]
    return ([exported['netbird_an_providers'][0]['name'], guardrail['name'],
             guardrail['description'], policy['name'], policy['description']]
            + policy['source_groups'] + [rule['name']] + rule['target_groups'])


EXPORTS = [groups, setup_keys, networks, routes, posture_checks, policies, dns_zones,
           dns_nameservers, dns_settings, settings, services, agent_network]


@pytest.mark.parametrize('text', TEXTS)
@pytest.mark.parametrize('export', EXPORTS, ids=lambda export: export.__name__)
def test_text_is_read_back_as_it_was(export, text):
    read_back = export(text)
    assert read_back
    assert read_back == [text] * len(read_back)
