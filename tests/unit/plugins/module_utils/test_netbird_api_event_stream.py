# -*- coding: utf-8 -*-
# Copyright: (c) 2024-2026, NetBird and contributors
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Unit tests for where the client finds the event-streaming API.

Run via:
    ansible-test units --docker default

NetBird Cloud serves the integrations at ``/api/integrations/event-streaming``.
The published API specification names ``/api/event-streaming``. The client
uses the first that answers, so it works against either.

Only the HTTP layer is stubbed; no request is made.
"""

from __future__ import absolute_import, division, print_function
__metaclass__ = type

import pytest

from ansible_collections.community.ansible_netbird.plugins.module_utils.netbird_api import (
    NetBirdAPI,
    NetBirdAPIError,
)

INTEGRATIONS = '/api/integrations/event-streaming'
SPEC = '/api/event-streaming'


def client(monkeypatch, served):
    """A client whose server answers only under the ``served`` base paths."""
    requests = []

    def fake_request(self, method, endpoint, data=None, params=None):
        requests.append((method, endpoint, data))
        if not any(endpoint == base or endpoint.startswith(base + '/') for base in served):
            raise NetBirdAPIError('not found', status_code=404)
        return ([] if method == 'GET' and endpoint in served else dict(data or {}, id=7)), {}

    monkeypatch.setattr(NetBirdAPI, '_request', fake_request)
    return NetBirdAPI(None, 'https://api.example.test', 'token'), requests


def writes(requests):
    return [(method, endpoint) for method, endpoint, _data in requests if method != 'GET']


class TestEventStreamPath:

    def test_the_integrations_path_is_used_where_it_is_served(self, monkeypatch):
        api, requests = client(monkeypatch, [INTEGRATIONS])
        assert api.list_event_streams()[0] == []
        api.create_event_stream({'platform': 'generic_http'})
        api.update_event_stream(7, {'enabled': False})
        api.delete_event_stream(7)
        assert writes(requests) == [
            ('POST', '/api/integrations/event-streaming'),
            ('PUT', '/api/integrations/event-streaming/7'),
            ('DELETE', '/api/integrations/event-streaming/7'),
        ]

    def test_the_specification_path_is_used_when_only_it_is_served(self, monkeypatch):
        api, requests = client(monkeypatch, [SPEC])
        assert api.list_event_streams()[0] == []
        api.create_event_stream({'platform': 'generic_http'})
        api.get_event_stream(7)
        assert writes(requests) == [('POST', '/api/event-streaming')]
        assert requests[-1][:2] == ('GET', '/api/event-streaming/7')

    def test_a_write_finds_the_path_without_a_prior_list(self, monkeypatch):
        api, requests = client(monkeypatch, [SPEC])
        api.delete_event_stream(7)
        assert writes(requests) == [('DELETE', '/api/event-streaming/7')]

    def test_a_server_without_the_feature_answers_404(self, monkeypatch):
        api, requests = client(monkeypatch, [])
        with pytest.raises(NetBirdAPIError) as raised:
            api.list_event_streams()
        assert raised.value.status_code == 404
        assert writes(requests) == []
