#!/usr/bin/python
# -*- coding: utf-8 -*-
# Copyright: (c) 2026, Community
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""Ansible module for managing NetBird IdP sync integrations."""

from __future__ import absolute_import, division, print_function
__metaclass__ = type

DOCUMENTATION = r'''
---
module: netbird_idp_sync
short_description: Manage NetBird IdP sync integrations
description:
  - Create, update, and delete the integrations that sync users and groups
    from an identity provider into NetBird by SCIM
    (C(/api/integrations/scim-idp)) or Okta SCIM
    (C(/api/integrations/okta-scim-idp)).
  - An integration has no name. It is addressed by O(integration_id)
    when given. Otherwise it
    is found among the SCIM integrations by its O(provider), which the
    task must then state. The API returns nothing that tells Okta SCIM
    integrations apart, so there the task addresses the only one. If more than one
    integration matches, the module fails instead of choosing one.
  - NetBird creates an admin service user for every integration. It
    cannot be deleted and stays when the integration is removed.
  - A sync removes users and groups that came from an integration of
    its type and are not in the identity provider it just read. Two
    enabled integrations of one type would therefore remove each other's
    users and groups, so the module refuses to create an integration, or
    to enable one, while another of the same type is enabled, or while
    one of the other type is enabled on the same connector.
  - Disabling or removing an integration removes its synced users who
    have never logged in. The other users and the groups it synced stay
    and are no longer tied to it.
  - The refusals look only at which integrations are enabled. They do not
    make it safe to replace an integration by another of the same type, or
    by one of the other type on the same connector. NetBird can disable an
    integration itself without that cleanup, and a sync that is running
    can finish after the integration was disabled. The first sync of the
    replacement then removes users and groups of its type that are not in
    its identity provider, and on a shared connector it takes over users
    the old integration left and can remove them later. Before enabling a
    replacement, remove the old integration and check which synced users
    and groups are left.
  - On a server without the embedded identity provider there is no
    connector, and the identifiers of synced users and groups start with
    the O(prefix) of a SCIM integration or with C(okta|<connection_name>)
    for an Okta SCIM integration. Two enabled integrations whose
    identifiers start the same way take over and can remove each other's
    users, for example a SCIM integration with the prefix C(okta|acme)
    beside an Okta SCIM integration with the connection name C(acme). The
    API does not return these values, so the module cannot check this.
    Give every enabled integration a prefix of its own that no other
    one's begins with.
  - The same holds between integrations that are enabled together, also
    with the embedded identity provider and on connectors of their own.
    When one of two integrations with overlapping group identifier
    prefixes is disabled or removed, its groups are no longer tied to it,
    and the next sync of the other removes those that its identity
    provider does not have. Give integrations whose groups must not
    affect each other prefixes that do not overlap before the first sync.
  - While two such integrations are both enabled, a group that both
    produce the same identifier for is one group in NetBird. Users of the
    second integration are added to the group the first one made and get
    whatever access that group gives, through policies and routes, without
    anyone having granted it to them.
  - Groups an integration synced keep their identifiers when it is removed.
    A later integration treats every such group whose identifier starts
    with its own identifier prefix as its own, and removes the ones its
    identity provider does not have. The prefixes need not be equal for
    that. An integration with the prefix C(acme) also claims the groups
    left by one with the prefix C(acme|prod). Do not give an integration
    a O(prefix) or O(connection_name) that an earlier one's begins with
    while those groups are still needed.
  - A sync matches the users it reads to existing NetBird users by email
    address, whatever connector they log in through. The only users it
    leaves out are those an integration of another type manages (an Okta
    SCIM integration does not match the users of a SCIM one). Local users,
    users who log in through another connector and users of another
    integration of the same type are all matched. A matched user gets
    the blocked state the identity provider reports and is put in the
    groups the integration syncs for that user. Groups the user has that
    did not come from the integration are kept. The name is taken over
    when the identity provider reports one. Whether that needs a
    O(connector_id) depends on the server version. NetBird Enterprise
    0.84.0 takes the name over with or without one, earlier versions only
    with one. Keep the email addresses of local
    administrators out of what the identity provider provisions, so that
    a sync cannot block them or change their synced groups.
  - This is a NetBird Cloud and Enterprise feature. On a server without
    it the module fails with a message that says so.
version_added: "1.6.0"
author:
  - NetBird (@netbirdio)
options:
  state:
    description:
      - The desired state of the integration.
    type: str
    choices: ['present', 'absent']
    default: present
  type:
    description:
      - The kind of integration. It cannot be changed.
    type: str
    choices: ['scim', 'okta_scim']
    required: true
  integration_id:
    description:
      - Numeric identifier of the integration within its O(type), as
        returned by the API.
      - When given, the integration is addressed by this id.
    type: int
  enabled:
    description:
      - Whether the integration is enabled.
      - An integration is created enabled. Left out on update, the current
        value is kept.
      - Enabling fails while another integration of the same O(type) is
        enabled.
      - The API creates every integration enabled, so V(false) on create
        is a second request. If that request fails, the task fails with
        C(changed) true and the created integration, its SCIM token
        included, in C(integration).
      - Disabling removes the synced users who have never logged in.
    type: bool
  connector_id:
    description:
      - Identifier of the identity provider connector the synced users log
        in through, as returned in C(id) by
        M(community.ansible_netbird.netbird_idp).
      - Required on a server with the embedded identity provider, and
        refused on any other.
      - It cannot be changed. NetBird finds the users of an integration by
        its current connector when it disables or removes the integration,
        so a change would leave the users on the old connector behind.
        Remove the integration and recreate it to use another connector.
        A task that states another connector than the integration has
        fails, for O(state=absent) too.
      - A SCIM and an Okta SCIM integration must not share a connector.
        NetBird gives a user from either the same identifier there, so
        each integration would take over the other's users. The module
        refuses to create or enable an integration on a connector that an
        enabled integration of the other type uses.
      - The same holds for the Google Workspace and Azure AD syncs that
        NetBird also has. This module does not manage them and does not
        look at them, so give an integration a connector that none of
        those uses either.
      - Do not give the connector of the local users (C(local)). An
        existing user on the integration's connector whose email address
        matches a synced one comes under the integration, and a later
        sync can remove that user. On the local connector that includes
        the administrators.
    type: str
  group_prefixes:
    description:
      - Only groups whose name starts with one of these prefixes are
        synced. An empty list syncs all groups.
      - Left out on update, the current list is kept.
    type: list
    elements: str
  user_group_prefixes:
    description:
      - Only users in a group whose name starts with one of these prefixes
        are synced. An empty list syncs all users.
      - Left out on update, the current list is kept.
    type: list
    elements: str
  regenerate_token:
    description:
      - Replace the SCIM token of an existing integration. The old token
        stops working. The task fails when the integration does not
        exist, and with O(state=absent).
      - The task then always reports C(changed) and returns the new token
        in C(integration.auth_token).
    type: bool
    default: false
  provider:
    description:
      - Name of the SCIM identity provider, for O(type=scim). Any text.
      - Required to create a SCIM integration, and used to find it.
      - It cannot be changed. Giving another provider together with
        O(integration_id) fails the task, for O(state=absent) too.
    type: str
  prefix:
    description:
      - Connection prefix of the SCIM provider, for O(type=scim). NetBird
        puts it in front of the identifiers of the groups it syncs. On a
        server without the embedded identity provider it also puts it in
        front of the identifiers of the users, and finds the users of the
        integration by it when the integration is disabled or removed.
      - It cannot be set or changed after the integration is created, so
        choose it before the first sync, and do not reuse the prefix of an
        earlier integration whose groups are still needed.
      - Required to create a SCIM integration on a server that uses Auth0,
        optional on a server with the embedded identity provider.
      - Only used when the integration is created. The API does not
        return it, so it is not compared, and it is ignored on update.
    type: str
  connection_name:
    description:
      - Name of the Okta connection, for O(type=okta_scim).
      - Required to create an Okta SCIM integration. The API does not
        return it, so it is not compared, and it is ignored on update.
      - NetBird builds the identifiers of the synced groups from it. Do
        not reuse the connection name of an earlier integration whose
        groups are still needed.
      - It is not used to find the integration. Given for an existing
        integration without O(integration_id), the task warns that it
        addresses the only Okta SCIM integration.
    type: str
notes:
  - Before it creates or enables an integration, the module checks, in
    separate requests, that no other integration of the type is enabled
    and that no enabled integration of the other type uses the same
    connector. NetBird does not enforce either rule itself, so tasks that
    run at the same time against one account can all pass the checks and
    leave two such integrations enabled.
  - These checks rest on what the API lists. NetBird Enterprise 0.84.0
    answers with an empty list when its own query for the integrations
    fails, which the module cannot tell from an account without any. In
    that moment a create or an enabling is not stopped by an integration
    that is already enabled, and a lookup by id that failed looks like an
    integration that does not exist. After a create or an enabling,
    confirm in the dashboard that only one integration of the type is
    enabled.
  - NetBird saves an integration whole on every change. An update or a
    token replacement that runs at the same time as another write can put
    back the enabled state it read, and enable again an integration that
    was disabled in between.
  - Run every write to the IdP sync integrations of an account one after
    another, whatever its O(type) and whatever it changes. That covers
    creating, enabling, disabling, changing prefixes, replacing a token
    and removing, from this module, from several plays or controllers,
    and from any other API client or the dashboard.
  - A write answered with a server error (HTTP 5xx) is reported as
    changed, because a proxy in front of NetBird can give that answer
    after NetBird carried the request out. For a token replacement that
    means the old token may no longer work; replace it again to get one.
  - A write that the server fails can still have had an effect, unless
    the server refused it at the start (a bad request, a rejected token,
    a missing permission or an integration that does not exist). NetBird releases an integration's users and
    groups before it saves a disabling or removes the integration, and
    makes the admin service user before it stores a new integration. The
    module reports such a failed disabling, removal or create as changed
    and says what may be left.
  - While NetBird releases the users and groups it checks permissions
    and values again, and answers HTTP 400 or 403 for those as it does
    for a request it refuses at the start. A disabling or removal
    answered with either is therefore reported as changed too, although
    nothing may have happened, for instance when the token of the task
    may read integrations but not change them.
  - A token the API returns is reported only if it has the form NetBird
    gives SCIM tokens, the prefix C(nbs_) followed by letters and digits.
    A write answered with anything else, or with another integration
    than the one addressed, fails as changed.
extends_documentation_fragment:
  - community.ansible_netbird.netbird
attributes:
  check_mode:
    description:
      - Can run in C(check_mode) and predict changes without modifying the target.
      - Check mode predicts a create from what the task states. It cannot tell whether the server will take
        it. A server with the embedded identity provider refuses a create whose O(connector_id) is missing or
        names no connector, a server without it refuses one that gives O(connector_id), and some refuse a
        SCIM create without O(prefix). Those refusals show only in a real run.
    support: full
  diff_mode:
    description: This module does not report a diff of the changes it makes.
    support: none
requirements:
  - python >= 3.9
'''

EXAMPLES = r'''
- name: Accept SCIM pushes from JumpCloud for the groups starting with netbird-
  community.ansible_netbird.netbird_idp_sync:
    api_url: "https://netbird.example.com"
    api_token: "{{ netbird_token }}"
    type: scim
    provider: jumpcloud
    connector_id: "{{ jumpcloud_connector.identity_provider.id }}"
    group_prefixes:
      - netbird-
    state: present
  register: scim
  no_log: true

# The integration must exist already, in check mode too. Set
# scim_integration_id to the id of the integration whose token is replaced.
- name: Replace the token of an existing SCIM integration
  community.ansible_netbird.netbird_idp_sync:
    api_url: "https://netbird.example.com"
    api_token: "{{ netbird_token }}"
    type: scim
    integration_id: "{{ scim_integration_id }}"
    regenerate_token: true
  register: scim
  no_log: true

- name: Disable the Okta SCIM integration
  community.ansible_netbird.netbird_idp_sync:
    api_url: "https://netbird.example.com"
    api_token: "{{ netbird_token }}"
    type: okta_scim
    enabled: false

- name: Remove the SCIM integration
  community.ansible_netbird.netbird_idp_sync:
    api_url: "https://netbird.example.com"
    api_token: "{{ netbird_token }}"
    type: scim
    provider: jumpcloud
    state: absent
'''

RETURN = r'''
integration:
  description:
    - The integration.
    - C(auth_token) is the whole token only when the task created the
      integration or regenerated the token. Otherwise it is masked. Keep it out of logs with C(no_log).
    - With O(state=absent), the integration that was removed, or an empty
      dict when there was none.
    - In check mode, the integration as the task would leave it.
  returned: success
  type: dict
  sample:
    id: 1
    provider: jumpcloud
    connector_id: "d5m8k2rl0ubs73c9n1pg"
    enabled: true
    group_prefixes: ["netbird-"]
    user_group_prefixes: []
    auth_token: "nbs_abc*********************************"
    last_synced_at: "0001-01-01T00:00:00Z"
'''

from ansible.module_utils.basic import AnsibleModule
from ansible_collections.community.ansible_netbird.plugins.module_utils.netbird_api import (
    NetBirdAPI,
    NetBirdAPIError,
    netbird_argument_spec
)

# Per type: the option that tells integrations apart (None when the API
# returns none), what a create needs, and what only a create takes.
KINDS = {
    'scim': dict(label='SCIM', key='provider', required=('provider',), create_only=('provider', 'prefix')),
    'okta_scim': dict(label='Okta SCIM', key=None, required=('connection_name',), create_only=('connection_name',)),
}
UPDATABLE = ('enabled', 'group_prefixes', 'user_group_prefixes')
# Taken by a create besides the kind's own inputs.
CREATE_COMMON = ('connector_id', 'group_prefixes', 'user_group_prefixes')
PREFIX_LISTS = ('group_prefixes', 'user_group_prefixes')
TYPE_OPTIONS = tuple(sorted(set(o for spec in KINDS.values() for o in spec['create_only'])))
# What a server error can leave behind when an integration is disabled or
# removed.
RELEASES = (
    "NetBird releases the integration's users and groups before it %s, so they may already have been released")

AMBIGUOUS = (
    "NetBird answers %s when it turns the request down before it starts and also when a later step is turned "
    "down, and the answer does not say which")

SERVER_ERROR = (
    "The answer is a server error, which a proxy in front of NetBird can give after NetBird carried the "
    "request out, so the request may have been applied")

UNAVAILABLE_MSG = (
    "the IdP sync API is not available on this server (HTTP 404). "
    "IdP sync is a NetBird Cloud and Enterprise feature; a self-hosted "
    "Community server does not provide it."
)
# Create inputs the API does not return.
NOT_RETURNED = ('prefix', 'connection_name')
# Stored at create and never changed by the server afterwards.
IMMUTABLE = {'scim': ('provider',)}


def options_of(kind):
    """Every type-specific option the kind takes. All of them are create inputs."""
    return set(KINDS[kind]['create_only'])


def id_of(value):
    """An integration id as the number it is, or None for anything else.

    Ids are positive numbers. One written as text counts as its number, so
    every comparison of two ids follows the same rule.
    """
    if isinstance(value, str) and value.isascii() and value.isdigit():
        value = int(value)
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    return value


def is_id(value):
    """Whether a value is an integration id."""
    return id_of(value) is not None


def same_id(one, other):
    """Whether two values are the same integration id."""
    return is_id(one) and id_of(one) == id_of(other)


TOKEN_PREFIX = 'nbs_'


def whole_token(value):
    """Whether a value is a token that can be used.

    NetBird makes these tokens of a fixed prefix and letters and digits.
    The ones it only shows are masked, and anything else is not a token a
    provider could be given.
    """
    if not isinstance(value, str) or not value.startswith(TOKEN_PREFIX):
        return False
    secret = value[len(TOKEN_PREFIX):]
    return bool(secret) and secret.isascii() and secret.isalnum()


# What an answer must carry for the task to report it.
ANSWER_CHECKS = {'id': is_id, 'auth_token': whole_token}


def complete(row, kind):
    """Whether a row of the API says enough to decide a write on.

    The checks for another active integration read ``enabled``, and a SCIM
    integration is found by its ``provider``. A row without them would pass
    for one that is disabled or for another provider's.
    """
    if not isinstance(row, dict) or not is_id(row.get('id')) or not isinstance(row.get('enabled'), bool):
        return False
    key = KINDS[kind]['key']
    return key is None or (isinstance(row.get(key), str) and bool(row[key]))


def refused(error, releasing=False):
    """Whether NetBird turned a write down before it did anything.

    It checks the token, the permission, the request and that the integration
    exists first. A connection that was never made counts as turned down.
    Every other failure comes from a later step, also the 404 it answers
    when it cannot save an integration.

    A write that releases the integration's users and groups (``releasing``)
    checks permissions and values again while it does so, and answers 400 or
    403 for those as well. Such an answer does not say which check failed.
    """
    if error.status_code in ((401, 429) if releasing else (400, 401, 403, 429)):
        return True
    if error.status_code == -1:
        # No answer at all. Only a connection lost after the request was
        # sent can have reached the server.
        return not error.maybe_applied
    return error.status_code == 404 and 'integration not found' in str(error)


def find_matches(integrations, kind, params):
    """Integrations of the kind the task addresses without an id."""
    key = KINDS[kind]['key']
    if key is None:
        return list(integrations or [])
    return [i for i in integrations or [] if i.get(key) == params[key]]


def differs(option, current, desired):
    """Compare one stated value with the current one. Prefix lists have no order."""
    if option in PREFIX_LISTS:
        return sorted(current or []) != sorted(desired or [])
    if option == 'connector_id':
        # The API leaves an empty connector out of its answer.
        return (current or '') != (desired or '')
    return current != desired


def build_create(kind, params):
    """The create request: everything the task states that a create takes."""
    names = list(KINDS[kind]['create_only']) + list(CREATE_COMMON)
    body = dict((name, params[name]) for name in names if params[name] is not None)
    if body.get('connector_id') == '':
        del body['connector_id']
    return body


def build_update(params, current):
    """The fields a partial update has to carry: only stated values that differ."""
    return dict(
        (name, params[name]) for name in UPDATABLE
        if params[name] is not None and differs(name, current.get(name), params[name]))


def run_module():
    """Main module execution."""
    argument_spec = netbird_argument_spec()
    argument_spec.update(
        state=dict(type='str', choices=['present', 'absent'], default='present'),
        type=dict(type='str', required=True, choices=list(KINDS)),
        integration_id=dict(type='int'),
        enabled=dict(type='bool'),
        connector_id=dict(type='str'),
        group_prefixes=dict(type='list', elements='str'),
        user_group_prefixes=dict(type='list', elements='str'),
        # Names a behaviour; it is not the token.
        regenerate_token=dict(type='bool', default=False, no_log=False),
        provider=dict(type='str'),
        prefix=dict(type='str'),
        connection_name=dict(type='str'),
    )

    module = AnsibleModule(
        argument_spec=argument_spec,
        supports_check_mode=True,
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
    kind = params['type']
    spec = KINDS[kind]
    label = spec['label']
    integration_id = params['integration_id']

    result = dict(changed=False, integration={})

    try:
        misplaced = sorted(o for o in TYPE_OPTIONS if params[o] is not None and o not in options_of(kind))
        if misplaced:
            module.fail_json(msg="not an option of %s integrations: %s" % (label, ', '.join(misplaced)))

        if state == 'absent' and params['regenerate_token']:
            module.fail_json(msg="regenerate_token cannot be used with state=absent: a removed integration has no token to replace")

        if integration_id is None and spec['key'] and params[spec['key']] is None:
            module.fail_json(msg="%s or integration_id is required to say which %s integration is meant" % (spec['key'], label))

        def listed(of_kind):
            """The integrations of a type, or a failure: no write follows a read that cannot be trusted."""
            items, _unused = api.list_idp_syncs(of_kind)
            if not isinstance(items, list) or not all(complete(i, of_kind) for i in items):
                module.fail_json(msg=(
                    "the API did not answer with the list of %s IdP sync integrations, so it is not known "
                    "which exist. Nothing was changed" % KINDS[of_kind]['label']))
            return items

        def list_all():
            """The integrations of the type; fails when the server has no such API."""
            try:
                return listed(kind)
            except NetBirdAPIError as e:
                if e.status_code == 404:
                    module.fail_json(msg=UNAVAILABLE_MSG, status_code=404)
                raise

        existing = None
        integrations = None
        if integration_id is not None:
            try:
                existing, _unused = api.get_idp_sync(kind, integration_id)
            except NetBirdAPIError as e:
                if e.status_code != 404:
                    raise
                # 404 means no such endpoint, no such integration, or a lookup
                # NetBird could not carry out: it answers 404 for that too.
                integrations = list_all()
                if any(same_id(i['id'], integration_id) for i in integrations):
                    module.fail_json(msg=(
                        "the API answered the lookup of %s IdP sync integration %s with %s, but its list has that "
                        "integration, so it is not known whether it can be reached. Nothing was changed; run the "
                        "task again" % (label, integration_id, e)), status_code=e.status_code, **result)
            else:
                if not complete(existing, kind) or not same_id(existing['id'], integration_id):
                    module.fail_json(msg=(
                        "the API did not answer the lookup of %s IdP sync integration %s with that integration. "
                        "Nothing was changed" % (label, integration_id)))
            if existing is None and state == 'present':
                module.fail_json(msg="%s IdP sync integration %s does not exist" % (label, integration_id))
        else:
            integrations = list_all()
            matches = find_matches(integrations, kind, params)
            if len(matches) > 1:
                module.fail_json(msg=(
                    "%d %s IdP sync integrations match (ids %s); give integration_id to choose one"
                    % (len(matches), label, ', '.join(str(i.get('id')) for i in matches))))
            existing = matches[0] if matches else None

        if existing:
            for name in IMMUTABLE.get(kind, ()):
                if params[name] is not None and params[name] != existing.get(name):
                    module.fail_json(msg=(
                        "%s of %s IdP sync integration %s is %s, not %s, and cannot be changed"
                        % (name, label, existing['id'], existing.get(name), params[name])))
            if params['connector_id'] is not None and differs('connector_id', existing.get('connector_id'), params['connector_id']):
                module.fail_json(msg=(
                    "connector_id of %s IdP sync integration %s is %s, not %s, and cannot be changed: NetBird finds "
                    "an integration's users by its current connector when it disables or removes it, so the users "
                    "on the old connector would be left behind. To use another connector, remove the integration "
                    "and recreate it" % (label, existing['id'], existing.get('connector_id'), params['connector_id'])))
            if integration_id is None and spec['key'] is None and params['connection_name'] is not None:
                module.warn(
                    "connection_name was not used to find the Okta SCIM integration: the API does not return it, "
                    "so the task addresses the only Okta SCIM integration (id %s)" % existing['id'])

        def refuse_second_active(action, connector):
            """Fail when the integration would not be the only active one.

            A sync removes the synced users and groups of every integration of
            its type that it did not just read, not only its own. And two
            integrations on one connector give the same user the same id.
            """
            others = integrations
            if others is None:
                others = list_all()
            active = [i for i in others or [] if i.get('enabled') and (not existing or not same_id(i.get('id'), existing['id']))]
            if active:
                module.fail_json(msg=(
                    "%s refused: %s IdP sync integration id %s is enabled. A sync of one integration removes the "
                    "users and groups synced by any other integration of the same type, so only one of a type "
                    "may be enabled. Disable or remove the other one first"
                    % (action, label, ', '.join(str(i.get('id')) for i in active))))
            if not connector:
                return
            for other_kind in KINDS:
                if other_kind == kind:
                    continue
                sharing = [i for i in listed(other_kind) if i.get('enabled') and i.get('connector_id') == connector]
                if sharing:
                    module.fail_json(msg=(
                        "%s refused: %s IdP sync integration id %s is enabled on the same connector (%s). NetBird "
                        "gives a user from either integration the same identifier there, so each would take over "
                        "and could remove the other's users. Use a connector of its own"
                        % (action, KINDS[other_kind]['label'], ', '.join(str(i.get('id')) for i in sharing), connector)))

        def answered(answer, done, needs=('id',), own_id=None):
            """The integration a write was answered with.

            The write went through, so an answer that lacks it fails the task
            as changed and with what is known of the integration so far. So
            does an answer about another integration than the one the write
            addressed (``own_id``): nothing of it is reported.
            """
            usable = isinstance(answer, dict) and all(ANSWER_CHECKS[name](answer.get(name)) for name in needs)
            foreign = (
                isinstance(answer, dict) and own_id is not None
                and answer.get('id') is not None and not same_id(answer['id'], own_id))
            if usable and not foreign:
                return answer
            result['changed'] = True
            if foreign:
                module.fail_json(msg=(
                    "%s, but the API answered with integration %s instead of %s, so the task cannot report the "
                    "result. Read the integration with a task that changes nothing%s"
                    % (done, answer['id'], own_id, (
                        "; a task with regenerate_token gives it a new token" if 'auth_token' in needs else ''))),
                    **result)
            if isinstance(answer, dict):
                # The latest answer is the latest state. Only a token that an
                # earlier answer gave in full is not replaced: later answers
                # mask it.
                known = result['integration']
                result['integration'] = dict(known, **answer)
                # Nor is the id given up for an answer that has none.
                for name in ('auth_token', 'id'):
                    if known.get(name) and (name == 'auth_token' or not is_id(answer.get(name))):
                        result['integration'][name] = known[name]
            module.fail_json(msg=(
                "%s, but the API answered without a usable %s, so the task cannot report the result. "
                "Read the integration with a task that changes nothing%s"
                % (done, ' and '.join(needs), (
                    "; a task with regenerate_token gives it a new token" if 'auth_token' in needs else ''))),
                **result)

        def write(call, *args, **kwargs):
            """Send a write. If its answer is lost, the task counts as changed.

            ``before_failing`` says what NetBird does for this write before
            its later steps, which can still fail. ``releasing`` marks a
            write that releases users and groups, see ``refused``. A failure that is not one
            of the refusals NetBird makes first counts as changed too, and
            its message says what may be left. So does a server error (5xx)
            on any write: a proxy can answer one after NetBird carried the
            request out.
            """
            before_failing = kwargs.get('before_failing')
            releasing = kwargs.get('releasing', False)
            try:
                return call(kind, *args)[0]
            except NetBirdAPIError as e:
                if e.maybe_applied:
                    result['changed'] = True
                notes = []
                if (e.status_code or 0) >= 500:
                    notes.append(SERVER_ERROR)
                if before_failing and not refused(e, releasing):
                    if refused(e):
                        notes.append(AMBIGUOUS % e.status_code)
                    notes.append(before_failing)
                if notes:
                    result['changed'] = True
                    noted = NetBirdAPIError(
                        "%s. %s" % (e, '. '.join(notes)), status_code=e.status_code, response=e.response)
                    # Still the same failure: callers ask it the same things.
                    noted.maybe_applied = e.maybe_applied
                    raise noted
                raise

        def removed(removed_id):
            """Whether the server no longer has the integration; None when it cannot be told."""
            try:
                found, _unused = api.get_idp_sync(kind, removed_id)
            except NetBirdAPIError as e:
                if e.status_code != 404:
                    return None
            else:
                return False if isinstance(found, dict) and same_id(found.get('id'), removed_id) else None
            # NetBird answers 404 for a lookup it could not carry out as
            # well, so the integration is gone only if the list agrees.
            try:
                rows, _unused = api.list_idp_syncs(kind)
            except NetBirdAPIError:
                return None
            if not isinstance(rows, list) or not all(complete(r, kind) for r in rows):
                return None
            return None if any(same_id(r['id'], removed_id) for r in rows) else True

        if state == 'absent':
            if existing:
                result['integration'] = existing
                releases = RELEASES % 'removes it'
                if not module.check_mode:
                    try:
                        write(api.delete_idp_sync, existing['id'], before_failing=releases, releasing=True)
                    except NetBirdAPIError as e:
                        # The server releases the users and groups, removes
                        # the integration and then clears the integration's
                        # own data. It can fail at each step.
                        if refused(e, releasing=True):
                            raise
                        gone = removed(existing['id'])
                        module.fail_json(
                            msg="%s IdP sync integration %s %s, and the server failed: %s" % (
                                label, existing['id'], {
                                    True: 'was removed', False: 'is still there',
                                }.get(gone, 'may have been removed (it could not be read back)'), e),
                            status_code=e.status_code, response=e.response, **result)
                result['changed'] = True
            module.exit_json(**result)

        if existing:
            body = build_update(params, existing)
            if body.get('enabled'):
                refuse_second_active(
                    "enabling %s IdP sync integration %s" % (label, existing['id']), existing.get('connector_id'))
            integration = existing
            updated = False
            if body:
                if module.check_mode:
                    integration = dict(existing, **body)
                else:
                    result['integration'] = existing
                    disabling = body.get('enabled') is False
                    answer = write(
                        api.update_idp_sync, existing['id'], body, releasing=disabling,
                        before_failing=RELEASES % 'saves it as disabled' if disabling else None)
                    # What a failure reports: the update was accepted.
                    result['integration'] = dict(existing, **body)
                    integration = answered(
                        answer, "%s IdP sync integration %s was updated" % (label, existing['id']),
                        own_id=existing['id'])
                    # The answer is the latest state; what it leaves out stays as known.
                    integration = dict(dict(existing, **body), **integration)
                    if 'enabled' in body and integration.get('enabled') is not body['enabled']:
                        result.update(changed=True, integration=integration)
                        module.fail_json(msg=(
                            "%s IdP sync integration %s was updated, but the API answered that it is %s. "
                            "Read the integration with a task that changes nothing" % (
                                label, existing['id'], 'still enabled' if body['enabled'] is False else 'not enabled')),
                            **result)
                    updated = True
                result['changed'] = True
            result['integration'] = integration
            if params['regenerate_token']:
                if not module.check_mode:
                    try:
                        answer = write(api.regenerate_idp_sync_token, existing['id'])
                    except NetBirdAPIError as e:
                        module.fail_json(
                            msg="the token of %s IdP sync integration %s could not be replaced%s: %s" % (
                                label, existing['id'],
                                ' (the integration was updated)' if updated else '', e),
                            status_code=e.status_code, response=e.response, **result)
                    # Servers answer with the whole integration or with the token alone.
                    answer = answered(
                        answer, "the token of %s IdP sync integration %s was replaced" % (label, existing['id']),
                        needs=('auth_token',), own_id=existing['id'])
                    result['integration'] = dict(integration, **answer)
                result['changed'] = True
            module.exit_json(**result)

        if params['regenerate_token']:
            module.fail_json(msg=(
                "regenerate_token needs an existing %s IdP sync integration and none was found; "
                "a new integration is created without it and returns its token" % label))
        refuse_second_active("creating a %s IdP sync integration" % label, params['connector_id'])
        missing = [name for name in spec['required'] if not params[name]]
        if missing:
            module.fail_json(msg="missing to create the %s IdP sync integration: %s" % (label, ', '.join(missing)))
        body = build_create(kind, params)
        if module.check_mode:
            # What the API would answer: enabled unless told otherwise, and
            # without the create inputs it never returns.
            visible = dict((k, v) for k, v in body.items() if k not in NOT_RETURNED)
            visible['enabled'] = params['enabled'] is not False
            result.update(changed=True, integration=visible)
            module.exit_json(**result)
        try:
            answer = write(api.create_idp_sync, body, before_failing=(
                "NetBird makes the integration's admin service user before it stores the integration, so one may "
                "have been left behind. It cannot be deleted, and another create makes another one"))
        except NetBirdAPIError as e:
            if not (e.maybe_applied or (e.status_code or 0) >= 500):
                raise
            # The integration may exist although the task never saw it.
            module.fail_json(msg=(
                "%s. If the %s IdP sync integration was created, it is enabled%s and its token was not received. "
                "Run the task again with regenerate_token: it then finds the integration, applies the settings "
                "and returns a new token" % (
                    e, label, ' although the task asks for it disabled' if params['enabled'] is False else '')),
                status_code=e.status_code, response=e.response, **result)
        created = answered(answer, "a %s IdP sync integration was created" % label)
        result.update(changed=True, integration=created)
        # Without its token a new integration cannot be set up at the
        # provider. That is reported last: the integration starts enabled,
        # and a task that wants it disabled must not leave it running.
        tokenless = not whole_token(created.get('auth_token'))
        if params['enabled'] is False:
            # A create takes no enabled value; the integration starts enabled.
            try:
                disabled = write(
                    api.update_idp_sync, created['id'], {'enabled': False}, releasing=True,
                    before_failing=RELEASES % 'saves it as disabled')
            except NetBirdAPIError as e:
                module.fail_json(
                    msg="%s IdP sync integration %s was created but could not be disabled: %s" % (label, created['id'], e),
                    status_code=e.status_code, response=e.response, **result)
            # What a failure reports: the disabling was accepted.
            result['integration'] = dict(created, enabled=False)
            disabled = answered(disabled, "%s IdP sync integration %s was created and its disabling was accepted" % (
                label, created['id']), own_id=created['id'])
            # Only the create answer carries the token in full.
            kept = dict((k, created[k]) for k in ('auth_token',) if created.get(k))
            if disabled.get('enabled') is True:
                result['integration'] = dict(dict(created, **disabled), **kept)
                module.fail_json(msg=(
                    "%s IdP sync integration %s was created and its disabling was accepted, but the API answered "
                    "that it is still enabled. Read the integration with a task that changes nothing"
                    % (label, created['id'])), **result)
            # The answer is the latest state; what it leaves out stays as known.
            result['integration'] = dict(dict(dict(created, enabled=False), **disabled), **kept)
        if tokenless:
            module.fail_json(msg=(
                "%s IdP sync integration %s was created%s, but the API answered without a usable auth_token. "
                "A task with regenerate_token gives it a new token"
                % (label, created['id'], ' and disabled' if params['enabled'] is False else '')), **result)
        module.exit_json(**result)

    except NetBirdAPIError as e:
        module.fail_json(msg=str(e), status_code=e.status_code, response=e.response, **result)


def main():
    run_module()


if __name__ == '__main__':
    main()
