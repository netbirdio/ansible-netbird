# -*- coding: utf-8 -*-
# Copyright: (c) 2024-2026, NetBird and contributors
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Unit tests for netbird_peer updates.

Run via:
    ansible-test units --docker default

The API replaces a peer's ``name``, ``ssh_enabled``,
``login_expiration_enabled`` and ``inactivity_expiration_enabled`` on every
update: any of them missing from the request is reset to an empty name or
``false``. A task that states only some of them must keep the others as they
are. ``approval_required`` and ``ip`` are optional in the request and are
left alone by the API when omitted, so they are sent only when stated.

The module's own argument spec is checked with ansible-core's
``ArgumentSpecValidator``, which is what ``AnsibleModule`` uses. Only the API
client's HTTP layer is replaced, so the request bodies asserted here are the
ones the module would send.
"""

from __future__ import absolute_import, division, print_function
__metaclass__ = type

import pytest

from ansible.module_utils.common.arg_spec import ArgumentSpecValidator

from ansible_collections.community.ansible_netbird.plugins.module_utils.netbird_api import NetBirdAPI
from ansible_collections.community.ansible_netbird.plugins.modules import netbird_peer


BASE_PARAMS = {
    'api_url': 'https://api.example.test',
    'api_token': 'token',
    'peer_id': 'peer-1',
}


def existing_peer():
    return {
        'id': 'peer-1',
        'name': 'web-01',
        'ip': '100.64.0.5',
        'ssh_enabled': True,
        'login_expiration_enabled': True,
        'inactivity_expiration_enabled': True,
        'approval_required': False,
        'connected': True,
        'hostname': 'web-01',
    }


class _Exit(Exception):
    pass


class ValidatedModule:
    """Stands in for AnsibleModule, validating params against the real spec."""

    def __init__(self, params, argument_spec, **kwargs):
        self.check_mode = False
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


def run_module(monkeypatch, params, check_mode=False, peer=None, expect_failure=False):
    """Drive netbird_peer.main(), returning ``(module, writes)``.

    ``peer`` overrides fields of the existing peer. ``writes`` lists every
    non-GET request as ``(method, endpoint, body)``.
    """
    current = dict(existing_peer(), **(peer or {}))
    writes = []
    holder = {}

    def module_factory(**kwargs):
        holder['module'] = ValidatedModule(dict(BASE_PARAMS, **params), **kwargs)
        holder['module'].check_mode = check_mode
        holder['module'].fail_on_invalid_params()
        return holder['module']

    class RecordingAPI(NetBirdAPI):
        def _request(self, method, endpoint, data=None, params=None):
            if method == 'GET':
                assert endpoint == '/api/peers/peer-1'
                return dict(current), 200
            writes.append((method, endpoint, data))
            return dict(current, **(data or {})), 200

    monkeypatch.setattr(netbird_peer, 'AnsibleModule', module_factory)
    monkeypatch.setattr(netbird_peer, 'NetBirdAPI', RecordingAPI)

    with pytest.raises(_Exit):
        netbird_peer.main()

    module = holder['module']
    if not expect_failure:
        assert module.fail_kwargs is None, module.fail_kwargs
    return module, writes


class TestUnstatedOptionsAreKept:

    def test_turning_ssh_off_keeps_the_name_and_expiration_settings(self, monkeypatch):
        module, writes = run_module(monkeypatch, {'ssh_enabled': False})
        assert writes == [('PUT', '/api/peers/peer-1', {
            'name': 'web-01',
            'ssh_enabled': False,
            'login_expiration_enabled': True,
            'inactivity_expiration_enabled': True,
        })]
        assert module.exit_kwargs['changed'] is True

    def test_renaming_keeps_ssh_and_expiration_settings(self, monkeypatch):
        module, writes = run_module(monkeypatch, {'name': 'web-02'})
        assert writes == [('PUT', '/api/peers/peer-1', {
            'name': 'web-02',
            'ssh_enabled': True,
            'login_expiration_enabled': True,
            'inactivity_expiration_enabled': True,
        })]
        assert module.exit_kwargs['changed'] is True

    def test_changing_login_expiration_keeps_inactivity_expiration(self, monkeypatch):
        module, writes = run_module(monkeypatch, {'login_expiration_enabled': False})
        assert writes == [('PUT', '/api/peers/peer-1', {
            'name': 'web-01',
            'ssh_enabled': True,
            'login_expiration_enabled': False,
            'inactivity_expiration_enabled': True,
        })]

    def test_changing_only_the_ip_keeps_every_other_option(self, monkeypatch):
        module, writes = run_module(monkeypatch, {'ip': '100.64.0.9'})
        assert writes == [('PUT', '/api/peers/peer-1', {
            'name': 'web-01',
            'ssh_enabled': True,
            'login_expiration_enabled': True,
            'inactivity_expiration_enabled': True,
            'ip': '100.64.0.9',
        })]


class TestNoChange:

    def test_a_task_matching_the_peer_sends_no_update(self, monkeypatch):
        module, writes = run_module(monkeypatch, {
            'name': 'web-01',
            'ssh_enabled': True,
            'login_expiration_enabled': True,
        })
        assert writes == []
        assert module.exit_kwargs['changed'] is False

    def test_a_task_stating_no_options_sends_no_update(self, monkeypatch):
        module, writes = run_module(monkeypatch, {})
        assert writes == []
        assert module.exit_kwargs['changed'] is False

    def test_check_mode_reports_a_change_without_sending_it(self, monkeypatch):
        module, writes = run_module(monkeypatch, {'ssh_enabled': False}, check_mode=True)
        assert writes == []
        assert module.exit_kwargs['changed'] is True


class TestApprovalRequired:
    """The API only lets a pending peer be approved. It answers a request to
    put an approved peer back to pending with success and leaves the peer
    approved, so the module refuses that request itself."""

    def test_approving_a_pending_peer_keeps_every_other_option(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, {'approval_required': False}, peer={'approval_required': True})
        assert writes == [('PUT', '/api/peers/peer-1', {
            'name': 'web-01',
            'ssh_enabled': True,
            'login_expiration_enabled': True,
            'inactivity_expiration_enabled': True,
            'approval_required': False,
        })]
        assert module.exit_kwargs['changed'] is True

    def test_requiring_approval_for_an_approved_peer_fails_and_sends_nothing(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, {'approval_required': True}, expect_failure=True)
        assert writes == []
        assert 'approval_required' in module.fail_kwargs['msg']
        assert 'pending' in module.fail_kwargs['msg']

    def test_it_fails_in_check_mode_too(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, {'approval_required': True}, check_mode=True, expect_failure=True)
        assert writes == []
        assert 'approval_required' in module.fail_kwargs['msg']

    def test_other_options_in_the_same_task_are_not_applied(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, {'name': 'web-02', 'approval_required': True}, expect_failure=True)
        assert writes == []
        assert module.fail_kwargs is not None

    def test_a_pending_peer_declared_pending_is_no_change(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, {'approval_required': True}, peer={'approval_required': True})
        assert writes == []
        assert module.exit_kwargs['changed'] is False

    def test_a_peer_whose_approval_state_is_unknown_is_not_refused(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, {'approval_required': True}, peer={'approval_required': None})
        assert [w[2]['approval_required'] for w in writes] == [True]
        assert module.exit_kwargs['changed'] is True
