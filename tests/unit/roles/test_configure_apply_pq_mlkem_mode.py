# -*- coding: utf-8 -*-
# Copyright: (c) 2024-2026, NetBird and contributors
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Unit tests for how the configure role's "Apply settings" task passes pq_mlkem_mode.

Run via:
    ansible-test units --docker default

The apply task must send the same canonical mode the pre-flight read
(``_pf_pq_mode``): a value the pre-flight accepted has to survive the module's
choices validation too, or the failure lands at "Apply settings", after groups
and posture checks may already have been written in a commit run. A padded or
mixed-case value (' STRICT ') pre-flights as strict, so that is what apply must
send; a bare YAML off (boolean false) is read as 'off'; an empty value (null or
"") states nothing and is omitted. Both tasks are rendered with Ansible's own
templar, one feeding the other, the way the play runs them. No request is made.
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


def _find_task(items, name):
    def find(items):
        for item in items:
            if not isinstance(item, dict):
                continue
            if item.get('name') == name:
                return item
            for key in ('block', 'rescue', 'always'):
                if key in item:
                    found = find(item[key])
                    if found is not None:
                        return found
        return None

    with open(TASKS, encoding='utf-8') as f:
        task = find(yaml.safe_load(f))
    assert task is not None, 'the "%s" task is not in roles/configure/tasks/main.yml' % name
    return task


def pre_flight_mode(settings):
    """Render the pre-flight's canonical mode for these settings."""
    task = _find_task(_load_tasks(), 'Pre-flight: read the pq_mlkem_mode the config states')
    variables = {'netbird_settings': settings}
    expression = task['ansible.builtin.set_fact']['_pf_pq_mode']
    return Templar(loader=DataLoader(), variables=variables).template(trust_as_template(expression))


def _load_tasks():
    with open(TASKS, encoding='utf-8') as f:
        return yaml.safe_load(f)


def apply_settings_task():
    """The "Apply settings" task, wherever the file nests it (blocks included)."""
    return _find_task(_load_tasks(), 'Apply settings')


def rendered_mode(settings):
    """Render "Apply settings" the way the play reaches it: pre-flight first.

    The pre-flight set_fact runs earlier in the same tasks file, so by the time
    "Apply settings" is rendered, ``_pf_pq_mode`` holds the canonical mode for
    exactly these settings. Feeding one rendering into the other is the
    cross-layer check: what the pre-flight accepted is what apply sends.
    """
    task = apply_settings_task()
    variables = {'netbird_settings': settings,
                 '_pf_pq_mode': pre_flight_mode(settings),
                 'omit': OMIT}
    expression = task['community.ansible_netbird.netbird_account']['pq_mlkem_mode']
    return Templar(loader=DataLoader(), variables=variables).template(trust_as_template(expression))


@pytest.mark.parametrize('empty', [None, '', '   '])
def test_an_empty_value_is_omitted(empty):
    assert rendered_mode({'peer_login_expiration': 86400, 'pq_mlkem_mode': empty}) == OMIT


def test_an_absent_value_is_omitted():
    assert rendered_mode({'peer_login_expiration': 86400}) == OMIT


def test_a_bare_yaml_off_is_passed_as_the_off_it_means():
    # The module's choices accept only the strings off/permissive/strict; the raw
    # boolean is rejected there, so the apply must send the canonical 'off'.
    assert rendered_mode({'pq_mlkem_mode': False}) == 'off'


@pytest.mark.parametrize('mode', ['off', 'permissive', 'strict'])
def test_a_stated_mode_is_passed_through(mode):
    assert rendered_mode({'pq_mlkem_mode': mode}) == mode


@pytest.mark.parametrize('stated,canonical', [
    (' STRICT ', 'strict'),
    ('  Permissive  ', 'permissive'),
    (' OFF ', 'off'),
])
def test_a_padded_or_mixed_case_mode_is_passed_canonically(stated, canonical):
    # The pre-flight trims and lowercases before its capability check, so
    # ' STRICT ' pre-flights as strict on a supporting server; the apply must
    # send that same canonical mode, not the raw value the module would reject
    # after groups and posture checks may already have been written.
    assert rendered_mode({'pq_mlkem_mode': stated}) == canonical


def test_the_module_choices_accept_every_mode_the_pre_flight_passes():
    # Cross-layer guard: whatever reaches "Apply settings" must be a mode the
    # module's choices (off/permissive/strict) accept.
    for settings in ({'pq_mlkem_mode': False}, {'pq_mlkem_mode': ' STRICT '},
                     {'pq_mlkem_mode': 'off'}, {'pq_mlkem_mode': 'Permissive'}):
        mode = rendered_mode(settings)
        assert mode in ('off', 'permissive', 'strict'), mode
