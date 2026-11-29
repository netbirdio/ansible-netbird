# -*- coding: utf-8 -*-
# Copyright: (c) 2024-2026, NetBird and contributors
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
"""netbird_api must import without ``ansible.module_utils.six``.

Run via:
    ansible-test units --docker default

ansible-core deprecates ``ansible.module_utils.six`` and removes it in 2.24.
Every module in the collection loads ``netbird_api``, so an import from six
there would break all of them at once. The test makes six unimportable, the
way it will be on 2.24, and imports the client fresh.
"""

from __future__ import absolute_import, division, print_function
__metaclass__ = type

import importlib
import sys

MODULE_UTILS = 'ansible_collections.community.ansible_netbird.plugins.module_utils'
NETBIRD_API = MODULE_UTILS + '.netbird_api'
SIX = 'ansible.module_utils.six'


def test_netbird_api_imports_without_six(monkeypatch):
    # Load the client's other dependencies first, so only six is missing.
    importlib.import_module(NETBIRD_API)
    # A fresh import rebinds the package attribute too; put it back afterwards
    # so other tests keep the original module.
    package = sys.modules[MODULE_UTILS]
    monkeypatch.setattr(package, 'netbird_api', package.netbird_api)

    for name in [n for n in sys.modules if n == SIX or n.startswith(SIX + '.')]:
        monkeypatch.setitem(sys.modules, name, None)
    monkeypatch.setitem(sys.modules, SIX, None)
    monkeypatch.delitem(sys.modules, NETBIRD_API)

    module = importlib.import_module(NETBIRD_API)

    assert module.NetBirdAPI
