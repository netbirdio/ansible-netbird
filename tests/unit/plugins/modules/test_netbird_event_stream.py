# -*- coding: utf-8 -*-
# Copyright: (c) 2026, Community
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Unit tests for the netbird_event_stream module.

An integration has no name and the server keeps one per platform, so it is
addressed by ``integration_id`` or by ``platform``. The API masks secret config
values on read -- as ``****``, or inside the generic_http headers JSON -- so
those are never compared, never sent back and never reported.

The module runs through ``main()`` with the real argument spec; only the API
client is faked, so no request is made.
"""

from __future__ import absolute_import, division, print_function
__metaclass__ = type

import json

import pytest
from ansible.module_utils.common.arg_spec import ArgumentSpecValidator

from ansible_collections.community.ansible_netbird.plugins.module_utils.netbird_api import NetBirdAPIError
from ansible_collections.community.ansible_netbird.plugins.modules import netbird_event_stream


SECRET = 'Bearer s3cr3t-token-value'

EXISTING = {
    'id': 7,
    'account_id': 'acc_1',
    'enabled': True,
    'platform': 'generic_http',
    'created_at': '2026-01-01T00:00:00Z',
    'updated_at': '2026-01-01T00:00:00Z',
    'config': {'url': 'https://events.invalid/', 'auth_header': '****', 'body_template': '{}'},
}

MASKED_HEADERS = '{"Authorization":"Bearer ****","X-Source":"****"}'
WITH_HEADERS = dict(EXISTING, config={'url': 'https://events.invalid/', 'headers': MASKED_HEADERS})

BASE_PARAMS = {
    'api_url': 'https://api.example.test',
    'api_token': 'token',
    'validate_certs': True,
    'timeout': 30,
}


class _Exit(Exception):
    pass


class ValidatedModule:
    """Stands in for AnsibleModule, validating params against the real spec."""

    def __init__(self, params, argument_spec, **kwargs):
        self.check_mode = kwargs.get('_check_mode', False)
        self.exit_kwargs = None
        self.fail_kwargs = None
        self._result = ArgumentSpecValidator(argument_spec).validate(params)
        self.params = self._result.validated_parameters
        self.required_one_of = kwargs.get('required_one_of')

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


def run_module(monkeypatch, params, existing=None, check_mode=False, list_error=None, get_error=None):
    """Drive netbird_event_stream.main(), returning ``(module, calls)``.

    ``existing`` is the list of integrations the API holds.
    """
    existing = [] if existing is None else existing
    calls = []
    holder = {}

    def module_factory(**kwargs):
        holder['module'] = ValidatedModule(dict(BASE_PARAMS, **params), **kwargs)
        holder['module'].check_mode = check_mode
        holder['module'].fail_on_invalid_params()
        return holder['module']

    class FakeAPI:
        def __init__(self, *args, **kwargs):
            self.module = holder['module']

        def list_event_streams(self):
            if list_error:
                raise list_error
            return [dict(i) for i in existing], 200

        def get_event_stream(self, integration_id):
            if get_error:
                raise get_error
            for i in existing:
                if i['id'] == integration_id:
                    return dict(i), 200
            raise NetBirdAPIError('not found', status_code=404)

        def create_event_stream(self, data):
            calls.append(('create', json.loads(json.dumps(data))))
            # The spec says POST may ignore ``enabled``; model a server that does.
            return dict(data, id=99, enabled=True), 200

        def update_event_stream(self, integration_id, data):
            calls.append(('update', integration_id, json.loads(json.dumps(data))))
            return dict(data, id=integration_id), 200

        def delete_event_stream(self, integration_id):
            calls.append(('delete', integration_id))
            return {}, 200

    monkeypatch.setattr(netbird_event_stream, 'AnsibleModule', module_factory)
    monkeypatch.setattr(netbird_event_stream, 'NetBirdAPI', FakeAPI)

    with pytest.raises(_Exit):
        netbird_event_stream.main()

    return holder['module'], calls


class TestCreate:

    def test_creates_when_nothing_matches(self, monkeypatch):
        module, calls = run_module(monkeypatch, {
            'platform': 'generic_http',
            'config': {'url': 'https://events.invalid/'},
            'secret_config': {'auth_header': SECRET},
        })
        assert module.fail_kwargs is None, module.fail_kwargs
        assert calls == [('create', {
            'platform': 'generic_http',
            'enabled': True,
            'config': {'url': 'https://events.invalid/', 'auth_header': SECRET},
        })]
        assert module.exit_kwargs['changed'] is True

    def test_another_platform_does_not_match(self, monkeypatch):
        module, calls = run_module(monkeypatch, {
            'platform': 'datadog',
            'config': {'api_url': 'https://api.datadoghq.eu'},
        }, existing=[EXISTING])
        assert [c[0] for c in calls] == ['create']

    def test_creation_needs_a_platform_and_config(self, monkeypatch):
        module, calls = run_module(monkeypatch, {'platform': 'generic_http'})
        assert calls == []
        assert 'config' in module.fail_kwargs['msg']

    def test_enabled_false_is_applied_when_the_api_ignores_it_on_create(self, monkeypatch):
        """The spec says POST may ignore ``enabled``; the module follows up."""
        module, calls = run_module(monkeypatch, {
            'platform': 'generic_http',
            'enabled': False,
            'config': {'url': 'https://events.invalid/'},
        })
        assert [c[0] for c in calls] == ['create', 'update']
        assert calls[1][1:] == (99, {'platform': 'generic_http', 'enabled': False})


class TestIdempotence:

    def test_matching_integration_is_no_change(self, monkeypatch):
        module, calls = run_module(monkeypatch, {
            'platform': 'generic_http',
            'enabled': True,
            'config': {'url': 'https://events.invalid/', 'body_template': '{}'},
        }, existing=[EXISTING])
        assert calls == []
        assert module.exit_kwargs['changed'] is False
        assert module.exit_kwargs['integration']['id'] == 7

    def test_a_masked_secret_does_not_cause_a_change(self, monkeypatch):
        """The API returns '****' for the secret; supplying it must not diff."""
        module, calls = run_module(monkeypatch, {
            'platform': 'generic_http',
            'config': {'url': 'https://events.invalid/'},
            'secret_config': {'auth_header': SECRET},
        }, existing=[EXISTING])
        assert calls == []
        assert module.exit_kwargs['changed'] is False

    def test_a_masked_value_given_in_config_is_not_compared(self, monkeypatch):
        module, calls = run_module(monkeypatch, {
            'integration_id': 7,
            'config': {'auth_header': 'whatever'},
        }, existing=[EXISTING])
        assert calls == []
        assert module.exit_kwargs['changed'] is False

    def test_masked_headers_with_the_same_names_are_no_change(self, monkeypatch):
        """Header values come back masked inside the JSON; the names still match."""
        module, calls = run_module(monkeypatch, {
            'platform': 'generic_http',
            'config': {
                'url': 'https://events.invalid/',
                'headers': json.dumps({'X-Source': 'ansible', 'Authorization': SECRET}),
            },
        }, existing=[WITH_HEADERS])
        assert calls == []
        assert module.exit_kwargs['changed'] is False

    def test_a_masked_value_that_is_not_json_is_not_compared(self, monkeypatch):
        existing = dict(EXISTING, config={'url': 'https://events.invalid/', 'auth_header': 'Bearer ****'})
        module, calls = run_module(monkeypatch, {
            'platform': 'generic_http',
            'config': {'auth_header': 'Bearer other'},
        }, existing=[existing])
        assert calls == []


class TestUpdate:

    def test_another_url_updates_the_platforms_integration(self, monkeypatch):
        """One integration per platform: a new url is an update, not a create."""
        module, calls = run_module(monkeypatch, {
            'platform': 'generic_http',
            'config': {'url': 'https://other.invalid/'},
        }, existing=[EXISTING])
        assert calls == [('update', 7, {
            'platform': 'generic_http',
            'enabled': True,
            'config': {'url': 'https://other.invalid/'},
        })]

    def test_a_url_that_contains_the_mask_text_is_still_compared(self, monkeypatch):
        """The API never masks url, so '****' in one is part of the address."""
        existing = dict(EXISTING, config={'url': 'https://events.invalid/****'})
        module, calls = run_module(monkeypatch, {
            'platform': 'generic_http',
            'config': {'url': 'https://events.invalid/events'},
        }, existing=[existing])
        assert [c[0] for c in calls] == ['update']
        assert calls[0][2]['config'] == {'url': 'https://events.invalid/events'}

    def test_another_header_name_updates(self, monkeypatch):
        headers = json.dumps({'X-Other': 'ansible'})
        module, calls = run_module(monkeypatch, {
            'platform': 'generic_http',
            'config': {'headers': headers},
        }, existing=[WITH_HEADERS])
        assert calls == [('update', 7, {
            'platform': 'generic_http',
            'enabled': True,
            'config': {'headers': headers},
        })]

    def test_masked_values_are_never_sent_back(self, monkeypatch):
        """An update the task states no config for sends none: the server keeps it."""
        module, calls = run_module(monkeypatch, {'integration_id': 7, 'enabled': False}, existing=[WITH_HEADERS])
        assert calls == [('update', 7, {'platform': 'generic_http', 'enabled': False})]
        assert '****' not in json.dumps(calls)

    def test_only_stated_config_keys_are_sent(self, monkeypatch):
        module, calls = run_module(monkeypatch, {
            'platform': 'generic_http',
            'config': {'url': 'https://other.invalid/'},
        }, existing=[WITH_HEADERS])
        assert calls[0][2]['config'] == {'url': 'https://other.invalid/'}

    def test_a_changed_returned_field_updates_and_keeps_the_rest(self, monkeypatch):
        module, calls = run_module(monkeypatch, {
            'platform': 'generic_http',
            'config': {'url': 'https://events.invalid/', 'body_template': '{"a": 1}'},
        }, existing=[EXISTING])
        assert calls == [('update', 7, {
            'platform': 'generic_http',
            'enabled': True,
            'config': {'url': 'https://events.invalid/', 'body_template': '{"a": 1}'},
        })]
        assert module.exit_kwargs['changed'] is True

    def test_enabled_change_updates(self, monkeypatch):
        module, calls = run_module(monkeypatch, {'integration_id': 7, 'enabled': False}, existing=[EXISTING])
        assert calls == [('update', 7, {'platform': 'generic_http', 'enabled': False})]

    def test_the_secret_rides_along_when_an_update_happens(self, monkeypatch):
        module, calls = run_module(monkeypatch, {
            'integration_id': 7,
            'enabled': False,
            'secret_config': {'auth_header': SECRET},
        }, existing=[EXISTING])
        assert calls[0][2]['config']['auth_header'] == SECRET
        assert SECRET not in json.dumps(module.exit_kwargs)

    def test_the_platform_cannot_be_changed(self, monkeypatch):
        module, calls = run_module(monkeypatch, {'integration_id': 7, 'platform': 'datadog'}, existing=[EXISTING])
        assert calls == []
        assert 'platform' in module.fail_kwargs['msg']


class TestAbsent:

    def test_deletes_a_matching_integration(self, monkeypatch):
        module, calls = run_module(monkeypatch, {
            'state': 'absent',
            'platform': 'generic_http',
            'config': {'url': 'https://events.invalid/'},
        }, existing=[EXISTING])
        assert calls == [('delete', 7)]
        assert module.exit_kwargs['changed'] is True

    def test_deletes_by_id(self, monkeypatch):
        module, calls = run_module(monkeypatch, {'state': 'absent', 'integration_id': 7}, existing=[EXISTING])
        assert calls == [('delete', 7)]

    def test_already_missing_is_no_change(self, monkeypatch):
        module, calls = run_module(monkeypatch, {
            'state': 'absent',
            'platform': 'datadog',
        }, existing=[EXISTING])
        assert calls == []
        assert module.exit_kwargs['changed'] is False

    def test_missing_id_is_no_change(self, monkeypatch):
        module, calls = run_module(monkeypatch, {'state': 'absent', 'integration_id': 123}, existing=[EXISTING])
        assert calls == []
        assert module.exit_kwargs['changed'] is False


class TestAmbiguity:

    def test_two_matches_fail_rather_than_pick_one(self, monkeypatch):
        twin = dict(EXISTING, id=8)
        module, calls = run_module(monkeypatch, {
            'platform': 'generic_http',
            'config': {'url': 'https://events.invalid/'},
        }, existing=[EXISTING, twin])
        assert calls == []
        assert '2' in module.fail_kwargs['msg']
        assert 'integration_id' in module.fail_kwargs['msg']

    def test_two_matches_fail_on_delete_too(self, monkeypatch):
        twin = dict(EXISTING, id=8)
        module, calls = run_module(monkeypatch, {
            'state': 'absent',
            'platform': 'generic_http',
            'config': {'url': 'https://events.invalid/'},
        }, existing=[EXISTING, twin])
        assert calls == []
        assert module.fail_kwargs is not None


class TestUnavailable:

    def test_a_404_on_list_says_the_feature_is_not_available(self, monkeypatch):
        module, calls = run_module(monkeypatch, {
            'platform': 'generic_http',
            'config': {'url': 'https://events.invalid/'},
        }, list_error=NetBirdAPIError('not found', status_code=404))
        assert calls == []
        assert 'not available on this server' in module.fail_kwargs['msg']

    def test_a_404_on_get_by_id_with_no_endpoint_says_the_same(self, monkeypatch):
        module, calls = run_module(
            monkeypatch, {'integration_id': 7},
            get_error=NetBirdAPIError('not found', status_code=404),
            list_error=NetBirdAPIError('not found', status_code=404),
        )
        assert 'not available on this server' in module.fail_kwargs['msg']

    def test_other_errors_pass_through(self, monkeypatch):
        module, calls = run_module(
            monkeypatch, {'platform': 'generic_http', 'config': {'url': 'x'}},
            list_error=NetBirdAPIError('boom', status_code=500),
        )
        assert 'not available' not in module.fail_kwargs['msg']
        assert module.fail_kwargs['status_code'] == 500


class TestCheckMode:

    def test_create_sends_nothing(self, monkeypatch):
        module, calls = run_module(monkeypatch, {
            'platform': 'generic_http',
            'config': {'url': 'https://events.invalid/'},
            'secret_config': {'auth_header': SECRET},
        }, check_mode=True)
        assert calls == []
        assert module.exit_kwargs['changed'] is True
        assert SECRET not in json.dumps(module.exit_kwargs)

    def test_update_sends_nothing(self, monkeypatch):
        module, calls = run_module(monkeypatch, {'integration_id': 7, 'enabled': False}, existing=[EXISTING], check_mode=True)
        assert calls == []
        assert module.exit_kwargs['changed'] is True

    def test_update_predicts_the_merged_integration_without_the_secret(self, monkeypatch):
        module, calls = run_module(monkeypatch, {
            'integration_id': 7,
            'enabled': False,
            'config': {'url': 'https://other.invalid/'},
            'secret_config': {'auth_header': SECRET},
        }, existing=[EXISTING], check_mode=True)
        predicted = module.exit_kwargs['integration']
        assert predicted['enabled'] is False
        assert predicted['config'] == {
            'url': 'https://other.invalid/', 'auth_header': '****', 'body_template': '{}'}
        assert SECRET not in json.dumps(module.exit_kwargs)

    def test_delete_sends_nothing(self, monkeypatch):
        module, calls = run_module(monkeypatch, {'state': 'absent', 'integration_id': 7}, existing=[EXISTING], check_mode=True)
        assert calls == []
        assert module.exit_kwargs['changed'] is True


class TestSecrets:

    def test_the_secret_is_never_in_the_result(self, monkeypatch):
        module, calls = run_module(monkeypatch, {
            'platform': 'generic_http',
            'config': {'url': 'https://events.invalid/'},
            'secret_config': {'auth_header': SECRET},
        })
        assert calls[0][1]['config']['auth_header'] == SECRET
        assert SECRET not in json.dumps(module.exit_kwargs)

    def test_secret_config_is_no_log_in_the_argument_spec(self, monkeypatch):
        captured = {}

        def factory(**kwargs):
            captured.update(kwargs)
            raise _Exit()

        monkeypatch.setattr(netbird_event_stream, 'AnsibleModule', factory)
        with pytest.raises(_Exit):
            netbird_event_stream.main()
        assert captured['argument_spec']['secret_config']['no_log'] is True
