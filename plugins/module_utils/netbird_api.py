# -*- coding: utf-8 -*-
# Copyright: (c) 2024, Community
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)

"""NetBird API utilities for Ansible modules."""

from __future__ import absolute_import, division, print_function
__metaclass__ = type

import http.client
import json
import ssl
import zlib
from ansible.module_utils.urls import open_url
from ansible.module_utils.basic import env_fallback
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, quote

# What reading a response body can raise once the request has been sent: a
# timeout or a dropped connection (OSError, which covers a TLS failure too),
# a short answer, and a compressed answer that is cut off or damaged.
_BODY_READ_ERRORS = (OSError, http.client.HTTPException, EOFError, zlib.error)


def extract_ids(items):
    """Extract IDs from a list that may contain dicts or plain strings.

    The NetBird API returns related objects as dicts (e.g.
    ``[{"id": "abc", "name": "..."}]``) while module parameters are plain
    ID strings.  This helper normalises both forms to a flat list of ID
    strings so they can be safely compared with ``set()``.
    """
    if not items:
        return []
    return [item['id'] if isinstance(item, dict) else item for item in items]


def find_one_by_name(api, items, name, plural):
    """Return the single item in ``items`` called ``name``, or None.

    The NetBird API does not enforce unique names, so a lookup by name can
    legitimately match more than one object — an IdP-synced group colliding
    with a hand-made one is the usual way it happens. Returning the first
    match in that situation means reading, diffing and rewriting an object
    the task never identified, reported as a plain ``changed: true``.

    There is no safe way to pick, so an ambiguous name fails the task and
    says how to resolve it. Callers that already know exactly which object
    they mean can address it by id and never reach this.

    ``plural`` names the kind of object, already pluralised, for the failure
    message: English inflection is not worth deriving here, and deriving it
    is how you get "policys".
    """
    matches = [item for item in (items or []) if item.get('name') == name]
    if len(matches) > 1:
        api.module.fail_json(msg=(
            "found %d %s named '%s' — refusing to guess which one was meant. "
            "Rename or remove the duplicates, or address the intended object "
            "by its id instead of by name."
            % (len(matches), plural, name)
        ))
    return matches[0] if matches else None


def find_auto_group_owners(api, group_id):
    """Every setup key and user whose ``auto_groups`` references ``group_id``.

    The API refuses to delete a group that any setup key's or any user's
    ``auto_groups`` still points at, answering 400 and naming only the first
    blocking reference it finds. Both owner types have to be considered: a caller
    that only handles setup keys still hits the rejection on the user case.

    Users skipped by the API's own listing are invisible here. ``GET /api/users``
    drops every ``non_deletable`` user before it filters on ``service_user``, so
    an integration-owned service user pinning the group cannot be found or
    unpinned, and the delete will still be refused. Nothing to do about it from
    this side; worth recognising in the error.

    Returns a list of ``(kind, id, label, owner)`` tuples, where kind is
    ``'setup key'`` or ``'user'`` and label is something a human recognises.
    """
    owners = []

    keys, _unused = api.list_setup_keys()
    for k in (keys or []):
        if group_id in extract_ids(k.get('auto_groups') or []):
            owners.append(('setup key', k['id'], k.get('name') or k['id'], k))

    users, _unused = api.list_users()
    for u in (users or []):
        if group_id in extract_ids(u.get('auto_groups') or []):
            label = u.get('email') or u.get('name') or u['id']
            owners.append(('user', u['id'], label, u))

    return owners


def unpin_group(api, group_id, owners=None, progress=None):
    """Drop ``group_id`` from the ``auto_groups`` of every owner that pins it.

    Never deletes anything -- keys, users and the group itself all keep
    existing; only an ``auto_groups`` list is edited.

    Each owner is re-sent with every mutable field it already had, not just the
    changed one. These PUTs are full-replace, so omitting a field clears it:
    a setup key must carry its ``revoked`` state and a user its ``role`` and
    ``is_blocked``, or unpinning would quietly un-revoke a key or strip a
    user's role.

    A user with no readable ``role`` fails the whole call before anything is
    sent. Omitting the field does not mean "leave it alone" -- ``update_user``
    drops a ``None`` from the payload, and the API then reads the role as empty
    and answers 422 "invalid user role", which says nothing about the group being
    unpinned. It is the one field with no safe fallback, so it is checked for
    every owner up front rather than guessed partway through.

    ``progress``, if given, is a list each successfully edited owner is appended
    to as the loop advances. A failure partway through leaves the caller holding
    exactly what was changed, which it cannot otherwise recover. The error itself
    is re-raised naming the owner it failed on, so the two together describe the
    whole partial state.

    Returns the list of owners edited, in the shape find_auto_group_owners
    produces.
    """
    if owners is None:
        owners = find_auto_group_owners(api, group_id)

    # Checked for every owner before anything is written, so an unusable one
    # cannot leave half the owners edited.
    roleless = [label for kind, _id, label, owner in owners
                if kind == 'user' and not owner.get('role')]
    if roleless:
        api.module.fail_json(msg=(
            "cannot unpin the group: the API reported no role for %s, and the "
            "user PUT is full-replace -- sending it without one is rejected as "
            "an invalid role. Nothing was changed. Remove the group from those "
            "users' auto_groups directly."
            % ', '.join(roleless)
        ))

    for kind, owner_id, label, owner in owners:
        remaining = [g for g in extract_ids(owner.get('auto_groups') or [])
                     if g != group_id]
        try:
            if kind == 'setup key':
                api.update_setup_key(
                    owner_id,
                    revoked=owner.get('revoked', False),
                    auto_groups=remaining,
                )
            else:
                api.update_user(
                    owner_id,
                    role=owner.get('role'),
                    auto_groups=remaining,
                    is_blocked=owner.get('is_blocked', False),
                )
        except NetBirdAPIError as e:
            # Re-raised naming the owner. The bare error says which request
            # failed but not which of possibly several owners it was for, and
            # the caller cannot tell from the progress list alone -- that says
            # what succeeded, not what broke.
            #
            # type(e) rather than NetBirdAPIError, so a connection or TLS failure
            # stays the subclass it was; callers distinguish a transient transport
            # error from an API rejection by catching those.
            raise type(e)(
                "failed to unpin the group from %s %s: %s" % (kind, label, e.message),
                status_code=e.status_code,
                response=e.response,
            ) from e
        if progress is not None:
            progress.append((kind, owner_id, label, owner))

    return owners


def _q(value):
    """Percent-encode a single URL path segment.

    Encodes reserved characters (including '/', '?' and '#') so a resource ID
    cannot inject extra path segments or a query string (path injection).
    """
    return quote(str(value), safe='')


class NetBirdAPIError(Exception):
    """Exception raised for NetBird API errors.

    ``maybe_applied`` is true when the failure came after the request was
    sent and without an answer, so the server may have carried it out.
    """
    maybe_applied = False

    def __init__(self, message, status_code=None, response=None):
        self.message = message
        self.status_code = status_code
        self.response = response
        super().__init__(self.message)


class NetBirdConnectionError(NetBirdAPIError):
    """Connection failure reaching the NetBird API (DNS, network, refused).

    Subclasses NetBirdAPIError so existing ``except NetBirdAPIError`` blocks
    keep working; callers that need to distinguish a transient transport
    failure from a real API error can catch this directly.
    """

    @classmethod
    def after_sending(cls, method, endpoint, error, while_doing=''):
        """The error for a request that failed once it was on its way.

        Only a request that changes something can have been applied: a
        read that lost its answer changed nothing.
        """
        writes = method.upper() != 'GET'
        lost = cls(
            f"Connection to the API was lost during {method} {endpoint}{while_doing}: "
            f"{str(error) or type(error).__name__}"
            + (". The request may have been applied" if writes else ""),
            status_code=-1,
            response=None,
        )
        lost.maybe_applied = writes
        return lost


class NetBirdSSLError(NetBirdAPIError):
    """TLS / certificate verification failure reaching the NetBird API."""


class NetBirdAPI:
    """NetBird API client for Ansible modules."""

    def __init__(self, module, api_url, api_token, validate_certs=True, timeout=30):
        """
        Initialize the NetBird API client.

        Args:
            module: Ansible module instance
            api_url: Base URL of the NetBird API
            api_token: Personal Access Token for authentication
            validate_certs: Whether to validate SSL certificates
            timeout: Per-request timeout in seconds (default 30).
        """
        self.module = module
        self.api_url = api_url.rstrip('/')
        if not self.api_url.lower().startswith('https://'):
            module.warn(
                "NetBird api_url is not HTTPS; the API token will be sent in "
                "cleartext and is exposed to anyone on the network path. Use an "
                "https:// URL in production."
            )
        self.api_token = api_token
        self.validate_certs = validate_certs
        self.timeout = timeout
        self.headers = {
            'Authorization': f'Token {api_token}',
            'Content-Type': 'application/json',
            'Accept': 'application/json'
        }

    def _request(self, method, endpoint, data=None, params=None):
        """
        Make an HTTP request to the NetBird API.

        Args:
            method: HTTP method (GET, POST, PUT, DELETE, PATCH)
            endpoint: API endpoint (e.g., /api/users)
            data: Request body data (dict)
            params: Query parameters (dict)

        Returns:
            tuple: (response_data, status_code)
        """
        url = f"{self.api_url}{endpoint}"

        if params:
            filtered = {k: v for k, v in params.items() if v is not None}
            if filtered:
                url = f"{url}?{urlencode(filtered)}"

        body = None
        if data is not None:
            body = json.dumps(data)

        try:
            response = open_url(
                url,
                method=method,
                headers=self.headers,
                data=body,
                validate_certs=self.validate_certs,
                timeout=self.timeout,
                follow_redirects='none',
            )
            status_code = response.getcode()
            # Do not follow redirects automatically: open_url would replay the
            # Authorization header to the redirect target, leaking the token to
            # another host. A well-behaved API returns 2xx/4xx, so treat a 3xx
            # as a misconfigured api_url rather than chasing it.
            if status_code is not None and 300 <= status_code < 400:
                raise NetBirdAPIError(
                    f"API request was redirected (HTTP {status_code}); refusing "
                    f"to follow it so the auth token is not forwarded to another "
                    f"host. Check that api_url is the correct base URL.",
                    status_code=status_code,
                    response=None,
                )
            try:
                response_body = response.read()
            except _BODY_READ_ERRORS as e:
                # The server answered, so it took the request. Say so, whatever
                # broke the read: a caller that made an earlier change in the
                # same task has to be able to report it.
                raise NetBirdConnectionError.after_sending(
                    method, endpoint, e, f" while its answer (HTTP {status_code}) was read") from e

            if response_body:
                try:
                    response_data = json.loads(response_body)
                except (ValueError, json.JSONDecodeError):
                    response_data = response_body.decode('utf-8', 'replace') if isinstance(response_body, bytes) else response_body
            else:
                response_data = None

            return response_data, status_code

        except HTTPError as e:
            status_code = e.code
            error_msg = str(e.reason)
            response_data = None
            try:
                error_body = e.read()
            except _BODY_READ_ERRORS as read_error:
                # The status arrived, its body did not. Keep the status: the
                # caller still has to learn that the request was refused.
                error_body = None
                error_msg = (f"{error_msg} (HTTP {status_code}; the error body could not be read: "
                             f"{str(read_error) or type(read_error).__name__})")

            if error_body:
                try:
                    response_data = json.loads(error_body)
                    if isinstance(response_data, dict):
                        error_msg = response_data.get('message', response_data.get('error', error_msg))
                except (ValueError, json.JSONDecodeError):
                    response_data = error_body.decode('utf-8', 'replace') if isinstance(error_body, bytes) else error_body

            raise NetBirdAPIError(
                f"API request failed: {error_msg}",
                status_code=status_code,
                response=response_data
            )

        except ssl.SSLError as e:
            # urllib wraps a failure to connect or to send the request in
            # URLError. A TLS error that arrives bare was raised while the
            # answer was awaited, so the request went out. Only a failed
            # certificate check is certain to have come before it.
            if not isinstance(e, ssl.SSLCertVerificationError):
                raise NetBirdConnectionError.after_sending(method, endpoint, e, " (TLS)") from e
            raise NetBirdSSLError(
                f"SSL error: {str(e)}. If using a private/self-signed CA, add it "
                f"to the system trust store (or point REQUESTS_CA_BUNDLE / "
                f"SSL_CERT_FILE at it) rather than disabling validate_certs.",
                status_code=-1,
                response=None,
            ) from e

        except URLError as e:
            raise NetBirdConnectionError(
                f"Failed to connect to API: {str(e.reason)}",
                status_code=-1,
                response=None,
            ) from e

        except (OSError, http.client.HTTPException) as e:
            # A timeout or a dropped connection, most often while the answer
            # is read. Unlike URLError this can come after the server took
            # the request, so the caller must be able to report what the
            # task had already changed.
            raise NetBirdConnectionError.after_sending(method, endpoint, e) from e

    def get(self, endpoint, params=None):
        """Make a GET request."""
        return self._request('GET', endpoint, params=params)

    def post(self, endpoint, data=None):
        """Make a POST request."""
        return self._request('POST', endpoint, data=data)

    def put(self, endpoint, data=None):
        """Make a PUT request."""
        return self._request('PUT', endpoint, data=data)

    def patch(self, endpoint, data=None):
        """Make a PATCH request."""
        return self._request('PATCH', endpoint, data=data)

    def delete(self, endpoint):
        """Make a DELETE request."""
        return self._request('DELETE', endpoint)

    # Account operations
    def list_accounts(self):
        """List all accounts."""
        return self.get('/api/accounts')

    def get_account(self, account_id):
        """Get a specific account."""
        return self.get(f'/api/accounts/{_q(account_id)}')

    def update_account(self, account_id, settings):
        """Update an account."""
        return self.put(f'/api/accounts/{_q(account_id)}', data=settings)

    def delete_account(self, account_id):
        """Delete an account."""
        return self.delete(f'/api/accounts/{_q(account_id)}')

    # User operations
    def list_users(self, service_user=None):
        """List all users."""
        params = {}
        if service_user is not None:
            params['service_user'] = str(service_user).lower()
        # _request already drops empty/None params, so no extra guard here.
        return self.get('/api/users', params=params)

    def get_user(self, user_id):
        """Get a specific user."""
        users, _unused = self.list_users()
        for user in users:
            if user.get('id') == user_id:
                return user, 200
        return None, 404

    def get_current_user(self):
        """Get the current authenticated user.

        The NetBird API does not have a dedicated /users/me endpoint.
        Instead, we list all users and match by the 'is_current' flag.
        Returns None if the current user cannot be identified.
        """
        users, status = self.list_users()
        if not users:
            return None, 404
        if not isinstance(users, list):
            return None, 404
        for user in users:
            if user.get('is_current', False):
                return user, 200
        # If only one user exists, it must be the current user
        if len(users) == 1:
            return users[0], 200
        raise NetBirdAPIError(
            "Cannot identify current user: no user has 'is_current' flag set "
            "and multiple users exist. Use 'resource: users' instead.",
            status_code=404
        )

    def create_user(self, email=None, name=None, role=None, auto_groups=None, is_service_user=False):
        """Create a new user."""
        data = {
            'role': role,
            'auto_groups': auto_groups or [],
            'is_service_user': is_service_user
        }
        if email:
            data['email'] = email
        if name:
            data['name'] = name
        return self.post('/api/users', data=data)

    def update_user(self, user_id, role=None, auto_groups=None, is_blocked=None):
        """Update a user."""
        data = {}
        if role is not None:
            data['role'] = role
        if auto_groups is not None:
            data['auto_groups'] = auto_groups
        if is_blocked is not None:
            data['is_blocked'] = is_blocked
        return self.put(f'/api/users/{_q(user_id)}', data=data)

    def delete_user(self, user_id):
        """Delete a user."""
        return self.delete(f'/api/users/{_q(user_id)}')

    def resend_user_invitation(self, user_id):
        """Resend user invitation."""
        return self.post(f'/api/users/{_q(user_id)}/invite')

    # Token operations
    def list_tokens(self, user_id):
        """List all tokens for a user."""
        return self.get(f'/api/users/{_q(user_id)}/tokens')

    def get_token(self, user_id, token_id):
        """Get a specific token."""
        return self.get(f'/api/users/{_q(user_id)}/tokens/{_q(token_id)}')

    def create_token(self, user_id, name, expires_in=None):
        """Create a new token."""
        data = {'name': name}
        if expires_in is not None:
            data['expires_in'] = expires_in
        return self.post(f'/api/users/{_q(user_id)}/tokens', data=data)

    def delete_token(self, user_id, token_id):
        """Delete a token."""
        return self.delete(f'/api/users/{_q(user_id)}/tokens/{_q(token_id)}')

    # Peer operations
    def list_peers(self):
        """List all peers."""
        return self.get('/api/peers')

    def get_peer(self, peer_id):
        """Get a specific peer."""
        return self.get(f'/api/peers/{_q(peer_id)}')

    def update_peer(self, peer_id, name=None, ssh_enabled=None, login_expiration_enabled=None,
                    inactivity_expiration_enabled=None, approval_required=None, ip=None):
        """Update a peer."""
        data = {}
        if name is not None:
            data['name'] = name
        if ssh_enabled is not None:
            data['ssh_enabled'] = ssh_enabled
        if login_expiration_enabled is not None:
            data['login_expiration_enabled'] = login_expiration_enabled
        if inactivity_expiration_enabled is not None:
            data['inactivity_expiration_enabled'] = inactivity_expiration_enabled
        if approval_required is not None:
            data['approval_required'] = approval_required
        if ip is not None:
            data['ip'] = ip
        return self.put(f'/api/peers/{_q(peer_id)}', data=data)

    def delete_peer(self, peer_id):
        """Delete a peer."""
        return self.delete(f'/api/peers/{_q(peer_id)}')

    # Setup Key operations
    def list_setup_keys(self):
        """List all setup keys."""
        return self.get('/api/setup-keys')

    def get_setup_key(self, key_id):
        """Get a specific setup key."""
        return self.get(f'/api/setup-keys/{_q(key_id)}')

    def create_setup_key(self, name, key_type='one-off', expires_in=86400, revoked=False,
                         auto_groups=None, usage_limit=0, ephemeral=False, allow_extra_dns_labels=False):
        """Create a new setup key."""
        data = {
            'name': name,
            'type': key_type,
            'expires_in': expires_in,
            'revoked': revoked,
            'auto_groups': auto_groups or [],
            'usage_limit': usage_limit,
            'ephemeral': ephemeral,
            'allow_extra_dns_labels': allow_extra_dns_labels
        }
        return self.post('/api/setup-keys', data=data)

    def update_setup_key(self, key_id, revoked=None, auto_groups=None):
        """Update a setup key. Only revoked and auto_groups can be changed after creation."""
        data = {}
        if revoked is not None:
            data['revoked'] = revoked
        if auto_groups is not None:
            data['auto_groups'] = auto_groups
        return self.put(f'/api/setup-keys/{_q(key_id)}', data=data)

    def delete_setup_key(self, key_id):
        """Delete a setup key."""
        return self.delete(f'/api/setup-keys/{_q(key_id)}')

    # Group operations
    def list_groups(self):
        """List all groups."""
        return self.get('/api/groups')

    def get_group(self, group_id):
        """Get a specific group."""
        return self.get(f'/api/groups/{_q(group_id)}')

    def create_group(self, name, peers=None, resources=None):
        """Create a new group."""
        data = {
            'name': name,
            'peers': peers or [],
        }
        if resources is not None:
            data['resources'] = resources
        return self.post('/api/groups', data=data)

    def update_group(self, group_id, name=None, peers=None, resources=None):
        """Update a group."""
        data = {}
        if name is not None:
            data['name'] = name
        if peers is not None:
            data['peers'] = peers
        if resources is not None:
            data['resources'] = resources
        return self.put(f'/api/groups/{_q(group_id)}', data=data)

    def delete_group(self, group_id):
        """Delete a group."""
        return self.delete(f'/api/groups/{_q(group_id)}')

    # Policy operations
    def list_policies(self):
        """List all policies."""
        return self.get('/api/policies')

    def get_policy(self, policy_id):
        """Get a specific policy."""
        return self.get(f'/api/policies/{_q(policy_id)}')

    def create_policy(self, name, enabled=True, description='', rules=None, source_posture_checks=None):
        """Create a new policy."""
        data = {
            'name': name,
            'enabled': enabled,
            'description': description,
            'rules': rules or []
        }
        if source_posture_checks is not None:
            data['source_posture_checks'] = source_posture_checks
        return self.post('/api/policies', data=data)

    def update_policy(self, policy_id, name=None, enabled=None, description=None, rules=None,
                      source_posture_checks=None):
        """Update a policy."""
        data = {}
        if name is not None:
            data['name'] = name
        if enabled is not None:
            data['enabled'] = enabled
        if description is not None:
            data['description'] = description
        if rules is not None:
            data['rules'] = rules
        if source_posture_checks is not None:
            data['source_posture_checks'] = source_posture_checks
        return self.put(f'/api/policies/{_q(policy_id)}', data=data)

    def delete_policy(self, policy_id):
        """Delete a policy."""
        return self.delete(f'/api/policies/{_q(policy_id)}')

    # Network operations
    def list_networks(self):
        """List all networks."""
        return self.get('/api/networks')

    def get_network(self, network_id):
        """Get a specific network."""
        return self.get(f'/api/networks/{_q(network_id)}')

    def create_network(self, name, description=''):
        """Create a new network."""
        data = {
            'name': name,
            'description': description
        }
        return self.post('/api/networks', data=data)

    def update_network(self, network_id, name=None, description=None):
        """Update a network."""
        data = {}
        if name is not None:
            data['name'] = name
        if description is not None:
            data['description'] = description
        return self.put(f'/api/networks/{_q(network_id)}', data=data)

    def delete_network(self, network_id):
        """Delete a network."""
        return self.delete(f'/api/networks/{_q(network_id)}')

    # Network Router operations
    def list_network_routers(self, network_id):
        """List all routers for a network."""
        return self.get(f'/api/networks/{_q(network_id)}/routers')

    def get_network_router(self, network_id, router_id):
        """Get a specific network router."""
        return self.get(f'/api/networks/{_q(network_id)}/routers/{_q(router_id)}')

    def create_network_router(self, network_id, peer_id=None, peer_groups=None, metric=9999,
                              masquerade=True, enabled=True):
        """Create a new network router."""
        data = {
            'metric': metric,
            'masquerade': masquerade,
            'enabled': enabled
        }
        if peer_id:
            data['peer'] = peer_id
        if peer_groups:
            data['peer_groups'] = peer_groups
        return self.post(f'/api/networks/{_q(network_id)}/routers', data=data)

    def update_network_router(self, network_id, router_id, peer_id=None, peer_groups=None,
                              metric=None, masquerade=None, enabled=None):
        """Update a network router."""
        data = {}
        if peer_id is not None:
            data['peer'] = peer_id
        if peer_groups is not None:
            data['peer_groups'] = peer_groups
        if metric is not None:
            data['metric'] = metric
        if masquerade is not None:
            data['masquerade'] = masquerade
        if enabled is not None:
            data['enabled'] = enabled
        return self.put(f'/api/networks/{_q(network_id)}/routers/{_q(router_id)}', data=data)

    def delete_network_router(self, network_id, router_id):
        """Delete a network router."""
        return self.delete(f'/api/networks/{_q(network_id)}/routers/{_q(router_id)}')

    # Network Resource operations
    def list_network_resources(self, network_id):
        """List all resources for a network."""
        return self.get(f'/api/networks/{_q(network_id)}/resources')

    def get_network_resource(self, network_id, resource_id):
        """Get a specific network resource."""
        return self.get(f'/api/networks/{_q(network_id)}/resources/{_q(resource_id)}')

    def create_network_resource(self, network_id, address, name='', description='', enabled=True, groups=None):
        """Create a new network resource."""
        data = {
            'address': address,
            'name': name,
            'description': description,
            'enabled': enabled,
            'groups': groups or []
        }
        return self.post(f'/api/networks/{_q(network_id)}/resources', data=data)

    def update_network_resource(self, network_id, resource_id, address=None, name=None,
                                description=None, enabled=None, groups=None):
        """Update a network resource."""
        data = {}
        if address is not None:
            data['address'] = address
        if name is not None:
            data['name'] = name
        if description is not None:
            data['description'] = description
        if enabled is not None:
            data['enabled'] = enabled
        if groups is not None:
            data['groups'] = groups
        return self.put(f'/api/networks/{_q(network_id)}/resources/{_q(resource_id)}', data=data)

    def delete_network_resource(self, network_id, resource_id):
        """Delete a network resource."""
        return self.delete(f'/api/networks/{_q(network_id)}/resources/{_q(resource_id)}')

    # Route operations (deprecated but still functional)
    def list_routes(self):
        """List all routes."""
        return self.get('/api/routes')

    def get_route(self, route_id):
        """Get a specific route."""
        return self.get(f'/api/routes/{_q(route_id)}')

    def create_route(self, network_id, network, description='', peer_id=None, peer_groups=None,
                     metric=9999, masquerade=True, enabled=True, groups=None, keep_route=False,
                     domains=None, access_control_groups=None, skip_auto_apply=None):
        """Create a new route."""
        data = {
            'network_id': network_id,
            'description': description,
            'metric': metric,
            'masquerade': masquerade,
            'enabled': enabled,
            'groups': groups or [],
            'keep_route': keep_route
        }
        # The API takes exactly one of network and domains.
        if network:
            data['network'] = network
        if peer_id:
            data['peer'] = peer_id
        if peer_groups:
            data['peer_groups'] = peer_groups
        if domains:
            data['domains'] = domains
        if access_control_groups is not None:
            data['access_control_groups'] = access_control_groups
        if skip_auto_apply is not None:
            data['skip_auto_apply'] = skip_auto_apply
        return self.post('/api/routes', data=data)

    def update_route(self, route_id, network_id=None, network=None, description=None,
                     peer_id=None, peer_groups=None, metric=None, masquerade=None,
                     enabled=None, groups=None, keep_route=None, domains=None,
                     access_control_groups=None, skip_auto_apply=None):
        """Update a route."""
        data = {}
        if network_id is not None:
            data['network_id'] = network_id
        if network is not None:
            data['network'] = network
        if description is not None:
            data['description'] = description
        if peer_id is not None:
            data['peer'] = peer_id
        if peer_groups is not None:
            data['peer_groups'] = peer_groups
        if metric is not None:
            data['metric'] = metric
        if masquerade is not None:
            data['masquerade'] = masquerade
        if enabled is not None:
            data['enabled'] = enabled
        if groups is not None:
            data['groups'] = groups
        if keep_route is not None:
            data['keep_route'] = keep_route
        if domains is not None:
            data['domains'] = domains
        if access_control_groups is not None:
            data['access_control_groups'] = access_control_groups
        if skip_auto_apply is not None:
            data['skip_auto_apply'] = skip_auto_apply
        return self.put(f'/api/routes/{_q(route_id)}', data=data)

    def delete_route(self, route_id):
        """Delete a route."""
        return self.delete(f'/api/routes/{_q(route_id)}')

    # DNS operations
    def get_dns_settings(self):
        """Get DNS settings."""
        return self.get('/api/dns/settings')

    def update_dns_settings(self, disabled_management_groups=None):
        """Update DNS settings."""
        data = {}
        if disabled_management_groups is not None:
            data['disabled_management_groups'] = disabled_management_groups
        return self.put('/api/dns/settings', data=data)

    def list_nameserver_groups(self):
        """List all nameserver groups."""
        return self.get('/api/dns/nameservers')

    def get_nameserver_group(self, nsgroup_id):
        """Get a specific nameserver group."""
        return self.get(f'/api/dns/nameservers/{_q(nsgroup_id)}')

    def create_nameserver_group(self, name, nameservers, description='', groups=None,
                                domains=None, enabled=True, primary=False,
                                search_domains_enabled=True):
        """Create a new nameserver group."""
        data = {
            'name': name,
            'nameservers': nameservers,
            'description': description,
            'groups': groups or [],
            'domains': domains or [],
            'enabled': enabled,
            'primary': primary,
            'search_domains_enabled': search_domains_enabled
        }
        return self.post('/api/dns/nameservers', data=data)

    def update_nameserver_group(self, nsgroup_id, name=None, nameservers=None, description=None,
                                groups=None, domains=None, enabled=None, primary=None,
                                search_domains_enabled=None):
        """Update a nameserver group."""
        data = {}
        if name is not None:
            data['name'] = name
        if nameservers is not None:
            data['nameservers'] = nameservers
        if description is not None:
            data['description'] = description
        if groups is not None:
            data['groups'] = groups
        if domains is not None:
            data['domains'] = domains
        if enabled is not None:
            data['enabled'] = enabled
        if primary is not None:
            data['primary'] = primary
        if search_domains_enabled is not None:
            data['search_domains_enabled'] = search_domains_enabled
        return self.put(f'/api/dns/nameservers/{_q(nsgroup_id)}', data=data)

    def delete_nameserver_group(self, nsgroup_id):
        """Delete a nameserver group."""
        return self.delete(f'/api/dns/nameservers/{_q(nsgroup_id)}')

    # DNS Zone operations
    def list_dns_zones(self):
        """List all DNS zones."""
        return self.get('/api/dns/zones')

    def get_dns_zone(self, zone_id):
        """Get a specific DNS zone."""
        return self.get(f'/api/dns/zones/{_q(zone_id)}')

    def create_dns_zone(self, name, domain, enabled=True, distribution_groups=None,
                        enable_search_domain=False):
        """Create a new DNS zone."""
        data = {
            'name': name,
            'domain': domain,
            'enabled': enabled,
            'enable_search_domain': enable_search_domain,
            'distribution_groups': distribution_groups or []
        }
        return self.post('/api/dns/zones', data=data)

    def update_dns_zone(self, zone_id, name=None, domain=None, enabled=None,
                        distribution_groups=None, enable_search_domain=None):
        """Update a DNS zone."""
        data = {}
        if name is not None:
            data['name'] = name
        if domain is not None:
            data['domain'] = domain
        if enabled is not None:
            data['enabled'] = enabled
        if distribution_groups is not None:
            data['distribution_groups'] = distribution_groups
        if enable_search_domain is not None:
            data['enable_search_domain'] = enable_search_domain
        return self.put(f'/api/dns/zones/{_q(zone_id)}', data=data)

    def delete_dns_zone(self, zone_id):
        """Delete a DNS zone."""
        return self.delete(f'/api/dns/zones/{_q(zone_id)}')

    # DNS Zone Record operations
    def list_dns_zone_records(self, zone_id):
        """List all records for a DNS zone."""
        return self.get(f'/api/dns/zones/{_q(zone_id)}/records')

    def get_dns_zone_record(self, zone_id, record_id):
        """Get a specific DNS zone record."""
        return self.get(f'/api/dns/zones/{_q(zone_id)}/records/{_q(record_id)}')

    def create_dns_zone_record(self, zone_id, name, record_type, content, ttl=300):
        """Create a DNS zone record."""
        data = {
            'name': name,
            'type': record_type,
            'content': content,
            'ttl': ttl
        }
        return self.post(f'/api/dns/zones/{_q(zone_id)}/records', data=data)

    def update_dns_zone_record(self, zone_id, record_id, name=None, record_type=None,
                               content=None, ttl=None):
        """Update a DNS zone record."""
        data = {}
        if name is not None:
            data['name'] = name
        if record_type is not None:
            data['type'] = record_type
        if content is not None:
            data['content'] = content
        if ttl is not None:
            data['ttl'] = ttl
        return self.put(f'/api/dns/zones/{_q(zone_id)}/records/{_q(record_id)}', data=data)

    def delete_dns_zone_record(self, zone_id, record_id):
        """Delete a DNS zone record."""
        return self.delete(f'/api/dns/zones/{_q(zone_id)}/records/{_q(record_id)}')

    # Posture Check operations
    def list_posture_checks(self):
        """List all posture checks."""
        return self.get('/api/posture-checks')

    def get_posture_check(self, check_id):
        """Get a specific posture check."""
        return self.get(f'/api/posture-checks/{_q(check_id)}')

    def create_posture_check(self, name, description='', checks=None):
        """Create a new posture check."""
        data = {
            'name': name,
            'description': description,
            'checks': checks or {}
        }
        return self.post('/api/posture-checks', data=data)

    def update_posture_check(self, check_id, name=None, description=None, checks=None):
        """Update a posture check."""
        data = {}
        if name is not None:
            data['name'] = name
        if description is not None:
            data['description'] = description
        if checks is not None:
            data['checks'] = checks
        return self.put(f'/api/posture-checks/{_q(check_id)}', data=data)

    def delete_posture_check(self, check_id):
        """Delete a posture check."""
        return self.delete(f'/api/posture-checks/{_q(check_id)}')

    # Event operations
    def list_events(self):
        """List all events."""
        return self.get('/api/events')

    # Identity Provider operations
    def list_identity_providers(self):
        """List all identity providers."""
        return self.get('/api/identity-providers')

    def get_identity_provider(self, idp_id):
        """Get a specific identity provider."""
        return self.get(f'/api/identity-providers/{_q(idp_id)}')

    def create_identity_provider(self, name, idp_type, issuer, client_id, client_secret):
        """Create a new identity provider."""
        data = {
            'name': name,
            'type': idp_type,
            'issuer': issuer,
            'client_id': client_id,
            'client_secret': client_secret
        }
        return self.post('/api/identity-providers', data=data)

    def update_identity_provider(self, idp_id, name=None, idp_type=None, issuer=None,
                                 client_id=None, client_secret=None):
        """Update an identity provider."""
        data = {}
        if name is not None:
            data['name'] = name
        if idp_type is not None:
            data['type'] = idp_type
        if issuer is not None:
            data['issuer'] = issuer
        if client_id is not None:
            data['client_id'] = client_id
        if client_secret is not None:
            data['client_secret'] = client_secret
        return self.put(f'/api/identity-providers/{_q(idp_id)}', data=data)

    def delete_identity_provider(self, idp_id):
        """Delete an identity provider."""
        return self.delete(f'/api/identity-providers/{_q(idp_id)}')

    # User Invite operations
    def list_user_invites(self):
        """List all user invites."""
        return self.get('/api/users/invites')

    def create_user_invite(self, email, name=None, role=None, auto_groups=None, expires_in=None):
        """Create a new user invite."""
        data = {'email': email}
        if name is not None:
            data['name'] = name
        if role is not None:
            data['role'] = role
        if auto_groups is not None:
            data['auto_groups'] = auto_groups
        if expires_in is not None:
            data['expires_in'] = expires_in
        return self.post('/api/users/invites', data=data)

    def delete_user_invite(self, invite_id):
        """Delete a user invite."""
        return self.delete(f'/api/users/invites/{_q(invite_id)}')

    def regenerate_user_invite(self, invite_id, expires_in=None):
        """Regenerate a user invite token."""
        data = {}
        if expires_in is not None:
            data['expires_in'] = expires_in
        return self.post(f'/api/users/invites/{_q(invite_id)}/regenerate', data=data)

    # User approval operations
    def approve_user(self, user_id):
        """Approve a pending user."""
        return self.post(f'/api/users/{_q(user_id)}/approve')

    def reject_user(self, user_id):
        """Reject a pending user."""
        return self.delete(f'/api/users/{_q(user_id)}/reject')

    # Geo-location operations
    def list_countries(self):
        """List all countries."""
        return self.get('/api/locations/countries')

    def list_cities_by_country(self, country_code):
        """List cities by country code."""
        return self.get(f'/api/locations/countries/{_q(country_code)}/cities')

    # Service (reverse-proxy / Ingress) operations - /api/reverse-proxies/services.
    def list_services(self):
        """List all reverse-proxy services."""
        return self.get('/api/reverse-proxies/services')

    def get_service(self, service_id):
        """Get a specific reverse-proxy service."""
        return self.get(f'/api/reverse-proxies/services/{service_id}')

    def create_service(self, data):
        """Create a reverse-proxy service."""
        return self.post('/api/reverse-proxies/services', data=data)

    def update_service(self, service_id, data):
        """Update a reverse-proxy service."""
        return self.put(f'/api/reverse-proxies/services/{service_id}', data=data)

    def delete_service(self, service_id):
        """Delete a reverse-proxy service."""
        return self.delete(f'/api/reverse-proxies/services/{service_id}')

    # Service domain operations - /api/reverse-proxies/domains.
    def list_service_domains(self):
        """List all reverse-proxy service domains."""
        return self.get('/api/reverse-proxies/domains')

    def create_service_domain(self, data):
        """Create a custom service domain."""
        return self.post('/api/reverse-proxies/domains', data=data)

    def delete_service_domain(self, domain_id):
        """Delete a custom service domain."""
        return self.delete(f'/api/reverse-proxies/domains/{_q(domain_id)}')

    def validate_service_domain(self, domain_id):
        """Trigger validation for a custom service domain."""
        return self.get(f'/api/reverse-proxies/domains/{_q(domain_id)}/validate')

    # Proxy cluster operations - /api/reverse-proxies/clusters.
    def list_proxy_clusters(self):
        """List available proxy clusters."""
        return self.get('/api/reverse-proxies/clusters')

    def delete_proxy_cluster(self, cluster_address):
        """Delete a self-hosted (BYOP) proxy cluster."""
        return self.delete(f'/api/reverse-proxies/clusters/{_q(cluster_address)}')

    # Proxy token operations - /api/reverse-proxies/proxy-tokens.
    def list_proxy_tokens(self):
        """List the account's proxy access tokens, revoked ones included."""
        return self.get('/api/reverse-proxies/proxy-tokens')

    def create_proxy_token(self, name, expires_in=0):
        """Create a proxy access token. ``expires_in`` is in seconds; 0 never expires."""
        return self.post('/api/reverse-proxies/proxy-tokens',
                         data={'name': name, 'expires_in': expires_in})

    def delete_proxy_token(self, token_id):
        """Revoke a proxy access token."""
        return self.delete(f'/api/reverse-proxies/proxy-tokens/{_q(token_id)}')

    # Agent-Network Provider operations - /api/agent-network/providers.
    def list_an_providers(self):
        """List all agent-network AI providers."""
        return self.get('/api/agent-network/providers')

    def get_an_provider(self, provider_id):
        """Get a specific agent-network AI provider."""
        return self.get(f'/api/agent-network/providers/{_q(provider_id)}')

    def create_an_provider(self, data):
        """Create an agent-network AI provider."""
        return self.post('/api/agent-network/providers', data=data)

    def update_an_provider(self, provider_id, data):
        """Update an agent-network AI provider."""
        return self.put(f'/api/agent-network/providers/{_q(provider_id)}', data=data)

    def delete_an_provider(self, provider_id):
        """Delete an agent-network AI provider."""
        return self.delete(f'/api/agent-network/providers/{_q(provider_id)}')

    # Event-streaming integration operations.
    # Cloud and Enterprise only; a self-hosted Community server answers 404.
    # NetBird Cloud serves them under /api/integrations/event-streaming, and
    # the API specification names /api/event-streaming, so the first of the
    # two that answers is used.
    EVENT_STREAM_PATHS = ('/api/integrations/event-streaming', '/api/event-streaming')

    def _event_stream_path(self):
        """Return the base path this server serves event-streaming under."""
        if getattr(self, '_event_stream_base', None) is None:
            self.list_event_streams()
        return self._event_stream_base

    def list_event_streams(self):
        """List all event-streaming integrations."""
        base = getattr(self, '_event_stream_base', None)
        if base is not None:
            return self.get(base)
        for candidate in self.EVENT_STREAM_PATHS:
            try:
                result = self.get(candidate)
            except NetBirdAPIError as e:
                if e.status_code != 404 or candidate == self.EVENT_STREAM_PATHS[-1]:
                    raise
                continue
            self._event_stream_base = candidate
            return result

    def get_event_stream(self, integration_id):
        """Get a specific event-streaming integration (secret config values are masked)."""
        return self.get(f'{self._event_stream_path()}/{_q(integration_id)}')

    def create_event_stream(self, data):
        """Create an event-streaming integration."""
        return self.post(self._event_stream_path(), data=data)

    def update_event_stream(self, integration_id, data):
        """Update an event-streaming integration."""
        return self.put(f'{self._event_stream_path()}/{_q(integration_id)}', data=data)

    def delete_event_stream(self, integration_id):
        """Delete an event-streaming integration."""
        return self.delete(f'{self._event_stream_path()}/{_q(integration_id)}')

    # IdP sync integration operations - /api/integrations/<kind>-idp.
    _IDP_SYNC_PATHS = {
        'scim': '/api/integrations/scim-idp',
        'okta_scim': '/api/integrations/okta-scim-idp',
    }

    def list_idp_syncs(self, kind):
        """List the IdP sync integrations of one kind (scim or okta_scim)."""
        return self.get(self._IDP_SYNC_PATHS[kind])

    def get_idp_sync(self, kind, integration_id):
        """Get a specific IdP sync integration."""
        return self.get(f'{self._IDP_SYNC_PATHS[kind]}/{_q(integration_id)}')

    def create_idp_sync(self, kind, data):
        """Create an IdP sync integration."""
        return self.post(self._IDP_SYNC_PATHS[kind], data=data)

    def update_idp_sync(self, kind, integration_id, data):
        """Update an IdP sync integration. Fields left out are kept."""
        return self.put(f'{self._IDP_SYNC_PATHS[kind]}/{_q(integration_id)}', data=data)

    def delete_idp_sync(self, kind, integration_id):
        """Delete an IdP sync integration."""
        return self.delete(f'{self._IDP_SYNC_PATHS[kind]}/{_q(integration_id)}')

    def regenerate_idp_sync_token(self, kind, integration_id):
        """Replace the SCIM token of a scim or okta_scim integration."""
        return self.post(f'{self._IDP_SYNC_PATHS[kind]}/{_q(integration_id)}/token')

    # Notification channel operations - /api/integrations/notifications.
    def list_notification_event_types(self):
        """Map of the activity event type codes a channel can subscribe to."""
        return self.get('/api/integrations/notifications/types')

    def list_notification_channels(self):
        """List all notification channels."""
        return self.get('/api/integrations/notifications/channels')

    def get_notification_channel(self, channel_id):
        """Get a specific notification channel."""
        return self.get(f'/api/integrations/notifications/channels/{_q(channel_id)}')

    def create_notification_channel(self, data):
        """Create a notification channel."""
        return self.post('/api/integrations/notifications/channels', data=data)

    def update_notification_channel(self, channel_id, data):
        """Update a notification channel. The request replaces the whole channel."""
        return self.put(f'/api/integrations/notifications/channels/{_q(channel_id)}', data=data)

    def delete_notification_channel(self, channel_id):
        """Delete a notification channel."""
        return self.delete(f'/api/integrations/notifications/channels/{_q(channel_id)}')

    # Agent Network operations — /api/agent-network.

    # Settings
    def get_an_settings(self):
        """Get agent-network account settings."""
        return self.get('/api/agent-network/settings')

    def create_an_settings(self, data):
        """Bootstrap agent-network settings (POST)."""
        return self.post('/api/agent-network/settings', data=data)

    def update_an_settings(self, data):
        """Update agent-network account settings."""
        return self.put('/api/agent-network/settings', data=data)

    def delete_an_settings(self):
        """Delete agent-network account settings, releasing the endpoint."""
        return self.delete('/api/agent-network/settings')

    def get_an_agent_config(self):
        """Get the caller's agent-network connection config."""
        return self.get('/api/agent-network/agent-config')

    # Catalog
    def list_an_catalog_providers(self):
        """List the static catalog of supported AI providers."""
        return self.get('/api/agent-network/catalog/providers')

    def discover_an_provider_models(self, data):
        """List the models a provider credential can reach (POST, changes nothing)."""
        return self.post('/api/agent-network/catalog/providers/models', data=data)

    # Policies
    def list_an_policies(self):
        """List agent-network policies."""
        return self.get('/api/agent-network/policies')

    def get_an_policy(self, policy_id):
        """Get a specific agent-network policy."""
        return self.get(f'/api/agent-network/policies/{_q(policy_id)}')

    def create_an_policy(self, data):
        """Create an agent-network policy."""
        return self.post('/api/agent-network/policies', data=data)

    def update_an_policy(self, policy_id, data):
        """Update an agent-network policy."""
        return self.put(f'/api/agent-network/policies/{_q(policy_id)}', data=data)

    def delete_an_policy(self, policy_id):
        """Delete an agent-network policy."""
        return self.delete(f'/api/agent-network/policies/{_q(policy_id)}')

    # Guardrails
    def list_an_guardrails(self):
        """List agent-network guardrails."""
        return self.get('/api/agent-network/guardrails')

    def get_an_guardrail(self, guardrail_id):
        """Get a specific agent-network guardrail."""
        return self.get(f'/api/agent-network/guardrails/{_q(guardrail_id)}')

    def create_an_guardrail(self, data):
        """Create an agent-network guardrail."""
        return self.post('/api/agent-network/guardrails', data=data)

    def update_an_guardrail(self, guardrail_id, data):
        """Update an agent-network guardrail."""
        return self.put(f'/api/agent-network/guardrails/{_q(guardrail_id)}', data=data)

    def delete_an_guardrail(self, guardrail_id):
        """Delete an agent-network guardrail."""
        return self.delete(f'/api/agent-network/guardrails/{_q(guardrail_id)}')

    # Budget Rules
    def list_an_budget_rules(self):
        """List agent-network budget rules."""
        return self.get('/api/agent-network/budget-rules')

    def get_an_budget_rule(self, rule_id):
        """Get a specific agent-network budget rule."""
        return self.get(f'/api/agent-network/budget-rules/{_q(rule_id)}')

    def create_an_budget_rule(self, data):
        """Create an agent-network budget rule."""
        return self.post('/api/agent-network/budget-rules', data=data)

    def update_an_budget_rule(self, rule_id, data):
        """Update an agent-network budget rule."""
        return self.put(f'/api/agent-network/budget-rules/{_q(rule_id)}', data=data)

    def delete_an_budget_rule(self, rule_id):
        """Delete an agent-network budget rule."""
        return self.delete(f'/api/agent-network/budget-rules/{_q(rule_id)}')

    # Read-only endpoints
    def list_an_access_logs(self, params=None):
        """List agent-network access log entries."""
        return self.get('/api/agent-network/access-logs', params=params)

    def list_an_access_log_sessions(self, params=None):
        """List agent-network access log sessions."""
        return self.get('/api/agent-network/access-log-sessions', params=params)

    def get_an_usage_overview(self, params=None):
        """Get agent-network usage overview."""
        return self.get('/api/agent-network/usage/overview', params=params)

    def get_an_consumption(self):
        """Get agent-network consumption counters."""
        return self.get('/api/agent-network/consumption')


def netbird_argument_spec():
    """Return the argument spec common to all NetBird modules."""
    return dict(
        api_url=dict(
            type='str',
            required=True,
            fallback=(env_fallback, ['NETBIRD_API_URL'])
        ),
        api_token=dict(
            type='str',
            required=True,
            no_log=True,
            fallback=(env_fallback, ['NETBIRD_API_TOKEN'])
        ),
        validate_certs=dict(
            type='bool',
            default=True
        ),
        timeout=dict(
            type='int',
            default=30,
        ),
    )
