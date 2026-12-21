# -*- coding: utf-8 -*-
# Copyright: (c) 2026, NetBird and contributors
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Unit tests for the preview diff of a network's routers.

Run via:
    ansible-test units --docker default

``netbird_network`` matches a group router by its sorted peer group IDs,
defaults ``masquerade`` and ``enabled`` to true, and reads quoted booleans as
its argument spec does. The preview has to do the same.
"""

from __future__ import absolute_import, division, print_function
__metaclass__ = type

import pytest

from ansible_collections.community.ansible_netbird.plugins.filter.netbird_diff import (
    netbird_diff,
)


GROUP_IDS = {'devs': 'g-devs', 'servers': 'g-servers'}


def api_router(**overrides):
    """A router as the API returns it."""
    router = {'id': 'rt-1', 'peer': 'peer-1', 'peer_groups': None, 'metric': 9999,
              'masquerade': True, 'enabled': True}
    router.update(overrides)
    return router


def group_router(*groups):
    return api_router(peer='', peer_groups=list(groups))


def preview(routers, current, group_ids=None):
    """The preview's change lines for network ``office``."""
    result = netbird_diff(
        [{'name': 'office', 'routers': routers}],
        {'office': {'id': 'net-1', 'name': 'office', 'description': '',
                    'routers': current, 'resources': []}},
        'network', peer_ids={'gw': 'peer-1'}, peer_id_name={'peer-1': 'gw'},
        group_ids=GROUP_IDS if group_ids is None else group_ids)
    return result['changed'].get('office', [])


def cfg(**fields):
    """A config router. masquerade is stated, so only the field under test differs."""
    fields.setdefault('masquerade', True)
    return fields


class TestGroupRouters:

    def test_a_router_for_other_groups_is_replaced(self):
        assert preview([cfg(peer_groups=['servers'])], [group_router('g-devs')]) == [
            'router[peer_groups: servers]: + NEW',
            'router[peer_groups: devs]: - REMOVED',
        ]

    def test_the_same_groups_in_any_order_match(self):
        assert preview([cfg(peer_groups=['servers', 'devs'])],
                       [group_router('g-devs', 'g-servers')]) == []

    def test_a_group_written_as_its_id_matches(self):
        assert preview([cfg(peer_groups=['g-servers'])], [group_router('g-servers')]) == []

    def test_a_group_name_resolves_before_an_id(self):
        # The role resolves the name first, so this config means g-other.
        clashing = {'servers': 'g-servers', 'g-servers': 'g-other'}
        assert preview([cfg(peer_groups=['g-servers'])], [group_router('g-other')], clashing) == []
        assert preview([cfg(peer_groups=['g-servers'])], [group_router('g-servers')], clashing) == [
            'router[peer_groups: g-servers]: + NEW',
            'router[peer_groups: servers]: - REMOVED',
        ]

    def test_groups_are_keyed_by_id_not_by_name(self):
        # Both read 'a, b' by name, but the module sees two keys.
        group_ids = {'a, b': 'g-ab', 'a': 'g-a', 'b': 'g-b'}
        assert preview([cfg(peer_groups=['a, b'])], [group_router('g-a', 'g-b')], group_ids) == [
            'router[peer_groups: a, b]: + NEW',
            'router[peer_groups: a, b]: - REMOVED',
        ]

    @pytest.mark.parametrize('groups', [[123], [None, 'devs']])
    def test_groups_that_are_not_names_do_not_crash(self, groups):
        assert preview([cfg(peer_groups=groups)], [group_router('g-devs')])[0].endswith('+ NEW')


class TestDuplicateRouters:
    # netbird_network keeps the last router for a key.

    @pytest.mark.parametrize('field, current', [
        pytest.param('peer_groups', group_router('g-servers'), id='group router'),
        pytest.param('peer', api_router(), id='peer router'),
    ])
    def test_the_last_router_for_a_key_wins(self, field, current):
        ref = ['servers'] if field == 'peer_groups' else 'gw'
        current = dict(current, masquerade=False)
        routers = [{field: ref, 'masquerade': True, 'enabled': 'False'}, {field: ref, 'enabled': 'True'}]
        label = 'peer_groups: servers' if field == 'peer_groups' else 'gw'
        assert preview(routers, [current]) == ['router[{0}]: masquerade False \u2192 True'.format(label)]


class TestRouterBooleans:

    @pytest.mark.parametrize('field', ['masquerade', 'enabled'])
    @pytest.mark.parametrize('stored', ['left out', None])
    def test_the_api_value_is_read_as_it_is(self, field, stored):
        # The module compares the stored value as it is, so a missing one is updated.
        current = api_router()
        if stored == 'left out':
            del current[field]
        else:
            current[field] = stored
        assert preview([cfg(peer='gw')], [current]) == ['router[gw]: {0} None \u2192 True'.format(field)]

    def test_masquerade_left_out_is_true(self):
        assert preview([{'peer': 'gw'}], [api_router()]) == []
        assert preview([{'peer': 'gw'}], [api_router(masquerade=False)]) == [
            'router[gw]: masquerade False \u2192 True']

    @pytest.mark.parametrize('field', ['enabled', 'masquerade'])
    @pytest.mark.parametrize('value', ['false', 'no'])
    def test_a_quoted_false_is_false(self, field, value):
        assert preview([cfg(peer='gw', **{field: value})], [api_router()]) == [
            'router[gw]: {0} True \u2192 False'.format(field)]

    @pytest.mark.parametrize('field', ['enabled', 'masquerade'])
    def test_a_quoted_true_is_true(self, field):
        # The control for the quoted false cases.
        assert preview([cfg(peer='gw', **{field: 'yes'})], [api_router()]) == []


class TestRefusedRouters:

    @pytest.mark.parametrize('router, refused', [
        pytest.param(cfg(peer='gw', peer_groups=['devs']), True, id='peer and peer_groups'),
        pytest.param(cfg(peer='gw', peer_groups=[]), True, id='peer and empty peer_groups'),
        pytest.param(cfg(peer='gw', peer_groups=None), True, id='peer and null peer_groups'),
        pytest.param(cfg(peer='gw'), False, id='peer alone'),
    ])
    def test_peer_and_peer_groups_on_one_router_are_refused(self, router, refused):
        # netbird_network fails the task, so the description change is not applied either.
        result = netbird_diff(
            [{'name': 'office', 'description': 'HQ', 'routers': [router]}],
            {'office': {'id': 'net-1', 'name': 'office', 'description': '',
                        'routers': [api_router()], 'resources': []}},
            'network', peer_ids={'gw': 'peer-1'}, peer_id_name={'peer-1': 'gw'}, group_ids=GROUP_IDS)
        expected = (['routers: refused by netbird_network: parameters are mutually exclusive: peer|peer_groups']
                    if refused else ['description: "" \u2192 "HQ"'])
        assert result['changed'] == {'office': expected}
        assert result['unchanged'] == []
