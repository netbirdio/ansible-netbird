# -*- coding: utf-8 -*-
# Copyright: (c) 2024-2026, NetBird and contributors
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Unit tests for netbird_dns nameservers: defaults and change detection.

Run via:
    ansible-test units --docker default

A nameserver's ``ns_type`` and ``port`` are documented with defaults (udp,
53). The API rejects a nameserver without them, so a task giving only ``ip``
must still send both.

A nameserver group is updated when its nameservers differ, whatever order they
are listed in. Two nameservers may share an ip and differ by port, and listing
those in a different order is not a change either.

The module's own argument spec is checked with ansible-core's
``ArgumentSpecValidator``, which is what ``AnsibleModule`` uses, so these
tests see the parameters exactly as the module would. ``NetBirdAPI`` is
patched, so no request is made.
"""

from __future__ import absolute_import, division, print_function
__metaclass__ = type

import pytest

from ansible.module_utils.common.arg_spec import ArgumentSpecValidator

from ansible_collections.community.ansible_netbird.plugins.modules import netbird_dns


BASE_PARAMS = {
    'api_url': 'https://api.example.test',
    'api_token': 'token',
    'name': 'office-dns',
    'groups': ['group-1'],
}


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


def run_module(monkeypatch, params, existing=None):
    """Drive netbird_dns.main(), returning ``(module, calls)``.

    ``existing`` is the nameserver group the API already holds, if any.
    """
    calls = []
    holder = {}

    def module_factory(**kwargs):
        holder['module'] = ValidatedModule(dict(BASE_PARAMS, **params), **kwargs)
        holder['module'].fail_on_invalid_params()
        return holder['module']

    class FakeAPI:
        def __init__(self, *args, **kwargs):
            self.module = holder['module']

        def list_nameserver_groups(self):
            return ([existing] if existing else []), {}

        def update_nameserver_group(self, nsgroup_id, **kwargs):
            calls.append(('update', nsgroup_id, kwargs))
            return dict(existing, **kwargs), {}

        def create_nameserver_group(self, **kwargs):
            calls.append(('create', kwargs))
            return dict(kwargs, id='ns-new'), {}

    monkeypatch.setattr(netbird_dns, 'AnsibleModule', module_factory)
    monkeypatch.setattr(netbird_dns, 'NetBirdAPI', FakeAPI)

    with pytest.raises(_Exit):
        netbird_dns.main()

    return holder['module'], calls


class TestNameserverDefaults:

    def test_a_nameserver_given_only_an_ip_is_created_as_udp_on_port_53(self, monkeypatch):
        module, calls = run_module(monkeypatch, {'nameservers': [{'ip': '10.0.0.53'}]})
        assert module.fail_kwargs is None, module.fail_kwargs
        assert [c[0] for c in calls] == ['create'], calls
        assert calls[0][1]['nameservers'] == [
            {'ip': '10.0.0.53', 'ns_type': 'udp', 'port': 53},
        ]

    def test_a_given_port_is_kept(self, monkeypatch):
        module, calls = run_module(monkeypatch, {'nameservers': [{'ip': '10.0.0.53', 'port': 5353}]})
        assert module.fail_kwargs is None, module.fail_kwargs
        assert calls[0][1]['nameservers'] == [
            {'ip': '10.0.0.53', 'ns_type': 'udp', 'port': 5353},
        ]

    def test_a_port_given_as_a_string_is_sent_as_an_int(self, monkeypatch):
        module, calls = run_module(monkeypatch, {'nameservers': [{'ip': '10.0.0.53', 'port': '53'}]})
        assert module.fail_kwargs is None, module.fail_kwargs
        assert calls[0][1]['nameservers'][0]['port'] == 53

    def test_an_ns_type_the_api_rejects_fails_before_any_request(self, monkeypatch):
        module, calls = run_module(monkeypatch, {'nameservers': [{'ip': '10.0.0.53', 'ns_type': 'tcp'}]})
        assert calls == []
        assert 'ns_type' in module.fail_kwargs['msg']


def existing_group(nameservers):
    return {
        'id': 'ns-1',
        'name': 'office-dns',
        'description': '',
        'nameservers': nameservers,
        'groups': ['group-1'],
        'domains': [],
        'enabled': True,
        'primary': False,
        'search_domains_enabled': True,
    }


class TestNameserverOrder:

    def test_nameservers_sharing_an_ip_listed_in_another_order_are_not_a_change(self, monkeypatch):
        existing = existing_group([
            {'ip': '10.0.0.53', 'ns_type': 'udp', 'port': 53},
            {'ip': '10.0.0.53', 'ns_type': 'udp', 'port': 5353},
        ])
        module, calls = run_module(monkeypatch, {'nameservers': [
            {'ip': '10.0.0.53', 'port': 5353},
            {'ip': '10.0.0.53', 'port': 53},
        ]}, existing=existing)
        assert calls == []
        assert module.exit_kwargs['changed'] is False

    def test_a_port_change_among_nameservers_sharing_an_ip_is_still_a_change(self, monkeypatch):
        existing = existing_group([
            {'ip': '10.0.0.53', 'ns_type': 'udp', 'port': 53},
            {'ip': '10.0.0.53', 'ns_type': 'udp', 'port': 5353},
        ])
        module, calls = run_module(monkeypatch, {'nameservers': [
            {'ip': '10.0.0.53', 'port': 5354},
            {'ip': '10.0.0.53', 'port': 53},
        ]}, existing=existing)
        assert [c[0] for c in calls] == ['update'], calls
        assert module.exit_kwargs['changed'] is True

    def test_nameservers_on_different_ips_listed_in_another_order_are_not_a_change(self, monkeypatch):
        existing = existing_group([
            {'ip': '10.0.0.53', 'ns_type': 'udp', 'port': 53},
            {'ip': '10.0.0.54', 'ns_type': 'udp', 'port': 53},
        ])
        module, calls = run_module(monkeypatch, {'nameservers': [
            {'ip': '10.0.0.54'},
            {'ip': '10.0.0.53'},
        ]}, existing=existing)
        assert calls == []
        assert module.exit_kwargs['changed'] is False
