# -*- coding: utf-8 -*-
# Copyright: (c) 2024-2026, NetBird and contributors
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Unit tests for netbird_route's change detection and update requests.

Run via:
    ansible-test units --docker default

Focus is ``access_control_groups``, newly exposed by the module. It gates
which peers may reach the routed CIDR, so a change that is silently dropped
is an access-control change that did not happen.

``route_needs_update`` is pure.

``skip_auto_apply`` is tested through ``main()``. The route PUT replaces the
whole route and the API stores ``false`` when the field is left out, so an
update that does not state it must carry the route's current value. These
tests run the module's real argument spec and the real ``NetBirdAPI`` client;
only the HTTP layer is faked, so they see the request bodies as sent.
"""

from __future__ import absolute_import, division, print_function
__metaclass__ = type

import copy

import pytest

from ansible.module_utils.common.arg_spec import ArgumentSpecValidator

from ansible_collections.community.ansible_netbird.plugins.module_utils import netbird_api
from ansible_collections.community.ansible_netbird.plugins.modules import netbird_route
from ansible_collections.community.ansible_netbird.plugins.modules.netbird_route import (
    route_needs_update,
)


CURRENT = {
    'id': 'route-1',
    'network_id': 'internal',
    'network': '10.0.0.0/24',
    'description': '',
    'peer': 'peer-1',
    'metric': 9999,
    'masquerade': True,
    'enabled': True,
    'groups': ['g-dist'],
    'keep_route': False,
    'domains': [],
    'access_control_groups': ['g-acl'],
}


def params(**overrides):
    """Only the keys the module actually passes to the comparator."""
    base = {
        'network': CURRENT['network'],
        'description': CURRENT['description'],
        'peer_id': CURRENT['peer'],
        'peer_groups': None,
        'metric': CURRENT['metric'],
        'masquerade': CURRENT['masquerade'],
        'enabled': CURRENT['enabled'],
        'groups': list(CURRENT['groups']),
        'keep_route': CURRENT['keep_route'],
        'domains': None,
        'access_control_groups': list(CURRENT['access_control_groups']),
    }
    base.update(overrides)
    return base


class TestAccessControlGroups:

    def test_no_change_when_identical(self):
        assert route_needs_update(CURRENT, params()) is False

    def test_adding_an_acl_group_is_a_change(self):
        assert route_needs_update(
            CURRENT, params(access_control_groups=['g-acl', 'g-extra'])) is True

    def test_removing_all_acl_groups_is_a_change(self):
        """Clearing the ACL opens the routed CIDR to every peer the route
        reaches, so it must never be mistaken for a no-op."""
        assert route_needs_update(CURRENT, params(access_control_groups=[])) is True

    def test_replacing_the_acl_group_is_a_change(self):
        assert route_needs_update(
            CURRENT, params(access_control_groups=['g-other'])) is True

    def test_order_is_not_a_change(self):
        current = dict(CURRENT, access_control_groups=['a', 'b'])
        assert route_needs_update(
            current, params(access_control_groups=['b', 'a'])) is False

    def test_dict_shaped_groups_compare_against_plain_ids(self):
        """The API returns related objects as dicts; params are id strings."""
        current = dict(CURRENT,
                       access_control_groups=[{'id': 'g-acl', 'name': 'acl'}])
        assert route_needs_update(
            current, params(access_control_groups=['g-acl'])) is False

    def test_none_means_unspecified_not_empty(self):
        """None is 'leave alone'. The module substitutes the route's existing
        value before calling the comparator, so None must never read as a
        request to clear."""
        assert route_needs_update(
            CURRENT, params(access_control_groups=None)) is False

    def test_absent_on_the_route_and_requested_is_a_change(self):
        current = dict(CURRENT)
        del current['access_control_groups']
        assert route_needs_update(
            current, params(access_control_groups=['g-acl'])) is True


class TestOtherFieldsStillCompared:
    """Guard against the new branch shadowing the existing ones."""

    def test_network_change(self):
        assert route_needs_update(CURRENT, params(network='10.9.0.0/24')) is True

    def test_masquerade_change(self):
        assert route_needs_update(CURRENT, params(masquerade=False)) is True

    def test_distribution_group_change(self):
        assert route_needs_update(CURRENT, params(groups=['g-other'])) is True


class _Exit(Exception):
    pass


class ValidatedModule:
    """Stands in for AnsibleModule, validating params against the real spec."""

    def __init__(self, params, argument_spec, check_mode=False, **kwargs):
        self.check_mode = check_mode
        self.exit_kwargs = None
        self.fail_kwargs = None
        self._result = ArgumentSpecValidator(
            argument_spec,
            mutually_exclusive=kwargs.get('mutually_exclusive'),
            required_one_of=kwargs.get('required_one_of'),
        ).validate(params)
        self.params = self._result.validated_parameters

    def fail_on_invalid_params(self):
        if self._result.error_messages:
            self.fail_json(msg=' '.join(self._result.error_messages))

    def exit_json(self, **kwargs):
        self.exit_kwargs = kwargs
        raise _Exit()

    def fail_json(self, **kwargs):
        self.fail_kwargs = kwargs
        raise _Exit()

    def warn(self, msg):
        pass


EXIT_ROUTE = {
    'id': 'route-1',
    'network_id': 'office',
    'network': '0.0.0.0/0',
    'network_type': 'IPv4',
    'description': 'exit node',
    'peer_groups': ['g-exit'],
    'metric': 9999,
    'masquerade': True,
    'enabled': True,
    'groups': ['g-dist'],
    'keep_route': False,
    'domains': [],
    'access_control_groups': [],
    'skip_auto_apply': True,
}

# A task that restates EXIT_ROUTE exactly.
EXIT_TASK = {
    'api_url': 'https://api.example.test',
    'api_token': 'token',
    'network_id': 'office',
    'network': '0.0.0.0/0',
    'description': 'exit node',
    'peer_groups': ['g-exit'],
    'groups': ['g-dist'],
}


def run_module(monkeypatch, params, routes=(), check_mode=False):
    """Drive netbird_route.main() and return ``(module, writes)``.

    ``routes`` are the routes the API already holds. ``writes`` lists each
    ``(method, endpoint, body)`` the module sent.
    """
    routes = copy.deepcopy(list(routes))
    writes = []
    holder = {}

    def module_factory(**kwargs):
        holder['module'] = ValidatedModule(dict(params), check_mode=check_mode, **kwargs)
        holder['module'].fail_on_invalid_params()
        return holder['module']

    def fake_request(self, method, endpoint, data=None, params=None):
        if method == 'GET' and endpoint == '/api/routes':
            return copy.deepcopy(routes), {}
        if method == 'GET':
            for route in routes:
                if endpoint == '/api/routes/' + route['id']:
                    return copy.deepcopy(route), {}
            raise netbird_api.NetBirdAPIError('not found', status_code=404)
        writes.append((method, endpoint, copy.deepcopy(data)))
        return dict(data or {}, id='route-new'), {}

    monkeypatch.setattr(netbird_route, 'AnsibleModule', module_factory)
    monkeypatch.setattr(netbird_api.NetBirdAPI, '_request', fake_request)

    with pytest.raises(_Exit):
        netbird_route.main()

    return holder['module'], writes


class TestSkipAutoApply:

    def test_an_update_that_does_not_state_it_keeps_the_routes_value(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, dict(EXIT_TASK, description='new description'), routes=[EXIT_ROUTE])
        assert module.fail_kwargs is None, module.fail_kwargs
        assert module.exit_kwargs['changed'] is True
        assert [(w[0], w[1]) for w in writes] == [('PUT', '/api/routes/route-1')]
        assert writes[0][2]['description'] == 'new description'
        assert writes[0][2]['skip_auto_apply'] is True

    def test_an_update_keeps_false_too(self, monkeypatch):
        route = dict(EXIT_ROUTE, skip_auto_apply=False)
        module, writes = run_module(
            monkeypatch, dict(EXIT_TASK, metric=10), routes=[route])
        assert module.fail_kwargs is None, module.fail_kwargs
        assert writes[0][2]['skip_auto_apply'] is False

    def test_an_update_by_route_id_keeps_the_routes_value(self, monkeypatch):
        task = dict(EXIT_TASK, route_id='route-1', enabled=False)
        module, writes = run_module(monkeypatch, task, routes=[EXIT_ROUTE])
        assert module.fail_kwargs is None, module.fail_kwargs
        assert writes[0][2]['skip_auto_apply'] is True

    def test_stating_a_different_value_is_a_change_and_is_sent(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, dict(EXIT_TASK, skip_auto_apply=False), routes=[EXIT_ROUTE])
        assert module.fail_kwargs is None, module.fail_kwargs
        assert module.exit_kwargs['changed'] is True
        assert [(w[0], w[1]) for w in writes] == [('PUT', '/api/routes/route-1')]
        assert writes[0][2]['skip_auto_apply'] is False

    def test_turning_it_on_is_a_change(self, monkeypatch):
        route = dict(EXIT_ROUTE, skip_auto_apply=False)
        module, writes = run_module(
            monkeypatch, dict(EXIT_TASK, skip_auto_apply=True), routes=[route])
        assert module.exit_kwargs['changed'] is True
        assert writes[0][2]['skip_auto_apply'] is True

    def test_stating_the_current_value_is_not_a_change(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, dict(EXIT_TASK, skip_auto_apply=True), routes=[EXIT_ROUTE])
        assert module.fail_kwargs is None, module.fail_kwargs
        assert module.exit_kwargs['changed'] is False
        assert writes == []

    def test_leaving_it_unstated_is_not_a_change(self, monkeypatch):
        module, writes = run_module(monkeypatch, dict(EXIT_TASK), routes=[EXIT_ROUTE])
        assert module.fail_kwargs is None, module.fail_kwargs
        assert module.exit_kwargs['changed'] is False
        assert writes == []

    def test_a_change_in_check_mode_sends_nothing(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, dict(EXIT_TASK, skip_auto_apply=False), routes=[EXIT_ROUTE],
            check_mode=True)
        assert module.exit_kwargs['changed'] is True
        assert writes == []

    def test_create_sends_a_stated_value(self, monkeypatch):
        module, writes = run_module(monkeypatch, dict(EXIT_TASK, skip_auto_apply=True))
        assert module.fail_kwargs is None, module.fail_kwargs
        assert [(w[0], w[1]) for w in writes] == [('POST', '/api/routes')]
        assert writes[0][2]['skip_auto_apply'] is True

    def test_create_leaves_it_out_when_unstated(self, monkeypatch):
        module, writes = run_module(monkeypatch, dict(EXIT_TASK))
        assert module.fail_kwargs is None, module.fail_kwargs
        assert 'skip_auto_apply' not in writes[0][2]

    def test_a_route_without_the_field_does_not_get_one_invented(self, monkeypatch):
        """An older server that does not return the field must not be sent one."""
        route = dict(EXIT_ROUTE)
        del route['skip_auto_apply']
        module, writes = run_module(
            monkeypatch, dict(EXIT_TASK, description='new description'), routes=[route])
        assert module.fail_kwargs is None, module.fail_kwargs
        assert 'skip_auto_apply' not in writes[0][2]


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
