# -*- coding: utf-8 -*-
# Copyright: (c) 2024-2026, NetBird and contributors
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Unit tests for netbird_an_model_info.

Run via:
    ansible-test units --docker default

The module asks NetBird which models a provider credential can reach. The
credential is either an ``api_key`` for a provider that is not saved yet, or
the one stored on an existing provider named by ``provider_id``. The lookup
is a POST that changes nothing, so it also runs in check mode.

The tests run the module's real argument spec, including its
``mutually_exclusive`` and ``required_one_of`` rules, and the real
``NetBirdAPI`` client; only the HTTP layer is faked.
"""

from __future__ import absolute_import, division, print_function
__metaclass__ = type

import pytest

from ansible.module_utils.common.arg_spec import ArgumentSpecValidator

from ansible_collections.community.ansible_netbird.plugins.module_utils.netbird_api import (
    NetBirdAPI,
    NetBirdAPIError,
)
from ansible_collections.community.ansible_netbird.plugins.modules import netbird_an_model_info

MODELS = '/api/agent-network/catalog/providers/models'
BASE = {'api_url': 'https://api.example.test', 'api_token': 'token'}

DISCOVERED = [
    {'id': 'gpt-5.4', 'label': 'GPT-5.4', 'pricing_known': True,
     'input_per_1k': 0.0025, 'output_per_1k': 0.015, 'cached_input_per_1k': 0.00025},
    {'id': 'ft:gpt-4o:acme', 'pricing_known': False,
     'input_per_1k': 0, 'output_per_1k': 0},
]


class _Exit(Exception):
    pass


class ValidatedModule:
    """Stands in for AnsibleModule, validating with the real argument spec."""

    def __init__(self, params, check_mode, argument_spec, **kwargs):
        self._result = ArgumentSpecValidator(
            argument_spec,
            mutually_exclusive=kwargs.get('mutually_exclusive'),
            required_one_of=kwargs.get('required_one_of'),
        ).validate(params)
        self.params = self._result.validated_parameters
        self.check_mode = check_mode
        self.supports_check_mode = kwargs.get('supports_check_mode')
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


def run_module(monkeypatch, params, check_mode=False, error=None):
    """Drive netbird_an_model_info.main() and return ``(module, requests)``.

    ``requests`` lists every request as ``(method, endpoint, body)``.
    ``error`` is ``(status, message)`` for a lookup the API refuses.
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
        requests.append((method, endpoint, data))
        if error:
            raise NetBirdAPIError(error[1], status_code=error[0])
        return {'models': [dict(m) for m in DISCOVERED]}, 200

    monkeypatch.setattr(netbird_an_model_info, 'AnsibleModule', module_factory)
    monkeypatch.setattr(NetBirdAPI, '_request', fake_request)

    with pytest.raises(_Exit):
        netbird_an_model_info.main()

    return holder['module'], requests


class TestLookup:

    def test_a_key_that_is_not_saved_yet_is_looked_up(self, monkeypatch):
        module, requests = run_module(monkeypatch, {
            'catalog_provider_id': 'openai_api',
            'api_key': 'sk-test',
            'upstream_url': 'https://api.openai.com/v1',
        })
        assert module.fail_kwargs is None, module.fail_kwargs
        assert requests == [('POST', MODELS, {
            'catalog_provider_id': 'openai_api',
            'api_key': 'sk-test',
            'upstream_url': 'https://api.openai.com/v1',
        })]
        assert module.exit_kwargs['models'] == DISCOVERED
        assert module.exit_kwargs['count'] == 2
        assert module.exit_kwargs['changed'] is False

    def test_the_credential_stored_on_a_provider_is_used(self, monkeypatch):
        module, requests = run_module(monkeypatch, {
            'catalog_provider_id': 'bedrock_api',
            'provider_id': 'ainp_1',
        })
        assert module.fail_kwargs is None, module.fail_kwargs
        assert requests == [('POST', MODELS, {
            'catalog_provider_id': 'bedrock_api',
            'provider_id': 'ainp_1',
        })]
        assert module.exit_kwargs['models'] == DISCOVERED

    def test_an_upstream_url_rides_along_with_a_provider(self, monkeypatch):
        module, requests = run_module(monkeypatch, {
            'catalog_provider_id': 'bedrock_api',
            'provider_id': 'ainp_1',
            'upstream_url': 'https://bedrock-runtime.eu-central-1.amazonaws.com',
        })
        assert requests[0][2] == {
            'catalog_provider_id': 'bedrock_api',
            'provider_id': 'ainp_1',
            'upstream_url': 'https://bedrock-runtime.eu-central-1.amazonaws.com',
        }

    def test_check_mode_sends_the_same_lookup(self, monkeypatch):
        module, requests = run_module(monkeypatch, {
            'catalog_provider_id': 'openai_api',
            'provider_id': 'ainp_1',
        }, check_mode=True)
        assert module.supports_check_mode is True
        assert len(requests) == 1
        assert module.exit_kwargs['models'] == DISCOVERED
        assert module.exit_kwargs['changed'] is False

    def test_an_empty_value_is_sent_as_given(self, monkeypatch):
        module, requests = run_module(monkeypatch, {
            'catalog_provider_id': 'openai_api',
            'api_key': '',
        })
        assert requests[0][2] == {
            'catalog_provider_id': 'openai_api',
            'api_key': '',
        }


class TestRefusals:

    def test_a_key_and_a_provider_together_fail_before_any_request(self, monkeypatch):
        module, requests = run_module(monkeypatch, {
            'catalog_provider_id': 'openai_api',
            'provider_id': 'ainp_1',
            'api_key': 'sk-test',
        })
        assert requests == []
        assert 'mutually exclusive' in module.fail_kwargs['msg']

    def test_neither_a_key_nor_a_provider_fails_before_any_request(self, monkeypatch):
        module, requests = run_module(
            monkeypatch, {'catalog_provider_id': 'openai_api'})
        assert requests == []
        assert 'provider_id' in module.fail_kwargs['msg']
        assert 'api_key' in module.fail_kwargs['msg']

    def test_a_provider_that_cannot_be_listed_points_at_the_catalog(self, monkeypatch):
        module, requests = run_module(monkeypatch, {
            'catalog_provider_id': 'custom',
            'provider_id': 'ainp_1',
        }, error=(422, 'provider has no model-discovery endpoint'))
        assert module.exit_kwargs is None
        assert module.fail_kwargs['status_code'] == 422
        assert 'provider has no model-discovery endpoint' in module.fail_kwargs['msg']
        assert 'an_catalog_providers' in module.fail_kwargs['msg']

    def test_a_key_the_vendor_refuses_fails_with_the_api_answer(self, monkeypatch):
        module, requests = run_module(monkeypatch, {
            'catalog_provider_id': 'openai_api',
            'api_key': 'sk-wrong',
            'upstream_url': 'https://api.openai.com/v1',
        }, error=(422, 'the provider rejected the credential'))
        assert module.fail_kwargs['status_code'] == 422
        assert module.fail_kwargs['msg'] == 'the provider rejected the credential'
