# -*- coding: utf-8 -*-
# Copyright: (c) 2024-2026, NetBird and contributors
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Unit tests for netbird_info geo-location and agent config resources.

Run via:
    ansible-test units --docker default

``resource: cities`` lists the cities of the country named by
``country_code``. Without ``country_code`` there is nothing to list, so the
module fails before calling the API.

``resource: an_agent_config`` reads the agent-network connection config of
the user the API token belongs to.

The module's own argument spec is checked with ansible-core's
``ArgumentSpecValidator``, which is what ``AnsibleModule`` uses. Only the API
client's HTTP layer is replaced, so the requests asserted here are the ones
the module would send.
"""

from __future__ import absolute_import, division, print_function
__metaclass__ = type

import pytest

from ansible.module_utils.common.arg_spec import ArgumentSpecValidator

from ansible_collections.community.ansible_netbird.plugins.module_utils.netbird_api import NetBirdAPI
from ansible_collections.community.ansible_netbird.plugins.modules import netbird_info


BASE_PARAMS = {
    'api_url': 'https://api.example.test',
    'api_token': 'token',
}

COUNTRIES = [
    {'country_code': 'DE', 'country_name': 'Germany'},
    {'country_code': 'FR', 'country_name': 'France'},
]

CITIES = [
    {'geoname_id': 2950159, 'city_name': 'Berlin'},
    {'geoname_id': 2867714, 'city_name': 'Munich'},
    {'geoname_id': 2911298, 'city_name': 'Hamburg'},
]


AGENT_CONFIG = {
    'configured': True,
    'endpoint': 'https://calm-otter.proxy.example.test',
    'providers': [
        {'name': 'Bedrock prod', 'catalog_id': 'bedrock_api',
         'api_flavor': 'anthropic', 'all_models_allowed': False,
         'models': ['eu.anthropic.claude-haiku-4-5-20251001-v1:0']},
    ],
}

EVENT_TYPES = {'user.join': 'User joined', 'peer.add': 'Peer added'}

NOTIFICATION_CHANNELS = [
    {'id': 'ch-1', 'type': 'email', 'target': {'emails': ['ops@example.test']},
     'event_types': ['user.join'], 'enabled': True},
]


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


def run_module(monkeypatch, params):
    """Drive netbird_info.main(), returning ``(module, requests)``.

    ``requests`` lists every request as ``(method, endpoint)``.
    """
    requests = []
    holder = {}

    def module_factory(**kwargs):
        holder['module'] = ValidatedModule(dict(BASE_PARAMS, **params), **kwargs)
        holder['module'].fail_on_invalid_params()
        return holder['module']

    def fake_request(self, method, endpoint, data=None, params=None):
        requests.append((method, endpoint))
        if endpoint == '/api/locations/countries':
            return list(COUNTRIES), 200
        if endpoint == '/api/agent-network/agent-config':
            return dict(AGENT_CONFIG), 200
        if endpoint == '/api/integrations/notifications/types':
            return dict(EVENT_TYPES), 200
        if endpoint == '/api/integrations/notifications/channels':
            return list(NOTIFICATION_CHANNELS), 200
        assert endpoint == '/api/locations/countries/DE/cities', endpoint
        return list(CITIES), 200

    monkeypatch.setattr(netbird_info, 'AnsibleModule', module_factory)
    monkeypatch.setattr(NetBirdAPI, '_request', fake_request)

    with pytest.raises(_Exit):
        netbird_info.main()

    return holder['module'], requests


class TestCities:

    def test_the_cities_of_a_country_are_listed(self, monkeypatch):
        module, requests = run_module(
            monkeypatch, {'resource': 'cities', 'country_code': 'DE'})
        assert module.fail_kwargs is None, module.fail_kwargs
        assert requests == [('GET', '/api/locations/countries/DE/cities')]
        assert module.exit_kwargs['data'] == CITIES
        assert module.exit_kwargs['count'] == 3
        assert module.exit_kwargs['changed'] is False

    def test_cities_without_a_country_code_fails_before_any_request(self, monkeypatch):
        module, requests = run_module(monkeypatch, {'resource': 'cities'})
        assert requests == []
        assert 'country_code' in module.fail_kwargs['msg']

    def test_countries_are_still_listed(self, monkeypatch):
        module, requests = run_module(monkeypatch, {'resource': 'countries'})
        assert module.fail_kwargs is None, module.fail_kwargs
        assert requests == [('GET', '/api/locations/countries')]
        assert module.exit_kwargs['data'] == COUNTRIES


class TestAgentConfig:

    def test_the_agent_config_of_the_token_owner_is_read(self, monkeypatch):
        module, requests = run_module(
            monkeypatch, {'resource': 'an_agent_config'})
        assert module.fail_kwargs is None, module.fail_kwargs
        assert requests == [('GET', '/api/agent-network/agent-config')]
        assert module.exit_kwargs['data'] == AGENT_CONFIG
        assert module.exit_kwargs['changed'] is False
        assert 'count' not in module.exit_kwargs


class TestNotifications:

    def test_notification_channels_are_listed(self, monkeypatch):
        module, requests = run_module(
            monkeypatch, {'resource': 'notification_channels'})
        assert module.fail_kwargs is None, module.fail_kwargs
        assert requests == [('GET', '/api/integrations/notifications/channels')]
        assert module.exit_kwargs['data'] == NOTIFICATION_CHANNELS
        assert module.exit_kwargs['count'] == 1

    def test_notification_event_types_are_a_dict_of_codes(self, monkeypatch):
        module, requests = run_module(
            monkeypatch, {'resource': 'notification_event_types'})
        assert module.fail_kwargs is None, module.fail_kwargs
        assert requests == [('GET', '/api/integrations/notifications/types')]
        assert module.exit_kwargs['data'] == EVENT_TYPES
        assert 'count' not in module.exit_kwargs
