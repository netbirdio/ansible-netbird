# -*- coding: utf-8 -*-
# Copyright: (c) 2024-2026, NetBird and contributors
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Unit tests for netbird_idp_sync.

Run via:
    ansible-test units --docker default

An IdP sync integration has no name and an account may hold several of one
kind. The module finds one by ``integration_id``, or by the value that tells
integrations of its kind apart where the API returns one: ``provider`` for
SCIM. Okta SCIM returns none, so there it is the only integration of the kind
or the task fails.

Updates are partial on the server, and the SCIM token is returned in full
only by the create and the regenerate call. The fake server below behaves
the same way.

The tests run the module's real argument spec and the real ``NetBirdAPI``
client; only the HTTP layer is faked.
"""

from __future__ import absolute_import, division, print_function
__metaclass__ = type

import copy

import pytest

from ansible.module_utils.common.arg_spec import ArgumentSpecValidator

from ansible_collections.community.ansible_netbird.plugins.module_utils.netbird_api import (
    NetBirdAPI,
    NetBirdAPIError,
    NetBirdConnectionError,
    NetBirdSSLError,
)
from ansible_collections.community.ansible_netbird.plugins.modules import netbird_idp_sync

BASE = {'api_url': 'https://api.example.test', 'api_token': 'token'}
PATHS = {
    'scim': '/api/integrations/scim-idp',
    'okta_scim': '/api/integrations/okta-scim-idp',
}
TOKEN = 'nbs_PLAINTOKEN0000000000000000000000000000'
NEW_TOKEN = 'nbs_NEWTOKEN00000000000000000000000000000'

SCIM = {
    'id': 1, 'provider': 'jumpcloud', 'prefix': '', 'connector_id': 'conn-1',
    'enabled': True, 'group_prefixes': ['eng-'], 'user_group_prefixes': [],
    'auth_token': TOKEN, 'last_synced_at': '0001-01-01T00:00:00Z',
}
OKTA = {
    'id': 1, 'connector_id': 'conn-1', 'enabled': True,
    'group_prefixes': [], 'user_group_prefixes': [],
    'auth_token': TOKEN, 'last_synced_at': '0001-01-01T00:00:00Z',
}


class _Exit(Exception):
    pass


class ValidatedModule:
    """Stands in for AnsibleModule, validating with the real argument spec."""

    def __init__(self, params, check_mode, argument_spec, **kwargs):
        self._result = ArgumentSpecValidator(
            argument_spec,
            mutually_exclusive=kwargs.get('mutually_exclusive'),
            required_one_of=kwargs.get('required_one_of'),
            required_if=kwargs.get('required_if'),
        ).validate(params)
        self.params = self._result.validated_parameters
        self.check_mode = check_mode
        self.exit_kwargs = None
        self.fail_kwargs = None
        self.warnings = []

    def exit_json(self, **kwargs):
        self.exit_kwargs = kwargs
        raise _Exit()

    def fail_json(self, **kwargs):
        self.fail_kwargs = kwargs
        raise _Exit()

    def warn(self, msg):
        self.warnings.append(msg)


def shown(item, plain_token=False):
    """An integration as the API returns it: the token masked."""
    out = copy.deepcopy(item)
    if 'prefix' in out:
        out['prefix'] = ''
    if 'auth_token' in out and not plain_token:
        out['auth_token'] = out['auth_token'][:7] + '*' * 33
    return out


def run_module(monkeypatch, params, stored=None, check_mode=False, put_error=None,
               token_only=False, token_error=None, no_api=False, answers=None, lost=None,
               delete_error=None, delete_keeps=False, readback_error=None, create_error=None, unsent=None, reads=None,
               read_errors=None):
    """Drive netbird_idp_sync.main().

    ``stored`` maps a kind to the integrations the fake server holds. Returns
    ``(module, writes, stored)`` with every write as ``(method, endpoint, body)``.
    ``module.requests`` lists every request, reads included.
    ``put_error`` is ``(status, message)`` for a server that refuses updates,
    ``token_error`` the same for token replacement. ``token_only`` makes the
    token call answer with the token alone, as the API reference describes.
    ``no_api`` is a server that does not have these endpoints at all.
    ``answers`` maps ``create``, ``update`` or ``token`` to what the server
    answers that write with, after applying it, in place of the integration.
    ``lost`` names a method (``PUT``, ``POST``, ``DELETE``) whose answer is
    lost on the way back, after the server applied the request; ``TOKEN`` is
    the token replacement. ``delete_error`` is ``(status, message)`` for a
    server that fails a removal after it removed the integration, or without
    removing it when ``delete_keeps`` is set. ``create_error`` is the same
    for a create the server fails. ``unsent`` is an exception raised for
    every write in place of sending it. ``reads`` maps an endpoint to what
    a GET of it answers in place of the real content, ``read_errors`` to the
    ``(status, message)`` it fails with.
    """
    answers = answers or {}

    def maybe_lost(method, endpoint):
        if method == lost:
            error = NetBirdConnectionError('Connection to the API was lost. The request may have been applied',
                                           status_code=-1)
            error.maybe_applied = True
            raise error

    stored = dict((kind, copy.deepcopy(list((stored or {}).get(kind, [])))) for kind in PATHS)
    by_path = dict((path, kind) for kind, path in PATHS.items())
    writes = []
    requests = []
    holder = {}

    def module_factory(**kwargs):
        module = ValidatedModule(dict(BASE, **params), check_mode, **kwargs)
        holder['module'] = module
        module.requests = requests
        if module._result.error_messages:
            module.fail_json(msg=' '.join(module._result.error_messages))
        return module

    def find(kind, raw_id):
        for item in stored[kind]:
            if str(item['id']) == raw_id:
                return item
        raise NetBirdAPIError('integration not found', status_code=404)

    def fake_request(self, method, endpoint, data=None, params=None):
        requests.append((method, endpoint))
        if unsent is not None and method != 'GET':
            raise unsent
        if method == 'GET' and endpoint in (read_errors or {}):
            raise NetBirdAPIError(read_errors[endpoint][1], status_code=read_errors[endpoint][0])
        if method == 'GET' and endpoint in (reads or {}):
            return reads[endpoint], 200
        if no_api:
            raise NetBirdAPIError('404 page not found', status_code=404)
        if endpoint in by_path:
            kind = by_path[endpoint]
            if method == 'GET':
                return [shown(i) for i in stored[kind]], 200
            assert method == 'POST', method
            writes.append((method, endpoint, copy.deepcopy(data)))
            if create_error:
                raise NetBirdAPIError(create_error[1], status_code=create_error[0])
            created = dict(copy.deepcopy(data), id=99, enabled=True,
                           last_synced_at='0001-01-01T00:00:00Z')
            created.setdefault('group_prefixes', [])
            created.setdefault('user_group_prefixes', [])
            created['auth_token'] = TOKEN
            created.pop('connection_name', None)
            stored[kind].append(created)
            maybe_lost(method, endpoint)
            if 'create' in answers:
                return answers['create'], 200
            return shown(created, plain_token=True), 200
        parts = endpoint.split('/')
        if parts[-1] == 'token':
            kind = by_path['/'.join(parts[:-2])]
            item = find(kind, parts[-2])
            assert method == 'POST', method
            writes.append((method, endpoint, copy.deepcopy(data)))
            if token_error:
                raise NetBirdAPIError(token_error[1], status_code=token_error[0])
            item['auth_token'] = NEW_TOKEN
            maybe_lost('TOKEN', endpoint)
            if 'token' in answers:
                return answers['token'], 200
            if token_only:
                return {'auth_token': NEW_TOKEN}, 200
            return shown(item, plain_token=True), 200
        kind = by_path['/'.join(parts[:-1])]
        if method == 'GET' and readback_error and any(w[0] == 'DELETE' for w in writes):
            raise NetBirdAPIError(readback_error[1], status_code=readback_error[0])
        item = find(kind, parts[-1])
        if method == 'GET':
            return shown(item), 200
        writes.append((method, endpoint, copy.deepcopy(data)))
        if method == 'PUT':
            if put_error:
                raise NetBirdAPIError(put_error[1], status_code=put_error[0])
            item.update(copy.deepcopy(data))
            maybe_lost(method, endpoint)
            if 'update' in answers:
                return answers['update'], 200
            return shown(item), 200
        assert method == 'DELETE', method
        if delete_error and delete_keeps:
            raise NetBirdAPIError(delete_error[1], status_code=delete_error[0])
        stored[kind].remove(item)
        if delete_error:
            raise NetBirdAPIError(delete_error[1], status_code=delete_error[0])
        maybe_lost(method, endpoint)
        return {}, 200

    monkeypatch.setattr(netbird_idp_sync, 'AnsibleModule', module_factory)
    monkeypatch.setattr(NetBirdAPI, '_request', fake_request)

    with pytest.raises(_Exit):
        netbird_idp_sync.main()

    return holder['module'], writes, stored


class TestCreate:

    def test_a_scim_integration_is_created_and_its_token_returned_once(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim',
            'provider': 'jumpcloud',
            'connector_id': 'conn-1',
            'group_prefixes': ['eng-'],
        })
        assert module.fail_kwargs is None, module.fail_kwargs
        assert writes == [('POST', PATHS['scim'], {
            'provider': 'jumpcloud',
            'connector_id': 'conn-1',
            'group_prefixes': ['eng-'],
        })]
        assert module.exit_kwargs['changed'] is True
        assert module.exit_kwargs['integration']['auth_token'] == TOKEN
        assert module.exit_kwargs['integration']['id'] == 99

    def test_an_okta_scim_integration_is_created(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'okta_scim', 'connection_name': 'acme', 'connector_id': 'conn-1',
        })
        assert writes == [('POST', PATHS['okta_scim'], {
            'connection_name': 'acme', 'connector_id': 'conn-1',
        })]
        assert module.exit_kwargs['integration']['auth_token'] == TOKEN

    def test_created_disabled_is_a_create_followed_by_a_disable(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'connector_id': 'conn-1',
            'enabled': False,
        })
        assert [w[:2] for w in writes] == [
            ('POST', PATHS['scim']), ('PUT', PATHS['scim'] + '/99')]
        assert writes[1][2] == {'enabled': False}
        assert module.exit_kwargs['integration']['enabled'] is False
        assert module.exit_kwargs['integration']['auth_token'] == TOKEN

    @pytest.mark.parametrize('params, missing', [
        ({'type': 'scim', 'connector_id': 'c'}, 'provider'),
        ({'type': 'okta_scim'}, 'connection_name'),
    ])
    def test_a_create_names_what_is_missing(self, monkeypatch, params, missing):
        module, writes, stored = run_module(monkeypatch, params)
        assert writes == []
        assert missing in module.fail_kwargs['msg']


class TestNoChange:

    def test_the_same_scim_integration_is_no_change_and_the_token_stays_masked(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'connector_id': 'conn-1',
            'group_prefixes': ['eng-'], 'user_group_prefixes': [], 'enabled': True,
        }, stored={'scim': [SCIM]})
        assert module.fail_kwargs is None, module.fail_kwargs
        assert writes == []
        assert module.exit_kwargs['changed'] is False
        assert TOKEN not in repr(module.exit_kwargs)
        assert module.exit_kwargs['integration']['auth_token'].startswith('nbs_PLA*')

    def test_prefixes_in_another_order_are_no_change(self, monkeypatch):
        item = dict(SCIM, group_prefixes=['eng-', 'ops-'])
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'group_prefixes': ['ops-', 'eng-'],
        }, stored={'scim': [item]})
        assert writes == []

    def test_the_scim_prefix_and_the_okta_connection_name_are_not_compared(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'prefix': 'another',
        }, stored={'scim': [SCIM]})
        assert writes == []
        module, writes, stored = run_module(monkeypatch, {
            'type': 'okta_scim', 'connection_name': 'another',
        }, stored={'okta_scim': [OKTA]})
        assert writes == []
        assert module.exit_kwargs['changed'] is False


class TestUpdate:

    def test_only_the_stated_value_that_differs_is_sent(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'connector_id': 'conn-1',
            'group_prefixes': ['ops-'],
        }, stored={'scim': [SCIM]})
        assert writes == [('PUT', PATHS['scim'] + '/1', {'group_prefixes': ['ops-']})]
        assert module.exit_kwargs['changed'] is True
        assert stored['scim'][0]['enabled'] is True

    def test_an_empty_prefix_list_clears_the_filter(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'group_prefixes': [],
        }, stored={'scim': [SCIM]})
        assert writes == [('PUT', PATHS['scim'] + '/1', {'group_prefixes': []})]

    def test_disabling_sends_only_enabled(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'okta_scim', 'enabled': False,
        }, stored={'okta_scim': [OKTA]})
        assert writes == [('PUT', PATHS['okta_scim'] + '/1', {'enabled': False})]

    def test_another_provider_by_id_fails(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'integration_id': 1, 'provider': 'onelogin',
        }, stored={'scim': [SCIM]})
        assert writes == []
        assert 'provider' in module.fail_kwargs['msg']
        assert 'cannot be changed' in module.fail_kwargs['msg']

    def test_an_unknown_id_fails_for_present(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'integration_id': 7, 'enabled': False,
        }, stored={'scim': [SCIM]})
        assert writes == []
        assert '7' in module.fail_kwargs['msg']


class TestOptionsOfAnotherType:

    @pytest.mark.parametrize('params, named', [
        ({'type': 'scim', 'provider': 'p', 'connection_name': 'c'}, 'connection_name'),
        ({'type': 'okta_scim', 'connection_name': 'c', 'provider': 'p'}, 'provider'),
        ({'type': 'okta_scim', 'connection_name': 'c', 'prefix': 'x'}, 'prefix'),
    ])
    def test_they_fail_before_any_request(self, monkeypatch, params, named):
        module, writes, stored = run_module(monkeypatch, params)
        assert module.requests == []
        assert named in module.fail_kwargs['msg']


class TestToken:

    def test_the_token_is_replaced_and_returned(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'regenerate_token': True,
        }, stored={'scim': [SCIM]})
        assert writes == [('POST', PATHS['scim'] + '/1/token', None)]
        assert module.exit_kwargs['changed'] is True
        assert module.exit_kwargs['integration']['auth_token'] == NEW_TOKEN

    def test_an_update_and_a_new_token_in_one_task(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'okta_scim', 'enabled': False, 'regenerate_token': True,
        }, stored={'okta_scim': [OKTA]})
        assert [w[:2] for w in writes] == [
            ('PUT', PATHS['okta_scim'] + '/1'), ('POST', PATHS['okta_scim'] + '/1/token')]
        assert module.exit_kwargs['integration']['auth_token'] == NEW_TOKEN
        assert module.exit_kwargs['integration']['enabled'] is False

    def test_check_mode_predicts_a_new_token_and_sends_nothing(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'regenerate_token': True,
        }, stored={'scim': [SCIM]}, check_mode=True)
        assert writes == []
        assert module.exit_kwargs['changed'] is True

    def test_a_new_token_for_an_integration_that_does_not_exist_fails(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'connector_id': 'c',
            'regenerate_token': True,
        })
        assert writes == []
        assert 'regenerate_token' in module.fail_kwargs['msg']
        assert stored['scim'] == []


class TestSeveralOfOneKind:

    def test_two_okta_integrations_need_an_id(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'okta_scim', 'enabled': False,
        }, stored={'okta_scim': [OKTA, dict(OKTA, id=2)]})
        assert writes == []
        assert 'integration_id' in module.fail_kwargs['msg']
        assert '1, 2' in module.fail_kwargs['msg']

    def test_two_scim_integrations_of_one_provider_need_an_id(self, monkeypatch):
        twins = {'scim': [SCIM, dict(SCIM, id=2)]}
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'state': 'absent',
        }, stored=twins)
        assert writes == []
        assert 'integration_id' in module.fail_kwargs['msg']

    def test_the_provider_picks_one_of_two_scim_integrations(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'onelogin', 'enabled': False,
        }, stored={'scim': [SCIM, dict(SCIM, id=2, provider='onelogin')]})
        assert writes == [('PUT', PATHS['scim'] + '/2', {'enabled': False})]

    def test_an_id_picks_one_of_two(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'okta_scim', 'integration_id': 2, 'state': 'absent',
        }, stored={'okta_scim': [OKTA, dict(OKTA, id=2)]})
        assert writes == [('DELETE', PATHS['okta_scim'] + '/2', None)]
        assert [i['id'] for i in stored['okta_scim']] == [1]


class TestAbsent:

    def test_check_mode_predicts_the_removal_and_sends_nothing(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'state': 'absent',
        }, stored={'scim': [SCIM]}, check_mode=True)
        assert writes == []
        assert module.exit_kwargs['changed'] is True

    def test_none_is_no_change(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'onelogin', 'state': 'absent',
        }, stored={'scim': [SCIM]})
        assert writes == []
        assert module.exit_kwargs['changed'] is False
        assert module.exit_kwargs['integration'] == {}

    def test_an_unknown_id_is_no_change(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'integration_id': 7, 'state': 'absent',
        }, stored={'scim': [SCIM]})
        assert module.fail_kwargs is None, module.fail_kwargs
        assert writes == []
        assert module.exit_kwargs['changed'] is False


class TestCreatedButNotDisabled:

    def test_the_failure_says_it_was_created_and_keeps_the_token(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'connector_id': 'conn-1',
            'enabled': False,
        }, put_error=(500, 'boom'))
        assert module.exit_kwargs is None
        assert module.fail_kwargs['changed'] is True
        assert module.fail_kwargs['integration']['id'] == 99
        assert module.fail_kwargs['integration']['auth_token'] == TOKEN
        assert module.fail_kwargs['integration']['enabled'] is True
        assert 'created' in module.fail_kwargs['msg']
        assert 'boom' in module.fail_kwargs['msg']
        assert module.fail_kwargs['status_code'] == 500


class TestWhichIntegration:

    @pytest.mark.parametrize('params, named', [
        ({'type': 'scim', 'enabled': False}, 'provider'),
        ({'type': 'scim', 'state': 'absent'}, 'provider'),
    ])
    def test_a_task_that_names_none_fails_before_any_request(self, monkeypatch, params, named):
        module, writes, stored = run_module(monkeypatch, params, stored={'scim': [SCIM]})
        assert module.requests == []
        assert named in module.fail_kwargs['msg']
        assert 'integration_id' in module.fail_kwargs['msg']

    def test_okta_scim_needs_neither(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'okta_scim', 'enabled': False,
        }, stored={'okta_scim': [OKTA]})
        assert module.fail_kwargs is None, module.fail_kwargs


class TestSmallThings:

    def test_enabled_true_on_create_sends_no_second_request(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'connector_id': 'c', 'enabled': True,
        })
        assert [w[:2] for w in writes] == [('POST', PATHS['scim'])]
        assert 'enabled' not in writes[0][2]

    def test_created_disabled_in_check_mode_shows_it_disabled(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'connector_id': 'c', 'enabled': False,
        }, check_mode=True)
        assert writes == []
        assert module.exit_kwargs['integration']['enabled'] is False

    def test_an_empty_prefix_list_against_none_stored_is_no_change(self, monkeypatch):
        item = dict(SCIM, group_prefixes=None)
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'group_prefixes': [],
        }, stored={'scim': [item]})
        assert writes == []
        assert module.exit_kwargs['changed'] is False

    def test_the_token_is_masked_after_an_update(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'enabled': False,
        }, stored={'scim': [SCIM]})
        assert module.exit_kwargs['changed'] is True
        assert TOKEN not in repr(module.exit_kwargs)


class TestCheckModeAndRemoval:

    def test_check_mode_predicts_the_create_and_sends_nothing(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'connector_id': 'conn-1',
        }, check_mode=True)
        assert writes == []
        assert module.exit_kwargs['changed'] is True
        assert module.exit_kwargs['integration']['provider'] == 'jumpcloud'

    def test_check_mode_predicts_the_update_and_sends_nothing(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'enabled': False,
        }, stored={'scim': [SCIM]}, check_mode=True)
        assert writes == []
        assert module.exit_kwargs['changed'] is True
        assert module.exit_kwargs['integration']['enabled'] is False
        assert module.exit_kwargs['integration']['id'] == 1

    def test_the_integration_is_removed_and_the_other_kind_left_alone(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'state': 'absent',
        }, stored={'scim': [SCIM], 'okta_scim': [OKTA]})
        assert writes == [('DELETE', PATHS['scim'] + '/1', None)]
        assert module.exit_kwargs['changed'] is True
        assert module.exit_kwargs['integration']['id'] == 1
        assert stored['okta_scim'] == [OKTA]

    def test_an_id_is_enough_to_say_which(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'integration_id': 1, 'enabled': False,
        }, stored={'scim': [SCIM]})
        assert writes == [('PUT', PATHS['scim'] + '/1', {'enabled': False})]


class TestTokenAnswerWithTheTokenAlone:

    def test_the_rest_of_the_integration_is_kept(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'regenerate_token': True,
        }, stored={'scim': [SCIM]}, token_only=True)
        integration = module.exit_kwargs['integration']
        assert integration['auth_token'] == NEW_TOKEN
        assert integration['id'] == 1
        assert integration['provider'] == 'jumpcloud'

    def test_an_update_in_the_same_task_is_kept_too(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'okta_scim', 'enabled': False, 'regenerate_token': True,
        }, stored={'okta_scim': [OKTA]}, token_only=True)
        integration = module.exit_kwargs['integration']
        assert integration['auth_token'] == NEW_TOKEN
        assert integration['enabled'] is False
        assert integration['id'] == 1


class TestTokenReplacementFails:

    def test_after_an_update_the_failure_reports_the_update(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'enabled': False,
            'regenerate_token': True,
        }, stored={'scim': [SCIM]}, token_error=(500, 'boom'))
        assert module.exit_kwargs is None
        assert module.fail_kwargs['changed'] is True
        assert module.fail_kwargs['integration']['enabled'] is False
        assert module.fail_kwargs['status_code'] == 500
        assert 'updated' in module.fail_kwargs['msg']
        assert 'boom' in module.fail_kwargs['msg']

    def test_without_an_update_nothing_changed(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'regenerate_token': True,
        }, stored={'scim': [SCIM]}, token_error=(403, 'boom'))
        assert module.fail_kwargs['changed'] is False
        assert module.fail_kwargs['status_code'] == 403


class TestOptionsOfAnotherTypeOnRemoval:

    def test_removal_with_an_option_of_the_other_type_fails_and_removes_nothing(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'okta_scim', 'provider': 'jumpcloud', 'state': 'absent',
        }, stored={'okta_scim': [OKTA]})
        assert writes == []
        assert 'provider' in module.fail_kwargs['msg']
        assert stored['okta_scim'] == [OKTA]


class TestRemovalByIdWithAnotherProvider:

    def test_it_fails_and_removes_nothing(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'integration_id': 1, 'provider': 'entra', 'state': 'absent',
        }, stored={'scim': [SCIM, dict(SCIM, id=2, provider='entra')]})
        assert writes == []
        assert 'provider' in module.fail_kwargs['msg']
        assert 'jumpcloud' in module.fail_kwargs['msg']
        assert len(stored['scim']) == 2

    def test_the_matching_provider_removes_it(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'integration_id': 1, 'provider': 'jumpcloud', 'state': 'absent',
        }, stored={'scim': [SCIM]})
        assert writes == [('DELETE', PATHS['scim'] + '/1', None)]


class TestEmptyConnector:

    def test_an_empty_connector_against_none_stored_is_no_change(self, monkeypatch):
        item = dict((k, v) for k, v in SCIM.items() if k != 'connector_id')
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'connector_id': '',
        }, stored={'scim': [item]})
        assert writes == []
        assert module.exit_kwargs['changed'] is False

    def test_an_empty_connector_is_not_sent_on_create(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'connector_id': '',
        })
        assert writes == [('POST', PATHS['scim'], {'provider': 'jumpcloud'})]


class TestOktaConnectionNameDoesNotChoose:

    def test_a_warning_says_so_for_an_existing_integration(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'okta_scim', 'connection_name': 'staging', 'state': 'absent',
        }, stored={'okta_scim': [OKTA]}, check_mode=True)
        assert len(module.warnings) == 1
        assert 'connection_name' in module.warnings[0]

    def test_no_warning_on_create_or_by_id(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'okta_scim', 'connection_name': 'acme', 'connector_id': 'c',
        })
        assert module.warnings == []
        module, writes, stored = run_module(monkeypatch, {
            'type': 'okta_scim', 'integration_id': 1, 'connection_name': 'acme',
        }, stored={'okta_scim': [OKTA]})
        assert module.warnings == []


class TestCheckModeCreateLooksLikeARealOne:

    def test_it_is_enabled_and_carries_no_create_only_input(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'okta_scim', 'connection_name': 'acme', 'connector_id': 'c',
        }, check_mode=True)
        integration = module.exit_kwargs['integration']
        assert integration['enabled'] is True
        assert 'connection_name' not in integration
        assert integration['connector_id'] == 'c'


class TestSecondActiveIntegrationOfAType:

    OFF = dict(SCIM, enabled=False)

    def test_a_create_beside_an_enabled_one_fails_and_names_it(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'onelogin', 'connector_id': 'conn-2',
        }, stored={'scim': [SCIM]})
        assert writes == []
        assert 'id 1' in module.fail_kwargs['msg']
        assert 'enabled' in module.fail_kwargs['msg']
        assert len(stored['scim']) == 1

    def test_it_fails_in_check_mode_and_when_created_disabled(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'onelogin', 'connector_id': 'conn-2',
            'enabled': False,
        }, stored={'scim': [SCIM]}, check_mode=True)
        assert writes == []
        assert module.exit_kwargs is None
        assert 'id 1' in module.fail_kwargs['msg']

    def test_a_create_beside_a_disabled_one_is_allowed(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'onelogin', 'connector_id': 'conn-2',
        }, stored={'scim': [self.OFF]})
        assert module.fail_kwargs is None, module.fail_kwargs
        assert [w[:2] for w in writes] == [('POST', PATHS['scim'])]

    def test_the_other_type_does_not_count(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'connector_id': 'c',
        }, stored={'okta_scim': [OKTA]})
        assert module.fail_kwargs is None, module.fail_kwargs
        assert [w[:2] for w in writes] == [('POST', PATHS['scim'])]

    def test_enabling_one_beside_an_enabled_one_fails(self, monkeypatch):
        both = {'scim': [SCIM, dict(self.OFF, id=2, provider='onelogin')]}
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'onelogin', 'enabled': True,
        }, stored=both)
        assert writes == []
        assert 'id 1' in module.fail_kwargs['msg']
        assert stored['scim'][1]['enabled'] is False

    def test_enabling_by_id_beside_an_enabled_one_fails(self, monkeypatch):
        both = {'okta_scim': [OKTA, dict(OKTA, id=2, enabled=False)]}
        module, writes, stored = run_module(monkeypatch, {
            'type': 'okta_scim', 'integration_id': 2, 'enabled': True,
        }, stored=both)
        assert writes == []
        assert 'id 1' in module.fail_kwargs['msg']

    def test_enabling_the_only_one_is_allowed(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'enabled': True,
        }, stored={'scim': [self.OFF]})
        assert writes == [('PUT', PATHS['scim'] + '/1', {'enabled': True})]

    def test_other_changes_to_one_of_two_are_allowed(self, monkeypatch):
        both = {'scim': [SCIM, dict(self.OFF, id=2, provider='onelogin')]}
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'onelogin', 'group_prefixes': ['x-'],
        }, stored=both)
        assert writes == [('PUT', PATHS['scim'] + '/2', {'group_prefixes': ['x-']})]


class TestConnectorCannotChange:

    @pytest.mark.parametrize('enabled', [True, False])
    def test_another_connector_fails_whether_enabled_or_not(self, monkeypatch, enabled):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'connector_id': 'conn-2',
        }, stored={'scim': [dict(SCIM, enabled=enabled)]})
        assert writes == []
        assert 'connector_id' in module.fail_kwargs['msg']
        assert 'conn-1' in module.fail_kwargs['msg']
        assert 'recreate' in module.fail_kwargs['msg']
        assert stored['scim'][0]['connector_id'] == 'conn-1'

    def test_it_fails_in_check_mode_and_together_with_other_changes(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'okta_scim', 'connector_id': 'conn-2', 'enabled': False,
        }, stored={'okta_scim': [OKTA]}, check_mode=True)
        assert module.exit_kwargs is None
        assert 'connector_id' in module.fail_kwargs['msg']

    def test_the_same_connector_stated_is_fine(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'enabled': False,
            'connector_id': 'conn-1',
        }, stored={'scim': [SCIM]})
        assert writes == [('PUT', PATHS['scim'] + '/1', {'enabled': False})]

    def test_removal_naming_another_connector_fails_and_removes_nothing(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'connector_id': 'conn-2',
            'state': 'absent',
        }, stored={'scim': [SCIM]})
        assert writes == []
        assert 'connector_id' in module.fail_kwargs['msg']
        assert 'conn-1' in module.fail_kwargs['msg']
        assert 'conn-2' in module.fail_kwargs['msg']
        assert len(stored['scim']) == 1

    def test_removal_naming_the_same_connector_removes_it(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'connector_id': 'conn-1',
            'state': 'absent',
        }, stored={'scim': [SCIM]})
        assert writes == [('DELETE', PATHS['scim'] + '/1', None)]


class TestOneConnectorForBothTypes:

    def test_a_create_on_the_connector_of_the_other_enabled_type_fails(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'connector_id': 'conn-1',
        }, stored={'okta_scim': [OKTA]})
        assert writes == []
        assert 'Okta SCIM' in module.fail_kwargs['msg']
        assert 'conn-1' in module.fail_kwargs['msg']
        assert stored['scim'] == []

    def test_another_connector_is_allowed(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'connector_id': 'conn-2',
        }, stored={'okta_scim': [OKTA]})
        assert module.fail_kwargs is None, module.fail_kwargs
        assert [w[:2] for w in writes] == [('POST', PATHS['scim'])]

    def test_the_other_type_disabled_on_the_connector_is_allowed(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'connector_id': 'conn-1',
        }, stored={'okta_scim': [dict(OKTA, enabled=False)]})
        assert module.fail_kwargs is None, module.fail_kwargs

    def test_enabling_on_the_connector_of_the_other_enabled_type_fails(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'okta_scim', 'enabled': True,
        }, stored={'okta_scim': [dict(OKTA, enabled=False)], 'scim': [SCIM]})
        assert writes == []
        assert 'SCIM' in module.fail_kwargs['msg']
        assert 'conn-1' in module.fail_kwargs['msg']

    def test_no_connector_means_nothing_to_share(self, monkeypatch):
        bare = dict((k, v) for k, v in OKTA.items() if k != 'connector_id')
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud',
        }, stored={'okta_scim': [bare]})
        assert module.fail_kwargs is None, module.fail_kwargs


class TestTypeChoicesComeFromTheKinds:

    def test_the_argument_spec_offers_exactly_the_kinds(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {'type': 'nope'})
        for kind in netbird_idp_sync.KINDS:
            assert kind in module.fail_kwargs['msg']


class TestPrefix:

    def test_it_goes_into_the_create_request_and_is_not_in_the_answer(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'prefix': 'jc', 'connector_id': 'c',
        })
        assert writes == [('POST', PATHS['scim'], {
            'provider': 'jumpcloud', 'prefix': 'jc', 'connector_id': 'c'})]
        assert module.exit_kwargs['integration'].get('prefix') == ''

    def test_a_rerun_with_the_prefix_is_no_change(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'prefix': 'jc',
        }, stored={'scim': [dict(SCIM, prefix='jc')]})
        assert writes == []
        assert module.exit_kwargs['changed'] is False


class TestServerWithoutTheApi:

    @pytest.mark.parametrize('params', [
        {'type': 'scim', 'integration_id': 5, 'state': 'absent'},
        {'type': 'okta_scim', 'integration_id': 5, 'enabled': False},
        {'type': 'scim', 'provider': 'jumpcloud', 'state': 'absent'},
    ])
    def test_it_fails_and_says_the_api_is_not_there(self, monkeypatch, params):
        module, writes, stored = run_module(monkeypatch, params, no_api=True)
        assert module.exit_kwargs is None
        assert module.fail_kwargs['status_code'] == 404
        assert 'not available' in module.fail_kwargs['msg']

    def test_a_missing_integration_on_a_server_with_the_api_is_still_no_change(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'integration_id': 5, 'state': 'absent',
        }, stored={'scim': [SCIM]})
        assert module.fail_kwargs is None, module.fail_kwargs
        assert module.exit_kwargs['changed'] is False
        assert module.requests == [('GET', PATHS['scim'] + '/5'), ('GET', PATHS['scim'])]


class TestNewTokenForARemoval:

    def test_it_fails_before_any_request(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'regenerate_token': True,
            'state': 'absent',
        }, stored={'scim': [SCIM]})
        assert module.requests == []
        assert 'regenerate_token' in module.fail_kwargs['msg']
        assert len(stored['scim']) == 1


class TestCheckModeCreateLeavesOutThePrefix:

    def test_the_prefix_is_not_echoed(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'prefix': 'jc', 'connector_id': 'c',
        }, check_mode=True)
        integration = module.exit_kwargs['integration']
        assert 'prefix' not in integration
        assert integration['provider'] == 'jumpcloud'


class TestTypeOptionsComeFromTheKinds:

    def test_every_create_only_option_is_checked_against_the_other_type(self):
        declared = set()
        for spec in netbird_idp_sync.KINDS.values():
            declared |= set(spec['create_only'])
        assert set(netbird_idp_sync.TYPE_OPTIONS) == declared
        assert set(netbird_idp_sync.options_of('scim')) == set(netbird_idp_sync.KINDS['scim']['create_only'])


class TestConnectionLostAfterTheCreate:

    def test_the_failure_still_carries_the_created_integration_and_its_token(self, monkeypatch):
        from ansible_collections.community.ansible_netbird.plugins.module_utils.netbird_api import (
            NetBirdConnectionError,
        )

        real = NetBirdAPI.update_idp_sync

        def lost(self, kind, integration_id, data):
            raise NetBirdConnectionError('the connection was lost', status_code=-1)

        monkeypatch.setattr(NetBirdAPI, 'update_idp_sync', lost)
        try:
            module, writes, stored = run_module(monkeypatch, {
                'type': 'scim', 'provider': 'jumpcloud', 'connector_id': 'conn-1',
                'enabled': False,
            })
        finally:
            monkeypatch.setattr(NetBirdAPI, 'update_idp_sync', real)
        assert module.fail_kwargs['changed'] is True
        assert module.fail_kwargs['integration']['id'] == 99
        assert module.fail_kwargs['integration']['auth_token'] == TOKEN
        assert module.fail_kwargs['status_code'] == -1


class TestCreateThenDisableThroughTheRealClient:
    """Only open_url is replaced, so the client's own error handling runs."""

    def drive(self, monkeypatch, put_outcome):
        import io
        import json

        from ansible_collections.community.ansible_netbird.plugins.module_utils import netbird_api

        holder = {}

        class Answer:
            def __init__(self, body):
                self._body = json.dumps(body).encode()

            def getcode(self):
                return 200

            def read(self):
                return self._body

        def fake_open_url(url, method=None, data=None, **kwargs):
            if method == 'GET':
                return Answer([])
            if method == 'POST':
                return Answer(dict(json.loads(data), id=99, enabled=True, auth_token=TOKEN))
            return put_outcome(url, io)

        def module_factory(**kwargs):
            holder['module'] = ValidatedModule(dict(BASE, type='scim', provider='jumpcloud',
                                                    connector_id='conn-1', enabled=False), False, **kwargs)
            return holder['module']

        monkeypatch.setattr(netbird_idp_sync, 'AnsibleModule', module_factory)
        monkeypatch.setattr(netbird_api, 'open_url', fake_open_url)
        with pytest.raises(_Exit):
            netbird_idp_sync.main()
        return holder['module']

    def assert_created_is_reported(self, module):
        assert module.exit_kwargs is None
        assert module.fail_kwargs['changed'] is True
        assert module.fail_kwargs['integration']['id'] == 99
        assert module.fail_kwargs['integration']['auth_token'] == TOKEN
        assert 'created' in module.fail_kwargs['msg']

    def test_the_answer_to_the_disable_times_out(self, monkeypatch):
        import socket

        class Broken:
            def getcode(self):
                return 200

            def read(self):
                raise socket.timeout('The read operation timed out')

        module = self.drive(monkeypatch, lambda url, io: Broken())
        self.assert_created_is_reported(module)

    def test_the_answer_to_the_disable_is_a_compressed_body_cut_short(self, monkeypatch):
        class Truncated:
            def getcode(self):
                return 200

            def read(self):
                raise EOFError('Compressed file ended before the end-of-stream marker was reached')

        module = self.drive(monkeypatch, lambda url, io: Truncated())
        self.assert_created_is_reported(module)
        assert 'may have been applied' in module.fail_kwargs['msg']

    def test_the_disable_answers_500_and_its_body_times_out(self, monkeypatch):
        import socket
        from urllib.error import HTTPError

        def outcome(url, io):
            class BrokenBody(io.BytesIO):
                def read(self, *args, **kwargs):
                    raise socket.timeout('The read operation timed out')
            raise HTTPError(url, 500, 'Internal Server Error', {}, BrokenBody())

        module = self.drive(monkeypatch, outcome)
        self.assert_created_is_reported(module)
        assert module.fail_kwargs['status_code'] == 500


UNUSABLE = [None, '', 'ok', [], {}]


class TestAWriteAnsweredWithoutTheIntegration:
    """The server took the write; its answer does not say what it holds now."""

    @pytest.mark.parametrize('answer', UNUSABLE + [{'auth_token': ''}, {'auth_token': None}, {'id': SCIM['id']}])
    def test_a_token_answer_without_a_token_fails_and_says_it_may_be_replaced(self, monkeypatch, answer):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'regenerate_token': True,
        }, stored={'scim': [SCIM]}, answers={'token': answer})
        assert module.exit_kwargs is None
        assert module.fail_kwargs['changed'] is True
        assert module.fail_kwargs['integration']['id'] == SCIM['id']
        assert 'token' in module.fail_kwargs['msg']
        assert 'regenerate_token' in module.fail_kwargs['msg']

    @pytest.mark.parametrize('answer', UNUSABLE)
    def test_after_an_update_the_token_failure_keeps_the_update(self, monkeypatch, answer):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'enabled': False, 'regenerate_token': True,
        }, stored={'scim': [SCIM]}, answers={'token': answer})
        assert module.fail_kwargs['changed'] is True
        assert module.fail_kwargs['integration']['enabled'] is False

    @pytest.mark.parametrize('answer', UNUSABLE)
    def test_a_disable_answer_without_the_integration_keeps_the_created_one(self, monkeypatch, answer):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'connector_id': 'conn-1', 'enabled': False,
        }, answers={'update': answer})
        assert module.exit_kwargs is None
        assert module.fail_kwargs['changed'] is True
        assert module.fail_kwargs['integration']['id'] == 99
        assert module.fail_kwargs['integration']['auth_token'] == TOKEN
        assert 'created' in module.fail_kwargs['msg']

    @pytest.mark.parametrize('answer', UNUSABLE)
    def test_an_update_answer_without_the_integration_fails_as_changed(self, monkeypatch, answer):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'enabled': False,
        }, stored={'scim': [SCIM]}, answers={'update': answer})
        assert module.exit_kwargs is None
        assert module.fail_kwargs['changed'] is True
        assert module.fail_kwargs['integration']['id'] == SCIM['id']
        assert stored['scim'][0]['enabled'] is False

    @pytest.mark.parametrize('answer', UNUSABLE + [{'auth_token': TOKEN}])
    def test_a_create_answer_without_the_integration_fails_as_changed(self, monkeypatch, answer):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'connector_id': 'conn-1', 'enabled': False,
        }, answers={'create': answer})
        assert module.exit_kwargs is None
        assert module.fail_kwargs['changed'] is True
        assert 'created' in module.fail_kwargs['msg']
        assert [w[0] for w in writes] == ['POST']

    def test_a_create_answer_with_only_the_token_keeps_the_token(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'connector_id': 'conn-1',
        }, answers={'create': {'auth_token': TOKEN}})
        assert module.fail_kwargs['changed'] is True
        assert module.fail_kwargs['integration']['auth_token'] == TOKEN

    def test_a_create_answer_without_the_token_fails_and_keeps_the_id(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'connector_id': 'conn-1',
        }, answers={'create': {'id': 99, 'enabled': True}})
        assert module.exit_kwargs is None
        assert module.fail_kwargs['changed'] is True
        assert module.fail_kwargs['integration']['id'] == 99
        assert 'regenerate_token' in module.fail_kwargs['msg']

    def test_a_masked_token_in_a_bad_disable_answer_does_not_replace_the_real_one(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'connector_id': 'conn-1', 'enabled': False,
        }, answers={'update': {'auth_token': 'nbs_abc' + '*' * 33, 'enabled': False}})
        assert module.fail_kwargs['integration']['auth_token'] == TOKEN
        assert module.fail_kwargs['integration']['id'] == 99


class TestTheAnswerToAWriteIsLost:
    """The request went out and may have been applied; the task must say so."""

    def test_an_update(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'enabled': False,
        }, stored={'scim': [SCIM]}, lost='PUT')
        assert module.exit_kwargs is None
        assert module.fail_kwargs['changed'] is True
        assert module.fail_kwargs['integration']['id'] == SCIM['id']
        assert 'may have been applied' in module.fail_kwargs['msg']

    def test_a_removal(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'state': 'absent',
        }, stored={'scim': [SCIM]}, lost='DELETE')
        assert module.fail_kwargs['changed'] is True
        assert module.fail_kwargs['integration']['id'] == SCIM['id']

    def test_a_create(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'connector_id': 'conn-1',
        }, lost='POST')
        assert module.fail_kwargs['changed'] is True
        assert 'may have been applied' in module.fail_kwargs['msg']

    def test_a_refused_update_that_does_not_disable_is_not_a_change(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'group_prefixes': ['ops-'],
        }, stored={'scim': [SCIM]}, put_error=(404, 'could not update the integration'))
        assert module.fail_kwargs['changed'] is False
        assert module.fail_kwargs['status_code'] == 404
        assert 'may have been applied' not in module.fail_kwargs['msg']


class TestAWriteTheServerFailsAfterItChangedSomething:
    """NetBird does part of these writes before the step that can fail."""

    def test_a_failed_disable_may_have_released_the_users_and_groups(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'enabled': False,
        }, stored={'scim': [SCIM]}, put_error=(500, 'boom'))
        assert module.fail_kwargs['changed'] is True
        assert module.fail_kwargs['status_code'] == 500
        assert 'boom' in module.fail_kwargs['msg']
        assert 'users and groups' in module.fail_kwargs['msg']
        assert module.fail_kwargs['integration']['id'] == SCIM['id']

    def test_a_refused_disable_is_not_a_change(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'enabled': False,
        }, stored={'scim': [SCIM]}, put_error=(401, 'no'))
        assert module.fail_kwargs['changed'] is False
        assert 'users and groups' not in module.fail_kwargs['msg']

    def test_a_failed_create_may_have_left_a_service_user(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'connector_id': 'conn-1',
        }, create_error=(500, 'db down'))
        assert module.fail_kwargs['changed'] is True
        assert module.fail_kwargs['status_code'] == 500
        assert 'db down' in module.fail_kwargs['msg']
        assert 'service user' in module.fail_kwargs['msg']

    def test_a_refused_create_is_not_a_change(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'connector_id': 'conn-1',
        }, create_error=(400, 'prefix is required'))
        assert module.fail_kwargs['changed'] is False
        assert 'service user' not in module.fail_kwargs['msg']


class TestWhichFailuresComeAfterTheServerChangedSomething:
    """NetBird refuses with 400, 401, 403 and 404 'integration not found' first."""

    DISABLE = {'type': 'scim', 'provider': 'jumpcloud', 'enabled': False}
    CREATE = {'type': 'scim', 'provider': 'jumpcloud', 'connector_id': 'conn-1'}
    ABSENT = {'type': 'scim', 'provider': 'jumpcloud', 'state': 'absent'}

    @pytest.mark.parametrize('error', [
        (404, 'could not update the integration'),
        (422, 'failed to connect to IdP: timeout'),
        (502, 'Bad Gateway'),
    ])
    def test_a_disable_that_fails_after_the_cleanup_is_a_change(self, monkeypatch, error):
        module, writes, stored = run_module(monkeypatch, self.DISABLE, stored={'scim': [SCIM]}, put_error=error)
        assert module.fail_kwargs['changed'] is True
        assert module.fail_kwargs['status_code'] == error[0]
        assert error[1] in module.fail_kwargs['msg']
        assert 'users and groups' in module.fail_kwargs['msg']

    @pytest.mark.parametrize('error', [
        (401, 'token invalid'), (404, 'integration not found'), (429, 'too many requests'),
    ])
    def test_a_disable_refused_before_the_cleanup_is_no_change(self, monkeypatch, error):
        module, writes, stored = run_module(monkeypatch, self.DISABLE, stored={'scim': [SCIM]}, put_error=error)
        assert module.fail_kwargs['changed'] is False
        assert module.fail_kwargs['status_code'] == error[0]
        assert 'users and groups' not in module.fail_kwargs['msg']

    # The cleanup checks permissions and values again after it changed
    # groups and users, and answers with the same statuses as the handler.
    @pytest.mark.parametrize('error', [(400, 'group name is invalid'), (403, 'permission denied')])
    def test_a_disable_answered_400_or_403_may_have_released(self, monkeypatch, error):
        module, writes, stored = run_module(monkeypatch, self.DISABLE, stored={'scim': [SCIM]}, put_error=error)
        assert module.fail_kwargs['changed'] is True
        assert module.fail_kwargs['status_code'] == error[0]
        assert 'users and groups' in module.fail_kwargs['msg']
        assert 'does not say which' in module.fail_kwargs['msg']

    @pytest.mark.parametrize('error', [(400, 'bad prefix'), (403, 'permission denied')])
    def test_an_update_that_does_not_disable_is_still_refused_by_them(self, monkeypatch, error):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'group_prefixes': ['new-'],
        }, stored={'scim': [SCIM]}, put_error=error)
        assert module.fail_kwargs['changed'] is False
        assert 'users and groups' not in module.fail_kwargs['msg']

    def test_a_create_that_fails_after_the_service_user_is_a_change(self, monkeypatch):
        module, writes, stored = run_module(
            monkeypatch, self.CREATE, create_error=(422, 'failed to initialize IdP: boom'))
        assert module.fail_kwargs['changed'] is True
        assert module.fail_kwargs['status_code'] == 422
        assert 'service user' in module.fail_kwargs['msg']

    def test_a_removal_that_fails_with_another_4xx_is_read_back(self, monkeypatch):
        module, writes, stored = run_module(
            monkeypatch, self.ABSENT, stored={'scim': [SCIM]}, delete_error=(422, 'failed'), delete_keeps=True)
        assert module.fail_kwargs['changed'] is True
        assert 'is still there' in module.fail_kwargs['msg']
        assert 'users and groups' in module.fail_kwargs['msg']

    def test_a_removal_refused_as_not_found_is_no_change(self, monkeypatch):
        module, writes, stored = run_module(
            monkeypatch, self.ABSENT, stored={'scim': [SCIM]}, delete_error=(404, 'integration not found'),
            delete_keeps=True)
        assert module.fail_kwargs['changed'] is False


class TestARemovalWhoseAnswerIsLostIsReadBack:

    def test_it_says_the_integration_was_removed(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'state': 'absent',
        }, stored={'scim': [SCIM]}, lost='DELETE')
        assert module.requests[-2:] == [('GET', '%s/%s' % (PATHS['scim'], SCIM['id'])), ('GET', PATHS['scim'])]
        assert module.fail_kwargs['changed'] is True
        assert module.fail_kwargs['status_code'] == -1
        assert 'was removed' in module.fail_kwargs['msg']
        assert 'may have been applied' in module.fail_kwargs['msg']

    def test_a_lost_disable_keeps_its_note_and_counts_as_changed(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'enabled': False,
        }, stored={'scim': [SCIM]}, lost='PUT')
        assert module.fail_kwargs['changed'] is True
        assert 'users and groups' in module.fail_kwargs['msg']


class TestAWriteThatWasNeverSent:
    """No connection, no change: nothing reached the server."""

    NEVER = [
        NetBirdConnectionError('Failed to connect to API: Connection refused', status_code=-1),
        NetBirdSSLError('SSL error: certificate verify failed', status_code=-1),
    ]

    @pytest.mark.parametrize('error', NEVER)
    @pytest.mark.parametrize('params, stored', [
        ({'type': 'scim', 'provider': 'jumpcloud', 'connector_id': 'conn-1'}, None),
        ({'type': 'scim', 'provider': 'jumpcloud', 'enabled': False}, {'scim': [SCIM]}),
        ({'type': 'scim', 'provider': 'jumpcloud', 'state': 'absent'}, {'scim': [SCIM]}),
    ])
    def test_it_is_no_change_and_claims_no_side_effect(self, monkeypatch, error, params, stored):
        module, writes, left = run_module(monkeypatch, params, stored=stored, unsent=error)
        assert module.exit_kwargs is None
        assert module.fail_kwargs['changed'] is False
        assert module.fail_kwargs['status_code'] == -1
        assert 'service user' not in module.fail_kwargs['msg']
        assert 'users and groups' not in module.fail_kwargs['msg']
        assert [r[0] for r in module.requests].count('GET') == len(module.requests) - 1


class TestACreateAnsweredWithoutTheTokenIsStillDisabled:

    def test_the_disable_is_sent_and_the_missing_token_reported(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'connector_id': 'conn-1', 'enabled': False,
        }, answers={'create': {'id': 99, 'enabled': True}})
        assert [w[0] for w in writes] == ['POST', 'PUT']
        assert stored['scim'][0]['enabled'] is False
        assert module.exit_kwargs is None
        assert module.fail_kwargs['changed'] is True
        assert module.fail_kwargs['integration']['id'] == 99
        assert module.fail_kwargs['integration']['enabled'] is False
        assert 'auth_token' in module.fail_kwargs['msg']
        assert 'regenerate_token' in module.fail_kwargs['msg']

    def test_a_disable_answer_without_the_id_still_shows_it_disabled(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'connector_id': 'conn-1', 'enabled': False,
        }, answers={'update': {'enabled': False, 'auth_token': 'nbs_abc' + '*' * 33}})
        assert module.fail_kwargs['integration']['enabled'] is False
        assert module.fail_kwargs['integration']['id'] == 99
        assert module.fail_kwargs['integration']['auth_token'] == TOKEN


class TestARemovalThatFailsOnTheServer:
    """The server removes the integration first and can still fail after it."""

    ABSENT = {'type': 'scim', 'provider': 'jumpcloud', 'state': 'absent'}

    def test_gone_after_a_500_is_a_change_and_the_error_is_kept(self, monkeypatch):
        module, writes, stored = run_module(
            monkeypatch, self.ABSENT, stored={'scim': [SCIM]}, delete_error=(500, 'store cleanup failed'))
        assert module.exit_kwargs is None
        assert module.fail_kwargs['changed'] is True
        assert module.fail_kwargs['status_code'] == 500
        assert 'store cleanup failed' in module.fail_kwargs['msg']
        assert 'was removed' in module.fail_kwargs['msg']
        assert module.fail_kwargs['integration']['id'] == SCIM['id']
        assert module.requests[-2:] == [('GET', '%s/%s' % (PATHS['scim'], SCIM['id'])), ('GET', PATHS['scim'])]

    def test_still_there_after_a_500_may_have_released_the_users_and_groups(self, monkeypatch):
        module, writes, stored = run_module(
            monkeypatch, self.ABSENT, stored={'scim': [SCIM]}, delete_error=(500, 'boom'), delete_keeps=True)
        assert module.fail_kwargs['changed'] is True
        assert module.fail_kwargs['status_code'] == 500
        assert 'was removed' not in module.fail_kwargs['msg']
        assert 'is still there' in module.fail_kwargs['msg']
        assert 'users and groups' in module.fail_kwargs['msg']

    @pytest.mark.parametrize('readback', [(-1, 'connection lost'), (500, 'boom again')])
    def test_a_read_back_that_fails_leaves_it_unknown_and_counts_as_a_change(self, monkeypatch, readback):
        module, writes, stored = run_module(
            monkeypatch, self.ABSENT, stored={'scim': [SCIM]}, delete_error=(500, 'store cleanup failed'),
            readback_error=readback)
        assert module.fail_kwargs['changed'] is True
        assert module.fail_kwargs['status_code'] == 500
        assert 'store cleanup failed' in module.fail_kwargs['msg']
        assert 'may have been removed' in module.fail_kwargs['msg']
        assert module.fail_kwargs['integration']['id'] == SCIM['id']

    def test_a_refusal_is_not_read_back(self, monkeypatch):
        module, writes, stored = run_module(
            monkeypatch, self.ABSENT, stored={'scim': [SCIM]}, delete_error=(401, 'no'), delete_keeps=True)
        assert module.fail_kwargs['changed'] is False
        assert module.requests[-1][0] == 'DELETE'

    @pytest.mark.parametrize('error', [(400, 'group name is invalid'), (403, 'permission denied')])
    def test_a_400_or_403_is_read_back_and_may_have_released(self, monkeypatch, error):
        module, writes, stored = run_module(
            monkeypatch, self.ABSENT, stored={'scim': [SCIM]}, delete_error=error, delete_keeps=True)
        assert module.fail_kwargs['changed'] is True
        assert module.fail_kwargs['status_code'] == error[0]
        assert 'is still there' in module.fail_kwargs['msg']
        assert 'users and groups' in module.fail_kwargs['msg']
        assert module.requests[-1][0] == 'GET'


class TestATokenAnswerLostSaysWhatWasDone:

    def test_without_an_update_it_does_not_claim_one(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'regenerate_token': True,
        }, stored={'scim': [SCIM]}, lost='TOKEN')
        assert [w[0] for w in writes] == ['POST']
        assert module.fail_kwargs['changed'] is True
        assert 'was updated' not in module.fail_kwargs['msg']
        assert 'may have been applied' in module.fail_kwargs['msg']

    def test_after_an_update_it_says_so(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'enabled': False, 'regenerate_token': True,
        }, stored={'scim': [SCIM]}, lost='TOKEN')
        assert 'was updated' in module.fail_kwargs['msg']
        assert module.fail_kwargs['integration']['enabled'] is False

    def test_a_disable_answer_with_an_empty_id_keeps_the_known_id(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'connector_id': 'conn-1', 'enabled': False,
        }, answers={'update': {'id': None, 'enabled': False}})
        assert module.fail_kwargs['integration']['id'] == 99
        assert module.fail_kwargs['integration']['enabled'] is False
        assert module.fail_kwargs['integration']['auth_token'] == TOKEN


MALFORMED_LISTS = [None, '', 'ok', {}, {'id': 1}, [None], ['x']]


class TestAReadThatDoesNotSayWhatExists:
    """No write may follow a read that cannot be trusted."""

    @pytest.mark.parametrize('answer', MALFORMED_LISTS)
    def test_a_malformed_list_stops_a_create(self, monkeypatch, answer):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'connector_id': 'conn-1',
        }, reads={PATHS['scim']: answer})
        assert writes == []
        assert module.exit_kwargs is None
        assert 'changed' not in module.fail_kwargs or module.fail_kwargs['changed'] is False
        assert 'list' in module.fail_kwargs['msg']

    @pytest.mark.parametrize('answer', MALFORMED_LISTS)
    def test_a_malformed_list_of_the_other_type_stops_a_create(self, monkeypatch, answer):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'connector_id': 'conn-1',
        }, reads={PATHS['okta_scim']: answer})
        assert writes == []
        assert module.exit_kwargs is None

    @pytest.mark.parametrize('answer', MALFORMED_LISTS)
    def test_a_malformed_list_stops_an_enable(self, monkeypatch, answer):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'integration_id': 1, 'enabled': True,
        }, stored={'scim': [dict(SCIM, enabled=False)]}, reads={PATHS['scim']: answer})
        assert writes == []
        assert module.exit_kwargs is None

    @pytest.mark.parametrize('answer', [None, '', 'ok', [], {}, {'enabled': True}, {'id': 2, 'provider': 'jumpcloud'}])
    def test_a_lookup_by_id_must_answer_with_that_integration(self, monkeypatch, answer):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'integration_id': 1, 'provider': 'jumpcloud', 'connector_id': 'conn-1',
            'enabled': False,
        }, stored={'scim': [SCIM]}, reads={'%s/1' % PATHS['scim']: answer})
        assert writes == []
        assert module.exit_kwargs is None
        assert 'integration 1' in module.fail_kwargs['msg']

    def test_an_empty_list_is_a_valid_answer(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'connector_id': 'conn-1',
        }, reads={PATHS['scim']: [], PATHS['okta_scim']: []})
        assert module.fail_kwargs is None
        assert [w[0] for w in writes] == ['POST']


class TestAServerErrorAfterAWriteWasSent:
    """A proxy can answer 502 or 504 after NetBird carried the request out."""

    @pytest.mark.parametrize('status', [500, 502, 504])
    def test_a_token_replacement_may_have_been_applied(self, monkeypatch, status):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'regenerate_token': True,
        }, stored={'scim': [SCIM]}, token_error=(status, 'Gateway Timeout'))
        assert module.exit_kwargs is None
        assert module.fail_kwargs['changed'] is True
        assert module.fail_kwargs['status_code'] == status
        assert 'Gateway Timeout' in module.fail_kwargs['msg']
        assert 'may have been applied' in module.fail_kwargs['msg']
        assert 'was updated' not in module.fail_kwargs['msg']

    @pytest.mark.parametrize('error', [(403, 'permission denied'), (404, 'integration not found'),
                                       (404, 'could not update the integration')])
    def test_a_refused_token_replacement_is_no_change(self, monkeypatch, error):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'regenerate_token': True,
        }, stored={'scim': [SCIM]}, token_error=error)
        assert module.fail_kwargs['changed'] is False
        assert 'may have been applied' not in module.fail_kwargs['msg']

    @pytest.mark.parametrize('status', [500, 504])
    def test_an_update_that_does_not_disable_may_have_been_applied(self, monkeypatch, status):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'group_prefixes': ['ops-'],
        }, stored={'scim': [SCIM]}, put_error=(status, 'boom'))
        assert module.fail_kwargs['changed'] is True
        assert module.fail_kwargs['status_code'] == status
        assert 'may have been applied' in module.fail_kwargs['msg']
        assert 'users and groups' not in module.fail_kwargs['msg']


class TestADisableAfterACreateWarnsLikeAnyDisable:

    def test_a_failed_disable_names_the_users_and_groups(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'connector_id': 'conn-1', 'enabled': False,
        }, put_error=(404, 'could not update the integration'))
        assert module.fail_kwargs['changed'] is True
        assert module.fail_kwargs['integration']['auth_token'] == TOKEN
        assert 'created' in module.fail_kwargs['msg']
        assert 'users and groups' in module.fail_kwargs['msg']


class TestAListRowThatDoesNotSayEnough:
    """The rows decide whether a write is safe, so each must say what it is."""

    CREATE = {'type': 'scim', 'provider': 'jumpcloud', 'connector_id': 'conn-1'}

    @pytest.mark.parametrize('row', [
        {'id': 5, 'provider': 'okta'},
        {'id': 5, 'provider': 'okta', 'enabled': None},
        {'id': 5, 'provider': 'okta', 'enabled': 'true'},
        {'id': 5, 'enabled': True},
        {'id': 5, 'enabled': True, 'provider': None},
    ])
    def test_an_incomplete_scim_row_stops_a_create(self, monkeypatch, row):
        module, writes, stored = run_module(monkeypatch, self.CREATE, reads={PATHS['scim']: [row]})
        assert writes == []
        assert module.exit_kwargs is None
        assert 'list' in module.fail_kwargs['msg']

    @pytest.mark.parametrize('row', [{'id': 5}, {'id': 5, 'enabled': 1}])
    def test_an_incomplete_okta_row_stops_a_scim_create(self, monkeypatch, row):
        module, writes, stored = run_module(monkeypatch, self.CREATE, reads={PATHS['okta_scim']: [row]})
        assert writes == []
        assert module.exit_kwargs is None

    def test_an_okta_row_needs_no_provider(self, monkeypatch):
        module, writes, stored = run_module(
            monkeypatch, self.CREATE,
            reads={PATHS['okta_scim']: [{'id': 5, 'enabled': False, 'connector_id': 'conn-9'}]})
        assert module.fail_kwargs is None
        assert [w[0] for w in writes] == ['POST']


BY_ID = '%s/1' % PATHS['scim']
NOT_FOUND = {BY_ID: (404, 'integration not found')}


class TestALookupThatSaysNotFoundWhileTheListHasIt:
    """NetBird answers a lookup by id with 404 for any database error."""

    def test_absent_does_not_report_it_gone(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'integration_id': 1, 'state': 'absent',
        }, stored={'scim': [SCIM]}, read_errors=NOT_FOUND)
        assert writes == []
        assert module.exit_kwargs is None
        assert module.fail_kwargs['changed'] is False
        assert 'integration 1' in module.fail_kwargs['msg']
        assert 'list' in module.fail_kwargs['msg']

    def test_present_does_not_say_it_does_not_exist(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'integration_id': 1, 'enabled': False,
        }, stored={'scim': [SCIM]}, read_errors=NOT_FOUND)
        assert writes == []
        assert 'does not exist' not in module.fail_kwargs['msg']
        assert 'list' in module.fail_kwargs['msg']

    def test_absent_from_both_reads_is_absent(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'integration_id': 1, 'state': 'absent',
        }, stored={'scim': [dict(SCIM, id=2)]})
        assert module.fail_kwargs is None
        assert module.exit_kwargs['changed'] is False

    def test_a_failed_removal_is_not_called_removed_while_the_list_has_it(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'state': 'absent',
        }, stored={'scim': [SCIM]}, delete_error=(500, 'boom'), delete_keeps=True, read_errors=NOT_FOUND)
        assert module.fail_kwargs['changed'] is True
        assert 'was removed' not in module.fail_kwargs['msg']
        assert 'may have been removed' in module.fail_kwargs['msg']

    def test_a_failed_removal_is_removed_when_both_reads_agree(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'state': 'absent',
        }, stored={'scim': [SCIM]}, delete_error=(500, 'boom'))
        assert 'was removed' in module.fail_kwargs['msg']
        assert module.requests[-1] == ('GET', PATHS['scim'])


class TestADisableAfterACreateAnsweredWithNothing:

    @pytest.mark.parametrize('answer', [None, '', {}])
    def test_the_result_shows_it_disabled_with_its_token(self, monkeypatch, answer):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'connector_id': 'conn-1', 'enabled': False,
        }, answers={'update': answer})
        assert module.fail_kwargs['integration']['enabled'] is False
        assert module.fail_kwargs['integration']['id'] == 99
        assert module.fail_kwargs['integration']['auth_token'] == TOKEN


class TestACreateWhoseAnswerNeverCame:

    @pytest.mark.parametrize('how', [{'lost': 'POST'}, {'create_error': (504, 'Gateway Timeout')}])
    def test_it_says_the_integration_may_be_enabled_and_how_to_recover(self, monkeypatch, how):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'connector_id': 'conn-1', 'enabled': False,
        }, **how)
        assert [w[0] for w in writes] == ['POST']
        msg = module.fail_kwargs['msg']
        assert module.fail_kwargs['changed'] is True
        assert 'enabled' in msg
        assert 'token' in msg
        assert 'regenerate_token' in msg

    def test_a_refused_create_says_nothing_of_the_kind(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'connector_id': 'conn-1', 'enabled': False,
        }, create_error=(400, 'prefix is required'))
        assert module.fail_kwargs['changed'] is False
        assert 'regenerate_token' not in module.fail_kwargs['msg']


MASKED = 'nbs_abc' + '*' * 33


class TestAMaskedTokenIsNotANewToken:

    @pytest.mark.parametrize('token', [MASKED, '****', 7, ['nbs_x']])
    def test_a_rotation_answered_with_one_fails_as_changed(self, monkeypatch, token):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'regenerate_token': True,
        }, stored={'scim': [SCIM]}, answers={'token': dict(SCIM, auth_token=token)})
        assert module.exit_kwargs is None
        assert module.fail_kwargs['changed'] is True
        assert 'regenerate_token' in module.fail_kwargs['msg']

    @pytest.mark.parametrize('token', [MASKED, 7])
    def test_a_create_answered_with_one_fails_as_changed_and_is_still_disabled(self, monkeypatch, token):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'connector_id': 'conn-1', 'enabled': False,
        }, answers={'create': {'id': 99, 'enabled': True, 'provider': 'jumpcloud', 'auth_token': token}})
        assert [w[0] for w in writes] == ['POST', 'PUT']
        assert module.exit_kwargs is None
        assert module.fail_kwargs['changed'] is True
        assert module.fail_kwargs['integration']['id'] == 99
        assert 'regenerate_token' in module.fail_kwargs['msg']

    def test_a_whole_token_is_accepted(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'regenerate_token': True,
        }, stored={'scim': [SCIM]})
        assert module.fail_kwargs is None
        assert module.exit_kwargs['integration']['auth_token'] == NEW_TOKEN


class TestTheReadBackTrustsOnlyRowsItCanCompare:

    @pytest.mark.parametrize('rows', [
        [{'id': [1], 'enabled': True, 'provider': 'jumpcloud'}],
        [{'id': 2}],
        [{'id': 2, 'enabled': 'yes', 'provider': 'jumpcloud'}],
    ])
    def test_a_malformed_list_leaves_a_failed_removal_unknown(self, monkeypatch, rows):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'integration_id': 1, 'state': 'absent',
        }, stored={'scim': [SCIM]}, delete_error=(500, 'boom'),
            reads={PATHS['scim']: rows})
        assert module.fail_kwargs['changed'] is True
        assert 'was removed' not in module.fail_kwargs['msg']
        assert 'may have been removed' in module.fail_kwargs['msg']

    @pytest.mark.parametrize('bad_id', [[1], {'x': 1}, True, 1.5])
    def test_a_row_with_an_id_that_is_no_id_is_incomplete(self, monkeypatch, bad_id):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'connector_id': 'conn-1',
        }, reads={PATHS['scim']: [{'id': bad_id, 'enabled': False, 'provider': 'okta'}]})
        assert writes == []
        assert module.exit_kwargs is None


class TestAFailureResultKeepsAnIdItCanTrust:

    @pytest.mark.parametrize('bad_id', [True, [5], {'a': 1}, 1.5, 0, ''])
    def test_a_malformed_id_in_a_rejected_answer_does_not_replace_it(self, monkeypatch, bad_id):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'connector_id': 'conn-1', 'enabled': False,
        }, answers={'update': {'id': bad_id, 'enabled': False}})
        assert module.exit_kwargs is None
        assert module.fail_kwargs['integration']['id'] == 99
        assert module.fail_kwargs['integration']['enabled'] is False
        assert module.fail_kwargs['integration']['auth_token'] == TOKEN


class TestATokenMustBeUsableAsACredential:

    @pytest.mark.parametrize('token', ['   ', '\t', 'nbs_abc def', 'nbs_abc\n', ' nbs_abc', 'nbs_\x00abc'])
    def test_a_rotation_answered_with_blanks_or_control_characters_fails(self, monkeypatch, token):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'regenerate_token': True,
        }, stored={'scim': [SCIM]}, answers={'token': dict(SCIM, auth_token=token)})
        assert module.exit_kwargs is None
        assert module.fail_kwargs['changed'] is True
        assert 'regenerate_token' in module.fail_kwargs['msg']

    def test_a_create_answered_with_a_blank_token_fails_after_the_disable(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'connector_id': 'conn-1', 'enabled': False,
        }, answers={'create': {'id': 99, 'enabled': True, 'provider': 'jumpcloud', 'auth_token': '  '}})
        assert [w[0] for w in writes] == ['POST', 'PUT']
        assert module.fail_kwargs['changed'] is True


class TestAnAnswerAboutAnotherIntegrationIsNotReported:

    def test_a_create_then_disable_answered_with_another_id(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'connector_id': 'conn-1', 'enabled': False,
        }, answers={'update': {'id': 100}})
        assert module.exit_kwargs is None
        assert module.fail_kwargs['changed'] is True
        assert module.fail_kwargs['integration']['id'] == 99
        assert module.fail_kwargs['integration']['enabled'] is False
        assert module.fail_kwargs['integration']['auth_token'] == TOKEN
        assert 'integration 100 instead of 99' in module.fail_kwargs['msg']

    def test_a_create_then_disable_answered_with_the_id_alone_reports_it_disabled(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'connector_id': 'conn-1', 'enabled': False,
        }, answers={'update': {'id': 99}})
        assert module.fail_kwargs is None
        integration = module.exit_kwargs['integration']
        assert integration['enabled'] is False
        assert integration['auth_token'] == TOKEN
        assert integration['provider'] == 'jumpcloud'

    def test_a_create_then_disable_answered_as_still_enabled_fails(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'connector_id': 'conn-1', 'enabled': False,
        }, answers={'update': {'id': 99, 'enabled': True}})
        assert module.exit_kwargs is None
        assert module.fail_kwargs['changed'] is True
        assert 'still enabled' in module.fail_kwargs['msg']
        assert module.fail_kwargs['integration']['auth_token'] == TOKEN

    def test_a_disabling_answered_as_still_enabled_fails(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'enabled': False,
        }, stored={'scim': [SCIM]}, answers={'update': {'id': SCIM['id'], 'enabled': True}})
        assert module.exit_kwargs is None
        assert module.fail_kwargs['changed'] is True
        assert 'still enabled' in module.fail_kwargs['msg']
        assert module.fail_kwargs['integration']['enabled'] is True

    def test_an_enabling_answered_as_disabled_fails(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'enabled': True,
        }, stored={'scim': [dict(SCIM, enabled=False)]}, answers={'update': {'id': SCIM['id'], 'enabled': False}})
        assert module.exit_kwargs is None
        assert module.fail_kwargs['changed'] is True
        assert 'not enabled' in module.fail_kwargs['msg']

    def test_an_update_answered_with_another_id(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'group_prefixes': ['new-'],
        }, stored={'scim': [SCIM]}, answers={'update': dict(SCIM, id=SCIM['id'] + 1, group_prefixes=['other-'])})
        assert module.exit_kwargs is None
        assert module.fail_kwargs['changed'] is True
        assert module.fail_kwargs['integration']['id'] == SCIM['id']
        assert module.fail_kwargs['integration']['group_prefixes'] == ['new-']

    def test_a_rotation_answered_with_another_id(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'regenerate_token': True,
        }, stored={'scim': [SCIM]}, answers={'token': {'id': SCIM['id'] + 1, 'auth_token': NEW_TOKEN}})
        assert module.exit_kwargs is None
        assert module.fail_kwargs['changed'] is True
        assert module.fail_kwargs['integration']['id'] == SCIM['id']
        assert module.fail_kwargs['integration'].get('auth_token') != NEW_TOKEN
        assert 'regenerate_token' in module.fail_kwargs['msg']

    def test_a_rotation_answered_with_the_id_as_text_is_the_same_integration(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'regenerate_token': True,
        }, stored={'scim': [SCIM]}, answers={'token': {'id': str(SCIM['id']), 'auth_token': NEW_TOKEN}})
        assert module.fail_kwargs is None
        assert module.exit_kwargs['integration']['auth_token'] == NEW_TOKEN


class TestIdsFollowOneRule:

    @pytest.mark.parametrize('value, number', [(1, 1), ('1', 1), ('01', 1), (42, 42)])
    def test_an_id_is_its_number(self, value, number):
        assert netbird_idp_sync.id_of(value) == number

    @pytest.mark.parametrize('value', [0, -1, True, '', 'abc', '1.0', ' 1', None, 1.0, [1], '\u0661'])
    def test_anything_else_is_not_an_id(self, value):
        assert netbird_idp_sync.id_of(value) is None
        assert not netbird_idp_sync.same_id(value, value)

    def test_a_row_whose_id_is_text_still_contradicts_a_404(self, monkeypatch):
        row = dict(SCIM, id='0%d' % SCIM['id'])
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'integration_id': SCIM['id'], 'state': 'absent',
        }, stored={'scim': [SCIM]},
            read_errors={'%s/%d' % (PATHS['scim'], SCIM['id']): (404, 'integration not found')},
            reads={PATHS['scim']: [row]})
        assert module.exit_kwargs is None
        assert writes == []
        assert 'run the task again' in module.fail_kwargs['msg']


class TestATokenHasTheFormNetBirdGivesIt:

    @pytest.mark.parametrize('token', ['not-a-token', 'nbs_', 'nbs_abc-def', 'NBS_abc', 'abc', 'nbs_ab\u00e9'])
    def test_a_rotation_answered_with_something_else_fails_as_changed(self, monkeypatch, token):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'scim', 'provider': 'jumpcloud', 'regenerate_token': True,
        }, stored={'scim': [SCIM]}, answers={'token': dict(SCIM, auth_token=token)})
        assert module.exit_kwargs is None
        assert module.fail_kwargs['changed'] is True
        assert 'regenerate_token' in module.fail_kwargs['msg']

    def test_a_token_of_the_form_is_whole(self):
        assert netbird_idp_sync.whole_token(TOKEN)
        assert netbird_idp_sync.whole_token('nbs_' + 'aZ09' * 9)
