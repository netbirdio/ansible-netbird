# -*- coding: utf-8 -*-
# Copyright: (c) 2026, NetBird and contributors
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Unit tests for the preview diff of groups, posture checks, setup keys,
DNS zones, service domains, network resources and nameserver search domains.

Run via:
    ansible-test units --docker default

For each type the preview has to report a change when the module the configure
role calls would make one, and none when it would not. The comparisons follow
what the role passes to the module, including the role's defaults for options
a config leaves out.

The filter is pure.
"""

from __future__ import absolute_import, division, print_function
__metaclass__ = type

import pytest

from ansible_collections.community.ansible_netbird.plugins.filter.netbird_diff import (
    netbird_diff,
)


GROUP_IDS = {'devs': 'g-devs', 'servers': 'g-servers'}


def compare(resource_type, desired, current, **kwargs):
    """Diff one item; returns its change lines, or [] when unchanged."""
    key = kwargs.pop('key', 'name')
    name = desired[key]
    kwargs.setdefault('group_ids', GROUP_IDS)
    if key != 'name':
        kwargs['key_field'] = key
    result = netbird_diff([desired], {name: current}, resource_type, **kwargs)
    if name in result['unchanged']:
        assert result['changed'] == {}
        return []
    return result['changed'][name]


class TestGroup:

    CURRENT = {'id': 'g-devs', 'name': 'devs', 'peers_count': 1, 'issued': 'api',
               'peers': [{'id': 'peer-1', 'name': 'laptop'}], 'resources': None}

    def test_name_only_is_unchanged(self):
        assert compare('group', {'name': 'devs'}, self.CURRENT) == []

    def test_same_peers_are_unchanged(self):
        assert compare('group', {'name': 'devs', 'peers': ['peer-1']}, self.CURRENT) == []

    def test_changed_peers(self):
        assert compare('group', {'name': 'devs', 'peers': ['peer-1', 'peer-2']},
                       self.CURRENT) == ['peers changed']

    def test_peers_cleared(self):
        assert compare('group', {'name': 'devs', 'peers': []}, self.CURRENT) == [
            'peers changed']


class TestPostureCheck:

    CURRENT = {
        'id': 'pc-1', 'name': 'os', 'description': 'minimum versions',
        'checks': {
            'nb_version_check': {'min_version': '0.30.0'},
            'geo_location_check': {'action': 'allow',
                                   'locations': [{'country_code': 'DE'}]},
        },
    }

    def desired(self, **fields):
        item = {'name': 'os', 'description': 'minimum versions', 'checks': {
            'nb_version_check': {'min_version': '0.30.0'},
            'geo_location_check': {'action': 'allow',
                                   'locations': [{'country_code': 'DE'}]},
        }}
        item.update(fields)
        return item

    def test_same_checks_are_unchanged(self):
        assert compare('posture_check', self.desired(), self.CURRENT) == []

    def test_description_left_out_is_kept(self):
        item = self.desired()
        del item['description']
        assert compare('posture_check', item, self.CURRENT) == []

    def test_an_empty_description_clears_it(self):
        assert compare('posture_check', self.desired(description=''),
                       self.CURRENT) == ['description changed']

    def test_a_null_description_is_kept(self):
        # The configure role passes a null description as left out.
        assert compare('posture_check', self.desired(description=None),
                       self.CURRENT) == []

    def test_a_null_check_is_not_a_check(self):
        item = self.desired()
        item['checks']['os_version_check'] = None
        assert compare('posture_check', item, self.CURRENT) == []

    def test_changed_minimum_version(self):
        item = self.desired()
        item['checks']['nb_version_check'] = {'min_version': '0.40.0'}
        assert compare('posture_check', item, self.CURRENT) == [
            'checks.nb_version_check changed']

    def test_added_and_removed_checks(self):
        item = self.desired(checks={
            'nb_version_check': {'min_version': '0.30.0'},
            'process_check': {'processes': [{'linux_path': '/usr/bin/x'}]},
        })
        assert compare('posture_check', item, self.CURRENT) == [
            'checks.geo_location_check: - removed',
            'checks.process_check: + added',
        ]

    def test_changed_description(self):
        assert compare('posture_check', self.desired(description='new'),
                       self.CURRENT) == ['description changed']


class TestSetupKey:

    CURRENT = {
        'id': 'sk-1', 'name': 'ci', 'type': 'reusable', 'revoked': False,
        'valid': True, 'usage_limit': 5, 'used_times': 1, 'ephemeral': False,
        'auto_groups': ['g-devs'], 'expires': '2030-01-01T00:00:00Z',
    }

    def test_groups_by_name_are_unchanged(self):
        item = {'name': 'ci', 'key_type': 'reusable', 'usage_limit': 5,
                'auto_groups': ['devs']}
        assert compare('setup_key', item, self.CURRENT) == []

    def test_groups_left_out_are_unchanged(self):
        assert compare('setup_key', {'name': 'ci'}, self.CURRENT) == []

    def test_groups_present_but_null_are_cleared(self):
        # The role resolves a present-but-null list to an empty one.
        assert compare('setup_key', {'name': 'ci', 'auto_groups': None},
                       self.CURRENT) == ['auto_groups changed']

    def test_changed_groups(self):
        item = {'name': 'ci', 'auto_groups': ['devs', 'servers']}
        assert compare('setup_key', item, self.CURRENT) == ['auto_groups changed']

    def test_revoking(self):
        assert compare('setup_key', {'name': 'ci', 'revoked': True},
                       self.CURRENT) == ['revoked: False → True']

    def test_a_revoked_key_is_not_un_revoked(self):
        current = dict(self.CURRENT, revoked=True, valid=False)
        assert compare('setup_key', {'name': 'ci', 'revoked': False}, current) == []

    def test_options_fixed_at_creation_are_not_reported(self):
        item = {'name': 'ci', 'key_type': 'one-off', 'usage_limit': 99,
                'ephemeral': True, 'expires_in': 3600}
        assert compare('setup_key', item, self.CURRENT) == []


class TestDnsZone:

    CURRENT = {
        'id': 'z-1', 'name': 'corp', 'domain': 'corp.example.com',
        'enabled': True, 'enable_search_domain': False,
        'distribution_groups': ['g-devs'],
        'records': [
            {'id': 'r-1', 'name': 'app.corp.example.com', 'type': 'A',
             'content': '10.0.0.1', 'ttl': 300},
            {'id': 'r-2', 'name': 'db.corp.example.com', 'type': 'CNAME',
             'content': 'app.corp.example.com', 'ttl': 60},
        ],
    }

    def desired(self, **fields):
        item = {
            'name': 'corp', 'domain': 'corp.example.com', 'enabled': True,
            'enable_search_domain': False, 'distribution_groups': ['devs'],
            'records': [
                {'name': 'db.corp.example.com', 'type': 'CNAME',
                 'content': 'app.corp.example.com', 'ttl': 60},
                {'name': 'app.corp.example.com', 'type': 'A', 'content': '10.0.0.1'},
            ],
        }
        item.update(fields)
        return item

    def test_same_zone_is_unchanged(self):
        assert compare('dns_zone', self.desired(), self.CURRENT) == []

    @pytest.mark.parametrize('groups, expected', [
        (['servers', 'devs'], []),
        (['devs', 'readers'], ['distribution_groups changed']),
    ])
    def test_distribution_group_membership(self, groups, expected):
        current = dict(self.CURRENT, distribution_groups=[
            {'id': 'g-devs'}, {'id': 'g-servers'},
        ])
        desired = self.desired(distribution_groups=groups)
        ids = dict(GROUP_IDS, readers='g-readers')
        assert compare('dns_zone', desired, current, group_ids=ids) == expected

    def test_records_left_out_are_unchanged(self):
        item = self.desired()
        del item['records']
        assert compare('dns_zone', item, self.CURRENT) == []

    def test_changed_record_content_and_ttl(self):
        item = self.desired(records=[
            {'name': 'app.corp.example.com', 'type': 'A', 'content': '10.0.0.2'},
            {'name': 'db.corp.example.com', 'type': 'CNAME',
             'content': 'app.corp.example.com', 'ttl': 120},
        ])
        assert compare('dns_zone', item, self.CURRENT) == [
            'record[app.corp.example.com A]: content 10.0.0.1 → 10.0.0.2',
            'record[db.corp.example.com CNAME]: ttl 60 → 120',
        ]

    def test_added_and_removed_records(self):
        item = self.desired(records=[
            {'name': 'app.corp.example.com', 'type': 'A', 'content': '10.0.0.1'},
            {'name': 'new.corp.example.com', 'type': 'A', 'content': '10.0.0.9'},
        ])
        assert compare('dns_zone', item, self.CURRENT) == [
            'record[db.corp.example.com CNAME]: - REMOVED',
            'record[new.corp.example.com A]: + NEW',
        ]

    def test_changed_settings(self):
        item = self.desired(enabled=False, enable_search_domain=True,
                            distribution_groups=['servers'])
        assert compare('dns_zone', item, self.CURRENT) == [
            'enabled: True → False',
            'enable_search_domain: False → True',
            'distribution_groups changed',
        ]

    def test_role_defaults_apply_to_options_left_out(self):
        current = dict(self.CURRENT, enabled=False, enable_search_domain=True)
        item = {'name': 'corp', 'domain': 'corp.example.com'}
        assert compare('dns_zone', item, current) == [
            'enabled: False → True',
            'enable_search_domain: True → False',
            'distribution_groups changed',
        ]


class TestServiceDomain:

    CURRENT = {'id': 'd-1', 'domain': 'app.example.com', 'type': 'custom',
               'target_cluster': 'eu.proxy.example.com', 'validated': False}

    def test_same_cluster_is_unchanged(self):
        item = {'domain': 'app.example.com', 'target_cluster': 'eu.proxy.example.com'}
        assert compare('service_domain', item, self.CURRENT, key='domain') == []

    def test_changed_cluster(self):
        item = {'domain': 'app.example.com', 'target_cluster': 'us.proxy.example.com'}
        assert compare('service_domain', item, self.CURRENT, key='domain') == [
            'target_cluster: eu.proxy.example.com → us.proxy.example.com '
            '(delete and re-create)']

    def test_validation_requested_for_an_unvalidated_domain(self):
        item = {'domain': 'app.example.com', 'target_cluster': 'eu.proxy.example.com',
                'validate': True}
        assert compare('service_domain', item, self.CURRENT, key='domain') == [
            'validate: will be validated']

    def test_validation_requested_for_a_validated_domain(self):
        item = {'domain': 'app.example.com', 'target_cluster': 'eu.proxy.example.com',
                'validate': True}
        current = dict(self.CURRENT, validated=True)
        assert compare('service_domain', item, current, key='domain') == []


class TestNetworkResources:

    CURRENT = {
        'id': 'n-1', 'name': 'office', 'description': '', 'routers': [],
        'resources': [
            {'id': 'res-1', 'name': 'printer', 'address': '10.1.0.5/32',
             'description': '', 'enabled': True, 'type': 'host',
             'groups': [{'id': 'g-devs', 'name': 'devs'}]},
            {'id': 'res-2', 'name': '', 'address': '10.2.0.0/24',
             'description': '', 'enabled': True, 'type': 'subnet', 'groups': []},
        ],
    }

    def desired(self, resources):
        return {'name': 'office', 'resources': resources}

    def same(self):
        return [
            {'address': '10.2.0.0/24'},
            {'name': 'printer', 'address': '10.1.0.5/32', 'groups': ['devs']},
        ]

    def test_same_resources_are_unchanged(self):
        assert compare('network', self.desired(self.same()), self.CURRENT) == []

    def test_resources_left_out_are_unchanged(self):
        assert compare('network', {'name': 'office'}, self.CURRENT) == []

    def test_changed_resource_fields(self):
        resources = self.same()
        resources[1] = {'name': 'printer', 'address': '10.1.0.6/32',
                        'description': 'second floor', 'enabled': False,
                        'groups': ['servers']}
        assert compare('network', self.desired(resources), self.CURRENT) == [
            'resource[printer]: address 10.1.0.5/32 → 10.1.0.6/32',
            'resource[printer]: description changed',
            'resource[printer]: enabled True → False',
            'resource[printer]: groups changed',
        ]

    def test_added_and_removed_resources(self):
        resources = [{'name': 'printer', 'address': '10.1.0.5/32', 'groups': ['devs']},
                     {'name': 'nas', 'address': '10.1.0.9/32'}]
        assert compare('network', self.desired(resources), self.CURRENT) == [
            'resource[nas]: + NEW',
            'resource[10.2.0.0/24]: - REMOVED',
        ]

    def test_resources_cleared(self):
        assert compare('network', self.desired([]), self.CURRENT) == [
            'resource[printer]: - REMOVED',
            'resource[10.2.0.0/24]: - REMOVED',
        ]

    def test_resource_ids_alone_cannot_be_compared(self):
        current = dict(self.CURRENT, resources=['res-1', 'res-2'])
        assert compare('network', self.desired(self.same()), current) == [
            'resources: could not be compared (resource details were not fetched)']


class TestNameserverSearchDomains:

    CURRENT = {'id': 'ns-1', 'name': 'office', 'description': '', 'enabled': True,
               'primary': False, 'domains': ['corp.example.com'], 'groups': [],
               'search_domains_enabled': False,
               'nameservers': [{'ip': '10.0.0.53', 'ns_type': 'udp', 'port': 53}]}

    def desired(self, **fields):
        item = {'name': 'office', 'domains': ['corp.example.com'],
                'nameservers': [{'ip': '10.0.0.53'}]}
        item.update(fields)
        return item

    def test_left_out_keeps_the_current_value(self):
        assert compare('dns', self.desired(), self.CURRENT) == []

    def test_left_out_matches_a_group_that_has_it_on(self):
        current = dict(self.CURRENT, search_domains_enabled=True)
        assert compare('dns', self.desired(), current) == []

    def test_same_value_is_unchanged(self):
        assert compare('dns', self.desired(search_domains_enabled=False),
                       self.CURRENT) == []

    def test_enabled_and_primary_written_as_quoted_booleans(self):
        current = dict(self.CURRENT, search_domains_enabled=True)
        assert compare('dns', self.desired(enabled='no', primary='yes'), current) == [
            'enabled: True \u2192 False', 'primary: False \u2192 True']
        assert compare('dns', self.desired(enabled='yes', primary='no'), current) == []

    def test_changed_value(self):
        assert compare('dns', self.desired(search_domains_enabled=True),
                       self.CURRENT) == ['search_domains_enabled: False → True']


class TestOptionsLeftOutOfTheConfig:
    """What an apply does with an option the config leaves out.

    Routers are synced only when stated, and a description left out keeps
    its current value. Stating an empty description clears it.
    """

    NETWORK = {'id': 'n-1', 'name': 'office', 'description': 'HQ', 'resources': [],
               'routers': [{'id': 'r-1', 'peer': 'peer-1', 'metric': 9999,
                            'masquerade': True, 'enabled': True}]}
    NSGROUP = dict(TestNameserverSearchDomains.CURRENT, description='main resolver',
                   search_domains_enabled=True)
    PEERS = {'peer_ids': {'gw': 'peer-1'}, 'peer_id_name': {'peer-1': 'gw'}}

    def nsgroup(self, **fields):
        item = {'name': 'office', 'domains': ['corp.example.com'],
                'nameservers': [{'ip': '10.0.0.53'}]}
        item.update(fields)
        return item

    def test_network_routers_left_out_are_not_removed(self):
        item = {'name': 'office', 'description': 'HQ'}
        assert compare('network', item, self.NETWORK, **self.PEERS) == []

    def test_network_routers_stated_as_empty_are_removed(self):
        item = {'name': 'office', 'description': 'HQ', 'routers': []}
        assert compare('network', item, self.NETWORK, **self.PEERS) == [
            'router[gw]: - REMOVED']

    def test_network_description_left_out_is_kept(self):
        assert compare('network', {'name': 'office'}, self.NETWORK, **self.PEERS) == []

    def test_network_description_stated_as_empty_is_cleared(self):
        item = {'name': 'office', 'description': ''}
        assert compare('network', item, self.NETWORK, **self.PEERS) == [
            'description: "HQ" \u2192 ""']

    def test_nameserver_group_description_left_out_is_kept(self):
        assert compare('dns', self.nsgroup(), self.NSGROUP) == []

    def test_nameserver_group_description_stated_as_empty_is_cleared(self):
        assert compare('dns', self.nsgroup(description=''), self.NSGROUP) == [
            'description changed']


class TestUnknownType:

    def test_simple_type_still_only_checks_existence(self):
        result = netbird_diff([{'name': 'a', 'anything': 1}], {'a': {'anything': 2}})
        assert result['unchanged'] == ['a']


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
