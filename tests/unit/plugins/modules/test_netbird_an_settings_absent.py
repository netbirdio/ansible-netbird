# -*- coding: utf-8 -*-
# Copyright: (c) 2024-2026, NetBird and contributors
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Unit tests for removing agent-network settings with netbird_an_settings.

Run via:
    ansible-test units --docker default

``state: absent`` deletes the account's settings row, which releases the
endpoint. An account that was never bootstrapped has no row: the API still
answers the read with default values, told apart by the missing
``created_at``. The server refuses the delete with 412 while a provider
exists or a proxy serves the endpoint.

The tests run the module's real argument spec and the real ``NetBirdAPI``
client; only the HTTP layer is faked.
"""

from __future__ import absolute_import, division, print_function
__metaclass__ = type

import pytest

from ansible.module_utils.common.arg_spec import ArgumentSpecValidator

from ansible_collections.community.ansible_netbird.plugins.module_utils.netbird_api import (
    NetBirdAPI,
    NetBirdAPIError,
)
from ansible_collections.community.ansible_netbird.plugins.modules import netbird_an_settings

SETTINGS = '/api/agent-network/settings'
BASE = {'api_url': 'https://api.example.test', 'api_token': 'token'}

DEFAULTS = {
    'endpoint': '',
    'proxy_address': '',
    'dedicated': False,
    'enable_log_collection': True,
    'enable_prompt_collection': False,
    'redact_pii': False,
    'access_log_retention_days': 30,
}

BOOTSTRAPPED = dict(
    DEFAULTS,
    endpoint='agents.example.test',
    proxy_address='agents.example.test',
    dedicated=True,
    created_at='2026-04-26T10:30:00Z',
    updated_at='2026-04-26T10:30:00Z',
)


NO_BODY = object()


class _Exit(Exception):
    pass


class ValidatedModule:
    """Stands in for AnsibleModule, validating with the real argument spec."""

    def __init__(self, params, check_mode, argument_spec, **kwargs):
        self._result = ArgumentSpecValidator(argument_spec).validate(params)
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


def run_module(monkeypatch, params, settings, check_mode=False, delete_error=None):
    """Drive netbird_an_settings.main() and return ``(module, requests)``.

    ``settings`` is what the read answers, ``None`` for a 404, or
    ``NO_BODY`` for a 200 with no body.
    ``delete_error`` is ``(status, message)`` for a refused delete.
    """
    requests = []
    holder = {}

    def module_factory(**kwargs):
        module = ValidatedModule(dict(BASE, **params), check_mode, **kwargs)
        holder['module'] = module
        if module._result.error_messages:
            module.fail_json(msg=' '.join(module._result.error_messages))
        return module

    def fake_request(self, method, endpoint, data=None, params=None):
        requests.append((method, endpoint))
        assert endpoint == SETTINGS, endpoint
        if method == 'GET':
            if settings is None:
                raise NetBirdAPIError('not found', status_code=404)
            if settings is NO_BODY:
                return None, 200
            return dict(settings), 200
        assert method == 'DELETE', method
        if delete_error:
            raise NetBirdAPIError(delete_error[1], status_code=delete_error[0])
        return None, 200

    monkeypatch.setattr(netbird_an_settings, 'AnsibleModule', module_factory)
    monkeypatch.setattr(NetBirdAPI, '_request', fake_request)

    with pytest.raises(_Exit):
        netbird_an_settings.main()

    return holder['module'], requests


class TestAbsent:

    def test_bootstrapped_settings_are_deleted(self, monkeypatch):
        module, requests = run_module(
            monkeypatch, {'state': 'absent'}, BOOTSTRAPPED)
        assert module.fail_kwargs is None, module.fail_kwargs
        assert requests == [('GET', SETTINGS), ('DELETE', SETTINGS)]
        assert module.exit_kwargs['changed'] is True
        assert module.exit_kwargs['settings'] == BOOTSTRAPPED

    def test_check_mode_predicts_the_delete_and_sends_none(self, monkeypatch):
        module, requests = run_module(
            monkeypatch, {'state': 'absent'}, BOOTSTRAPPED, check_mode=True)
        assert requests == [('GET', SETTINGS)]
        assert module.exit_kwargs['changed'] is True

    def test_defaults_of_an_account_never_bootstrapped_are_nothing_to_delete(self, monkeypatch):
        module, requests = run_module(
            monkeypatch, {'state': 'absent'}, DEFAULTS)
        assert module.fail_kwargs is None, module.fail_kwargs
        assert requests == [('GET', SETTINGS)]
        assert module.exit_kwargs['changed'] is False
        assert module.exit_kwargs['settings'] == {}

    def test_nothing_to_delete_is_no_change_in_check_mode_too(self, monkeypatch):
        module, requests = run_module(
            monkeypatch, {'state': 'absent'}, DEFAULTS, check_mode=True)
        assert requests == [('GET', SETTINGS)]
        assert module.exit_kwargs['changed'] is False

    def test_a_read_answered_with_no_body_is_nothing_to_delete(self, monkeypatch):
        module, requests = run_module(
            monkeypatch, {'state': 'absent'}, NO_BODY)
        assert module.fail_kwargs is None, module.fail_kwargs
        assert requests == [('GET', SETTINGS)]
        assert module.exit_kwargs['changed'] is False

    def test_a_read_answered_404_is_nothing_to_delete(self, monkeypatch):
        module, requests = run_module(monkeypatch, {'state': 'absent'}, None)
        assert module.fail_kwargs is None, module.fail_kwargs
        assert requests == [('GET', SETTINGS)]
        assert module.exit_kwargs['changed'] is False

    def test_a_refused_delete_fails_with_the_reason_the_api_gives(self, monkeypatch):
        reason = ('agent network settings cannot be deleted while 1 provider(s) '
                  'exist; delete the providers first')
        module, requests = run_module(
            monkeypatch, {'state': 'absent'}, BOOTSTRAPPED,
            delete_error=(412, reason))
        assert module.exit_kwargs is None
        assert module.fail_kwargs['status_code'] == 412
        assert module.fail_kwargs['msg'] == reason

    def test_other_options_are_ignored_when_removing(self, monkeypatch):
        module, requests = run_module(
            monkeypatch, {'state': 'absent', 'redact_pii': True}, BOOTSTRAPPED)
        assert requests == [('GET', SETTINGS), ('DELETE', SETTINGS)]


class TestPresentStillUpdates:

    def test_a_changed_toggle_is_still_written(self, monkeypatch):
        requests = []
        holder = {}

        def module_factory(**kwargs):
            holder['module'] = ValidatedModule(
                dict(BASE, redact_pii=True), False, **kwargs)
            return holder['module']

        def fake_request(self, method, endpoint, data=None, params=None):
            requests.append((method, endpoint, data))
            return dict(BOOTSTRAPPED, **(data or {})), 200

        monkeypatch.setattr(netbird_an_settings, 'AnsibleModule', module_factory)
        monkeypatch.setattr(NetBirdAPI, '_request', fake_request)
        with pytest.raises(_Exit):
            netbird_an_settings.main()

        assert [r[:2] for r in requests] == [('GET', SETTINGS), ('PUT', SETTINGS)]
        assert requests[1][2]['redact_pii'] is True
        assert requests[1][2]['endpoint'] == 'agents.example.test'
        assert holder['module'].exit_kwargs['changed'] is True
