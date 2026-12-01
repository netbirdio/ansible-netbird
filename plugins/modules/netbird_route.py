#!/usr/bin/python
# -*- coding: utf-8 -*-
# Copyright: (c) 2024, Community
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Ansible module for managing NetBird routes."""

from __future__ import absolute_import, division, print_function
__metaclass__ = type

DOCUMENTATION = r'''
---
module: netbird_route
short_description: Manage NetBird routes (deprecated API)
description:
  - Create, update, and delete routes in NetBird.
  - "Note: This uses the deprecated routes API. Consider using networks for new implementations."
version_added: "1.0.0"
author:
  - NetBird (@netbirdio)
options:
  state:
    description:
      - The desired state of the route.
    type: str
    choices: ['present', 'absent']
    default: present
  route_id:
    description:
      - The unique identifier of the route.
      - Required when state is absent or when updating by ID.
      - An update by route_id may state only the options to change. Every
        option left out keeps the route's current value.
    type: str
  network_id:
    description:
      - Network identifier for the route.
    type: str
  network:
    description:
      - Network CIDR (e.g., "10.0.0.0/24").
      - A new route needs either this or O(domains). A task that gives both fails.
      - When updating a route, an unstated network keeps the route's current network.
    type: str
  description:
    description:
      - Description of the route.
      - When creating a route, an unstated description is empty. When updating
        a route, an unstated description keeps the route's current value.
    type: str
  peer_id:
    description:
      - Peer ID to use as the routing peer.
      - Either peer_id or peer_groups must be specified.
      - When updating a route, stating neither keeps the route's current routing
        peer or peer groups. Stating one replaces the other.
    type: str
  peer_groups:
    description:
      - List of peer group IDs to use as routing peers.
      - Either peer_id or peer_groups must be specified.
      - When updating a route, stating neither keeps the route's current routing
        peer or peer groups. Stating one replaces the other.
    type: list
    elements: str
  metric:
    description:
      - Route metric/priority (lower is higher priority).
      - When creating a route, an unstated metric is V(9999). When updating a
        route, an unstated metric keeps the route's current value.
    type: int
  masquerade:
    description:
      - Whether to masquerade (NAT) traffic through the route.
      - When creating a route, an unstated value is V(true). When updating a
        route, an unstated value keeps the route's current value.
    type: bool
  enabled:
    description:
      - Whether the route is enabled.
      - When creating a route, an unstated value is V(true). When updating a
        route, an unstated value keeps the route's current value.
    type: bool
  groups:
    description:
      - List of group IDs that can access this route.
      - Required when creating a route, because the API rejects an empty list.
        When updating a route, an unstated list keeps the route's current groups.
    type: list
    elements: str
  keep_route:
    description:
      - Whether to keep the route when the peer is offline.
      - When creating a route, an unstated value is V(false). When updating a
        route, an unstated value keeps the route's current value.
    type: bool
  domains:
    description:
      - List of domains for DNS routing.
      - A new route needs either this or O(network). A task that gives both fails.
      - When updating a route, an unstated list keeps the route's current
        domains, or its current network when it has no domains.
    type: list
    elements: str
  access_control_groups:
    description:
      - Group IDs allowed to reach the routed network.
      - Without this, any peer the route is distributed to can reach the whole
        routed CIDR. Setting it restricts access to members of these groups,
        which is how a routed CIDR is ACL'd.
      - Omitting the option leaves whatever the route already has untouched;
        pass an empty list to clear it.
    type: list
    elements: str
    version_added: "1.3.0"
  skip_auto_apply:
    description:
      - Whether clients skip applying this exit node route (V(0.0.0.0/0)) automatically.
      - When V(true), the route is offered to clients but each client must select it.
      - Omitting the option leaves whatever the route already has untouched. A new
        route created without it gets the server default, V(false).
    type: bool
    version_added: "1.6.0"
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
- name: Create a route to internal network
  community.ansible_netbird.netbird_route:
    api_url: "https://netbird.example.com"
    api_token: "{{ netbird_token }}"
    network_id: "internal-route"
    network: "172.16.0.0/16"
    description: "Route to internal network"
    peer_id: "gateway-peer-id"
    metric: 100
    masquerade: true
    enabled: true
    groups:
      - "all-peers-group-id"
    state: present

- name: Create a route with peer groups
  community.ansible_netbird.netbird_route:
    api_url: "https://netbird.example.com"
    api_token: "{{ netbird_token }}"
    network_id: "ha-route"
    network: "192.168.0.0/16"
    description: "High availability route"
    peer_groups:
      - "gateway-group-id"
    metric: 100
    masquerade: true
    enabled: true
    groups:
      - "developers-group-id"
    state: present

- name: Create a DNS route
  community.ansible_netbird.netbird_route:
    api_url: "https://netbird.example.com"
    api_token: "{{ netbird_token }}"
    network_id: "apps-route"
    domains:
      - "app.example.com"
    peer_groups:
      - "gateway-group-id"
    groups:
      - "developers-group-id"
    state: present

- name: Disable a route
  community.ansible_netbird.netbird_route:
    api_url: "https://netbird.example.com"
    api_token: "{{ netbird_token }}"
    route_id: "route-id-123"
    enabled: false
    state: present

- name: Delete a route
  community.ansible_netbird.netbird_route:
    api_url: "https://netbird.example.com"
    api_token: "{{ netbird_token }}"
    route_id: "route-id-123"
    state: absent
'''

RETURN = r'''
route:
  description: The route object.
  returned: success
  type: dict
  contains:
    id:
      description: Route ID.
      type: str
    network_id:
      description: Network identifier.
      type: str
    network:
      description: Network CIDR.
      type: str
    description:
      description: Route description.
      type: str
    peer:
      description: Routing peer ID.
      type: str
    peer_groups:
      description: List of routing peer group IDs.
      type: list
    metric:
      description: Route metric.
      type: int
    masquerade:
      description: Whether masquerading is enabled.
      type: bool
    enabled:
      description: Whether route is enabled.
      type: bool
    groups:
      description: List of access group IDs.
      type: list
    access_control_groups:
      description: List of group IDs allowed to reach the routed network.
      type: list
    skip_auto_apply:
      description: Whether clients skip applying this exit node route automatically.
      type: bool
'''

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.community.ansible_netbird.plugins.module_utils.netbird_api import (
    NetBirdAPI,
    NetBirdAPIError,
    extract_ids,
    netbird_argument_spec
)


def find_route_by_network_id(api, network_id):
    """Find a route by network ID."""
    routes, _unused = api.list_routes()
    for route in (routes or []):
        if route.get('network_id') == network_id:
            return route
    return None


def route_needs_update(current, params):
    """Check if route needs to be updated."""
    check_fields = ['network', 'metric', 'masquerade', 'enabled', 'keep_route', 'skip_auto_apply']
    for field in check_fields:
        if params.get(field) is not None and current.get(field) != params[field]:
            return True

    # Check description (normalize None to '')
    if params.get('description') is not None:
        if (current.get('description') or '') != (params['description'] or ''):
            return True

    # Check peer
    if params.get('peer_id') is not None and current.get('peer') != params['peer_id']:
        return True

    # Check peer_groups
    if params.get('peer_groups') is not None:
        current_groups = set(extract_ids(current.get('peer_groups') or []))
        desired_groups = set(extract_ids(params['peer_groups'] or []))
        if current_groups != desired_groups:
            return True

    # Check groups
    if params.get('groups') is not None:
        current_groups = set(extract_ids(current.get('groups') or []))
        desired_groups = set(extract_ids(params['groups'] or []))
        if current_groups != desired_groups:
            return True

    # Domains are passed to api.update_route on every update path;
    # omitting them here meant editing only `domains` produced an
    # identical fingerprint and the change was silently dropped.
    if params.get('domains') is not None:
        current_domains = set(current.get('domains') or [])
        desired_domains = set(params['domains'] or [])
        if current_domains != desired_domains:
            return True

    # Access control groups gate which peers may use the routed CIDR. Like
    # domains above, they are sent on every update path, so leaving them out
    # of the fingerprint would silently drop a requested change.
    if params.get('access_control_groups') is not None:
        current_acl = set(extract_ids(current.get('access_control_groups') or []))
        desired_acl = set(extract_ids(params['access_control_groups'] or []))
        if current_acl != desired_acl:
            return True

    return False


def create_default(value, default):
    """Return the stated value, or the documented create-time default."""
    return default if value is None else value


def run_module():
    """Main module execution."""
    argument_spec = netbird_argument_spec()
    argument_spec.update(
        state=dict(type='str', choices=['present', 'absent'], default='present'),
        route_id=dict(type='str'),
        network_id=dict(type='str'),
        network=dict(type='str'),
        description=dict(type='str'),
        peer_id=dict(type='str'),
        peer_groups=dict(type='list', elements='str'),
        metric=dict(type='int'),
        masquerade=dict(type='bool'),
        enabled=dict(type='bool'),
        groups=dict(type='list', elements='str'),
        keep_route=dict(type='bool'),
        domains=dict(type='list', elements='str'),
        access_control_groups=dict(type='list', elements='str'),
        skip_auto_apply=dict(type='bool')
    )

    module = AnsibleModule(
        argument_spec=argument_spec,
        supports_check_mode=True,
        required_one_of=[
            ('route_id', 'network_id'),
        ],
        mutually_exclusive=[
            ('peer_id', 'peer_groups'),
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
    route_id = module.params['route_id']
    network_id = module.params['network_id']

    result = dict(
        changed=False,
        route={}
    )

    try:
        # Find existing route
        existing_route = None
        if route_id:
            try:
                existing_route, _unused = api.get_route(route_id)
            except NetBirdAPIError as e:
                if e.status_code != 404:
                    raise
        elif network_id:
            existing_route = find_route_by_network_id(api, network_id)

        if state == 'absent':
            if existing_route:
                if not module.check_mode:
                    api.delete_route(existing_route['id'])
                result['changed'] = True
                result['msg'] = 'Route deleted successfully'
            module.exit_json(**result)

        # state == 'present'
        # The API takes exactly one of the two and answers 422 to both.
        if module.params['network'] and module.params['domains']:
            module.fail_json(msg="Give only one of network and domains; a route is either "
                                 "a network route or a DNS route")

        # An empty network is no network; compared as given, it would differ
        # from the placeholder the API reports for a DNS route on every run.
        if not module.params['network']:
            module.params['network'] = None

        if existing_route:
            # update_route only sends the keys it is given a non-None value
            # for, and the route PUT is full-replace, so passing None straight
            # through would clear the route's access control groups on any
            # unrelated edit. Substitute what the route already has.
            effective_acl_groups = module.params['access_control_groups']
            if effective_acl_groups is None:
                effective_acl_groups = extract_ids(
                    existing_route.get('access_control_groups') or [])

            # The API stores false for skip_auto_apply when the PUT leaves it
            # out, so an update that does not state it carries the current
            # value. A route that does not report the field gets none sent.
            effective_skip_auto_apply = module.params['skip_auto_apply']
            if effective_skip_auto_apply is None:
                effective_skip_auto_apply = existing_route.get('skip_auto_apply')

            # The route PUT replaces the whole route and the API requires a
            # network or domains, a peer or peer groups, and non-empty groups.
            # Start from the current route and lay the stated options over it.
            # The pairs peer/peer_groups and network/domains are mutually
            # exclusive on the server, so a stated one replaces the other.
            params = module.params
            effective_domains = params['domains']
            effective_network = params['network']
            if effective_domains is None and effective_network is None:
                if existing_route.get('domains'):
                    effective_domains = existing_route['domains']
                else:
                    effective_network = existing_route.get('network')
            effective_peer = params['peer_id']
            effective_peer_groups = params['peer_groups']
            if effective_peer is None and effective_peer_groups is None:
                if existing_route.get('peer'):
                    effective_peer = existing_route['peer']
                else:
                    effective_peer_groups = extract_ids(existing_route.get('peer_groups') or [])
            effective_groups = params['groups']
            if effective_groups is None:
                effective_groups = extract_ids(existing_route.get('groups') or [])
            if not effective_groups:
                module.fail_json(msg="groups must not be empty; the API requires at least one group on a route")
            effective = {}
            for key in ('description', 'metric', 'masquerade', 'enabled', 'keep_route'):
                effective[key] = params[key] if params[key] is not None else existing_route.get(key)

            # Check if update is needed
            update_params = {
                'network': module.params['network'],
                'description': module.params['description'],
                'peer_id': module.params['peer_id'],
                'peer_groups': module.params['peer_groups'],
                'metric': module.params['metric'],
                'masquerade': module.params['masquerade'],
                'enabled': module.params['enabled'],
                'groups': module.params['groups'],
                'keep_route': module.params['keep_route'],
                'domains': module.params['domains'],
                'access_control_groups': effective_acl_groups,
                'skip_auto_apply': effective_skip_auto_apply,
            }

            if route_needs_update(existing_route, update_params):
                if not module.check_mode:
                    route, _unused = api.update_route(
                        existing_route['id'],
                        network_id=network_id or existing_route.get('network_id'),
                        network=effective_network,
                        description=effective['description'],
                        peer_id=effective_peer,
                        peer_groups=effective_peer_groups,
                        metric=effective['metric'],
                        masquerade=effective['masquerade'],
                        enabled=effective['enabled'],
                        groups=effective_groups,
                        keep_route=effective['keep_route'],
                        domains=effective_domains,
                        access_control_groups=effective_acl_groups,
                        skip_auto_apply=effective_skip_auto_apply
                    )
                    result['route'] = route
                else:
                    result['route'] = existing_route
                result['changed'] = True
            else:
                result['route'] = existing_route
        else:
            # Create new route
            if not network_id:
                module.fail_json(msg="network_id is required when creating a new route")
            if not module.params['network'] and not module.params['domains']:
                module.fail_json(msg="Either network or domains is required when creating a new route")
            if not module.params['peer_id'] and not module.params['peer_groups']:
                module.fail_json(msg="Either peer_id or peer_groups is required when creating a new route")

            if not module.params['groups']:
                module.fail_json(msg="groups is required when creating a new route")

            if not module.check_mode:
                route, _unused = api.create_route(
                    network_id=network_id,
                    network=module.params['network'],
                    description=create_default(module.params['description'], ''),
                    peer_id=module.params['peer_id'],
                    peer_groups=module.params['peer_groups'],
                    metric=create_default(module.params['metric'], 9999),
                    masquerade=create_default(module.params['masquerade'], True),
                    enabled=create_default(module.params['enabled'], True),
                    groups=module.params['groups'],
                    keep_route=create_default(module.params['keep_route'], False),
                    domains=module.params['domains'],
                    access_control_groups=module.params['access_control_groups'],
                    skip_auto_apply=module.params['skip_auto_apply']
                )
                result['route'] = route
            result['changed'] = True

        module.exit_json(**result)

    except NetBirdAPIError as e:
        module.fail_json(msg=str(e), status_code=e.status_code, response=e.response)


def main():
    run_module()


if __name__ == '__main__':
    main()
