# -*- coding: utf-8 -*-
# Copyright: (c) 2024-2026, NetBird and contributors
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Unit tests for the router masquerade default.

Run via:
    ansible-test units --docker default

``masquerade`` defaulted to ``false`` on ``netbird_network``'s routers while
``netbird_route`` defaulted it to ``true``, and the dashboard enables it on
every routing peer it creates. Networks are the successor to legacy routes, so
the natural migration silently dropped NAT.

These pin the consequence that makes the change breaking rather than merely
new: because the default is applied by the argspec before the comparison, a
router declared without an explicit ``masquerade`` no longer matches one the
old default created, so the next run updates it.

``router_needs_update`` is pure.

The API creates every router enabled, whatever the request says, and only an
update honours ``enabled``. ``TestCreateDisabled`` runs ``main()`` with the
real argument spec and the real ``NetBirdAPI`` client against a fake HTTP
layer that behaves that way.
"""

from __future__ import absolute_import, division, print_function
__metaclass__ = type

import copy

import pytest

from ansible.module_utils.common.arg_spec import ArgumentSpecValidator

from ansible_collections.community.ansible_netbird.plugins.module_utils import netbird_api
from ansible_collections.community.ansible_netbird.plugins.modules import netbird_network
from ansible_collections.community.ansible_netbird.plugins.modules.netbird_network import (
    router_needs_update,
)


def current(**overrides):
    """A router as the API returns it."""
    base = {'id': 'rt-1', 'peer': 'peer-1', 'metric': 9999,
            'masquerade': True, 'enabled': True}
    base.update(overrides)
    return base


def desired(**overrides):
    """A router as the argspec hands it over, defaults already filled in."""
    base = {'peer': 'peer-1', 'metric': 9999, 'masquerade': True,
            'enabled': True}
    base.update(overrides)
    return base


class TestMasqueradeDefault:

    def test_omitted_masquerade_means_true(self):
        """The default the comparator falls back to when the key is absent
        altogether, which is what a non-argspec caller passes."""
        assert router_needs_update(current(masquerade=True), {'metric': 9999}) is False
        assert router_needs_update(current(masquerade=False), {'metric': 9999}) is True

    def test_a_router_created_under_the_old_default_is_flagged_for_update(self):
        """The breaking consequence. Nothing else about the router changed."""
        assert router_needs_update(current(masquerade=False), desired()) is True

    def test_an_explicit_false_is_honoured_and_idempotent(self):
        """The migration path for playbooks that wanted the old behaviour."""
        assert router_needs_update(current(masquerade=False),
                                   desired(masquerade=False)) is False

    def test_enabling_masquerade_on_an_unmasqueraded_router_is_a_change(self):
        assert router_needs_update(current(masquerade=False),
                                   desired(masquerade=True)) is True

    def test_matching_routers_need_no_update(self):
        assert router_needs_update(current(), desired()) is False


class TestOtherFieldsAreUnaffected:

    def test_metric_change_is_detected(self):
        assert router_needs_update(current(), desired(metric=100)) is True

    def test_enabled_change_is_detected(self):
        assert router_needs_update(current(), desired(enabled=False)) is True

    def test_metric_default_is_unchanged(self):
        assert router_needs_update(current(metric=9999), {'masquerade': True}) is False


class _Exit(Exception):
    pass


class ValidatedModule:
    """Stands in for AnsibleModule, validating params against the real spec."""

    def __init__(self, params, argument_spec, check_mode=False, **kwargs):
        self.check_mode = check_mode
        self.exit_kwargs = None
        self.fail_kwargs = None
        self.params = ArgumentSpecValidator(
            argument_spec,
            required_one_of=kwargs.get('required_one_of'),
        ).validate(params).validated_parameters

    def exit_json(self, **kwargs):
        self.exit_kwargs = kwargs
        raise _Exit()

    def fail_json(self, **kwargs):
        self.fail_kwargs = kwargs
        raise _Exit()

    def warn(self, msg):
        pass


ROUTERS = '/api/networks/net-1/routers'


def run_module(monkeypatch, routers, existing=(), check_mode=False):
    """Drive netbird_network.main() for network ``office`` and return
    ``(module, writes, stored)``.

    ``existing`` are the routers the API already holds and ``stored`` the ones
    it holds afterwards. The fake API creates every router enabled and honours
    ``enabled`` on an update, as the server does.
    """
    network = {'id': 'net-1', 'name': 'office', 'description': ''}
    stored = {r['id']: copy.deepcopy(r) for r in existing}
    writes = []
    holder = {}

    def module_factory(**kwargs):
        params = {'api_url': 'https://api.example.test', 'api_token': 'token',
                  'name': 'office', 'routers': routers}
        holder['module'] = ValidatedModule(params, check_mode=check_mode, **kwargs)
        return holder['module']

    def fake_request(self, method, endpoint, data=None, params=None):
        if method == 'GET':
            if endpoint == '/api/networks':
                return [copy.deepcopy(network)], {}
            if endpoint == '/api/networks/net-1':
                return copy.deepcopy(network), {}
            if endpoint == ROUTERS:
                return copy.deepcopy(list(stored.values())), {}
            return [], {}
        writes.append((method, endpoint, copy.deepcopy(data)))
        if method == 'POST' and endpoint == ROUTERS:
            router = dict(data, id='rt-%d' % (len(stored) + 1), enabled=True)
            stored[router['id']] = router
            return copy.deepcopy(router), {}
        if method == 'PUT' and endpoint.startswith(ROUTERS + '/'):
            router_id = endpoint.rsplit('/', 1)[1]
            stored[router_id] = dict(data, id=router_id)
            return copy.deepcopy(stored[router_id]), {}
        return {}, {}

    monkeypatch.setattr(netbird_network, 'AnsibleModule', module_factory)
    monkeypatch.setattr(netbird_api.NetBirdAPI, '_request', fake_request)

    with pytest.raises(_Exit):
        netbird_network.main()

    module = holder['module']
    assert module.fail_kwargs is None, module.fail_kwargs
    return module, writes, list(stored.values())


DISABLED = {'peer_groups': ['g-routers'], 'metric': 120, 'masquerade': False,
            'enabled': False}


class TestCreateDisabled:

    def test_a_router_declared_disabled_is_disabled_after_one_run(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, [DISABLED])
        assert [r['enabled'] for r in stored] == [False]
        assert module.exit_kwargs['routers_changed'] is True
        assert module.exit_kwargs['network']['routers'][0]['enabled'] is False

    def test_the_follow_up_update_carries_the_whole_router(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, [DISABLED])
        assert [(method, endpoint) for method, endpoint, body in writes] == [
            ('POST', ROUTERS), ('PUT', ROUTERS + '/rt-1')]
        assert writes[1][2] == {'peer_groups': ['g-routers'], 'metric': 120,
                                'masquerade': False, 'enabled': False}

    def test_the_same_task_again_changes_nothing(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, [DISABLED])
        module, writes, stored = run_module(monkeypatch, [DISABLED], existing=stored)
        assert writes == []
        assert module.exit_kwargs['routers_changed'] is False

    def test_a_router_declared_enabled_is_created_with_one_request(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, [dict(DISABLED, enabled=True)])
        assert [(method, endpoint) for method, endpoint, body in writes] == [('POST', ROUTERS)]

    def test_a_peer_router_declared_disabled_keeps_its_peer(self, monkeypatch):
        module, writes, stored = run_module(
            monkeypatch, [{'peer': 'peer-1', 'enabled': False}])
        assert writes[1][2] == {'peer': 'peer-1', 'metric': 9999,
                                'masquerade': True, 'enabled': False}

    def test_check_mode_sends_nothing(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, [DISABLED], check_mode=True)
        assert writes == []
        assert module.exit_kwargs['routers_changed'] is True


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
