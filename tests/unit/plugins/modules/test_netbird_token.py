# -*- coding: utf-8 -*-
# Copyright: (c) 2024-2026, NetBird and contributors
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Unit tests for netbird_token removal.

Run via:
    ansible-test units --docker default

The API answers a delete for a token that does not exist with an error, so
removing a token by ``token_id`` has to look for it first: a token that is
already gone is no change, in a real run and in check mode.

The module's own argument spec is checked with ansible-core's
``ArgumentSpecValidator``, which is what ``AnsibleModule`` uses. Only the API
client's HTTP layer is replaced, so the requests asserted here are the ones
the module would send.
"""

from __future__ import absolute_import, division, print_function
__metaclass__ = type

import pytest

from ansible.module_utils.common.arg_spec import ArgumentSpecValidator

from ansible_collections.community.ansible_netbird.plugins.module_utils.netbird_api import (
    NetBirdAPI,
    NetBirdAPIError,
)
from ansible_collections.community.ansible_netbird.plugins.modules import netbird_token


BASE_PARAMS = {
    'api_url': 'https://api.example.test',
    'api_token': 'token',
    'user_id': 'user-1',
    'state': 'absent',
}

TOKEN = {'id': 'tok-1', 'name': 'ci', 'expiration_date': '2030-01-01T00:00:00Z'}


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


def run_module(monkeypatch, params, tokens, check_mode=False):
    """Drive netbird_token.main(), returning ``(module, writes)``.

    ``tokens`` is what the user has. A delete for an id that is not among
    them fails, as it does at the API. ``writes`` lists every non-GET request
    as ``(method, endpoint)``.
    """
    writes = []
    holder = {}

    def module_factory(**kwargs):
        holder['module'] = ValidatedModule(dict(BASE_PARAMS, **params), **kwargs)
        holder['module'].check_mode = check_mode
        holder['module'].fail_on_invalid_params()
        return holder['module']

    def fake_request(self, method, endpoint, data=None, params=None):
        if method == 'GET':
            assert endpoint == '/api/users/user-1/tokens', endpoint
            return [dict(t) for t in tokens], 200
        writes.append((method, endpoint))
        if endpoint.rsplit('/', 1)[-1] not in [t['id'] for t in tokens]:
            raise NetBirdAPIError('pat: not found', status_code=404)
        return {}, 200

    monkeypatch.setattr(netbird_token, 'AnsibleModule', module_factory)
    monkeypatch.setattr(NetBirdAPI, '_request', fake_request)

    with pytest.raises(_Exit):
        netbird_token.main()

    module = holder['module']
    assert module.fail_kwargs is None, module.fail_kwargs
    return module, writes


class TestAbsentByTokenId:

    def test_an_existing_token_is_deleted(self, monkeypatch):
        module, writes = run_module(monkeypatch, {'token_id': 'tok-1'}, tokens=[TOKEN])
        assert writes == [('DELETE', '/api/users/user-1/tokens/tok-1')]
        assert module.exit_kwargs['changed'] is True

    def test_a_token_that_is_already_gone_is_no_change(self, monkeypatch):
        module, writes = run_module(monkeypatch, {'token_id': 'tok-1'}, tokens=[])
        assert writes == []
        assert module.exit_kwargs['changed'] is False

    def test_check_mode_reports_no_change_for_a_token_that_is_gone(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, {'token_id': 'tok-1'}, tokens=[], check_mode=True)
        assert writes == []
        assert module.exit_kwargs['changed'] is False

    def test_check_mode_reports_a_change_for_an_existing_token(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, {'token_id': 'tok-1'}, tokens=[TOKEN], check_mode=True)
        assert writes == []
        assert module.exit_kwargs['changed'] is True
