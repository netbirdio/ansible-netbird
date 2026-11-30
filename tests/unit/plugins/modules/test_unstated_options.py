# -*- coding: utf-8 -*-
# Copyright: (c) 2024-2026, NetBird and contributors
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
"""An update must not change an option the task does not state.

Run via:
    ansible-test units --docker default

The NetBird API replaces the whole object on PUT. An option with an argument
default is sent on every update, so a task that leaves it out resets it. These
tests run each module's real argument spec and the real ``NetBirdAPI`` client;
only the HTTP layer is faked, so they see the request bodies as sent.

Covered: netbird_network, netbird_posture_check, netbird_dns (nameserver
groups), netbird_dns_zone and netbird_policy.
"""

from __future__ import absolute_import, division, print_function
__metaclass__ = type

import copy
import importlib

import pytest

from ansible.module_utils.common.arg_spec import ArgumentSpecValidator

from ansible_collections.community.ansible_netbird.plugins.module_utils import netbird_api

MODULES = 'ansible_collections.community.ansible_netbird.plugins.modules.'
BASE = {'api_url': 'https://api.example.test', 'api_token': 'token'}


class _Exit(Exception):
    pass


class ValidatedModule:
    """Stands in for AnsibleModule, validating with the real argument spec."""

    def __init__(self, params, check_mode, argument_spec, **kwargs):
        self._result = ArgumentSpecValidator(
            argument_spec,
            mutually_exclusive=kwargs.get('mutually_exclusive'),
            required_together=kwargs.get('required_together'),
            required_one_of=kwargs.get('required_one_of'),
            required_if=kwargs.get('required_if'),
            required_by=kwargs.get('required_by'),
        ).validate(params)
        self.params = self._result.validated_parameters
        self.check_mode = check_mode
        self.exit_kwargs = None
        self.fail_kwargs = None

    def exit_json(self, **kwargs):
        self.exit_kwargs = kwargs
        raise _Exit()

    def fail_json(self, **kwargs):
        self.fail_kwargs = kwargs
        raise _Exit()

    def warn(self, msg):
        pass


def run_module(monkeypatch, module_name, params, gets, check_mode=False):
    """Drive ``<module>.main()`` and return ``(module, writes)``.

    ``gets`` maps an endpoint to the response a GET of it returns. ``writes``
    lists each ``(method, endpoint, body)`` the module sent.
    """
    mod = importlib.import_module(MODULES + module_name)
    writes = []
    holder = {}

    def module_factory(**kwargs):
        module = ValidatedModule(dict(BASE, **params), check_mode, **kwargs)
        holder['module'] = module
        if module._result.error_messages:
            module.fail_json(msg=' '.join(module._result.error_messages))
        return module

    def fake_request(self, method, endpoint, data=None, params=None):
        if method == 'GET':
            if endpoint not in gets:
                raise netbird_api.NetBirdAPIError('not found', status_code=404)
            return copy.deepcopy(gets[endpoint]), {}
        writes.append((method, endpoint, copy.deepcopy(data)))
        return dict(data or {}, id='new-id'), {}

    monkeypatch.setattr(mod, 'AnsibleModule', module_factory)
    monkeypatch.setattr(netbird_api.NetBirdAPI, '_request', fake_request)

    with pytest.raises(_Exit):
        mod.main()

    module = holder['module']
    assert module.fail_kwargs is None, module.fail_kwargs
    return module, writes


def only_write(writes):
    assert len(writes) == 1, writes
    return writes[0]


# --- netbird_network -------------------------------------------------------

NETWORK = {'id': 'net-1', 'name': 'office', 'description': 'HQ'}
NETWORK_GETS = {'/api/networks': [NETWORK], '/api/networks/net-1': NETWORK}


class TestNetwork:

    def test_a_task_stating_only_the_name_changes_nothing(self, monkeypatch):
        module, writes = run_module(monkeypatch, 'netbird_network', {'name': 'office'}, NETWORK_GETS)
        assert writes == []
        assert module.exit_kwargs['changed'] is False

    def test_a_rename_by_id_carries_the_current_description(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, 'netbird_network', {'network_id': 'net-1', 'name': 'hq'}, NETWORK_GETS)
        method, endpoint, body = only_write(writes)
        assert (method, endpoint) == ('PUT', '/api/networks/net-1')
        assert body == {'name': 'hq', 'description': 'HQ'}

    def test_a_stated_empty_description_clears_it(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, 'netbird_network', {'name': 'office', 'description': ''}, NETWORK_GETS)
        assert only_write(writes)[2] == {'name': 'office', 'description': ''}

    def test_stating_the_current_description_changes_nothing(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, 'netbird_network', {'name': 'office', 'description': 'HQ'}, NETWORK_GETS)
        assert writes == []

    def test_create_without_a_description_sends_an_empty_one(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, 'netbird_network', {'name': 'lab'}, {'/api/networks': []})
        assert only_write(writes) == ('POST', '/api/networks', {'name': 'lab', 'description': ''})


# --- netbird_posture_check -------------------------------------------------

CHECKS = {'nb_version_check': {'min_version': '0.30.0'}}
POSTURE = {'id': 'pc-1', 'name': 'version', 'description': 'minimum client', 'checks': CHECKS}
POSTURE_GETS = {'/api/posture-checks': [POSTURE], '/api/posture-checks/pc-1': POSTURE}


class TestPostureCheck:

    def test_a_task_stating_name_and_checks_changes_nothing(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, 'netbird_posture_check', {'name': 'version', 'checks': CHECKS}, POSTURE_GETS)
        assert writes == []
        assert module.exit_kwargs['changed'] is False

    def test_changing_the_checks_carries_the_current_description(self, monkeypatch):
        new_checks = {'nb_version_check': {'min_version': '0.40.0'}}
        module, writes = run_module(
            monkeypatch, 'netbird_posture_check', {'name': 'version', 'checks': new_checks}, POSTURE_GETS)
        method, endpoint, body = only_write(writes)
        assert (method, endpoint) == ('PUT', '/api/posture-checks/pc-1')
        assert body == {'name': 'version', 'description': 'minimum client', 'checks': new_checks}

    def test_changing_the_description_carries_the_current_checks(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, 'netbird_posture_check', {'name': 'version', 'description': 'new'}, POSTURE_GETS)
        assert only_write(writes)[2] == {'name': 'version', 'description': 'new', 'checks': CHECKS}

    def test_a_stated_empty_description_clears_it(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, 'netbird_posture_check', {'name': 'version', 'description': ''}, POSTURE_GETS)
        assert only_write(writes)[2]['description'] == ''

    def test_create_without_a_description_sends_an_empty_one(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, 'netbird_posture_check', {'name': 'new', 'checks': CHECKS},
            {'/api/posture-checks': []})
        assert only_write(writes) == (
            'POST', '/api/posture-checks', {'name': 'new', 'description': '', 'checks': CHECKS})


# --- netbird_dns (nameserver groups) ---------------------------------------

NAMESERVERS = [{'ip': '10.0.0.53', 'ns_type': 'udp', 'port': 53}]
NSGROUP = {
    'id': 'ns-1',
    'name': 'corp',
    'description': 'corporate resolvers',
    'nameservers': NAMESERVERS,
    'groups': ['g-staff'],
    'domains': ['corp.example'],
    'enabled': False,
    'primary': False,
    'search_domains_enabled': False,
}
NSGROUP_GETS = {'/api/dns/nameservers': [NSGROUP], '/api/dns/nameservers/ns-1': NSGROUP}
NS_TASK = {'name': 'corp', 'nameservers': [{'ip': '10.0.0.53'}]}


class TestNameserverGroup:

    def test_a_task_stating_name_and_nameservers_changes_nothing(self, monkeypatch):
        module, writes = run_module(monkeypatch, 'netbird_dns', NS_TASK, NSGROUP_GETS)
        assert writes == []
        assert module.exit_kwargs['changed'] is False

    def test_a_task_stating_only_the_name_changes_nothing(self, monkeypatch):
        module, writes = run_module(monkeypatch, 'netbird_dns', {'name': 'corp'}, NSGROUP_GETS)
        assert writes == []

    def test_changing_a_nameserver_carries_every_unstated_option(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, 'netbird_dns',
            {'name': 'corp', 'nameservers': [{'ip': '10.0.0.54'}]}, NSGROUP_GETS)
        method, endpoint, body = only_write(writes)
        assert (method, endpoint) == ('PUT', '/api/dns/nameservers/ns-1')
        assert body == {
            'name': 'corp',
            'description': 'corporate resolvers',
            'nameservers': [{'ip': '10.0.0.54', 'ns_type': 'udp', 'port': 53}],
            'groups': ['g-staff'],
            'domains': ['corp.example'],
            'enabled': False,
            'primary': False,
            'search_domains_enabled': False,
        }

    def test_enabling_carries_the_current_nameservers(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, 'netbird_dns', {'name': 'corp', 'enabled': True}, NSGROUP_GETS)
        body = only_write(writes)[2]
        assert body['enabled'] is True
        assert body['nameservers'] == NAMESERVERS
        assert body['groups'] == ['g-staff']
        assert body['domains'] == ['corp.example']
        assert body['search_domains_enabled'] is False

    def test_stated_empty_lists_clear_groups_and_domains(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, 'netbird_dns', dict(NS_TASK, groups=[], domains=[]), NSGROUP_GETS)
        body = only_write(writes)[2]
        assert body['groups'] == []
        assert body['domains'] == []

    def test_group_objects_from_the_api_are_sent_as_ids(self, monkeypatch):
        current = dict(NSGROUP, groups=[{'id': 'g-staff', 'name': 'staff'}])
        gets = {'/api/dns/nameservers': [current]}
        module, writes = run_module(
            monkeypatch, 'netbird_dns', {'name': 'corp', 'enabled': True}, gets)
        assert only_write(writes)[2]['groups'] == ['g-staff']

    def test_null_lists_are_still_healed_to_empty(self, monkeypatch):
        current = dict(NSGROUP, groups=None, domains=None)
        gets = {'/api/dns/nameservers': [current]}
        module, writes = run_module(monkeypatch, 'netbird_dns', NS_TASK, gets)
        body = only_write(writes)[2]
        assert body['groups'] == []
        assert body['domains'] == []
        assert body['enabled'] is False

    def test_create_applies_the_documented_defaults(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, 'netbird_dns', {'name': 'new', 'nameservers': [{'ip': '10.0.0.53'}]},
            {'/api/dns/nameservers': []})
        assert only_write(writes) == ('POST', '/api/dns/nameservers', {
            'name': 'new',
            'description': '',
            'nameservers': NAMESERVERS,
            'groups': [],
            'domains': [],
            'enabled': True,
            'primary': False,
            'search_domains_enabled': True,
        })


# --- netbird_dns_zone ------------------------------------------------------

ZONE = {
    'id': 'zone-1',
    'name': 'corp.example',
    'domain': 'corp.example',
    'enabled': False,
    'enable_search_domain': True,
    'distribution_groups': ['g-staff'],
}
ZONE_GETS = {
    '/api/dns/zones': [ZONE],
    '/api/dns/zones/zone-1': ZONE,
    '/api/dns/zones/zone-1/records': [],
}


class TestDnsZone:

    def test_a_task_stating_only_the_name_changes_nothing(self, monkeypatch):
        module, writes = run_module(monkeypatch, 'netbird_dns_zone', {'name': 'corp.example'}, ZONE_GETS)
        assert writes == []
        assert module.exit_kwargs['changed'] is False

    def test_enabling_carries_the_other_current_values(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, 'netbird_dns_zone', {'name': 'corp.example', 'enabled': True}, ZONE_GETS)
        method, endpoint, body = only_write(writes)
        assert (method, endpoint) == ('PUT', '/api/dns/zones/zone-1')
        assert body == {
            'name': 'corp.example',
            'domain': 'corp.example',
            'enabled': True,
            'enable_search_domain': True,
            'distribution_groups': ['g-staff'],
        }

    def test_a_stated_empty_group_list_clears_it(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, 'netbird_dns_zone',
            {'name': 'corp.example', 'distribution_groups': []}, ZONE_GETS)
        body = only_write(writes)[2]
        assert body['distribution_groups'] == []
        assert body['enabled'] is False
        assert body['enable_search_domain'] is True

    def test_create_applies_the_documented_defaults(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, 'netbird_dns_zone', {'domain': 'new.example'}, {'/api/dns/zones': []})
        assert only_write(writes) == ('POST', '/api/dns/zones', {
            'name': 'new.example',
            'domain': 'new.example',
            'enabled': True,
            'enable_search_domain': False,
            'distribution_groups': [],
        })


# --- netbird_policy --------------------------------------------------------

POLICY = {
    'id': 'pol-1',
    'name': 'staff-to-db',
    'description': 'database access',
    'enabled': False,
    'source_posture_checks': [],
    'rules': [{
        'id': 'rule-1',
        'name': 'db',
        'description': '',
        'enabled': True,
        'action': 'accept',
        'bidirectional': True,
        'protocol': 'all',
        'sources': [{'id': 'g-staff', 'name': 'staff'}],
        'destinations': [{'id': 'g-db', 'name': 'db'}],
    }],
}
POLICY_GETS = {'/api/policies': [POLICY], '/api/policies/pol-1': POLICY}
RULE_TASK = [{'name': 'db', 'sources': ['g-staff'], 'destinations': ['g-db']}]


class TestPolicy:

    def test_a_task_stating_only_the_name_changes_nothing(self, monkeypatch):
        module, writes = run_module(monkeypatch, 'netbird_policy', {'name': 'staff-to-db'}, POLICY_GETS)
        assert writes == []
        assert module.exit_kwargs['changed'] is False

    def test_a_task_restating_the_rules_does_not_enable_a_disabled_policy(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, 'netbird_policy', {'name': 'staff-to-db', 'rules': RULE_TASK}, POLICY_GETS)
        assert writes == []

    def test_a_rule_change_carries_the_current_description_and_enabled(self, monkeypatch):
        rules = [dict(RULE_TASK[0], protocol='tcp', ports=['5432'])]
        module, writes = run_module(
            monkeypatch, 'netbird_policy', {'name': 'staff-to-db', 'rules': rules}, POLICY_GETS)
        method, endpoint, body = only_write(writes)
        assert (method, endpoint) == ('PUT', '/api/policies/pol-1')
        assert body['description'] == 'database access'
        assert body['enabled'] is False
        assert body['rules'][0]['protocol'] == 'tcp'

    def test_a_stated_empty_description_clears_it(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, 'netbird_policy',
            {'name': 'staff-to-db', 'description': '', 'rules': RULE_TASK}, POLICY_GETS)
        body = only_write(writes)[2]
        assert body['description'] == ''
        assert body['enabled'] is False

    def test_stating_enabled_is_a_change(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, 'netbird_policy',
            {'name': 'staff-to-db', 'enabled': True, 'rules': RULE_TASK}, POLICY_GETS)
        body = only_write(writes)[2]
        assert body['enabled'] is True
        assert body['description'] == 'database access'

    def test_an_update_without_rules_sends_the_current_rules(self, monkeypatch):
        # The API rejects a policy update that has no rules.
        current = copy.deepcopy(POLICY)
        current['source_posture_checks'] = [{'id': 'pc-1', 'name': 'version'}]
        current['rules'][0].update(
            protocol='netbird-ssh', authorized_groups={'g-staff': ['root']},
            port_ranges=[{'start': 8000, 'end': 8100}])
        module, writes = run_module(
            monkeypatch, 'netbird_policy', {'name': 'staff-to-db', 'description': 'new'},
            {'/api/policies': [current]})
        body = only_write(writes)[2]
        assert body == {
            'name': 'staff-to-db',
            'description': 'new',
            'enabled': False,
            'source_posture_checks': ['pc-1'],
            'rules': [{
                'id': 'rule-1',
                'name': 'db',
                'description': '',
                'enabled': True,
                'action': 'accept',
                'bidirectional': True,
                'protocol': 'netbird-ssh',
                'port_ranges': [{'start': 8000, 'end': 8100}],
                'authorized_groups': {'g-staff': ['root']},
                'sources': ['g-staff'],
                'destinations': ['g-db'],
            }],
        }

    def test_create_applies_the_documented_defaults(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, 'netbird_policy', {'name': 'new', 'rules': RULE_TASK}, {'/api/policies': []})
        method, endpoint, body = only_write(writes)
        assert (method, endpoint) == ('POST', '/api/policies')
        assert body['description'] == ''
        assert body['enabled'] is True
