# -*- coding: utf-8 -*-
# Copyright: (c) 2026, NetBird and contributors
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Unit tests for netbird_invite argument validation and request bodies.

Run via:
    ansible-test units --docker default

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
from ansible_collections.community.ansible_netbird.plugins.modules import netbird_invite


BASE_PARAMS = {
    'api_url': 'https://api.example.test',
    'api_token': 'token',
    'state': 'present',
}

INVITE = {
    'id': 'invite-1',
    'email': 'existing@example.test',
    'name': 'Existing User',
    'role': 'user',
    'auto_groups': [],
}


class _Exit(Exception):
    pass


class ValidatedModule:
    """Stands in for AnsibleModule, validating params against the real spec."""

    def __init__(self, params, argument_spec, **kwargs):
        self.check_mode = params.pop('_check_mode', False)
        self.exit_kwargs = None
        self.warnings = []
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
        self.warnings.append(msg)


def run_module(monkeypatch, params, invites=None, check_mode=False):
    """Drive netbird_invite.main(), returning ``(module, writes)``.

    ``invites`` is what ``GET /api/users/invites`` returns. ``writes`` lists
    every non-GET request as ``(method, endpoint, body)``.
    """
    invites = copy.deepcopy(invites or [])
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
            assert endpoint == '/api/users/invites', endpoint
            return copy.deepcopy(invites), 200
        writes.append((method, endpoint, copy.deepcopy(data)))
        return dict(data or {}, id='invite-new'), 200

    monkeypatch.setattr(netbird_invite, 'AnsibleModule', module_factory)
    monkeypatch.setattr(NetBirdAPI, '_request', fake_request)

    with pytest.raises(_Exit):
        netbird_invite.main()

    return holder['module'], writes


class TestCreateInvite:

    def test_name_is_required_to_create(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, {'email': 'new@example.test', 'role': 'network_admin'})
        assert module.fail_kwargs is not None
        assert 'name is required' in module.fail_kwargs['msg']
        assert writes == []

    def test_name_is_required_to_create_in_check_mode(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, {'email': 'new@example.test'}, check_mode=True)
        assert module.fail_kwargs is not None
        assert 'name is required' in module.fail_kwargs['msg']
        assert writes == []

    def test_existing_invite_without_name_is_returned_unchanged(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, {'email': INVITE['email']}, invites=[INVITE])
        assert module.fail_kwargs is None, module.fail_kwargs
        assert writes == []
        assert module.exit_kwargs['changed'] is False
        assert module.exit_kwargs['invite'] == INVITE

    @pytest.mark.parametrize('role', ['admin', 'user', 'network_admin', 'auditor', 'billing_admin'])
    def test_supported_roles_are_sent(self, monkeypatch, role):
        module, writes = run_module(
            monkeypatch,
            {'email': 'new@example.test', 'name': 'New User', 'role': role})
        assert module.fail_kwargs is None, module.fail_kwargs
        assert writes == [
            ('POST', '/api/users/invites',
             {'email': 'new@example.test', 'name': 'New User', 'role': role,
              'auto_groups': []}),
        ]
        assert module.exit_kwargs['changed'] is True

    def test_owner_is_not_an_invite_choice(self, monkeypatch):
        module, writes = run_module(
            monkeypatch,
            {'email': 'owner@example.test', 'name': 'Owner', 'role': 'owner'})
        assert module.fail_kwargs is not None
        assert 'role' in module.fail_kwargs['msg']
        assert writes == []

    def test_check_mode_sends_no_create_request(self, monkeypatch):
        module, writes = run_module(
            monkeypatch,
            {'email': 'new@example.test', 'name': 'New User', 'role': 'auditor'},
            check_mode=True)
        assert module.fail_kwargs is None, module.fail_kwargs
        assert writes == []
        assert module.exit_kwargs['changed'] is True

    def test_role_and_groups_default_when_unstated(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, {'email': 'new@example.test', 'name': 'New User'})
        assert module.fail_kwargs is None, module.fail_kwargs
        assert writes == [
            ('POST', '/api/users/invites',
             {'email': 'new@example.test', 'name': 'New User', 'role': 'user',
              'auto_groups': []}),
        ]


GROUPED_ADMIN = dict(INVITE, role='admin', auto_groups=['g-1', 'g-2'])


class TestExistingInviteThatDiffers:

    def test_warns_and_names_the_fields_that_differ(self, monkeypatch):
        module, writes = run_module(
            monkeypatch,
            {'email': INVITE['email'], 'name': 'Existing User', 'role': 'admin',
             'auto_groups': ['g-1']},
            invites=[INVITE])
        assert module.fail_kwargs is None, module.fail_kwargs
        assert writes == []
        assert module.exit_kwargs['changed'] is False
        assert len(module.warnings) == 1
        assert 'role, auto_groups' in module.warnings[0]
        assert 'name' not in module.warnings[0].split('differs')[1].split('.')[0]

    def test_warns_when_only_the_name_differs(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, {'email': INVITE['email'], 'name': 'Another Name'},
            invites=[INVITE])
        assert writes == []
        assert len(module.warnings) == 1
        assert 'name' in module.warnings[0]

    def test_unstated_options_are_not_compared(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, {'email': INVITE['email']}, invites=[GROUPED_ADMIN])
        assert module.fail_kwargs is None, module.fail_kwargs
        assert writes == []
        assert module.warnings == []

    def test_group_order_is_not_a_difference(self, monkeypatch):
        module, writes = run_module(
            monkeypatch,
            {'email': INVITE['email'], 'role': 'admin', 'auto_groups': ['g-2', 'g-1']},
            invites=[GROUPED_ADMIN])
        assert writes == []
        assert module.warnings == []

    def test_regeneration_also_warns(self, monkeypatch):
        module, writes = run_module(
            monkeypatch,
            {'email': INVITE['email'], 'role': 'auditor', 'regenerate': True},
            invites=[INVITE])
        assert writes == [('POST', '/api/users/invites/invite-1/regenerate', {})]
        assert len(module.warnings) == 1
        assert 'role' in module.warnings[0]


class TestRegenerateInvite:

    def test_regeneration_does_not_require_name(self, monkeypatch):
        module, writes = run_module(
            monkeypatch,
            {'email': INVITE['email'], 'regenerate': True, 'expires_in': 3600},
            invites=[INVITE])
        assert module.fail_kwargs is None, module.fail_kwargs
        assert writes == [
            ('POST', '/api/users/invites/invite-1/regenerate', {'expires_in': 3600}),
        ]
        assert module.exit_kwargs['changed'] is True

    def test_regeneration_without_an_existing_invite_requires_name(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, {'email': 'new@example.test', 'regenerate': True})
        assert module.fail_kwargs is not None
        assert 'name is required' in module.fail_kwargs['msg']
        assert writes == []


class TestDeleteInvite:

    def test_delete_by_id_does_not_require_name(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, {'state': 'absent', 'invite_id': 'invite-1'})
        assert module.fail_kwargs is None, module.fail_kwargs
        assert writes == [('DELETE', '/api/users/invites/invite-1', None)]
        assert module.exit_kwargs['changed'] is True


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
