# -*- coding: utf-8 -*-
# Copyright: (c) 2024-2026, NetBird and contributors
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Unit tests for how the preview diff compares a nameserver group's nameservers.

Run via:
    ansible-test units --docker default

``netbird_dns`` updates a nameserver group when a nameserver's ip, ns_type or
port differs, reading a missing ns_type as udp and a missing port as 53. The
preview has to compare the same three fields with the same defaults, or it
reports no change for something an apply then changes.

The filter is pure.
"""

from __future__ import absolute_import, division, print_function
__metaclass__ = type

import pytest

from ansible_collections.community.ansible_netbird.plugins.filter.netbird_diff import (
    netbird_diff,
)


def current_group(nameservers):
    return {'office': {
        'id': 'ns-1',
        'name': 'office',
        'description': '',
        'enabled': True,
        'primary': False,
        'domains': ['corp.example.com'],
        'groups': [],
        'search_domains_enabled': True,
        'nameservers': nameservers,
    }}


def desired_group(nameservers):
    return [{
        'name': 'office',
        'domains': ['corp.example.com'],
        'nameservers': nameservers,
    }]


def diff(current_nameservers, desired_nameservers):
    return netbird_diff(desired_group(desired_nameservers),
                        current_group(current_nameservers), 'dns', group_ids={})


class TestNameserverChanges:

    def test_a_port_change_is_reported(self):
        result = diff([{'ip': '9.9.9.9', 'ns_type': 'udp', 'port': 53}],
                      [{'ip': '9.9.9.9', 'ns_type': 'udp', 'port': 5353}])
        assert result['changed'] == {'office': ['nameservers changed']}

    def test_an_ns_type_change_is_reported(self):
        result = diff([{'ip': '9.9.9.9', 'ns_type': 'udp', 'port': 53}],
                      [{'ip': '9.9.9.9', 'ns_type': 'tcp', 'port': 53}])
        assert result['changed'] == {'office': ['nameservers changed']}

    def test_an_ip_change_is_reported(self):
        result = diff([{'ip': '9.9.9.9', 'ns_type': 'udp', 'port': 53}],
                      [{'ip': '1.1.1.1', 'ns_type': 'udp', 'port': 53}])
        assert result['changed'] == {'office': ['nameservers changed']}

    def test_a_null_port_is_reported_not_raised(self):
        """The module rejects a null port, so the preview shows a change. Two
        entries for one ip keep the comparison from tripping on None."""
        result = diff([{'ip': '9.9.9.9', 'ns_type': 'udp', 'port': 53},
                       {'ip': '9.9.9.9', 'ns_type': 'udp', 'port': 5353}],
                      [{'ip': '9.9.9.9', 'ns_type': 'udp', 'port': None},
                       {'ip': '9.9.9.9', 'ns_type': 'udp', 'port': 5353}])
        assert result['changed'] == {'office': ['nameservers changed']}

    def test_a_port_that_is_not_a_number_is_reported_not_raised(self):
        result = diff([{'ip': '9.9.9.9', 'ns_type': 'udp', 'port': 53}],
                      [{'ip': '9.9.9.9', 'ns_type': 'udp', 'port': u'\u00b2'}])
        assert result['changed'] == {'office': ['nameservers changed']}


class TestNameserversThatAnApplyLeavesAlone:

    def test_a_port_given_as_a_string_compares_as_a_number(self):
        result = diff([{'ip': '9.9.9.9', 'ns_type': 'udp', 'port': 53}],
                      [{'ip': '9.9.9.9', 'ns_type': 'udp', 'port': '53'}])
        assert result['changed'] == {}

    def test_a_signed_string_port_compares_as_a_number(self):
        """Not a usable port, but the module sends it as the number it is, so
        the preview must read it the same way."""
        result = diff([{'ip': '9.9.9.9', 'ns_type': 'udp', 'port': -5}],
                      [{'ip': '9.9.9.9', 'ns_type': 'udp', 'port': '-5'}])
        assert result['changed'] == {}

    def test_a_config_that_leaves_out_ns_type_and_port_matches_udp_53(self):
        result = diff([{'ip': '9.9.9.9', 'ns_type': 'udp', 'port': 53}],
                      [{'ip': '9.9.9.9'}])
        assert result['changed'] == {}

    def test_a_config_port_differing_from_the_default_is_reported_when_the_api_omits_it(self):
        result = diff([{'ip': '9.9.9.9'}],
                      [{'ip': '9.9.9.9', 'port': 5353}])
        assert result['changed'] == {'office': ['nameservers changed']}

    def test_reordered_nameservers_are_unchanged(self):
        result = diff([{'ip': '9.9.9.9', 'ns_type': 'udp', 'port': 53},
                       {'ip': '1.1.1.1', 'ns_type': 'udp', 'port': 53}],
                      [{'ip': '1.1.1.1', 'ns_type': 'udp', 'port': 53},
                       {'ip': '9.9.9.9', 'ns_type': 'udp', 'port': 53}])
        assert result['changed'] == {}
        assert result['unchanged'] == ['office']


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
