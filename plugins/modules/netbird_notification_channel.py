#!/usr/bin/python
# -*- coding: utf-8 -*-
# Copyright: (c) 2026, Community
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Ansible module for managing NetBird notification channels."""

from __future__ import absolute_import, division, print_function
__metaclass__ = type

DOCUMENTATION = r'''
---
module: netbird_notification_channel
short_description: Manage NetBird notification channels
description:
  - Create, update, and delete the channels NetBird sends activity
    notifications to (C(/api/integrations/notifications/channels)), by email
    or to a webhook.
  - A channel has no name. An account holds at most one email channel and
    any number of webhook channels. A channel is addressed by O(channel_id)
    when given. Otherwise an email channel is found by its O(type) and a
    webhook channel by its O(url). If more than one webhook channel has the
    URL, the module fails instead of choosing one.
  - The API returns webhook header values masked, so they are never
    compared. See O(headers).
version_added: "1.6.0"
author:
  - NetBird (@netbirdio)
options:
  state:
    description:
      - The desired state of the channel.
    type: str
    choices: ['present', 'absent']
    default: present
  channel_id:
    description:
      - Identifier of the channel, as returned by the API.
      - When given, the channel is addressed by this id and not looked up
        by O(type) and O(url). Use it to change the URL of a webhook
        channel.
    type: str
  type:
    description:
      - The kind of channel.
      - Required without O(channel_id).
      - Cannot be changed. Giving another type together with
        O(channel_id) fails the task.
    type: str
    choices: ['email', 'webhook']
  emails:
    description:
      - Email addresses the notifications are sent to. Their order does
        not matter.
      - Required to create an email channel. Left out on update, the
        current addresses are kept.
      - Only for an email channel. Giving it for a webhook channel fails
        the task.
    type: list
    elements: str
  url:
    description:
      - Webhook URL the notifications are sent to. NetBird requires
        C(https).
      - Required for a webhook channel without O(channel_id).
      - Only for a webhook channel, like O(headers). Giving either for an
        email channel fails the task.
    type: str
  headers:
    description:
      - HTTP headers sent with every webhook request, as header name and
        value pairs.
      - Never logged. The API returns the values masked, so only the
        header names are compared. A changed value alone is not detected
        and does not make the task report C(changed). The headers are sent
        on create and whenever the task updates the channel.
      - The API replaces the whole channel on update and cannot be given
        the stored values back. A task that changes a channel which has
        headers must therefore state O(headers) again, and fails when it
        does not.
      - An empty dict removes the headers.
    type: dict
  event_types:
    description:
      - Codes of the activity events the channel is notified of, for
        example C(user.join) or C(peer.add). Their order does not matter.
      - M(community.ansible_netbird.netbird_info) with
        C(resource=notification_event_types) lists the codes the server
        supports.
      - Required to create a channel, with at least one code. Left out on
        update, the current list is kept.
    type: list
    elements: str
  enabled:
    description:
      - Whether the channel is active.
      - Defaults to C(true) on create. Left out on update, the current
        value is kept.
    type: bool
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
- name: Email the operations team when a user or a peer joins
  community.ansible_netbird.netbird_notification_channel:
    api_url: "https://netbird.example.com"
    api_token: "{{ netbird_token }}"
    type: email
    emails:
      - ops@example.com
    event_types:
      - user.join
      - peer.add
    state: present

- name: Send peer approval requests to a webhook
  community.ansible_netbird.netbird_notification_channel:
    api_url: "https://netbird.example.com"
    api_token: "{{ netbird_token }}"
    type: webhook
    url: "https://hooks.example.com/netbird"
    headers:
      Authorization: "Bearer {{ webhook_token }}"
    event_types:
      - peer.pending.approval
    state: present
  register: approvals_hook

- name: Disable the email channel
  community.ansible_netbird.netbird_notification_channel:
    api_url: "https://netbird.example.com"
    api_token: "{{ netbird_token }}"
    type: email
    enabled: false

- name: Move the webhook channel to another URL
  community.ansible_netbird.netbird_notification_channel:
    api_url: "https://netbird.example.com"
    api_token: "{{ netbird_token }}"
    channel_id: "{{ approvals_hook.channel.id }}"
    url: "https://hooks.example.com/netbird-v2"
    headers:
      Authorization: "Bearer {{ webhook_token }}"

- name: Remove the webhook channel
  community.ansible_netbird.netbird_notification_channel:
    api_url: "https://netbird.example.com"
    api_token: "{{ netbird_token }}"
    type: webhook
    url: "https://hooks.example.com/netbird-v2"
    state: absent
'''

RETURN = r'''
channel:
  description:
    - The notification channel. Webhook header values are masked.
    - In check mode, the channel as the task would leave it.
    - With O(state=absent), the channel that was removed, or an empty dict
      when there was none.
  returned: success
  type: dict
  sample:
    id: "ch8i4ug6lnn4g9hqv7m0"
    type: webhook
    target:
      url: "https://hooks.example.com/netbird"
      headers:
        Authorization: "****"
    event_types: ["peer.pending.approval"]
    enabled: true
'''

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.community.ansible_netbird.plugins.module_utils.netbird_api import (
    NetBirdAPI,
    NetBirdAPIError,
    netbird_argument_spec
)

MASK = '****'


def scrub(channel):
    """Copy of ``channel`` with every webhook header value masked."""
    clean = dict(channel or {})
    target = clean.get('target')
    if isinstance(target, dict) and target.get('headers'):
        clean['target'] = dict(target, headers=dict((name, MASK) for name in target['headers']))
    return clean


def find_matches(channels, params):
    """Channels the task addresses without an id: by type, and for a webhook by URL."""
    matches = [c for c in channels or [] if c.get('type') == params['type']]
    if params['type'] == 'webhook':
        matches = [c for c in matches if (c.get('target') or {}).get('url') == params['url']]
    return matches


def build_body(params, current=None):
    """The whole channel as the task wants it; what it leaves out stays as it is.

    Stored header values are not in ``current`` (the API masks them), so the
    body carries headers only when the task states them.
    """
    current = current or {}
    current_target = current.get('target') or {}
    channel_type = current.get('type') or params['type']

    if channel_type == 'email':
        emails = params['emails'] if params['emails'] is not None else current_target.get('emails')
        target = {'emails': list(emails or [])}
    else:
        target = {'url': params['url'] if params['url'] is not None else current_target.get('url')}
        if params['headers']:
            target['headers'] = dict(params['headers'])

    if params['event_types'] is not None:
        event_types = list(params['event_types'])
    else:
        event_types = list(current.get('event_types') or [])
    if params['enabled'] is not None:
        enabled = params['enabled']
    else:
        enabled = current.get('enabled', True)

    return {
        'type': channel_type,
        'target': target,
        'event_types': event_types,
        'enabled': enabled,
    }


def channel_needs_update(current, body, params):
    """True when the channel the task wants differs from the current one."""
    current_target = current.get('target') or {}
    if set(current.get('event_types') or []) != set(body['event_types']):
        return True
    if bool(current.get('enabled', True)) != bool(body['enabled']):
        return True
    if body['type'] == 'email':
        return set(current_target.get('emails') or []) != set(body['target']['emails'])
    if current_target.get('url') != body['target']['url']:
        return True
    if params['headers'] is None:
        return False
    return set(current_target.get('headers') or {}) != set(params['headers'])


def run_module():
    """Main module execution."""
    argument_spec = netbird_argument_spec()
    argument_spec.update(
        state=dict(type='str', choices=['present', 'absent'], default='present'),
        channel_id=dict(type='str'),
        type=dict(type='str', choices=['email', 'webhook']),
        emails=dict(type='list', elements='str'),
        url=dict(type='str'),
        headers=dict(type='dict', no_log=True),
        event_types=dict(type='list', elements='str'),
        enabled=dict(type='bool'),
    )

    module = AnsibleModule(
        argument_spec=argument_spec,
        supports_check_mode=True,
        required_one_of=[('channel_id', 'type')],
    )

    api = NetBirdAPI(
        module,
        module.params['api_url'],
        module.params['api_token'],
        module.params['validate_certs'],
        timeout=module.params['timeout'],
    )

    params = module.params
    state = params['state']
    channel_id = params['channel_id']

    result = dict(changed=False, channel={})

    def exit_with(**kwargs):
        result.update(kwargs)
        result['channel'] = scrub(result['channel'])
        module.exit_json(**result)

    try:
        existing = None
        if channel_id is not None:
            try:
                existing, _unused = api.get_notification_channel(channel_id)
            except NetBirdAPIError as e:
                if e.status_code != 404:
                    raise
            if existing is None and state == 'present':
                module.fail_json(msg="notification channel %s does not exist" % channel_id)
            if existing and params['type'] and params['type'] != existing.get('type'):
                module.fail_json(msg=(
                    "notification channel %s is a %s channel; the type of a channel cannot be changed"
                    % (channel_id, existing.get('type'))))
        else:
            if params['type'] == 'webhook' and not params['url']:
                module.fail_json(msg="url is required to find a webhook channel without channel_id")
            channels, _unused = api.list_notification_channels()
            matches = find_matches(channels, params)
            if len(matches) > 1:
                module.fail_json(msg=(
                    "%d webhook notification channels have the url %s (ids %s); give channel_id to choose one"
                    % (len(matches), params['url'], ', '.join(str(c.get('id')) for c in matches))))
            existing = matches[0] if matches else None

        if state == 'present':
            channel_type = existing.get('type') if existing else params['type']
            other_type_options = ('url', 'headers') if channel_type == 'email' else ('emails',)
            misplaced = [o for o in other_type_options if params[o] is not None]
            if misplaced:
                module.fail_json(msg="%s cannot be given for %s channel: only %s applies to it" % (
                    ' and '.join(misplaced),
                    'an email' if channel_type == 'email' else 'a webhook',
                    'emails' if channel_type == 'email' else 'url and headers'))
            if params['event_types'] is not None and not params['event_types']:
                module.fail_json(msg="event_types cannot be empty: a notification channel needs at least one event type")
            if params['emails'] is not None and not params['emails']:
                module.fail_json(msg="emails cannot be empty: an email channel needs at least one address")

        if state == 'absent':
            if existing:
                if not module.check_mode:
                    api.delete_notification_channel(existing['id'])
                exit_with(changed=True, channel=existing)
            exit_with()

        if existing:
            body = build_body(params, existing)
            if not channel_needs_update(existing, body, params):
                exit_with(channel=existing)
            stored_headers = (existing.get('target') or {}).get('headers')
            if body['type'] == 'webhook' and stored_headers and params['headers'] is None:
                module.fail_json(msg=(
                    "notification channel %s has headers (%s) that this update would remove: the API "
                    "replaces the whole channel and does not return header values. Give headers again, "
                    "or an empty dict to remove them"
                    % (existing['id'], ', '.join(sorted(stored_headers)))))
            if module.check_mode:
                exit_with(changed=True, channel=dict(body, id=existing['id']))
            updated, _unused = api.update_notification_channel(existing['id'], body)
            exit_with(changed=True, channel=updated)

        if params['type'] == 'email' and not params['emails']:
            module.fail_json(msg="emails is required to create an email channel")
        if not params['event_types']:
            module.fail_json(msg="event_types is required to create a notification channel, with at least one event type")
        body = build_body(params)
        if module.check_mode:
            exit_with(changed=True, channel=body)
        created, _unused = api.create_notification_channel(body)
        exit_with(changed=True, channel=created)

    except NetBirdAPIError as e:
        module.fail_json(msg=str(e), status_code=e.status_code, response=e.response)


def main():
    run_module()


if __name__ == '__main__':
    main()
