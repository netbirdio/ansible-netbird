# -*- coding: utf-8 -*-
# Copyright: (c) 2024-2026, NetBird and contributors
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Unit tests for how the configure role's "Apply settings" task passes pq_mlkem_mode.

Run via:
    ansible-test units --docker default

An empty value (null or "") states nothing and must be omitted, exactly as the
pre-flight reads it: passing it on is rejected by Ansible against the module's
choices, after groups and posture checks may already have been written in a
commit run. A bare YAML off loads as boolean false and is a real value, so it
is preserved and reaches netbird_account. The task is rendered with Ansible's
own templar. No request is made.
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

OMIT = '__omit_place_holder__'


def apply_settings_task():
    """The "Apply settings" task, wherever the file nests it (blocks included)."""
    def find(items):
        for item in items:
            if not isinstance(item, dict):
                continue
            if item.get('name') == 'Apply settings':
                return item
            for key in ('block', 'rescue', 'always'):
                if key in item:
                    found = find(item[key])
                    if found is not None:
                        return found
        return None

    with open(TASKS, encoding='utf-8') as f:
        task = find(yaml.safe_load(f))
    assert task is not None, 'the Apply settings task is not in roles/configure/tasks/main.yml'
    return task


def rendered_mode(settings):
    task = apply_settings_task()
    variables = {'netbird_settings': settings, 'omit': OMIT}
    expression = task['community.ansible_netbird.netbird_account']['pq_mlkem_mode']
    return Templar(loader=DataLoader(), variables=variables).template(trust_as_template(expression))


@pytest.mark.parametrize('empty', [None, '', '   '])
def test_an_empty_value_is_omitted(empty):
    assert rendered_mode({'peer_login_expiration': 86400, 'pq_mlkem_mode': empty}) == OMIT


def test_an_absent_value_is_omitted():
    assert rendered_mode({'peer_login_expiration': 86400}) == OMIT


def test_a_bare_yaml_off_is_preserved_as_false():
    assert rendered_mode({'pq_mlkem_mode': False}) is False


@pytest.mark.parametrize('mode', ['off', 'permissive', 'strict'])
def test_a_stated_mode_is_passed_through(mode):
    assert rendered_mode({'pq_mlkem_mode': mode}) == mode
