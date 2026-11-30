#!/usr/bin/python
# -*- coding: utf-8 -*-
# Copyright: (c) 2024, Community
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Ansible module for managing NetBird user invites."""

from __future__ import absolute_import, division, print_function
__metaclass__ = type

DOCUMENTATION = r'''
---
module: netbird_invite
short_description: Manage NetBird user invites
description:
  - Create, delete, and regenerate user invites in NetBird.
  - Invites are used to onboard new users to a NetBird account.
  - Invites cannot be updated, only created, deleted, or regenerated. When an invite for the email already exists
    and its name, role or groups differ from the values the task states, the module warns and leaves the invite as it is.
  - Invite links are only available on NetBird instances that use the embedded identity provider. Elsewhere,
    including NetBird Cloud, the API answers 412. There, invite a user by creating them with
    M(community.ansible_netbird.netbird_user) and O(community.ansible_netbird.netbird_user#module:email).
version_added: "1.0.0"
author:
  - NetBird (@netbirdio)
options:
  state:
    description:
      - The desired state of the user invite.
    type: str
    choices: ['present', 'absent']
    default: present
  invite_id:
    description:
      - The unique identifier of the user invite.
      - Can be used to delete a specific invite when state is absent.
    type: str
  email:
    description:
      - Email address for the invite.
      - Required when state is present.
    type: str
  name:
    description:
      - Name of the invited user.
      - Required when creating a new invite.
      - Not required when the invite already exists, or when regenerating or deleting an invite.
    type: str
  role:
    description:
      - Role to assign to the invited user.
      - The API rejects C(owner) for invites; C(billing_admin), C(network_admin) and C(auditor) are accepted.
      - When creating an invite and this is not specified, the invite is created with the C(user) role.
    type: str
    choices: ['admin', 'user', 'network_admin', 'auditor', 'billing_admin']
  auto_groups:
    description:
      - List of group IDs to auto-assign to the invited user.
      - When creating an invite and this is not specified, the invite is created with no groups.
    type: list
    elements: str
  expires_in:
    description:
      - Expiration time for the invite in seconds.
    type: int
  regenerate:
    description:
      - If true and an invite already exists for the email, regenerate the invite token.
    type: bool
    default: false
extends_documentation_fragment:
  - community.ansible_netbird.netbird
attributes:
  check_mode:
    description: Can run in C(check_mode) and predict changes without modifying the target.
    support: full
  diff_mode:
    description: This module does not report a diff of the changes it makes.
    support: none
requirements:
  - python >= 3.9
'''

EXAMPLES = r'''
- name: Create a user invite
  community.ansible_netbird.netbird_invite:
    api_url: "https://netbird.example.com"
    api_token: "{{ netbird_token }}"
    email: "newuser@example.com"
    name: "New User"
    role: "user"
    auto_groups:
      - "group-id-1"
    expires_in: 604800
    state: present

- name: Create an admin invite
  community.ansible_netbird.netbird_invite:
    api_url: "https://netbird.example.com"
    api_token: "{{ netbird_token }}"
    email: "admin@example.com"
    name: "Admin User"
    role: "admin"
    state: present

- name: Create a network admin invite
  community.ansible_netbird.netbird_invite:
    api_url: "https://netbird.example.com"
    api_token: "{{ netbird_token }}"
    email: "network-admin@example.com"
    name: "Network Admin"
    role: "network_admin"
    state: present

- name: Regenerate an existing invite
  community.ansible_netbird.netbird_invite:
    api_url: "https://netbird.example.com"
    api_token: "{{ netbird_token }}"
    email: "newuser@example.com"
    regenerate: true
    state: present

- name: Delete an invite by email
  community.ansible_netbird.netbird_invite:
    api_url: "https://netbird.example.com"
    api_token: "{{ netbird_token }}"
    email: "newuser@example.com"
    state: absent

- name: Delete an invite by ID
  community.ansible_netbird.netbird_invite:
    api_url: "https://netbird.example.com"
    api_token: "{{ netbird_token }}"
    invite_id: "invite-id-123"
    state: absent
'''

RETURN = r'''
invite:
  description: The user invite object.
  returned: success
  type: dict
  contains:
    id:
      description: Invite ID.
      type: str
    email:
      description: Invited user email.
      type: str
    name:
      description: Invited user name.
      type: str
    role:
      description: Assigned role.
      type: str
    auto_groups:
      description: Auto-assigned group IDs.
      type: list
    expires_at:
      description: Invite expiration timestamp.
      type: str
    created_at:
      description: Invite creation timestamp.
      type: str
    expired:
      description: Whether the invite has expired.
      type: bool
'''

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.community.ansible_netbird.plugins.module_utils.netbird_api import (
    NetBirdAPI,
    NetBirdAPIError,
    netbird_argument_spec
)


def find_invite_by_email(api, email):
    """Find a user invite by email address."""
    invites, _unused = api.list_user_invites()
    for invite in (invites or []):
        if invite.get('email') == email:
            return invite
    return None


def differing_fields(invite, name, role, auto_groups):
    """Names the stated options whose value is not the one the invite has."""
    differing = []
    if name is not None and name != invite.get('name'):
        differing.append('name')
    if role is not None and role != invite.get('role'):
        differing.append('role')
    if auto_groups is not None and sorted(auto_groups) != sorted(invite.get('auto_groups') or []):
        differing.append('auto_groups')
    return differing


def run_module():
    """Main module execution."""
    argument_spec = netbird_argument_spec()
    argument_spec.update(
        state=dict(type='str', choices=['present', 'absent'], default='present'),
        invite_id=dict(type='str'),
        email=dict(type='str'),
        name=dict(type='str'),
        role=dict(type='str', choices=['admin', 'user', 'network_admin', 'auditor', 'billing_admin']),
        auto_groups=dict(type='list', elements='str'),
        expires_in=dict(type='int'),
        regenerate=dict(type='bool', default=False)
    )

    module = AnsibleModule(
        argument_spec=argument_spec,
        supports_check_mode=True,
        required_if=[
            ('state', 'present', ['email']),
        ]
    )

    state = module.params['state']
    invite_id = module.params['invite_id']
    email = module.params['email']
    name = module.params['name']
    role = module.params['role']
    auto_groups = module.params['auto_groups']
    expires_in = module.params['expires_in']
    regenerate = module.params['regenerate']

    api = NetBirdAPI(
        module,
        module.params['api_url'],
        module.params['api_token'],
        module.params['validate_certs'],
        timeout=module.params['timeout']
    )

    result = dict(
        changed=False,
        invite={}
    )

    try:
        if state == 'absent':
            if invite_id:
                if not module.check_mode:
                    api.delete_user_invite(invite_id)
                result['changed'] = True
                result['msg'] = 'User invite deleted successfully'
            elif email:
                existing_invite = find_invite_by_email(api, email)
                if existing_invite:
                    if not module.check_mode:
                        api.delete_user_invite(existing_invite['id'])
                    result['changed'] = True
                    result['msg'] = 'User invite deleted successfully'
            module.exit_json(**result)

        # state == 'present'
        existing_invite = find_invite_by_email(api, email)

        if existing_invite:
            differing = differing_fields(existing_invite, name, role, auto_groups)
            if differing:
                module.warn(
                    "The invite for %s already exists and differs from the task in: %s. "
                    "Invites cannot be updated, so it was left as it is. To apply the change, "
                    "delete the invite and create it again, which issues a new link."
                    % (email, ', '.join(differing))
                )
            if regenerate:
                # Regenerate the invite token
                if not module.check_mode:
                    invite, _unused = api.regenerate_user_invite(
                        existing_invite['id'],
                        expires_in=expires_in
                    )
                    result['invite'] = invite
                else:
                    result['invite'] = existing_invite
                result['changed'] = True
            else:
                # Invite already exists, return it
                result['invite'] = existing_invite
                result['msg'] = 'User invite already exists'
        else:
            # Create new invite. The API rejects an invite without a name.
            if not name:
                module.fail_json(msg="name is required when creating a user invite")
            if not module.check_mode:
                invite, _unused = api.create_user_invite(
                    email=email,
                    name=name,
                    role=role or 'user',
                    auto_groups=auto_groups or [],
                    expires_in=expires_in
                )
                result['invite'] = invite
            result['changed'] = True

        module.exit_json(**result)

    except NetBirdAPIError as e:
        module.fail_json(msg=str(e), status_code=e.status_code, response=e.response)


def main():
    run_module()


if __name__ == '__main__':
    main()
