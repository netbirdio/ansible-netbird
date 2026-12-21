# -*- coding: utf-8 -*-
# Copyright: (c) 2024-2026, NetBird and contributors
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Unit tests for the roles' own requests to the NetBird API.

Run via:
    ansible-test units --docker default

A few role tasks call the API with ``ansible.builtin.uri`` and send the API
token in the ``Authorization`` header. The module's default follows a
redirected GET and keeps the request headers, so the token would go to
wherever a redirect points. Each of these tasks has to refuse redirects, as
the collection's own client does.

Refusing redirects makes the URL matter: a ``netbird_api_url`` written with a
trailing slash gives ``//api/...``, which NetBird Cloud answers with a
redirect. Each task has to drop the slash, as the modules do.

The task files are read as YAML and each URL is rendered with Ansible's own
templar. No request is made.
"""

from __future__ import absolute_import, division, print_function
__metaclass__ = type

import glob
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

ROLES = os.path.join(os.path.dirname(__file__), '..', '..', '..', 'roles')
URI = ('ansible.builtin.uri', 'uri')


def walk(tasks):
    for task in tasks or []:
        if not isinstance(task, dict):
            continue
        yield task
        for section in ('block', 'rescue', 'always'):
            yield from walk(task.get(section))


def uri_tasks():
    found = []
    for path in sorted(glob.glob(os.path.join(ROLES, '*', 'tasks', '*.yml'))):
        with open(path, encoding='utf-8') as f:
            tasks = yaml.safe_load(f)
        for task in walk(tasks):
            for module in URI:
                if module in task:
                    label = '%s: %s' % (os.path.relpath(path, ROLES), task.get('name'))
                    found.append(pytest.param(task[module], id=label))
    return found


URI_TASKS = uri_tasks()


def test_the_roles_have_uri_tasks():
    # The export role's two reads, the configure role's two.
    assert len(URI_TASKS) >= 4


@pytest.mark.parametrize('args', URI_TASKS)
def test_uri_task_does_not_follow_redirects(args):
    assert args.get('follow_redirects') == 'none'


@pytest.mark.parametrize('api_url', [
    'https://netbird.example.com',
    'https://netbird.example.com/',
    'https://netbird.example.com//',
])
@pytest.mark.parametrize('args', URI_TASKS)
def test_uri_task_drops_a_trailing_slash_from_the_api_url(args, api_url):
    variables = {'netbird_api_url': api_url, 'item': {'id': 'net-1', 'name': 'office'}}
    url = Templar(loader=DataLoader(), variables=variables).template(trust_as_template(args['url']))
    assert url.startswith('https://netbird.example.com/api/networks/net-1/')


def test_preview_router_read_runs_in_check_mode():
    # Ansible skips a uri task in check mode, and the preview then shows every router as new.
    with open(os.path.join(ROLES, 'configure', 'tasks', 'main.yml'), encoding='utf-8') as f:
        tasks = list(walk(yaml.safe_load(f)))
    task = next(t for t in tasks if t.get('name') == 'Fetch routers for each network (preview diff)')
    assert task.get('check_mode') is False
