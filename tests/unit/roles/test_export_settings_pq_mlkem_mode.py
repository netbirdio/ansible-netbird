# -*- coding: utf-8 -*-
# Copyright: (c) 2024-2026, NetBird and contributors
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Unit tests for how the export role's settings template writes pq_mlkem_mode.

Run via:
    ansible-test units --docker default

The mode is quoted, because YAML reads a bare off as false. A server without
the setting does not report it, and nothing is written.

The template is rendered with Ansible's own templar. No request is made.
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

TEMPLATE = os.path.join(
    os.path.dirname(__file__), '..', '..', '..',
    'roles', 'export', 'templates', 'export', 'settings.yml.j2')


def render(settings):
    variables = {
        'netbird_api_url': 'https://netbird.example.com',
        'ansible_date_time': {'date': '2026-01-01'},
        'accounts_data': {'data': [{'id': 'acc-1', 'settings': settings}]},
        'group_id_map': {},
    }
    with open(TEMPLATE, encoding='utf-8') as f:
        source = f.read()
    rendered = Templar(loader=DataLoader(), variables=variables).template(trust_as_template(source))
    return yaml.safe_load(rendered)['netbird_settings']


@pytest.mark.parametrize('mode', ['off', 'permissive', 'strict'])
def test_reported_mode_is_written_as_a_string(mode):
    assert render({'peer_login_expiration': 86400, 'pq_mlkem_mode': mode})['pq_mlkem_mode'] == mode


def test_unreported_mode_is_not_written():
    assert render({'peer_login_expiration': 86400}) == {'peer_login_expiration': 86400}
