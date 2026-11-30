#!/usr/bin/python
# -*- coding: utf-8 -*-
# Copyright: (c) 2026, Community
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Ansible module for managing NetBird self-hosted proxy access tokens."""

from __future__ import absolute_import, division, print_function
__metaclass__ = type

DOCUMENTATION = r'''
---
module: netbird_proxy_token
short_description: Manage NetBird self-hosted proxy access tokens
description:
  - Create and revoke the account-scoped access tokens that a self-hosted
    reverse proxy uses to register (C(/api/reverse-proxies/proxy-tokens)).
  - A token cannot be changed after it is created. It can only be revoked,
    and a revoked token stays listed.
  - Tokens are matched by O(name) among the tokens that can still be used,
    which are those that are neither revoked nor expired. When more than one
    such token has the name, the module fails. Use O(token_id) to revoke one
    of them.
version_added: "1.6.0"
author:
  - NetBird (@netbirdio)
options:
  state:
    description:
      - The desired state of the token.
      - V(present) creates a token when no usable token has the name.
      - V(absent) revokes the token. By name, it also revokes expired
        tokens with that name, which the API leaves unrevoked.
    type: str
    choices: ['present', 'absent']
    default: present
  name:
    description:
      - Name of the token.
      - Required when O(state=present). With O(state=absent), either this or
        O(token_id) is required.
    type: str
  token_id:
    description:
      - The unique identifier of the token to revoke.
      - Only used with O(state=absent).
    type: str
  expires_in:
    description:
      - Lifetime of a new token in seconds. V(0) means the token never
        expires.
      - Only used when a token is created. It does not change an existing
        token.
    type: int
    default: 0
extends_documentation_fragment:
  - community.ansible_netbird.netbird
attributes:
  check_mode:
    description: Can run in C(check_mode) and predict changes without modifying the target.
    support: full
  diff_mode:
    description: This module does not report a diff of the changes it makes.
    support: none
notes:
  - The token's secret is returned in RV(token.plain_token) only by the task
    that creates the token. It cannot be read again. Set C(no_log) to V(true)
    on the task and on every task that handles the registered result, and
    store the secret at once.
  - Re-running a task for a token that already exists reports no change and
    returns no secret. To get a new secret, revoke the token and create it
    again.
  - An expired token is not revoked by the API and stays listed. A task with
    O(state=present) creates a new token beside it.
requirements:
  - python >= 3.9
'''

EXAMPLES = r'''
- name: Create a token for a self-hosted proxy
  community.ansible_netbird.netbird_proxy_token:
    api_url: "https://netbird.example.com"
    api_token: "{{ netbird_token }}"
    name: "proxy-eu-1"
    expires_in: 2592000  # 30 days
    state: present
  register: proxy_token
  no_log: true  # the result carries the secret

- name: Store the secret (only available from the task that created the token)
  ansible.builtin.copy:
    content: "{{ proxy_token.token.plain_token }}"
    dest: "/etc/netbird-proxy/token"
    mode: "0600"
  no_log: true
  when: proxy_token.token.plain_token is defined

- name: Create a token that never expires
  community.ansible_netbird.netbird_proxy_token:
    api_url: "https://netbird.example.com"
    api_token: "{{ netbird_token }}"
    name: "proxy-lab"
    state: present
  register: lab_token
  no_log: true

- name: Revoke a token by name
  community.ansible_netbird.netbird_proxy_token:
    api_url: "https://netbird.example.com"
    api_token: "{{ netbird_token }}"
    name: "proxy-eu-1"
    state: absent

- name: Revoke a token by ID
  community.ansible_netbird.netbird_proxy_token:
    api_url: "https://netbird.example.com"
    api_token: "{{ netbird_token }}"
    token_id: "d2abc3def4ghi5jkl6mn"
    state: absent
'''

RETURN = r'''
token:
  description:
    - The token object.
    - Empty when O(state=absent) finds no token to revoke, and in check mode
      when a token would be created.
  returned: success
  type: dict
  contains:
    id:
      description: Token ID.
      type: str
    name:
      description: Token name.
      type: str
    created_at:
      description: When the token was created.
      type: str
    expires_at:
      description: When the token expires. Absent for a token that never expires.
      type: str
    last_used:
      description: When the token was last used. Absent for a token that was never used.
      type: str
    revoked:
      description: Whether the token is revoked.
      type: bool
    plain_token:
      description:
        - The token's secret. Returned only by the task that creates the
          token.
        - This is a live credential. Ansible cannot mark a single return
          field as sensitive, so set C(no_log) to V(true) on any task that
          registers or handles this result.
      type: str
'''

from datetime import datetime, timezone

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.community.ansible_netbird.plugins.module_utils.netbird_api import (
    NetBirdAPI,
    NetBirdAPIError,
    netbird_argument_spec
)


def parse_time(value):
    """Parse an API timestamp such as ``2026-11-09T14:21:14.814712345Z``.

    Returns None when the value is missing or cannot be read.
    """
    if not value or not isinstance(value, str):
        return None
    text = value.strip()
    if text.endswith('Z'):
        text = text[:-1] + '+00:00'
    # datetime.fromisoformat() reads at most six fractional digits.
    head, dot, rest = text.partition('.')
    if dot:
        digits = ''
        while rest and rest[0].isdigit():
            digits, rest = digits + rest[0], rest[1:]
        text = '%s.%s%s' % (head, (digits + '000000')[:6], rest)
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def is_expired(token, now=None):
    """Whether the token's ``expires_at`` has passed.

    A token without ``expires_at`` never expires. The API also writes the
    zero time (year 1) for one, which is not an expiry.
    """
    expires_at = parse_time(token.get('expires_at'))
    if expires_at is None or expires_at.year <= 1:
        return False
    return expires_at <= (now or datetime.now(timezone.utc))


def is_usable(token, now=None):
    """Whether a proxy could still register with the token."""
    return not token.get('revoked') and not is_expired(token, now)


def run_module():
    """Main module execution."""
    argument_spec = netbird_argument_spec()
    argument_spec.update(
        state=dict(type='str', choices=['present', 'absent'], default='present'),
        name=dict(type='str'),
        # no_log=False: this is the token's identifier, not its secret.
        token_id=dict(type='str', no_log=False),
        expires_in=dict(type='int', default=0)
    )

    module = AnsibleModule(
        argument_spec=argument_spec,
        supports_check_mode=True,
        required_if=[
            ('state', 'present', ['name']),
            ('state', 'absent', ['name', 'token_id'], True),
        ]
    )

    api = NetBirdAPI(
        module,
        module.params['api_url'],
        module.params['api_token'],
        module.params['validate_certs'],
        timeout=module.params['timeout']
    )

    state = module.params['state']
    name = module.params['name']
    token_id = module.params['token_id']
    expires_in = module.params['expires_in']

    if expires_in < 0:
        module.fail_json(msg="expires_in must be 0 or more seconds, got %d" % expires_in)

    result = dict(
        changed=False,
        token={}
    )

    try:
        tokens, _unused = api.list_proxy_tokens()
        tokens = tokens or []

        if state == 'absent':
            if token_id:
                matches = [t for t in tokens if t.get('id') == token_id]
            else:
                matches = [t for t in tokens if t.get('name') == name]
                usable = [t for t in matches if is_usable(t)]
                if len(usable) > 1:
                    module.fail_json(msg=(
                        "found %d usable proxy tokens named '%s'. "
                        "Revoke the intended one by token_id." % (len(usable), name)))
                # The usable token first, so it is the one returned. Expired
                # tokens with the name are not revoked yet, so they are
                # revoked with it.
                matches = usable + [t for t in matches if not is_usable(t)]
            to_revoke = [t for t in matches if not t.get('revoked')]
            if matches:
                result['token'] = (to_revoke or matches)[0]
            for token in to_revoke:
                if not module.check_mode:
                    api.delete_proxy_token(token['id'])
                result['changed'] = True
                result['msg'] = 'Proxy token revoked'
            module.exit_json(**result)

        # state == 'present'
        usable = [t for t in tokens if t.get('name') == name and is_usable(t)]
        if len(usable) > 1:
            module.fail_json(msg=(
                "found %d usable proxy tokens named '%s'. Revoke the ones "
                "that are not needed by token_id." % (len(usable), name)))

        if usable:
            # A token cannot be changed, and its secret cannot be read again.
            result['token'] = usable[0]
            result['msg'] = 'Proxy token already exists'
        else:
            if not module.check_mode:
                token, _unused = api.create_proxy_token(name=name, expires_in=expires_in)
                result['token'] = token
                if isinstance(token, dict) and token.get('plain_token'):
                    module.warn(
                        "A new proxy token was created; its secret is in the "
                        "'plain_token' return field and is shown only once. "
                        "Store it securely and set no_log: true on tasks that "
                        "register or handle this result."
                    )
            result['changed'] = True

        module.exit_json(**result)

    except NetBirdAPIError as e:
        module.fail_json(msg=str(e), status_code=e.status_code, response=e.response)


def main():
    run_module()


if __name__ == '__main__':
    main()
