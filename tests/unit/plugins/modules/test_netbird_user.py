# -*- coding: utf-8 -*-
# Copyright: (c) 2024-2026, NetBird and contributors
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Unit tests for netbird_user: an update keeps what the task does not state.

Run via:
    ansible-test units --docker default

The user PUT replaces ``role``, ``auto_groups`` and ``is_blocked``. A task that
leaves one of them out must not change it: an admin must stay an admin and a
blocked user must stay blocked. On create, an unstated role is still ``user``.

The module's own argument spec is checked with ansible-core's
``ArgumentSpecValidator``, which is what ``AnsibleModule`` uses. The real
``NetBirdAPI`` client is used with only its HTTP layer faked, so the tests see
the request bodies the module would send.
"""

from __future__ import absolute_import, division, print_function
__metaclass__ = type

import copy

import pytest

from ansible.module_utils.common.arg_spec import ArgumentSpecValidator

from ansible_collections.community.ansible_netbird.plugins.module_utils.netbird_api import NetBirdAPI
from ansible_collections.community.ansible_netbird.plugins.modules import netbird_user


BASE_PARAMS = {
    'api_url': 'https://api.example.test',
    'api_token': 'token',
    'state': 'present',
}

ADMIN = {
    'id': 'user-1',
    'email': 'admin@example.test',
    'name': 'Admin',
    'role': 'admin',
    'auto_groups': ['g-1'],
    'is_service_user': False,
    'is_blocked': False,
}

BLOCKED = {
    'id': 'user-2',
    'email': 'blocked@example.test',
    'name': 'Blocked',
    'role': 'user',
    'auto_groups': ['g-1'],
    'is_service_user': False,
    'is_blocked': True,
}


class _Exit(Exception):
    pass


class ValidatedModule:
    """Stands in for AnsibleModule, validating params against the real spec."""

    def __init__(self, params, argument_spec, **kwargs):
        self.check_mode = params.pop('_check_mode', False)
        self.exit_kwargs = None
        self.fail_kwargs = None
        self._result = ArgumentSpecValidator(argument_spec).validate(params)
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


def run_module(monkeypatch, params, users=None, check_mode=False):
    """Drive netbird_user.main(), returning ``(module, writes)``.

    ``users`` is what ``GET /api/users`` returns. ``writes`` lists every
    non-GET request as ``(method, endpoint, body)``.
    """
    users = copy.deepcopy(users or [])
    writes = []
    holder = {}

    def module_factory(**kwargs):
        p = dict(BASE_PARAMS, **params)
        p['_check_mode'] = check_mode
        holder['module'] = ValidatedModule(p, **kwargs)
        holder['module'].fail_on_invalid_params()
        return holder['module']

    def fake_request(self, method, endpoint, data=None, params=None):
        if method == 'GET':
            assert endpoint == '/api/users', endpoint
            return copy.deepcopy(users), 200
        writes.append((method, endpoint, copy.deepcopy(data)))
        return dict(data or {}, id='user-new'), 200

    monkeypatch.setattr(netbird_user, 'AnsibleModule', module_factory)
    monkeypatch.setattr(NetBirdAPI, '_request', fake_request)

    with pytest.raises(_Exit):
        netbird_user.main()

    return holder['module'], writes


class TestRoleIsKeptWhenUnstated:

    def test_changing_auto_groups_keeps_an_admin_an_admin(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, {'user_id': 'user-1', 'auto_groups': ['g-2']}, users=[ADMIN])
        assert module.fail_kwargs is None, module.fail_kwargs
        assert writes == [
            ('PUT', '/api/users/user-1',
             {'role': 'admin', 'auto_groups': ['g-2'], 'is_blocked': False}),
        ]
        assert module.exit_kwargs['changed'] is True

    def test_naming_an_admin_with_nothing_else_is_not_a_change(self, monkeypatch):
        module, writes = run_module(monkeypatch, {'user_id': 'user-1'}, users=[ADMIN])
        assert module.fail_kwargs is None, module.fail_kwargs
        assert writes == []
        assert module.exit_kwargs['changed'] is False

    def test_a_stated_role_is_sent(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, {'user_id': 'user-1', 'role': 'user'}, users=[ADMIN])
        assert module.fail_kwargs is None, module.fail_kwargs
        assert writes == [
            ('PUT', '/api/users/user-1',
             {'role': 'user', 'auto_groups': ['g-1'], 'is_blocked': False}),
        ]
        assert module.exit_kwargs['changed'] is True

    def test_a_stated_role_equal_to_the_current_one_is_not_a_change(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, {'user_id': 'user-1', 'role': 'admin'}, users=[ADMIN])
        assert module.fail_kwargs is None, module.fail_kwargs
        assert writes == []
        assert module.exit_kwargs['changed'] is False


class TestBlockedIsKeptWhenUnstated:

    def test_changing_role_keeps_a_blocked_user_blocked(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, {'user_id': 'user-2', 'role': 'auditor'}, users=[BLOCKED])
        assert module.fail_kwargs is None, module.fail_kwargs
        assert writes == [
            ('PUT', '/api/users/user-2',
             {'role': 'auditor', 'auto_groups': ['g-1'], 'is_blocked': True}),
        ]

    def test_naming_a_blocked_user_with_nothing_else_is_not_a_change(self, monkeypatch):
        module, writes = run_module(monkeypatch, {'user_id': 'user-2'}, users=[BLOCKED])
        assert module.fail_kwargs is None, module.fail_kwargs
        assert writes == []
        assert module.exit_kwargs['changed'] is False

    def test_unblocking_is_sent(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, {'user_id': 'user-2', 'is_blocked': False}, users=[BLOCKED])
        assert module.fail_kwargs is None, module.fail_kwargs
        assert writes == [
            ('PUT', '/api/users/user-2',
             {'role': 'user', 'auto_groups': ['g-1'], 'is_blocked': False}),
        ]


class TestCheckMode:

    def test_a_change_in_check_mode_sends_nothing(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, {'user_id': 'user-1', 'auto_groups': ['g-2']},
            users=[ADMIN], check_mode=True)
        assert module.fail_kwargs is None, module.fail_kwargs
        assert writes == []
        assert module.exit_kwargs['changed'] is True


class TestCreate:

    def test_an_unstated_role_creates_a_user(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, {'email': 'new@example.test'}, users=[ADMIN])
        assert module.fail_kwargs is None, module.fail_kwargs
        assert writes == [
            ('POST', '/api/users',
             {'role': 'user', 'auto_groups': [], 'is_service_user': False,
              'email': 'new@example.test'}),
        ]

    def test_a_stated_role_is_created(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, {'name': 'robot', 'is_service_user': True, 'role': 'admin'})
        assert module.fail_kwargs is None, module.fail_kwargs
        assert writes == [
            ('POST', '/api/users',
             {'role': 'admin', 'auto_groups': [], 'is_service_user': True,
              'name': 'robot'}),
        ]


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
