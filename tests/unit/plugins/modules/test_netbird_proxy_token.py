# -*- coding: utf-8 -*-
# Copyright: (c) 2024-2026, NetBird and contributors
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Unit tests for netbird_proxy_token.

Run via:
    ansible-test units --docker default

A proxy token has no update and its secret is returned once, so the module
is idempotent by name among the tokens that can still be used: a revoked
token stays listed and must not count, and neither must an expired one.

The tests run the module's real argument spec and the real ``NetBirdAPI``
client; only the HTTP layer is faked.
"""

from __future__ import absolute_import, division, print_function
__metaclass__ = type

import copy
from datetime import datetime, timezone

import pytest

from ansible.module_utils.common.arg_spec import ArgumentSpecValidator

from ansible_collections.community.ansible_netbird.plugins.module_utils import netbird_api
from ansible_collections.community.ansible_netbird.plugins.modules import netbird_proxy_token
from ansible_collections.community.ansible_netbird.plugins.modules.netbird_proxy_token import (
    is_expired,
    parse_time,
)

TOKENS = '/api/reverse-proxies/proxy-tokens'
BASE = {'api_url': 'https://api.example.test', 'api_token': 'token'}


class _Exit(Exception):
    pass


class ValidatedModule:
    """Stands in for AnsibleModule, validating with the real argument spec."""

    def __init__(self, params, check_mode, argument_spec, **kwargs):
        self._result = ArgumentSpecValidator(
            argument_spec,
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


def run_module(monkeypatch, params, tokens=(), check_mode=False):
    """Drive netbird_proxy_token.main() and return ``(module, writes)``."""
    tokens = copy.deepcopy(list(tokens))
    writes = []
    holder = {}

    def module_factory(**kwargs):
        module = ValidatedModule(dict(BASE, **params), check_mode, **kwargs)
        holder['module'] = module
        if module._result.error_messages:
            module.fail_json(msg=' '.join(module._result.error_messages))
        return module

    def fake_request(self, method, endpoint, data=None, params=None):
        if method == 'GET':
            assert endpoint == TOKENS
            return copy.deepcopy(tokens), {}
        writes.append((method, endpoint, copy.deepcopy(data)))
        if method == 'POST':
            return dict(data, id='tok-new', revoked=False, plain_token='nbx_secret'), {}
        return {}, {}

    monkeypatch.setattr(netbird_proxy_token, 'AnsibleModule', module_factory)
    monkeypatch.setattr(netbird_api.NetBirdAPI, '_request', fake_request)

    with pytest.raises(_Exit):
        netbird_proxy_token.main()

    return holder['module'], writes


def token(token_id='tok-1', name='proxy-eu', **fields):
    item = {'id': token_id, 'name': name, 'created_at': '2026-01-01T00:00:00Z', 'revoked': False}
    item.update(fields)
    return item


PAST = '2020-01-01T00:00:00.123456789Z'
FUTURE = '2999-01-01T00:00:00Z'


class TestPresent:

    def test_creates_a_token_and_returns_the_secret(self, monkeypatch):
        module, writes = run_module(monkeypatch, {'name': 'proxy-eu', 'expires_in': 3600})
        assert writes == [('POST', TOKENS, {'name': 'proxy-eu', 'expires_in': 3600})]
        assert module.exit_kwargs['changed'] is True
        assert module.exit_kwargs['token']['plain_token'] == 'nbx_secret'
        assert len(module.warnings) == 1

    def test_expires_in_defaults_to_never(self, monkeypatch):
        module, writes = run_module(monkeypatch, {'name': 'proxy-eu'})
        assert writes[0][2] == {'name': 'proxy-eu', 'expires_in': 0}

    def test_an_existing_token_is_not_recreated(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, {'name': 'proxy-eu', 'expires_in': 60}, [token(expires_at=FUTURE)])
        assert writes == []
        assert module.exit_kwargs['changed'] is False
        assert module.exit_kwargs['token']['id'] == 'tok-1'
        assert 'plain_token' not in module.exit_kwargs['token']
        assert module.warnings == []

    def test_a_revoked_token_does_not_count(self, monkeypatch):
        module, writes = run_module(monkeypatch, {'name': 'proxy-eu'}, [token(revoked=True)])
        assert [w[0] for w in writes] == ['POST']
        assert module.exit_kwargs['changed'] is True

    def test_an_expired_token_does_not_count(self, monkeypatch):
        module, writes = run_module(monkeypatch, {'name': 'proxy-eu'}, [token(expires_at=PAST)])
        assert [w[0] for w in writes] == ['POST']

    def test_another_name_does_not_count(self, monkeypatch):
        module, writes = run_module(monkeypatch, {'name': 'proxy-eu'}, [token(name='proxy-us')])
        assert [w[0] for w in writes] == ['POST']

    def test_two_usable_tokens_with_the_name_fail(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, {'name': 'proxy-eu'}, [token('tok-1'), token('tok-2')])
        assert writes == []
        assert "found 2 usable proxy tokens named 'proxy-eu'" in module.fail_kwargs['msg']

    def test_check_mode_predicts_a_create_and_sends_nothing(self, monkeypatch):
        module, writes = run_module(monkeypatch, {'name': 'proxy-eu'}, check_mode=True)
        assert writes == []
        assert module.exit_kwargs['changed'] is True
        assert module.exit_kwargs['token'] == {}

    def test_a_name_is_required(self, monkeypatch):
        module, writes = run_module(monkeypatch, {})
        assert 'name' in module.fail_kwargs['msg']

    def test_a_negative_lifetime_fails_before_any_request(self, monkeypatch):
        module, writes = run_module(monkeypatch, {'name': 'proxy-eu', 'expires_in': -1})
        assert writes == []
        assert 'expires_in must be 0 or more' in module.fail_kwargs['msg']


class TestAbsent:

    def test_revokes_by_name(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, {'name': 'proxy-eu', 'state': 'absent'},
            [token('tok-old', revoked=True), token('tok-1')])
        assert [w[:2] for w in writes] == [('DELETE', TOKENS + '/tok-1')]
        assert module.exit_kwargs['changed'] is True

    def test_revokes_by_id(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, {'token_id': 'tok-2', 'state': 'absent'},
            [token('tok-1'), token('tok-2')])
        assert [w[:2] for w in writes] == [('DELETE', TOKENS + '/tok-2')]

    def test_an_expired_token_is_still_revoked(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, {'name': 'proxy-eu', 'state': 'absent'}, [token(expires_at=PAST)])
        assert [w[:2] for w in writes] == [('DELETE', TOKENS + '/tok-1')]

    @pytest.mark.parametrize('params', [{'name': 'proxy-eu'}, {'token_id': 'tok-1'}])
    def test_an_already_revoked_token_is_no_change(self, monkeypatch, params):
        module, writes = run_module(
            monkeypatch, dict(params, state='absent'), [token(revoked=True)])
        assert writes == []
        assert module.exit_kwargs['changed'] is False

    @pytest.mark.parametrize('params', [{'name': 'proxy-eu'}, {'token_id': 'tok-1'}])
    def test_a_missing_token_is_no_change(self, monkeypatch, params):
        module, writes = run_module(monkeypatch, dict(params, state='absent'))
        assert writes == []
        assert module.exit_kwargs['changed'] is False
        assert module.exit_kwargs['token'] == {}

    def test_two_usable_tokens_with_the_name_fail(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, {'name': 'proxy-eu', 'state': 'absent'}, [token('tok-1'), token('tok-2')])
        assert writes == []
        assert 'Revoke the intended one by token_id' in module.fail_kwargs['msg']

    def test_an_expired_token_beside_a_usable_one_does_not_block_the_revoke(self, monkeypatch):
        # present creates a new token beside an expired one, so absent by
        # name has to cope with the pair.
        module, writes = run_module(
            monkeypatch, {'name': 'proxy-eu', 'state': 'absent'},
            [token('tok-old', expires_at=PAST), token('tok-live', expires_at=FUTURE),
             token('tok-gone', revoked=True)])
        assert module.fail_kwargs is None, module.fail_kwargs
        assert [w[:2] for w in writes] == [
            ('DELETE', TOKENS + '/tok-live'), ('DELETE', TOKENS + '/tok-old')]
        assert module.exit_kwargs['changed'] is True
        assert module.exit_kwargs['token']['id'] == 'tok-live'

    def test_check_mode_predicts_a_revoke_and_sends_nothing(self, monkeypatch):
        module, writes = run_module(
            monkeypatch, {'name': 'proxy-eu', 'state': 'absent'}, [token()], check_mode=True)
        assert writes == []
        assert module.exit_kwargs['changed'] is True

    def test_a_name_or_an_id_is_required(self, monkeypatch):
        module, writes = run_module(monkeypatch, {'state': 'absent'})
        assert module.fail_kwargs is not None


class TestExpiry:

    NOW = datetime(2026, 6, 1, tzinfo=timezone.utc)

    @pytest.mark.parametrize('value, expected', [
        ('2026-05-31T23:59:59Z', True),
        ('2026-05-31T23:59:59.999999999Z', True),
        ('2026-06-01T00:00:01+00:00', False),
        ('2026-06-01T02:00:00+02:00', True),
        ('0001-01-01T00:00:00Z', False),
        (None, False),
        ('', False),
        ('not a time', False),
    ])
    def test_is_expired(self, value, expected):
        assert is_expired({'expires_at': value}, self.NOW) is expected

    def test_a_token_without_the_field_never_expires(self):
        assert is_expired({}, self.NOW) is False

    def test_nanoseconds_are_read(self):
        assert parse_time('2026-11-09T14:21:14.814712345Z') == datetime(
            2026, 11, 9, 14, 21, 14, 814712, tzinfo=timezone.utc)
