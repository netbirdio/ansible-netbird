#!/usr/bin/python
# -*- coding: utf-8 -*-
# Copyright: (c) 2026, Community
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Ansible module for managing NetBird event-streaming integrations."""

from __future__ import absolute_import, division, print_function
__metaclass__ = type

DOCUMENTATION = r'''
---
module: netbird_event_stream
short_description: Manage NetBird event-streaming integrations
description:
  - Create, update, and delete event-streaming integrations that send
    activity events to a SIEM or log sink.
  - The server sends a test request to the target when an integration is
    created, and when an update leaves it enabled. It rejects the request if
    that test fails, so the target must be reachable from the NetBird server.
  - This is a NetBird Cloud and Enterprise feature. A self-hosted Community
    server answers 404 for the endpoint and the module then fails with a
    message saying the feature is not available on this server.
  - An integration has no name and the server keeps one per platform. It is
    addressed by O(integration_id) when given, otherwise by O(platform). If
    more than one integration of a platform exists, the module fails instead
    of choosing one.
  - The API masks secret config values with C(****) when it returns an
    integration, so secrets are never compared. See O(secret_config).
version_added: "1.6.0"
author:
  - Jack Carter (@SunsetDrifter)
options:
  state:
    description:
      - The desired state of the integration.
    type: str
    choices: ['present', 'absent']
    default: present
  integration_id:
    description:
      - Numeric identifier of the integration, as returned by the API.
      - When given, the integration is addressed by this id and not looked
        up by O(platform).
    type: int
  platform:
    description:
      - Event-streaming platform.
      - Required to create an integration and to find one without
        O(integration_id). The server keeps one integration per platform.
      - Immutable after creation. Giving a different platform together with
        O(integration_id) fails the task.
    type: str
    choices: ['datadog', 's3', 'firehose', 'generic_http']
  enabled:
    description:
      - Whether the integration is enabled.
      - Defaults to C(true) on create; omit to keep the current value on update.
    type: bool
  config:
    description:
      - Platform-specific, non-secret settings as key and string value pairs,
        for example C(url) for C(generic_http).
      - Every value is a string. For C(generic_http), C(headers) is a JSON
        object written as a string, in the form C({"header-name":"header-value"}).
      - Keys the task does not name keep their current value on update.
      - The API masks C(generic_http) header values inside C(headers). For
        such a value only the header names are compared, so a changed header
        value alone is not detected. A value masked as a whole is not
        compared at all.
      - Required to create an integration, together with or instead of
        O(secret_config).
    type: dict
  secret_config:
    description:
      - Platform-specific secret settings such as tokens, access keys and
        auth header values, as key and string value pairs.
      - Never logged and never returned by the module.
      - The API returns secret values masked, so a changed secret alone is
        not detected and does not make the task report C(changed). The values
        are sent on create and whenever the task updates the integration for
        another reason.
      - Keys the task does not name keep their stored value on update.
    type: dict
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
- name: Send activity events to an HTTP endpoint
  community.ansible_netbird.netbird_event_stream:
    api_url: "https://api.netbird.io"
    api_token: "{{ netbird_token }}"
    platform: generic_http
    config:
      url: "https://siem.example.com/netbird-events"
    secret_config:
      headers: "{{ {'Authorization': 'Bearer ' ~ siem_token} | to_json }}"
    enabled: true
    state: present

- name: Disable an integration by id
  community.ansible_netbird.netbird_event_stream:
    api_url: "https://api.netbird.io"
    api_token: "{{ netbird_token }}"
    integration_id: 7
    enabled: false

- name: Remove the generic HTTP integration
  community.ansible_netbird.netbird_event_stream:
    api_url: "https://api.netbird.io"
    api_token: "{{ netbird_token }}"
    platform: generic_http
    state: absent
'''

RETURN = r'''
integration:
  description:
    - The event-streaming integration as the API returns it.
    - Secret config values are masked and values given in O(secret_config)
      never appear. After a delete, or when nothing exists to delete, it is empty.
    - Under C(check_mode) it is the current integration, or the request that
      would be sent.
  returned: success
  type: dict
  sample:
    id: 7
    platform: generic_http
    enabled: true
    config:
      url: "https://siem.example.com/netbird-events"
      auth_header: "****"
msg:
  description: Outcome of a delete.
  returned: when an integration was deleted
  type: str
  sample: Integration deleted successfully
'''

import json

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.community.ansible_netbird.plugins.module_utils.netbird_api import (
    NetBirdAPI,
    NetBirdAPIError,
    netbird_argument_spec
)

MASK = '****'

# Config keys the API returns as stored, so they are always compared as they are.
NEVER_MASKED = frozenset(['url'])

UNAVAILABLE_MSG = (
    "the event-streaming API is not available on this server (HTTP 404). "
    "Event streaming is a NetBird Cloud and Enterprise feature; a self-hosted "
    "Community server does not provide it."
)


def is_masked(value):
    """True when the API put its mask in ``value``, as a whole or in part.

    A secret comes back as ``****``; generic_http headers come back as a JSON
    object whose values are masked, some only in part (``Bearer ****``).
    """
    return isinstance(value, str) and MASK in value


def _json_object(value):
    """``value`` parsed as a JSON object, or None when it is not one."""
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


def value_differs(current, desired):
    """Compare one stated config value against the current one.

    A masked current value cannot be compared. When both sides are JSON
    objects the keys still can be, and so can any value the API left unmasked.
    """
    if not is_masked(current):
        return current != desired
    current_obj, desired_obj = _json_object(current), _json_object(desired)
    if current_obj is None or desired_obj is None:
        return False
    if set(current_obj) != set(desired_obj):
        return True
    return any(
        not is_masked(current_obj[key]) and current_obj[key] != desired_obj[key]
        for key in desired_obj
    )


def scrub(integration, secrets):
    """Copy of ``integration`` with any supplied secret value replaced by the mask."""
    clean = dict(integration or {})
    config = clean.get('config')
    if isinstance(config, dict):
        clean['config'] = {
            k: (MASK if v in secrets else v) for k, v in config.items()
        }
    return clean


def config_differs(current, desired):
    """True when a stated non-secret config value differs from the current one."""
    current = current or {}
    for key, value in desired.items():
        if key not in current:
            return True
        if key in NEVER_MASKED:
            if current[key] != value:
                return True
        elif value_differs(current[key], value):
            return True
    return False


def build_body(params, current=None):
    """Build the request body from the config the task states.

    The server merges config per key on update, so current values are not
    sent back: a masked one is not the secret and would replace it.
    """
    current = current or {}
    config = dict(params.get('config') or {})
    config.update(params.get('secret_config') or {})
    if params.get('enabled') is not None:
        enabled = params['enabled']
    else:
        enabled = current.get('enabled', True)
    body = {
        'platform': current.get('platform') or params.get('platform'),
        'enabled': enabled,
    }
    if config or not current:
        body['config'] = config
    return body


def find_matches(integrations, params):
    """Integrations of the stated platform. The server keeps one per platform."""
    return [
        item for item in integrations or []
        if item.get('platform') == params.get('platform')
    ]


def run_module():
    """Main module execution."""
    argument_spec = netbird_argument_spec()
    argument_spec.update(
        state=dict(type='str', choices=['present', 'absent'], default='present'),
        integration_id=dict(type='int'),
        platform=dict(type='str', choices=['datadog', 's3', 'firehose', 'generic_http']),
        enabled=dict(type='bool'),
        config=dict(type='dict'),
        secret_config=dict(type='dict', no_log=True),
    )

    module = AnsibleModule(
        argument_spec=argument_spec,
        supports_check_mode=True,
        required_one_of=[('integration_id', 'platform')],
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
    integration_id = params['integration_id']
    secrets = set(str(v) for v in (params.get('secret_config') or {}).values())

    overlap = set(params.get('config') or {}) & set(params.get('secret_config') or {})
    if overlap:
        module.fail_json(msg="keys given in both config and secret_config: %s" % ', '.join(sorted(overlap)))

    result = dict(changed=False, integration={})

    def exit_with(**kwargs):
        result.update(kwargs)
        result['integration'] = scrub(result['integration'], secrets)
        module.exit_json(**result)

    def list_all():
        try:
            items, _unused = api.list_event_streams()
        except NetBirdAPIError as e:
            if e.status_code == 404:
                module.fail_json(msg=UNAVAILABLE_MSG, status_code=404)
            raise
        return items

    try:
        existing = None
        if integration_id is not None:
            try:
                existing, _unused = api.get_event_stream(integration_id)
            except NetBirdAPIError as e:
                if e.status_code != 404:
                    raise
                # 404 means either no such integration or no such endpoint.
                list_all()

            if existing is None and state == 'present':
                module.fail_json(msg="event-streaming integration %s does not exist" % integration_id)
        else:
            matches = find_matches(list_all(), params)
            if len(matches) > 1:
                module.fail_json(msg=(
                    "found %d %s event-streaming integrations -- refusing to guess which one "
                    "was meant. Address the intended one with integration_id."
                    % (len(matches), params.get('platform'))
                ))
            existing = matches[0] if matches else None

        if existing and params.get('platform') and existing.get('platform') != params['platform']:
            module.fail_json(msg=(
                "integration %s is a %s integration; the platform cannot be changed after creation"
                % (existing.get('id'), existing.get('platform'))
            ))

        if state == 'absent':
            if existing:
                if not module.check_mode:
                    api.delete_event_stream(existing['id'])
                exit_with(changed=True, integration={}, msg='Integration deleted successfully')
            exit_with()

        # state == 'present'
        desired = build_body(params, current=existing)

        if existing:
            needs_update = (
                (params.get('enabled') is not None and bool(existing.get('enabled')) != params['enabled'])
                or config_differs(existing.get('config'), params.get('config') or {})
            )
            if not needs_update:
                exit_with(integration=existing)
            if module.check_mode:
                predicted = dict(existing, enabled=desired['enabled'])
                predicted['config'] = dict(existing.get('config') or {}, **desired.get('config', {}))
                exit_with(changed=True, integration=predicted)
            updated, _unused = api.update_event_stream(existing['id'], desired)
            exit_with(changed=True, integration=updated)

        if not params.get('platform'):
            module.fail_json(msg='platform is required to create an integration')
        if not (params.get('config') or params.get('secret_config')):
            module.fail_json(msg='config is required to create an integration')
        if module.check_mode:
            exit_with(changed=True, integration=desired)

        created, _unused = api.create_event_stream(desired)
        # The server creates an integration enabled whatever the request says.
        if isinstance(created, dict) and created.get('id') is not None \
                and created.get('enabled') is not None and bool(created['enabled']) != desired['enabled']:
            created, _unused = api.update_event_stream(
                created['id'], {'platform': desired['platform'], 'enabled': desired['enabled']})
        exit_with(changed=True, integration=created)

    except NetBirdAPIError as e:
        module.fail_json(msg=str(e), status_code=e.status_code, response=e.response)


def main():
    run_module()


if __name__ == '__main__':
    main()
