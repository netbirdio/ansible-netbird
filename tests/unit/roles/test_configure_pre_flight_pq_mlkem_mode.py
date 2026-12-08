# -*- coding: utf-8 -*-
# Copyright: (c) 2024-2026, NetBird and contributors
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Unit tests for how the configure role's pre-flight reads pq_mlkem_mode.

Run via:
    ansible-test units --docker default

The pre-flight selects the empty-value fallback ('off', which means "nothing
stated" and skips the capability check) for an absent, null, empty or
whitespace-only value — a whitespace-only value survives default('off', true)
as a real value and then the capability assert fails on a server older than
0.85.0, in preview and in apply, before anything changes. Boolean false (a
bare YAML off) keeps its original meaning, and a stated mode is trimmed and
lowercased. The task is rendered with Ansible's own templar. No request is
made.
"""

from __future__ import absolute_import, division, print_function
__metaclass__ = type

import os

import pytest
import yaml

from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar

try:
    # ansible-core 2.19+ renders only template strings marked as trusted.
    from ansible.template import trust_as_template
except ImportError:
    def trust_as_template(value):
        return value

TASKS = os.path.join(
    os.path.dirname(__file__), '..', '..', '..',
    'roles', 'configure', 'tasks', 'main.yml')


def pre_flight_task():
    """The pre-flight set_fact that reads pq_mlkem_mode, wherever the file nests it."""
    def find(items):
        for item in items:
            if not isinstance(item, dict):
                continue
            if item.get('name') == 'Pre-flight: read the pq_mlkem_mode the config states':
                return item
            for key in ('block', 'rescue', 'always'):
                if key in item:
                    found = find(item[key])
                    if found is not None:
                        return found
        return None

    with open(TASKS, encoding='utf-8') as f:
        task = find(yaml.safe_load(f))
    assert task is not None, 'the pre-flight task is not in roles/configure/tasks/main.yml'
    return task


def rendered_mode(settings):
    task = pre_flight_task()
    variables = {'netbird_settings': settings}
    expression = task['ansible.builtin.set_fact']['_pf_pq_mode']
    return Templar(loader=DataLoader(), variables=variables).template(trust_as_template(expression))


@pytest.mark.parametrize('nothing', [None, '', '   ', ' \t '])
def test_an_empty_or_whitespace_value_states_nothing(nothing):
    assert rendered_mode({'peer_login_expiration': 86400, 'pq_mlkem_mode': nothing}) == 'off'


def test_an_absent_value_states_nothing():
    assert rendered_mode({'peer_login_expiration': 86400}) == 'off'


def test_a_stated_mode_is_trimmed_and_lowercased():
    assert rendered_mode({'pq_mlkem_mode': ' STRICT '}) == 'strict'
    assert rendered_mode({'pq_mlkem_mode': 'Permissive'}) == 'permissive'


def test_boolean_values_keep_their_original_reading():
    # The original expression mapped a bare YAML off (false) to 'off' and true to 'true';
    # the trim must not change that.
    assert rendered_mode({'pq_mlkem_mode': False}) == 'off'
    assert rendered_mode({'pq_mlkem_mode': True}) == 'true'
