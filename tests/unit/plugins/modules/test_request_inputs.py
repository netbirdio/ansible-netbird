# -*- coding: utf-8 -*-
# Copyright: (c) 2024-2026, NetBird and contributors
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Unit tests for the requests netbird_token, netbird_idp and netbird_policy send.

Run via:
    ansible-test units --docker default

``netbird_token``: the API has no default expiration and accepts 1 to 365
days, so a token cannot be created without ``expires_in``.

``netbird_idp``: the API requires name, type and client_id on every update,
so an update sends the current provider with the stated options laid over it.

Both run the module's real argument spec and the real ``NetBirdAPI`` client;
only the HTTP layer is faked.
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
    """Drive ``<module>.main()`` and return ``(module, requests)``.

    ``gets`` maps an endpoint to the response a GET of it returns.
    ``requests`` lists every ``(method, endpoint, body)``, reads included.
    """
    mod = importlib.import_module(MODULES + module_name)
    requests = []
    holder = {}

    def module_factory(**kwargs):
        module = ValidatedModule(dict(BASE, **params), check_mode, **kwargs)
        holder['module'] = module
        if module._result.error_messages:
            module.fail_json(msg=' '.join(module._result.error_messages))
        return module

    def fake_request(self, method, endpoint, data=None, params=None):
        requests.append((method, endpoint, copy.deepcopy(data)))
        if method == 'GET':
            if endpoint not in gets:
                raise netbird_api.NetBirdAPIError('not found', status_code=404)
            return copy.deepcopy(gets[endpoint]), {}
        return dict(data or {}, id='new-id'), {}

    monkeypatch.setattr(mod, 'AnsibleModule', module_factory)
    monkeypatch.setattr(netbird_api.NetBirdAPI, '_request', fake_request)

    with pytest.raises(_Exit):
        mod.main()

    return holder['module'], requests


def writes(requests):
    return [r for r in requests if r[0] != 'GET']


TOKENS = '/api/users/user-1/tokens'
TOKEN_TASK = {'user_id': 'user-1', 'name': 'ci'}


class TestTokenExpiresIn:

    def test_create_sends_expires_in(self, monkeypatch):
        module, requests = run_module(
            monkeypatch, 'netbird_token', dict(TOKEN_TASK, expires_in=30), {TOKENS: []})
        assert writes(requests) == [('POST', TOKENS, {'name': 'ci', 'expires_in': 30})]
        assert module.exit_kwargs['changed'] is True

    def test_create_without_expires_in_fails_before_any_write(self, monkeypatch):
        module, requests = run_module(monkeypatch, 'netbird_token', TOKEN_TASK, {TOKENS: []})
        assert writes(requests) == []
        assert 'expires_in is required when creating a token' in module.fail_kwargs['msg']
        assert '1 to 365' in module.fail_kwargs['msg']

    def test_create_without_expires_in_fails_in_check_mode_too(self, monkeypatch):
        module, requests = run_module(
            monkeypatch, 'netbird_token', TOKEN_TASK, {TOKENS: []}, check_mode=True)
        assert 'expires_in is required' in module.fail_kwargs['msg']

    @pytest.mark.parametrize('value', [0, -1, 366])
    def test_a_value_outside_the_range_fails_before_any_write(self, monkeypatch, value):
        module, requests = run_module(
            monkeypatch, 'netbird_token', dict(TOKEN_TASK, expires_in=value), {TOKENS: []})
        assert writes(requests) == []
        assert 'between 1 and 365' in module.fail_kwargs['msg']

    def test_an_existing_token_ignores_expires_in(self, monkeypatch):
        # A token cannot be changed, so the option is not used for one that exists.
        module, requests = run_module(
            monkeypatch, 'netbird_token', dict(TOKEN_TASK, expires_in=400),
            {TOKENS: [{'id': 't-1', 'name': 'ci'}]})
        assert module.fail_kwargs is None, module.fail_kwargs
        assert module.exit_kwargs['changed'] is False

    @pytest.mark.parametrize('value', [1, 365])
    def test_the_ends_of_the_range_are_accepted(self, monkeypatch, value):
        module, requests = run_module(
            monkeypatch, 'netbird_token', dict(TOKEN_TASK, expires_in=value), {TOKENS: []})
        assert writes(requests)[0][2]['expires_in'] == value

    def test_an_existing_token_needs_no_expires_in(self, monkeypatch):
        module, requests = run_module(
            monkeypatch, 'netbird_token', TOKEN_TASK, {TOKENS: [{'id': 't-1', 'name': 'ci'}]})
        assert writes(requests) == []
        assert module.exit_kwargs['changed'] is False

    def test_delete_needs_no_expires_in(self, monkeypatch):
        module, requests = run_module(
            monkeypatch, 'netbird_token',
            {'user_id': 'user-1', 'token_id': 't-1', 'state': 'absent'},
            {TOKENS: [{'id': 't-1', 'name': 'ci'}]})
        assert module.fail_kwargs is None, module.fail_kwargs
        assert [r[:2] for r in writes(requests)] == [('DELETE', TOKENS + '/t-1')]


IDP = {'id': 'idp-1', 'name': 'corp', 'type': 'okta',
       'issuer': 'https://corp.okta.example', 'client_id': 'client-1'}
IDP_GETS = {'/api/identity-providers': [IDP], '/api/identity-providers/idp-1': IDP}


class TestIdentityProvider:

    def test_adfs_is_an_accepted_type(self, monkeypatch):
        params = {'name': 'adfs', 'type': 'adfs', 'issuer': 'https://adfs.example/adfs',
                  'client_id': 'c', 'client_secret': 's'}
        module, requests = run_module(
            monkeypatch, 'netbird_idp', params, {'/api/identity-providers': []})
        assert module.fail_kwargs is None, module.fail_kwargs
        assert writes(requests) == [('POST', '/api/identity-providers', {
            'name': 'adfs', 'type': 'adfs', 'issuer': 'https://adfs.example/adfs',
            'client_id': 'c', 'client_secret': 's'})]

    def test_an_issuer_change_sends_every_required_field(self, monkeypatch):
        module, requests = run_module(
            monkeypatch, 'netbird_idp',
            {'name': 'corp', 'issuer': 'https://new.okta.example'}, IDP_GETS)
        assert writes(requests) == [('PUT', '/api/identity-providers/idp-1', {
            'name': 'corp', 'type': 'okta', 'issuer': 'https://new.okta.example',
            'client_id': 'client-1'})]

    def test_a_rename_by_id_sends_every_required_field(self, monkeypatch):
        module, requests = run_module(
            monkeypatch, 'netbird_idp', {'idp_id': 'idp-1', 'name': 'renamed'}, IDP_GETS)
        assert writes(requests)[0][2] == {
            'name': 'renamed', 'type': 'okta', 'issuer': 'https://corp.okta.example',
            'client_id': 'client-1'}

    def test_a_stated_secret_is_sent_with_the_update(self, monkeypatch):
        module, requests = run_module(
            monkeypatch, 'netbird_idp',
            {'name': 'corp', 'client_id': 'client-2', 'client_secret': 'new'}, IDP_GETS)
        assert writes(requests)[0][2] == {
            'name': 'corp', 'type': 'okta', 'issuer': 'https://corp.okta.example',
            'client_id': 'client-2', 'client_secret': 'new'}

    def test_a_task_that_changes_nothing_sends_no_update(self, monkeypatch):
        module, requests = run_module(
            monkeypatch, 'netbird_idp',
            {'name': 'corp', 'type': 'okta', 'issuer': 'https://corp.okta.example',
             'client_id': 'client-1', 'client_secret': 'same-or-not'}, IDP_GETS)
        assert writes(requests) == []
        assert module.exit_kwargs['changed'] is False


class TestPolicyPorts:

    def test_spaces_around_ports_in_a_comma_string_are_removed(self, monkeypatch):
        params = {'name': 'web', 'rules': [{
            'name': 'pair', 'sources': ['g-1'], 'destinations': ['g-1'],
            'protocol': 'tcp', 'ports': '443, 80'}]}
        module, requests = run_module(monkeypatch, 'netbird_policy', params, {'/api/policies': []})
        assert module.fail_kwargs is None, module.fail_kwargs
        assert writes(requests)[0][2]['rules'][0]['ports'] == ['443', '80']


class TestIdentityProviderTypeAndSecret:

    def test_a_different_type_fails_before_any_write(self, monkeypatch):
        module, requests = run_module(
            monkeypatch, 'netbird_idp', {'name': 'corp', 'type': 'oidc'}, IDP_GETS)
        assert writes(requests) == []
        assert "cannot be changed to 'oidc'" in module.fail_kwargs['msg']

    def test_a_different_type_fails_in_check_mode_too(self, monkeypatch):
        module, requests = run_module(
            monkeypatch, 'netbird_idp', {'name': 'corp', 'type': 'oidc'}, IDP_GETS,
            check_mode=True)
        assert module.fail_kwargs is not None

    def test_a_secret_alone_is_not_sent_by_default(self, monkeypatch):
        module, requests = run_module(
            monkeypatch, 'netbird_idp', {'name': 'corp', 'client_secret': 'new'}, IDP_GETS)
        assert writes(requests) == []
        assert module.exit_kwargs['changed'] is False

    def test_update_client_secret_always_sends_the_secret(self, monkeypatch):
        module, requests = run_module(
            monkeypatch, 'netbird_idp',
            {'name': 'corp', 'client_secret': 'new', 'update_client_secret': 'always'}, IDP_GETS)
        assert writes(requests) == [('PUT', '/api/identity-providers/idp-1', {
            'name': 'corp', 'type': 'okta', 'issuer': 'https://corp.okta.example',
            'client_id': 'client-1', 'client_secret': 'new'})]
        assert module.exit_kwargs['changed'] is True

    def test_always_without_a_secret_changes_nothing(self, monkeypatch):
        module, requests = run_module(
            monkeypatch, 'netbird_idp',
            {'name': 'corp', 'update_client_secret': 'always'}, IDP_GETS)
        assert writes(requests) == []

    def test_always_in_check_mode_predicts_a_change_and_sends_nothing(self, monkeypatch):
        module, requests = run_module(
            monkeypatch, 'netbird_idp',
            {'name': 'corp', 'client_secret': 'new', 'update_client_secret': 'always'},
            IDP_GETS, check_mode=True)
        assert writes(requests) == []
        assert module.exit_kwargs['changed'] is True
