# -*- coding: utf-8 -*-
# Copyright: (c) 2024-2026, NetBird and contributors
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Unit tests for netbird_notification_channel.

Run via:
    ansible-test units --docker default

A notification channel has no name. An account holds at most one email
channel and any number of webhook channels, so the module finds an email
channel by its type and a webhook channel by its URL, or either by
``channel_id``.

The API returns webhook header values masked and replaces the whole channel
on update: a request without headers deletes the stored ones. The fake
server below does both.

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
)
from ansible_collections.community.ansible_netbird.plugins.modules import netbird_notification_channel

CHANNELS = '/api/integrations/notifications/channels'
BASE = {'api_url': 'https://api.example.test', 'api_token': 'token'}
HOOK = 'https://hooks.example.test/netbird'

EMAIL = {
    'id': 'ch-email',
    'type': 'email',
    'target': {'emails': ['ops@example.test', 'admin@example.test']},
    'event_types': ['user.join', 'peer.add'],
    'enabled': True,
}

WEBHOOK = {
    'id': 'ch-hook',
    'type': 'webhook',
    'target': {'url': HOOK, 'headers': {'Authorization': 'Bearer one'}},
    'event_types': ['user.join'],
    'enabled': True,
}

PLAIN_WEBHOOK = {
    'id': 'ch-plain',
    'type': 'webhook',
    'target': {'url': 'https://plain.example.test/hook'},
    'event_types': ['user.join'],
    'enabled': False,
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

    def exit_json(self, **kwargs):
        self.exit_kwargs = kwargs
        raise _Exit()

    def fail_json(self, **kwargs):
        self.fail_kwargs = kwargs
        raise _Exit()

    def warn(self, msg):
        pass


def masked(channel):
    """The channel as the API returns it: header values replaced by the mask."""
    shown = copy.deepcopy(channel)
    headers = (shown.get('target') or {}).get('headers')
    if headers:
        shown['target']['headers'] = dict((name, '****') for name in headers)
    return shown


def run_module(monkeypatch, params, channels=(), check_mode=False, list_status=200):
    """Drive netbird_notification_channel.main().

    Returns ``(module, writes, stored)``: every write as
    ``(method, endpoint, body)`` and the channels the fake server holds
    afterwards, unmasked.
    """
    stored = copy.deepcopy(list(channels))
    writes = []
    holder = {}

    def module_factory(**kwargs):
        module = ValidatedModule(dict(BASE, **params), check_mode, **kwargs)
        holder['module'] = module
        if module._result.error_messages:
            module.fail_json(msg=' '.join(module._result.error_messages))
        return module

    def find(channel_id):
        for channel in stored:
            if channel['id'] == channel_id:
                return channel
        raise NetBirdAPIError('notification channel %s not found' % channel_id, status_code=404)

    def fake_request(self, method, endpoint, data=None, params=None):
        if method == 'GET' and endpoint == CHANNELS:
            if list_status != 200:
                raise NetBirdAPIError('not found', status_code=list_status)
            return [masked(c) for c in stored], 200
        if method == 'GET':
            return masked(find(endpoint.rsplit('/', 1)[1])), 200
        writes.append((method, endpoint, copy.deepcopy(data)))
        if method == 'POST':
            assert endpoint == CHANNELS, endpoint
            created = dict(copy.deepcopy(data), id='ch-new')
            stored.append(created)
            return masked(created), 200
        channel = find(endpoint.rsplit('/', 1)[1])
        if method == 'PUT':
            channel_id = channel['id']
            channel.clear()
            channel.update(copy.deepcopy(data), id=channel_id)
            return masked(channel), 200
        assert method == 'DELETE', method
        stored.remove(channel)
        return {}, 200

    monkeypatch.setattr(netbird_notification_channel, 'AnsibleModule', module_factory)
    monkeypatch.setattr(NetBirdAPI, '_request', fake_request)

    with pytest.raises(_Exit):
        netbird_notification_channel.main()

    return holder['module'], writes, stored


class TestCreate:

    def test_an_email_channel_is_created(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'email',
            'emails': ['ops@example.test'],
            'event_types': ['user.join'],
        })
        assert module.fail_kwargs is None, module.fail_kwargs
        assert writes == [('POST', CHANNELS, {
            'type': 'email',
            'target': {'emails': ['ops@example.test']},
            'event_types': ['user.join'],
            'enabled': True,
        })]
        assert module.exit_kwargs['changed'] is True
        assert module.exit_kwargs['channel']['id'] == 'ch-new'

    def test_a_webhook_channel_is_created_with_its_headers(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'webhook',
            'url': HOOK,
            'headers': {'Authorization': 'Bearer one'},
            'event_types': ['peer.add'],
            'enabled': False,
        }, channels=[EMAIL, PLAIN_WEBHOOK])
        assert module.fail_kwargs is None, module.fail_kwargs
        assert writes == [('POST', CHANNELS, {
            'type': 'webhook',
            'target': {'url': HOOK, 'headers': {'Authorization': 'Bearer one'}},
            'event_types': ['peer.add'],
            'enabled': False,
        })]
        assert module.exit_kwargs['channel']['target']['headers'] == {'Authorization': '****'}

    def test_check_mode_predicts_the_create_and_sends_nothing(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'webhook',
            'url': HOOK,
            'headers': {'Authorization': 'Bearer one'},
            'event_types': ['peer.add'],
        }, check_mode=True)
        assert writes == []
        assert module.exit_kwargs['changed'] is True
        assert 'Bearer one' not in repr(module.exit_kwargs)

    def test_an_email_channel_needs_emails(self, monkeypatch):
        module, writes, stored = run_module(
            monkeypatch, {'type': 'email', 'event_types': ['user.join']})
        assert writes == []
        assert 'emails' in module.fail_kwargs['msg']

    def test_a_new_channel_needs_event_types(self, monkeypatch):
        module, writes, stored = run_module(
            monkeypatch, {'type': 'email', 'emails': ['ops@example.test']})
        assert writes == []
        assert 'event_types' in module.fail_kwargs['msg']

    def test_a_webhook_channel_needs_a_url(self, monkeypatch):
        module, writes, stored = run_module(
            monkeypatch, {'type': 'webhook', 'event_types': ['user.join']})
        assert writes == []
        assert 'url' in module.fail_kwargs['msg']

    def test_neither_a_type_nor_an_id_fails(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {'enabled': False})
        assert writes == []
        assert 'channel_id' in module.fail_kwargs['msg']
        assert 'type' in module.fail_kwargs['msg']


class TestNoChange:

    def test_the_same_email_channel_in_another_order_is_no_change(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'email',
            'emails': ['admin@example.test', 'ops@example.test'],
            'event_types': ['peer.add', 'user.join'],
            'enabled': True,
        }, channels=[EMAIL])
        assert writes == []
        assert module.exit_kwargs['changed'] is False
        assert module.exit_kwargs['channel']['id'] == 'ch-email'

    def test_a_webhook_with_the_same_header_names_is_no_change(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'webhook',
            'url': HOOK,
            'headers': {'Authorization': 'Bearer another value'},
            'event_types': ['user.join'],
        }, channels=[WEBHOOK, PLAIN_WEBHOOK])
        assert writes == []
        assert module.exit_kwargs['changed'] is False

    def test_a_task_with_only_the_type_changes_nothing(self, monkeypatch):
        module, writes, stored = run_module(
            monkeypatch, {'type': 'email'}, channels=[EMAIL])
        assert module.fail_kwargs is None, module.fail_kwargs
        assert writes == []
        assert module.exit_kwargs['changed'] is False

    def test_a_webhook_task_without_headers_leaves_stored_headers_alone(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'webhook', 'url': HOOK, 'event_types': ['user.join'],
        }, channels=[WEBHOOK])
        assert module.fail_kwargs is None, module.fail_kwargs
        assert writes == []
        assert stored[0]['target']['headers'] == {'Authorization': 'Bearer one'}


class TestUpdate:

    def test_only_enabled_is_changed_and_the_rest_is_kept(self, monkeypatch):
        module, writes, stored = run_module(
            monkeypatch, {'type': 'email', 'enabled': False}, channels=[EMAIL])
        assert module.fail_kwargs is None, module.fail_kwargs
        assert writes == [('PUT', CHANNELS + '/ch-email', {
            'type': 'email',
            'target': {'emails': ['ops@example.test', 'admin@example.test']},
            'event_types': ['user.join', 'peer.add'],
            'enabled': False,
        })]
        assert module.exit_kwargs['changed'] is True

    def test_new_event_types_replace_the_list(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'email', 'event_types': ['peer.pending.approval'],
        }, channels=[EMAIL])
        assert stored[0]['event_types'] == ['peer.pending.approval']
        assert stored[0]['target'] == EMAIL['target']
        assert stored[0]['enabled'] is True

    def test_new_emails_replace_the_addresses(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'email', 'emails': ['sec@example.test'],
        }, channels=[EMAIL])
        assert stored[0]['target'] == {'emails': ['sec@example.test']}
        assert stored[0]['event_types'] == EMAIL['event_types']

    def test_check_mode_predicts_the_update_and_sends_nothing(self, monkeypatch):
        module, writes, stored = run_module(
            monkeypatch, {'type': 'email', 'enabled': False},
            channels=[EMAIL], check_mode=True)
        assert writes == []
        assert module.exit_kwargs['changed'] is True
        assert module.exit_kwargs['channel']['enabled'] is False
        assert module.exit_kwargs['channel']['id'] == 'ch-email'

    def test_a_webhook_update_sends_the_stated_headers_again(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'webhook',
            'url': HOOK,
            'headers': {'Authorization': 'Bearer two'},
            'enabled': False,
        }, channels=[WEBHOOK])
        assert module.fail_kwargs is None, module.fail_kwargs
        assert stored[0]['target'] == {'url': HOOK, 'headers': {'Authorization': 'Bearer two'}}
        assert stored[0]['enabled'] is False
        assert 'Bearer two' not in repr(module.exit_kwargs)

    def test_the_mask_is_never_sent_back_as_a_header_value(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'webhook',
            'url': HOOK,
            'headers': {'Authorization': 'Bearer two'},
            'event_types': ['peer.add'],
        }, channels=[WEBHOOK])
        assert '****' not in repr(writes)

    def test_an_update_that_would_drop_stored_headers_fails(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'webhook', 'url': HOOK, 'enabled': False,
        }, channels=[WEBHOOK])
        assert writes == []
        assert 'headers' in module.fail_kwargs['msg']
        assert 'Authorization' in module.fail_kwargs['msg']
        assert stored[0]['target']['headers'] == {'Authorization': 'Bearer one'}

    def test_other_header_names_are_a_change(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'webhook',
            'url': HOOK,
            'headers': {'X-Secret': 'value'},
        }, channels=[WEBHOOK])
        assert module.exit_kwargs['changed'] is True
        assert stored[0]['target']['headers'] == {'X-Secret': 'value'}

    def test_an_empty_headers_dict_removes_the_headers(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'webhook', 'url': HOOK, 'headers': {},
        }, channels=[WEBHOOK])
        assert module.fail_kwargs is None, module.fail_kwargs
        assert module.exit_kwargs['changed'] is True
        assert stored[0]['target'] == {'url': HOOK}

    def test_headers_are_added_to_a_webhook_that_had_none(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'webhook',
            'url': PLAIN_WEBHOOK['target']['url'],
            'headers': {'X-Secret': 'value'},
        }, channels=[WEBHOOK, PLAIN_WEBHOOK])
        assert stored[1]['target']['headers'] == {'X-Secret': 'value'}
        assert stored[1]['enabled'] is False
        assert stored[0] == WEBHOOK

    def test_a_webhook_without_headers_is_updated_without_stating_them(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'webhook',
            'url': PLAIN_WEBHOOK['target']['url'],
            'enabled': True,
        }, channels=[PLAIN_WEBHOOK])
        assert module.fail_kwargs is None, module.fail_kwargs
        assert stored[0]['enabled'] is True


class TestById:

    def test_the_url_of_a_webhook_is_changed_by_id(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'channel_id': 'ch-plain',
            'url': 'https://moved.example.test/hook',
        }, channels=[WEBHOOK, PLAIN_WEBHOOK])
        assert module.fail_kwargs is None, module.fail_kwargs
        assert [w[:2] for w in writes] == [('PUT', CHANNELS + '/ch-plain')]
        assert stored[1]['target'] == {'url': 'https://moved.example.test/hook'}
        assert stored[1]['event_types'] == ['user.join']

    def test_an_unknown_id_fails_for_present(self, monkeypatch):
        module, writes, stored = run_module(
            monkeypatch, {'channel_id': 'nope', 'enabled': False}, channels=[EMAIL])
        assert writes == []
        assert 'nope' in module.fail_kwargs['msg']

    def test_another_type_than_the_channel_has_fails(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'channel_id': 'ch-email', 'type': 'webhook', 'url': HOOK,
        }, channels=[EMAIL])
        assert writes == []
        assert 'cannot be changed' in module.fail_kwargs['msg']


class TestSeveralWebhooksWithOneUrl:

    TWINS = [WEBHOOK, dict(WEBHOOK, id='ch-twin')]

    def test_present_fails_and_names_the_ids(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'webhook', 'url': HOOK, 'enabled': False,
        }, channels=self.TWINS)
        assert writes == []
        assert 'ch-hook' in module.fail_kwargs['msg']
        assert 'ch-twin' in module.fail_kwargs['msg']
        assert 'channel_id' in module.fail_kwargs['msg']

    def test_absent_fails_too(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'webhook', 'url': HOOK, 'state': 'absent',
        }, channels=self.TWINS)
        assert writes == []
        assert 'channel_id' in module.fail_kwargs['msg']

    def test_absent_by_id_removes_only_that_one(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'channel_id': 'ch-twin', 'state': 'absent',
        }, channels=self.TWINS)
        assert writes == [('DELETE', CHANNELS + '/ch-twin', None)]
        assert [c['id'] for c in stored] == ['ch-hook']


class TestAbsent:

    def test_the_email_channel_is_removed(self, monkeypatch):
        module, writes, stored = run_module(
            monkeypatch, {'type': 'email', 'state': 'absent'},
            channels=[EMAIL, WEBHOOK])
        assert writes == [('DELETE', CHANNELS + '/ch-email', None)]
        assert module.exit_kwargs['changed'] is True
        assert module.exit_kwargs['channel']['id'] == 'ch-email'

    def test_check_mode_predicts_the_removal_and_sends_nothing(self, monkeypatch):
        module, writes, stored = run_module(
            monkeypatch, {'type': 'email', 'state': 'absent'},
            channels=[EMAIL], check_mode=True)
        assert writes == []
        assert module.exit_kwargs['changed'] is True

    def test_no_channel_is_no_change(self, monkeypatch):
        module, writes, stored = run_module(
            monkeypatch, {'type': 'email', 'state': 'absent'}, channels=[WEBHOOK])
        assert writes == []
        assert module.exit_kwargs['changed'] is False
        assert module.exit_kwargs['channel'] == {}

    def test_an_unknown_id_is_no_change(self, monkeypatch):
        module, writes, stored = run_module(
            monkeypatch, {'channel_id': 'gone', 'state': 'absent'}, channels=[EMAIL])
        assert module.fail_kwargs is None, module.fail_kwargs
        assert writes == []
        assert module.exit_kwargs['changed'] is False


class TestServerWithoutTheApi:

    def test_a_404_for_the_list_fails_with_the_status(self, monkeypatch):
        module, writes, stored = run_module(
            monkeypatch, {'type': 'email', 'state': 'absent'}, list_status=404)
        assert module.fail_kwargs['status_code'] == 404


class TestInputTheServerWouldRefuse:

    def test_an_empty_event_types_list_fails_before_any_write(self, monkeypatch):
        module, writes, stored = run_module(
            monkeypatch, {'type': 'email', 'event_types': []}, channels=[EMAIL])
        assert writes == []
        assert 'event_types' in module.fail_kwargs['msg']

    def test_an_empty_emails_list_fails_before_any_write(self, monkeypatch):
        module, writes, stored = run_module(
            monkeypatch, {'type': 'email', 'emails': []}, channels=[EMAIL])
        assert writes == []
        assert 'emails' in module.fail_kwargs['msg']

    def test_a_url_for_an_email_channel_fails(self, monkeypatch):
        module, writes, stored = run_module(
            monkeypatch, {'channel_id': 'ch-email', 'url': HOOK, 'enabled': False},
            channels=[EMAIL])
        assert writes == []
        assert 'url' in module.fail_kwargs['msg']
        assert 'email' in module.fail_kwargs['msg']

    def test_headers_for_an_email_channel_fail(self, monkeypatch):
        module, writes, stored = run_module(
            monkeypatch, {'type': 'email', 'headers': {'X-Token': 'secret-value'}, 'enabled': False},
            channels=[EMAIL])
        assert writes == []
        assert 'headers' in module.fail_kwargs['msg']
        assert 'secret-value' not in repr(module.fail_kwargs)

    def test_emails_for_a_webhook_channel_fail(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'type': 'webhook', 'url': HOOK, 'emails': ['ops@example.test'],
        }, channels=[WEBHOOK])
        assert writes == []
        assert 'emails' in module.fail_kwargs['msg']
        assert 'webhook' in module.fail_kwargs['msg']

    def test_removal_ignores_options_of_the_other_type(self, monkeypatch):
        module, writes, stored = run_module(monkeypatch, {
            'channel_id': 'ch-email', 'url': HOOK, 'state': 'absent',
        }, channels=[EMAIL])
        assert module.fail_kwargs is None, module.fail_kwargs
        assert writes == [('DELETE', CHANNELS + '/ch-email', None)]


class TestEnabledMissingFromTheAnswer:

    def test_a_channel_without_an_enabled_value_is_not_a_change_on_its_own(self, monkeypatch):
        channel = dict((k, v) for k, v in EMAIL.items() if k != 'enabled')
        module, writes, stored = run_module(
            monkeypatch, {'type': 'email', 'event_types': ['user.join', 'peer.add']},
            channels=[channel])
        assert writes == []
        assert module.exit_kwargs['changed'] is False
