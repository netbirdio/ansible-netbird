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

SERVICE_USER = {
    'id': 'user-3',
    'name': 'ci',
    'role': 'user',
    'auto_groups': [],
    'is_service_user': True,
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
        rules = dict((k, kwargs[k]) for k in (
            'mutually_exclusive', 'required_together', 'required_one_of', 'required_if', 'required_by')
            if k in kwargs)
        self._result = ArgumentSpecValidator(argument_spec, **rules).validate(params)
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


def run_module(monkeypatch, params, users=None, check_mode=False, stores_blocked=True):
    """Drive netbird_user.main(), returning ``(module, writes)``.

    ``users`` is what ``GET /api/users`` returns. ``writes`` lists every
    non-GET request as ``(method, endpoint, body)``. With ``stores_blocked``
    false the server answers every write with ``is_blocked: false``, as
    NetBird Cloud does for a service user; with ``None`` the answer carries
    no blocked state.
    """
    users = copy.deepcopy(users or [])
    writes = []
    holder = {}

    def module_factory(**kwargs):
        p = dict(BASE_PARAMS, **params)
        p = dict((k, v) for k, v in p.items() if v is not None)
        p['_check_mode'] = check_mode
        holder['module'] = ValidatedModule(p, **kwargs)
        holder['module'].fail_on_invalid_params()
        return holder['module']

    def fake_request(self, method, endpoint, data=None, params=None):
        if method == 'GET':
            assert endpoint == '/api/users', endpoint
            return copy.deepcopy(users), 200
        writes.append((method, endpoint, copy.deepcopy(data)))
        answer = dict(data or {}, id='user-new')
        if stores_blocked is None:
            answer['is_blocked'] = None
        elif not stores_blocked:
            answer['is_blocked'] = False
        return answer, 200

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

    def test_billing_admin_role_is_sent_on_update(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, {'user_id': 'user-1', 'role': 'billing_admin'}, users=[ADMIN])
        assert module.fail_kwargs is None, module.fail_kwargs
        assert writes == [
            ('PUT', '/api/users/user-1',
             {'role': 'billing_admin', 'auto_groups': ['g-1'], 'is_blocked': False}),
        ]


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


class TestBlockedThatTheServerDoesNotStore:
    """NetBird Cloud answers a request to block a service user with success
    and leaves the user active. The module reads the answer and fails rather
    than report a change on every run."""

    def test_blocking_fails_when_the_answer_is_not_blocked(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, {'user_id': 'user-3', 'is_blocked': True},
            users=[SERVICE_USER], stores_blocked=False)
        assert writes == [
            ('PUT', '/api/users/user-3',
             {'role': 'user', 'auto_groups': [], 'is_blocked': True}),
        ]
        assert module.exit_kwargs is None
        assert 'is_blocked' in module.fail_kwargs['msg']
        assert module.fail_kwargs['changed'] is False

    def test_a_role_applied_with_the_refused_block_is_reported_as_a_change(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, {'user_id': 'user-3', 'role': 'admin', 'is_blocked': True},
            users=[SERVICE_USER], stores_blocked=False)
        assert 'is_blocked' in module.fail_kwargs['msg']
        assert module.fail_kwargs['changed'] is True
        assert module.fail_kwargs['user']['role'] == 'admin'

    def test_blocking_succeeds_when_the_answer_is_blocked(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, {'user_id': 'user-3', 'is_blocked': True}, users=[SERVICE_USER])
        assert module.fail_kwargs is None, module.fail_kwargs
        assert module.exit_kwargs['changed'] is True
        assert module.exit_kwargs['user']['is_blocked'] is True

    def test_an_unstated_is_blocked_is_not_checked(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, {'user_id': 'user-2', 'role': 'admin'},
            users=[BLOCKED], stores_blocked=False)
        assert module.fail_kwargs is None, module.fail_kwargs
        assert module.exit_kwargs['changed'] is True

    def test_an_answer_without_a_blocked_state_is_not_a_failure(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, {'user_id': 'user-3', 'is_blocked': True},
            users=[SERVICE_USER], stores_blocked=None)
        assert module.fail_kwargs is None, module.fail_kwargs
        assert module.exit_kwargs['changed'] is True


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

    @pytest.mark.parametrize('role', ['billing_admin', 'network_admin', 'auditor'])
    def test_supported_roles_are_created(self, monkeypatch, role):
        module, writes = run_module(
            monkeypatch, {'email': 'new@example.test', 'role': role})
        assert module.fail_kwargs is None, module.fail_kwargs
        assert writes == [
            ('POST', '/api/users',
             {'role': role, 'auto_groups': [], 'is_service_user': False,
              'email': 'new@example.test'}),
        ]


BOT = {
    'id': 'svc-1',
    'name': 'ci-bot',
    'role': 'user',
    'auto_groups': [],
    'is_service_user': True,
    'is_blocked': False,
}


class TestStateDefaultsToPresent:

    def test_a_task_with_neither_state_nor_action_creates_the_user(self, monkeypatch):
        module, writes = run_module(
            monkeypatch,
            {'state': None, 'name': 'ci-bot', 'is_service_user': True, 'role': 'user'})
        assert module.fail_kwargs is None, module.fail_kwargs
        assert writes == [
            ('POST', '/api/users',
             {'role': 'user', 'auto_groups': [], 'is_service_user': True,
              'name': 'ci-bot'}),
        ]
        assert module.exit_kwargs['changed'] is True

    def test_a_task_with_neither_is_idempotent_for_an_existing_user(self, monkeypatch):
        module, writes = run_module(
            monkeypatch,
            {'state': None, 'name': 'ci-bot', 'is_service_user': True, 'role': 'user'},
            users=[BOT])
        assert module.fail_kwargs is None, module.fail_kwargs
        assert writes == []
        assert module.exit_kwargs['changed'] is False

    def test_an_action_alone_only_approves(self, monkeypatch):
        module, writes = run_module(
            monkeypatch,
            {'state': None, 'action': 'approve', 'user_id': 'user-1', 'role': 'user'},
            users=[ADMIN])
        assert module.fail_kwargs is None, module.fail_kwargs
        assert [w[:2] for w in writes] == [('POST', '/api/users/user-1/approve')]
        assert module.exit_kwargs['changed'] is True

    def test_state_and_action_together_are_still_rejected(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, {'state': 'present', 'action': 'approve', 'user_id': 'user-1'})
        assert 'mutually exclusive' in module.fail_kwargs['msg']
        assert writes == []


class TestAbsentServiceUserByName:

    def test_it_is_deleted_by_name(self, monkeypatch):
        module, writes = run_module(
            monkeypatch,
            {'state': 'absent', 'name': 'ci-bot', 'is_service_user': True},
            users=[ADMIN, BOT])
        assert module.fail_kwargs is None, module.fail_kwargs
        assert [w[:2] for w in writes] == [('DELETE', '/api/users/svc-1')]
        assert module.exit_kwargs['changed'] is True

    def test_an_email_in_the_task_does_not_redirect_the_delete(self, monkeypatch):
        module, writes = run_module(
            monkeypatch,
            {'state': 'absent', 'name': 'ci-bot', 'is_service_user': True,
             'email': ADMIN['email']},
            users=[ADMIN, BOT])
        assert module.fail_kwargs is None, module.fail_kwargs
        assert [w[:2] for w in writes] == [('DELETE', '/api/users/svc-1')]

    def test_no_user_by_that_name_is_already_absent(self, monkeypatch):
        module, writes = run_module(
            monkeypatch,
            {'state': 'absent', 'name': 'ghost', 'is_service_user': True},
            users=[BOT])
        assert module.fail_kwargs is None, module.fail_kwargs
        assert writes == []
        assert module.exit_kwargs['changed'] is False

    def test_an_ambiguous_name_fails_and_deletes_nothing(self, monkeypatch):
        twin = dict(BOT, id='svc-2')
        module, writes = run_module(
            monkeypatch,
            {'state': 'absent', 'name': 'ci-bot', 'is_service_user': True},
            users=[BOT, twin])
        assert 'found 2 users named' in module.fail_kwargs['msg']
        assert writes == []

    def test_check_mode_sends_no_delete(self, monkeypatch):
        module, writes = run_module(
            monkeypatch,
            {'state': 'absent', 'name': 'ci-bot', 'is_service_user': True},
            users=[BOT], check_mode=True)
        assert module.fail_kwargs is None, module.fail_kwargs
        assert writes == []
        assert module.exit_kwargs['changed'] is True

    def test_a_regular_user_without_user_id_still_fails(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, {'state': 'absent', 'email': 'admin@example.test'}, users=[ADMIN])
        assert 'user_id' in module.fail_kwargs['msg']
        assert writes == []

    def test_a_service_user_without_name_or_user_id_fails(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, {'state': 'absent', 'is_service_user': True}, users=[BOT])
        assert 'user_id' in module.fail_kwargs['msg']
        assert writes == []

    def test_user_id_still_deletes_by_id(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, {'state': 'absent', 'user_id': 'user-1'}, users=[ADMIN])
        assert [w[:2] for w in writes] == [('DELETE', '/api/users/user-1')]


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
