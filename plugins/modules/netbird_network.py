#!/usr/bin/python
# -*- coding: utf-8 -*-
# Copyright: (c) 2024, Community
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Ansible module for managing NetBird networks."""

from __future__ import absolute_import, division, print_function
__metaclass__ = type

DOCUMENTATION = r'''
---
module: netbird_network
short_description: Manage NetBird networks with routers and resources
description:
  - Create, update, and delete networks in NetBird.
  - Manage network routers (routing peers) and resources (network CIDRs/addresses).
  - This module provides full routing capabilities, replacing the deprecated routes API.
version_added: "1.0.0"
author:
  - NetBird (@netbirdio)
options:
  state:
    description:
      - The desired state of the network.
    type: str
    choices: ['present', 'absent']
    default: present
  network_id:
    description:
      - The unique identifier of the network.
      - Required when state is absent or when updating by ID.
    type: str
  name:
    description:
      - Name of the network.
      - Required when creating a new network.
    type: str
  description:
    description:
      - Description of the network.
      - When creating a network, an unstated description is empty. When
        updating a network, an unstated description keeps the network's
        current value.
    type: str
  routers:
    description:
      - List of routers (routing peers) for this network.
      - Routers are matched by peer or peer_groups combination.
      - Routers not in this list will be removed from the network.
      - Set to empty list to remove all routers.
      - Omit to leave existing routers unchanged.
    type: list
    elements: dict
    suboptions:
      peer:
        description:
          - Peer ID to use as the routing peer.
          - Either peer or peer_groups must be specified.
        type: str
      peer_groups:
        description:
          - List of peer group IDs to use as routing peers.
          - Either peer or peer_groups must be specified.
        type: list
        elements: str
      metric:
        description:
          - Route metric/priority (lower is higher priority).
        type: int
        default: 9999
      masquerade:
        description:
          - Whether to masquerade (NAT) traffic through this router.
          - Defaults to V(true), matching the dashboard, which enables it on
            every routing peer it creates. Traffic then leaves the router with
            the router's own source address.
          - Set to V(false) to preserve the original client address, which the
            destination network must then have a route back for.
          - The default changed from V(false) to V(true) in version 1.3.0. A
            router created before then, and declared without an explicit value,
            is updated to V(true) on the next run - set V(false) explicitly to
            keep the old behaviour.
        type: bool
        default: true
      enabled:
        description:
          - Whether the router is enabled.
        type: bool
        default: true
  resources:
    description:
      - List of resources (network addresses, CIDRs, or domains) for this network.
      - Resources are matched by O(resources[].name), falling back to
        O(resources[].address) for resources that have no name. Editing the
        address of a named resource is therefore an update in place, which keeps
        its ID and anything referring to it.
      - Renaming one is the other side of that. The new name matches nothing
        that exists, so the resource is deleted and recreated with a new ID, and
        policy rules pointing at the old ID by C(destination_resource) will need
        reapplying. Change a named resource's address freely; treat a rename as
        a replacement. An unnamed resource is identified by its address, so
        changing that is a replacement too.
      - Resources not in this list will be removed from the network.
      - Set to empty list to remove all resources.
      - Omit to leave existing resources unchanged.
    type: list
    elements: dict
    suboptions:
      address:
        description:
          - Network address, CIDR, or domain name.
          - Supports direct hosts (1.1.1.1), subnets (172.16.0.0/16), domains (example.com), and wildcards (*.example.com).
        type: str
        required: true
      name:
        description:
          - Name of the resource, and its identity for matching. Two resources
            in one network must not share a name.
        type: str
        default: ''
      description:
        description:
          - Description of the resource.
        type: str
        default: ''
      enabled:
        description:
          - Whether the resource is enabled.
        type: bool
        default: true
      groups:
        description:
          - List of group IDs that can access this resource.
        type: list
        elements: str
        default: []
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
- name: Create a simple network
  community.ansible_netbird.netbird_network:
    api_url: "https://netbird.example.com"
    api_token: "{{ netbird_token }}"
    name: "office-network"
    description: "Main office network"
    state: present

- name: Create a network with routers and resources (full routing)
  community.ansible_netbird.netbird_network:
    api_url: "https://netbird.example.com"
    api_token: "{{ netbird_token }}"
    name: "internal-network"
    description: "Internal corporate network"
    routers:
      - peer: "gateway-peer-id"
        metric: 100
        masquerade: true
    resources:
      - address: "172.16.0.0/16"
        name: "internal-range"
        description: "All internal IPs"
        groups:
          - "all-users-group-id"
    state: present

- name: Create HA network with multiple routers using peer groups
  community.ansible_netbird.netbird_network:
    api_url: "https://netbird.example.com"
    api_token: "{{ netbird_token }}"
    name: "ha-network"
    description: "High availability network with failover"
    routers:
      - peer_groups:
          - "primary-gateways-group"
        metric: 100
        masquerade: true
      - peer_groups:
          - "backup-gateways-group"
        metric: 200
        masquerade: true
    resources:
      - address: "192.168.0.0/16"
        name: "private-networks"
        groups:
          - "developers-group-id"
          - "ops-group-id"
      - address: "172.16.0.0/12"
        name: "docker-networks"
        groups:
          - "developers-group-id"
    state: present

- name: Create network with domain-based routing
  community.ansible_netbird.netbird_network:
    api_url: "https://netbird.example.com"
    api_token: "{{ netbird_token }}"
    name: "internal-services"
    description: "Route traffic to internal domains"
    routers:
      - peer: "dns-gateway-peer-id"
        metric: 100
        masquerade: true
    resources:
      # Route specific domain
      - address: "internal.example.com"
        name: "internal-portal"
        groups:
          - "all-users-group-id"
      # Route all subdomains with wildcard
      - address: "*.corp.example.com"
        name: "corp-subdomains"
        description: "All corporate subdomains"
        groups:
          - "employees-group-id"
      # Mix domains and IPs in the same network
      - address: "10.100.0.0/16"
        name: "backend-services"
        groups:
          - "developers-group-id"
    state: present

- name: Update network - add new resource
  community.ansible_netbird.netbird_network:
    api_url: "https://netbird.example.com"
    api_token: "{{ netbird_token }}"
    name: "internal-network"
    routers:
      - peer: "gateway-peer-id"
        metric: 100
        masquerade: true
    resources:
      - address: "172.16.0.0/16"
        name: "internal-range"
        groups:
          - "all-users-group-id"
      - address: "100.64.0.0/10"
        name: "cgnat-range"
        groups:
          - "all-users-group-id"
    state: present

- name: Remove all routers and resources from network
  community.ansible_netbird.netbird_network:
    api_url: "https://netbird.example.com"
    api_token: "{{ netbird_token }}"
    name: "internal-network"
    routers: []
    resources: []
    state: present

- name: Delete a network
  community.ansible_netbird.netbird_network:
    api_url: "https://netbird.example.com"
    api_token: "{{ netbird_token }}"
    network_id: "network-id-123"
    state: absent
'''

RETURN = r'''
network:
  description: The network object.
  returned: success
  type: dict
  contains:
    id:
      description: Network ID.
      type: str
    name:
      description: Network name.
      type: str
    description:
      description: Network description.
      type: str
    routers:
      description: List of routers in the network.
      type: list
      elements: dict
      contains:
        id:
          description: Router ID.
          type: str
        peer:
          description: Peer ID for this router.
          type: str
        peer_groups:
          description: List of peer group IDs.
          type: list
        metric:
          description: Route metric.
          type: int
        masquerade:
          description: Whether masquerading is enabled.
          type: bool
    resources:
      description: List of resources in the network.
      type: list
      elements: dict
      contains:
        id:
          description: Resource ID.
          type: str
        address:
          description: Network address, CIDR, or domain name.
          type: str
        name:
          description: Resource name.
          type: str
        description:
          description: Resource description.
          type: str
        enabled:
          description: Whether the resource is enabled.
          type: bool
        groups:
          description: List of group IDs with access.
          type: list
    routing_peers_count:
      description: Number of routing peers.
      type: int
    resources_count:
      description: Number of resources.
      type: int
routers_changed:
  description: Whether any routers were modified.
  returned: success
  type: bool
resources_changed:
  description: Whether any resources were modified.
  returned: success
  type: bool
'''

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.community.ansible_netbird.plugins.module_utils.netbird_api import (
    NetBirdAPI,
    NetBirdAPIError,
    extract_ids,
    find_one_by_name,
    netbird_argument_spec
)


def find_network_by_name(api, name):
    """Find a network by name."""
    networks, _unused = api.list_networks()
    return find_one_by_name(api, networks, name, 'networks')


def network_needs_update(current, params):
    """Check if network needs to be updated."""
    if params.get('name') is not None and current.get('name') != params['name']:
        return True
    if params.get('description') is not None:
        if (current.get('description') or '') != (params['description'] or ''):
            return True
    return False


def get_router_key(router):
    """Generate a unique key for a router based on peer/peer_groups."""
    peer = router.get('peer') or ''
    peer_groups = tuple(sorted(extract_ids(router.get('peer_groups') or [])))
    return (peer, peer_groups)


def router_needs_update(current, desired):
    """Check if a router needs to be updated."""
    if current.get('metric') != desired.get('metric', 9999):
        return True
    if current.get('masquerade') != desired.get('masquerade', True):
        return True
    if current.get('enabled') != desired.get('enabled', True):
        return True
    return False


def resource_key(resource):
    """Identity used to match a desired resource against an existing one.

    Name is the stable identity a config declares; address is a property of
    the resource and may legitimately change. Keying on address had two
    consequences, both silent:

    - two resources sharing an address -- the same host exposed under two
      names with different distribution groups, which the API allows --
      collapsed into one before any request was made;
    - editing an address became delete-and-recreate, so the resource id
      churned and anything holding it (a policy rule's destination_resource,
      an external ownership record) pointed at an object that no longer
      existed.

    Unnamed resources keep the previous address-based identity: ``name``
    defaults to ``''`` so they are legal and common, and there is nothing
    else to key them on.
    """
    name = (resource.get('name') or '').strip()
    if name:
        return ('name', name)
    return ('address', resource.get('address'))


def resource_needs_update(current, desired):
    """Check if a resource needs to be updated."""
    # Address is compared because it is no longer the identity -- a changed
    # address is now an update to the same resource rather than a different
    # one. Without this the edit would be silently dropped.
    if (current.get('address') or '') != (desired.get('address') or ''):
        return True
    # Stripped on both sides to agree with resource_key, which strips before
    # matching. Otherwise a stray space makes a config permanently non-idempotent
    # against the resource it already matched.
    if (current.get('name') or '').strip() != (desired.get('name') or '').strip():
        return True
    if (current.get('description') or '') != (desired.get('description') or ''):
        return True
    if current.get('enabled', True) != desired.get('enabled', True):
        return True
    current_groups = set(extract_ids(current.get('groups') or []))
    desired_groups = set(extract_ids(desired.get('groups') or []))
    if current_groups != desired_groups:
        return True
    return False


def sync_routers(api, module, network_id, desired_routers):
    """Synchronize routers for a network. Returns (changed, routers_list)."""
    changed = False

    # Get current routers
    current_routers, _unused = api.list_network_routers(network_id)
    current_by_key = {get_router_key(r): r for r in (current_routers or [])}

    # Build desired routers map
    desired_by_key = {}
    for router in desired_routers:
        peer = router.get('peer') or ''
        peer_groups = router.get('peer_groups') or []
        key = (peer, tuple(sorted(peer_groups)))
        desired_by_key[key] = router

    final_routers = []

    # Create or update routers
    for key, desired in desired_by_key.items():
        peer, peer_groups_tuple = key
        peer_groups = list(peer_groups_tuple) if peer_groups_tuple else None

        router_fields = dict(
            peer_id=peer if peer else None,
            peer_groups=peer_groups,
            metric=desired.get('metric', 9999),
            masquerade=desired.get('masquerade', True),
            enabled=desired.get('enabled', True)
        )

        if key in current_by_key:
            current = current_by_key[key]
            if router_needs_update(current, desired):
                if not module.check_mode:
                    updated, _unused = api.update_network_router(
                        network_id, current['id'], **router_fields)
                    final_routers.append(updated)
                else:
                    final_routers.append(current)
                changed = True
            else:
                final_routers.append(current)
        else:
            # Create new router
            if not module.check_mode:
                created, _unused = api.create_network_router(network_id, **router_fields)
                # The API creates every router enabled, whatever the request
                # says; only an update honours the option. Without this a
                # router declared disabled routes traffic until the next run.
                if router_needs_update(created, desired):
                    created, _unused = api.update_network_router(
                        network_id, created['id'], **router_fields)
                final_routers.append(created)
            changed = True

    # Delete routers not in desired state
    for key, current in current_by_key.items():
        if key not in desired_by_key:
            if not module.check_mode:
                api.delete_network_router(network_id, current['id'])
            changed = True

    return changed, final_routers


def sync_resources(api, module, network_id, desired_resources):
    """Synchronize resources for a network. Returns (changed, resources_list)."""
    changed = False

    # Ambiguity is refused on both sides, for the same reason an ambiguous name
    # lookup fails instead of guessing: dict construction resolves a collision
    # by keeping the last one, so the shadowed resource becomes invisible. On
    # the current side that is worse than on the desired side -- it also drops
    # out of the delete sweep below, so it survives every run unmanaged while
    # the task reports success.
    current_resources, _unused = api.list_network_resources(network_id)
    current_by_key = {}
    for current in (current_resources or []):
        key = resource_key(current)
        if key in current_by_key:
            module.fail_json(msg=(
                "network already has two resources with the same identity "
                "(%s %r), so which one this config refers to is undecidable. "
                "Rename or remove one in the dashboard." % (key[0], key[1])
            ))
        current_by_key[key] = current

    desired_by_key = {}
    for desired in desired_resources:
        key = resource_key(desired)
        if key in desired_by_key:
            module.fail_json(msg=(
                "two resources in this network resolve to the same identity "
                "(%s %r) -- give them distinct names, or distinct addresses if "
                "they are unnamed" % (key[0], key[1])
            ))
        desired_by_key[key] = desired

    final_resources = []

    # Create or update resources
    for key, desired in desired_by_key.items():
        address = desired['address']
        if key in current_by_key:
            current = current_by_key[key]
            if resource_needs_update(current, desired):
                if not module.check_mode:
                    updated, _unused = api.update_network_resource(
                        network_id,
                        current['id'],
                        address=address,
                        name=desired.get('name', ''),
                        description=desired.get('description', ''),
                        enabled=desired.get('enabled', True),
                        groups=desired.get('groups', [])
                    )
                    final_resources.append(updated)
                else:
                    final_resources.append(current)
                changed = True
            else:
                final_resources.append(current)
        else:
            # Create new resource
            if not module.check_mode:
                created, _unused = api.create_network_resource(
                    network_id,
                    address=address,
                    name=desired.get('name', ''),
                    description=desired.get('description', ''),
                    enabled=desired.get('enabled', True),
                    groups=desired.get('groups', [])
                )
                final_resources.append(created)
            changed = True

    # Delete resources not in desired state
    for key, current in current_by_key.items():
        if key not in desired_by_key:
            if not module.check_mode:
                api.delete_network_resource(network_id, current['id'])
            changed = True

    return changed, final_resources


def run_module():
    """Main module execution."""
    argument_spec = netbird_argument_spec()
    argument_spec.update(
        state=dict(type='str', choices=['present', 'absent'], default='present'),
        network_id=dict(type='str'),
        name=dict(type='str'),
        description=dict(type='str'),
        routers=dict(
            type='list',
            elements='dict',
            options=dict(
                peer=dict(type='str'),
                peer_groups=dict(type='list', elements='str'),
                metric=dict(type='int', default=9999),
                masquerade=dict(type='bool', default=True),
                enabled=dict(type='bool', default=True)
            ),
            required_one_of=[('peer', 'peer_groups')],
            mutually_exclusive=[('peer', 'peer_groups')]
        ),
        resources=dict(
            type='list',
            elements='dict',
            options=dict(
                address=dict(type='str', required=True),
                name=dict(type='str', default=''),
                description=dict(type='str', default=''),
                enabled=dict(type='bool', default=True),
                groups=dict(type='list', elements='str', default=[])
            )
        )
    )

    module = AnsibleModule(
        argument_spec=argument_spec,
        supports_check_mode=True,
        required_one_of=[
            ('network_id', 'name'),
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
    network_id = module.params['network_id']
    name = module.params['name']
    description = module.params['description']
    routers = module.params['routers']
    resources = module.params['resources']

    result = dict(
        changed=False,
        network={},
        routers_changed=False,
        resources_changed=False
    )

    try:
        # Find existing network
        existing_network = None
        if network_id:
            try:
                existing_network, _unused = api.get_network(network_id)
            except NetBirdAPIError as e:
                if e.status_code != 404:
                    raise
        elif name:
            existing_network = find_network_by_name(api, name)

        if state == 'absent':
            if existing_network:
                if not module.check_mode:
                    api.delete_network(existing_network['id'])
                result['changed'] = True
                result['msg'] = 'Network deleted successfully'
            module.exit_json(**result)

        # state == 'present'
        network_changed = False

        if existing_network:
            current_network_id = existing_network['id']

            # Check if network metadata needs update. The PUT replaces the
            # network, so an option the task does not state carries the
            # network's current value.
            update_params = {
                'name': name,
                'description': description
            }

            if network_needs_update(existing_network, update_params):
                if not module.check_mode:
                    network, _unused = api.update_network(
                        current_network_id,
                        name=name if name is not None else existing_network.get('name'),
                        description=(description if description is not None
                                     else existing_network.get('description') or '')
                    )
                    result['network'] = network
                else:
                    result['network'] = existing_network
                network_changed = True
            else:
                result['network'] = existing_network
        else:
            # Create new network
            if not name:
                module.fail_json(msg="name is required when creating a new network")

            if not module.check_mode:
                network, _unused = api.create_network(
                    name=name,
                    description=description or ''
                )
                result['network'] = network
                current_network_id = network['id']
            else:
                # In check mode, we can't sync routers/resources for a new network
                result['network'] = {'name': name, 'description': description or ''}
                result['changed'] = True
                module.exit_json(**result)
            network_changed = True

        # Sync routers if specified
        if routers is not None:
            routers_changed, final_routers = sync_routers(api, module, current_network_id, routers)
            result['routers_changed'] = routers_changed
            result['network']['routers'] = final_routers
            if routers_changed:
                result['changed'] = True

        # Sync resources if specified
        if resources is not None:
            resources_changed, final_resources = sync_resources(api, module, current_network_id, resources)
            result['resources_changed'] = resources_changed
            result['network']['resources'] = final_resources
            if resources_changed:
                result['changed'] = True

        if network_changed:
            result['changed'] = True

        # Refresh network data to get updated counts
        if not module.check_mode and (routers is not None or resources is not None):
            refreshed_network, _unused = api.get_network(current_network_id)
            # Preserve the routers/resources lists we built
            saved_routers = result['network'].get('routers')
            saved_resources = result['network'].get('resources')
            result['network'] = refreshed_network
            if saved_routers is not None:
                result['network']['routers'] = saved_routers
            if saved_resources is not None:
                result['network']['resources'] = saved_resources

        module.exit_json(**result)

    except NetBirdAPIError as e:
        module.fail_json(msg=str(e), status_code=e.status_code, response=e.response)


def main():
    run_module()


if __name__ == '__main__':
    main()
