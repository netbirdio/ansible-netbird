# -*- coding: utf-8 -*-
# Copyright: (c) 2024-2026, NetBird and contributors
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
"""Unit tests for netbird_policy rule ``authorized_groups``.

Run via:
    ansible-test units --docker default

A ``netbird-ssh`` rule can carry ``authorized_groups``, a map of group id to
the local users its members may log in as. The API replaces a policy's rules
on PUT, so a rule sent without the field loses it. A task that does not state
``authorized_groups`` keeps the value the rule already has (rules are paired
by name). A task that states it sets it, and ``{}`` clears it.

The module's own argument spec is checked with ansible-core's
``ArgumentSpecValidator``, which is what ``AnsibleModule`` uses, so these
tests see the parameters exactly as the module would. ``NetBirdAPI`` is
patched, so no request is made.
"""

from __future__ import absolute_import, division, print_function
__metaclass__ = type

import pytest

from ansible.module_utils.common.arg_spec import ArgumentSpecValidator

from ansible_collections.community.ansible_netbird.plugins.modules import netbird_policy


BASE_PARAMS = {
    'api_url': 'https://api.example.test',
    'api_token': 'token',
    'name': 'ssh-access',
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


def run_module(monkeypatch, params, existing=None, check_mode=False):
    """Drive netbird_policy.main(), returning ``(module, calls)``.

    ``existing`` is the policy the API already holds, if any.
    """
    calls = []
    holder = {}

    def module_factory(**kwargs):
        holder['module'] = ValidatedModule(dict(BASE_PARAMS, **params), **kwargs)
        holder['module'].check_mode = check_mode
        holder['module'].fail_on_invalid_params()
        return holder['module']

    class FakeAPI:
        def __init__(self, *args, **kwargs):
            self.module = holder['module']

        def list_policies(self):
            return ([existing] if existing else []), {}

        def update_policy(self, policy_id, **kwargs):
            calls.append(('update', policy_id, kwargs))
            return dict(existing, **kwargs), {}

        def create_policy(self, **kwargs):
            calls.append(('create', kwargs))
            return dict(kwargs, id='pol-new'), {}

    monkeypatch.setattr(netbird_policy, 'AnsibleModule', module_factory)
    monkeypatch.setattr(netbird_policy, 'NetBirdAPI', FakeAPI)

    with pytest.raises(_Exit):
        netbird_policy.main()

    return holder['module'], calls


def ssh_rule(**overrides):
    """A netbird-ssh rule as the API returns it."""
    rule = {
        'id': 'rule-1',
        'name': 'ssh',
        'description': '',
        'enabled': True,
        'sources': [{'id': 'g-admins', 'name': 'admins'}],
        'destinations': [{'id': 'g-servers', 'name': 'servers'}],
        'bidirectional': False,
        'protocol': 'netbird-ssh',
        'action': 'accept',
        'authorized_groups': {'g-admins': ['root', 'ubuntu']},
    }
    rule.update(overrides)
    return rule


def existing_policy(rules=None, **overrides):
    policy = {
        'id': 'pol-1',
        'name': 'ssh-access',
        'description': 'old description',
        'enabled': True,
        'source_posture_checks': [],
        'rules': rules if rules is not None else [ssh_rule()],
    }
    policy.update(overrides)
    return policy


def task_rule(**overrides):
    """The same rule as a task states it, without authorized_groups."""
    rule = {
        'name': 'ssh',
        'action': 'accept',
        'protocol': 'netbird-ssh',
        'bidirectional': False,
        'sources': ['g-admins'],
        'destinations': ['g-servers'],
    }
    rule.update(overrides)
    return rule


class TestAuthorizedGroupsPreserved:

    def test_an_unstated_authorized_groups_is_sent_back_unchanged(self, monkeypatch):
        module, calls = run_module(
            monkeypatch,
            {'description': 'new description', 'rules': [task_rule()]},
            existing=existing_policy(),
        )
        assert module.fail_kwargs is None, module.fail_kwargs
        assert [c[0] for c in calls] == ['update'], calls
        sent = calls[0][2]['rules']
        assert len(sent) == 1
        assert sent[0]['authorized_groups'] == {'g-admins': ['root', 'ubuntu']}
        assert calls[0][2]['description'] == 'new description'

    def test_an_unchanged_task_sends_no_write(self, monkeypatch):
        module, calls = run_module(
            monkeypatch,
            {'description': 'old description', 'rules': [task_rule()]},
            existing=existing_policy(),
        )
        assert module.fail_kwargs is None, module.fail_kwargs
        assert calls == []
        assert module.exit_kwargs['changed'] is False

    def test_rules_are_paired_by_name_not_position(self, monkeypatch):
        existing = existing_policy(rules=[
            ssh_rule(id='rule-1', name='ops-ssh', authorized_groups={'g-admins': ['root']}),
            ssh_rule(id='rule-2', name='dev-ssh', authorized_groups={'g-admins': ['dev']}),
        ])
        module, calls = run_module(
            monkeypatch,
            {'description': 'new description',
             'rules': [task_rule(name='dev-ssh'), task_rule(name='ops-ssh')]},
            existing=existing,
        )
        assert module.fail_kwargs is None, module.fail_kwargs
        sent = calls[0][2]['rules']
        assert [(r['name'], r['authorized_groups']) for r in sent] == [
            ('dev-ssh', {'g-admins': ['dev']}),
            ('ops-ssh', {'g-admins': ['root']}),
        ]

    def test_a_rule_the_task_leaves_unnamed_pairs_with_an_unnamed_rule(self, monkeypatch):
        unnamed = task_rule()
        del unnamed['name']
        module, calls = run_module(
            monkeypatch,
            {'description': 'new description', 'rules': [unnamed]},
            existing=existing_policy(rules=[ssh_rule(name='')]),
        )
        assert module.fail_kwargs is None, module.fail_kwargs
        sent = calls[0][2]['rules']
        assert sent[0]['authorized_groups'] == {'g-admins': ['root', 'ubuntu']}

    def test_a_new_rule_gets_no_authorized_groups(self, monkeypatch):
        module, calls = run_module(
            monkeypatch,
            {'description': 'old description',
             'rules': [task_rule(), task_rule(name='other-ssh')]},
            existing=existing_policy(),
        )
        assert module.fail_kwargs is None, module.fail_kwargs
        sent = calls[0][2]['rules']
        assert sent[0]['authorized_groups'] == {'g-admins': ['root', 'ubuntu']}
        assert 'authorized_groups' not in sent[1]


class TestAuthorizedGroupsStated:

    def test_a_stated_value_is_sent(self, monkeypatch):
        module, calls = run_module(
            monkeypatch,
            {'description': 'old description',
             'rules': [task_rule(authorized_groups={'g-admins': ['admin']})]},
            existing=existing_policy(),
        )
        assert module.fail_kwargs is None, module.fail_kwargs
        assert [c[0] for c in calls] == ['update'], calls
        assert calls[0][2]['rules'][0]['authorized_groups'] == {'g-admins': ['admin']}

    def test_an_empty_map_clears_it(self, monkeypatch):
        module, calls = run_module(
            monkeypatch,
            {'description': 'old description',
             'rules': [task_rule(authorized_groups={})]},
            existing=existing_policy(),
        )
        assert module.fail_kwargs is None, module.fail_kwargs
        assert [c[0] for c in calls] == ['update'], calls
        assert calls[0][2]['rules'][0]['authorized_groups'] == {}

    def test_an_empty_map_on_a_rule_without_it_is_not_a_change(self, monkeypatch):
        existing = existing_policy(rules=[ssh_rule(authorized_groups=None)])
        del existing['rules'][0]['authorized_groups']
        module, calls = run_module(
            monkeypatch,
            {'description': 'old description',
             'rules': [task_rule(authorized_groups={})]},
            existing=existing,
        )
        assert module.fail_kwargs is None, module.fail_kwargs
        assert calls == []
        assert module.exit_kwargs['changed'] is False

    def test_user_order_is_not_a_change(self, monkeypatch):
        module, calls = run_module(
            monkeypatch,
            {'description': 'old description',
             'rules': [task_rule(authorized_groups={'g-admins': ['ubuntu', 'root']})]},
            existing=existing_policy(),
        )
        assert module.fail_kwargs is None, module.fail_kwargs
        assert calls == []
        assert module.exit_kwargs['changed'] is False

    def test_a_stated_value_is_sent_on_create(self, monkeypatch):
        module, calls = run_module(
            monkeypatch,
            {'rules': [task_rule(authorized_groups={'g-admins': ['root']})]},
        )
        assert module.fail_kwargs is None, module.fail_kwargs
        assert [c[0] for c in calls] == ['create'], calls
        assert calls[0][1]['rules'][0]['authorized_groups'] == {'g-admins': ['root']}

    def test_check_mode_reports_the_change_and_sends_nothing(self, monkeypatch):
        module, calls = run_module(
            monkeypatch,
            {'description': 'old description',
             'rules': [task_rule(authorized_groups={'g-admins': ['admin']})]},
            existing=existing_policy(),
            check_mode=True,
        )
        assert module.fail_kwargs is None, module.fail_kwargs
        assert calls == []
        assert module.exit_kwargs['changed'] is True

    def test_a_value_on_a_rule_that_is_not_netbird_ssh_is_not_a_change(self, monkeypatch):
        """The API keeps authorized_groups only on netbird-ssh rules, so
        comparing it elsewhere would report a change on every run."""
        existing = existing_policy(rules=[ssh_rule(protocol='tcp', ports=['22'])])
        del existing['rules'][0]['authorized_groups']
        module, calls = run_module(
            monkeypatch,
            {'description': 'old description',
             'rules': [task_rule(protocol='tcp', ports=['22'],
                                 authorized_groups={'g-admins': ['root']})]},
            existing=existing,
        )
        assert module.fail_kwargs is None, module.fail_kwargs
        assert calls == []
        assert module.exit_kwargs['changed'] is False
