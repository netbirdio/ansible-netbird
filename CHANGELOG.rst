========================================
Community.Ansible\_Netbird Release Notes
========================================

.. contents:: Topics

v1.6.0
======

Release Summary
---------------

Feature and fix release. New modules: ``netbird_event_stream``, ``netbird_idp_sync``, ``netbird_notification_channel``, ``netbird_proxy_token`` and ``netbird_an_model_info``. ``netbird_account`` gains ``pq_mlkem_mode`` (NetBird 0.85.0 or later), and a policy rule in the configure and export roles can refer to a network resource by name. Two security fixes in the roles: the reads of a network's routers and resources no longer follow a redirect with the API token, and an export stops when exported text would be evaluated as a template on apply.

Upgrading - an update now keeps the options a task does not state, where several modules used to reset them to the module defaults (``netbird_peer``, ``netbird_user``, ``netbird_route``, ``netbird_dns``, ``netbird_dns_zone``, ``netbird_policy``, ``netbird_network``, ``netbird_posture_check``). A task that relied on a left-out option being reset must now state it. ``netbird_service`` no longer sends ``direct_upstream=true`` for a target that leaves it out, so a task that relied on that default to create a directly dialed target must state ``direct_upstream=true``. ``netbird_peer`` with ``approval_required=true`` for an approved peer, and ``netbird_user`` with an ``is_blocked`` value the API does not apply, now fail where they reported a change on every run. The preview now compares the fields an apply acts on, so a preview of an existing config may report changes it used to miss.

Minor Changes
-------------

- configure role - a network declared more than once in ``netbird_networks`` fails the pre-flight check. Its entries were applied one after the other, so the result could not be checked before the apply (https://github.com/netbirdio/ansible-netbird/issues/127).
- configure role - a network resource name declared more than once in the config's networks fails the pre-flight check. The server refuses a second resource with the same name, which stopped the apply partway (https://github.com/netbirdio/ansible-netbird/issues/127).
- configure role - a policy rule's ``source_resource`` / ``destination_resource`` may name a network resource (``name`` with ``type`` ``host``, ``subnet`` or ``domain``). The name is resolved to the resource ID after the networks are applied, so a rule can point at a resource the same run creates. A name that no resource has, that more than one has, or whose resource the same run removes fails the pre-flight check, and the preview compares the resolved ID (https://github.com/netbirdio/ansible-netbird/issues/127).
- configure role - an agent-network provider entry may set ``update_api_key``, which is passed to ``netbird_an_provider``. With ``on_create`` an apply that carries the key no longer updates the provider on every run (https://github.com/netbirdio/ansible-netbird/issues/105).
- configure role - the keys of a policy rule's ``authorized_groups`` may be group names. They are resolved to IDs, a name that does not exist fails the pre-flight check, and the preview compares the resolved map (https://github.com/netbirdio/ansible-netbird/issues/104).
- configure role - the rules of a policy whose ``state`` is ``absent`` are no longer resolved or checked, references and values alike. A policy could not be removed while one of its rules still referred to something that no longer existed (https://github.com/netbirdio/ansible-netbird/issues/127).
- configure role, export role - account settings now include ``pq_mlkem_mode``.
- export role - a ``netbird-ssh`` policy rule's ``authorized_groups`` is exported, keyed by group name like the rule's sources and destinations (https://github.com/netbirdio/ansible-netbird/issues/104).
- export role - a policy rule's ``source_resource`` / ``destination_resource`` that is a network resource is exported by name, like a peer. A resource with no name, or that shares its name with another, is still exported by ID (https://github.com/netbirdio/ansible-netbird/issues/127).
- export role - an agent-network provider's ``extra_values`` are exported (https://github.com/netbirdio/ansible-netbird/issues/105).
- netbird_account - new ``pq_mlkem_mode`` option to set the minimum ML-KEM post-quantum mode of the account's peers. It requires NetBird 0.85.0 or later, and the module fails if the server does not report the setting.
- netbird_an_model_info - new module that lists the models a provider credential can reach, with the default prices NetBird knows for them (``/api/agent-network/catalog/providers/models``).
- netbird_an_provider - new ``update_api_key`` option. With ``on_create`` the ``api_key`` is sent only when the provider is created, so a task or config that carries the key stays idempotent on rerun; the default ``always`` keeps the current behaviour (https://github.com/netbirdio/ansible-netbird/issues/76).
- netbird_an_settings - ``state=absent`` removes the agent-network settings, which releases the account's endpoint. NetBird refuses while a provider exists or a proxy is serving the endpoint, and the task then fails with its reason.
- netbird_event_stream - new module to create, update and delete event-streaming integrations (Cloud and Enterprise). An integration is addressed by ``integration_id`` or by ``platform``, and secret config values go in the ``no_log`` option ``secret_config`` (https://github.com/netbirdio/ansible-netbird/issues/77).
- netbird_idp - new ``update_client_secret`` option. With ``always`` the ``client_secret`` is sent on every run, so the stored secret can be replaced; the default ``on_change`` keeps the current behaviour of sending it only together with another change (https://github.com/netbirdio/ansible-netbird/issues/101).
- netbird_idp_sync - new module that creates, updates and removes the SCIM and Okta SCIM integrations that sync users and groups into NetBird (``/api/integrations/scim-idp``, ``/api/integrations/okta-scim-idp``), and replaces a SCIM token.
- netbird_info - new resource ``an_agent_config`` returns the agent-network endpoint and the providers and models the policies of the API token's user allow (``/api/agent-network/agent-config``).
- netbird_info - new resources ``notification_channels`` and ``notification_event_types``.
- netbird_notification_channel - new module that creates, updates and removes the email and webhook channels NetBird sends activity notifications to (``/api/integrations/notifications/channels``).
- netbird_policy - add the ``authorized_groups`` rule option, which sets the local users each user group may log in as on a ``netbird-ssh`` rule (https://github.com/netbirdio/ansible-netbird/issues/87).
- netbird_proxy_token - new module that creates and revokes the access tokens a self-hosted reverse proxy uses to register (``/api/reverse-proxies/proxy-tokens``). The secret is returned only by the task that creates the token (https://github.com/netbirdio/ansible-netbird/issues/106).
- netbird_route - add the ``skip_auto_apply`` option, which sets whether clients apply an exit node route automatically.
- netbird_user - ``state=absent`` with ``is_service_user=true`` now removes a service user by ``name`` when no ``user_id`` is given. It fails when more than one service user has the name and reports no change when none does (https://github.com/netbirdio/ansible-netbird/issues/75).
- netbird_user - ``state`` now defaults to ``present``, so a task that gives neither ``state`` nor ``action`` no longer fails (https://github.com/netbirdio/ansible-netbird/issues/75).

Security Fixes
--------------

- configure role, export role - the reads of a network's routers and resources no longer follow a redirect. They send the API token, and a redirect answer from the API URL would have sent it on to the redirect's target. A ``netbird_api_url`` written with a trailing slash still works (https://github.com/netbirdio/ansible-netbird/issues/130).
- export role - the export now stops, before writing any config file, when a name or other exported text holds ``{{``, ``{%`` or ``{#``. The configure role loads the exported files as variables and Ansible evaluates such text as a template, so a name written as an expression was applied as its result, and a lookup in a name would have run on the machine doing the apply. The message lists the text to rename in NetBird (https://github.com/netbirdio/ansible-netbird/issues/134).

Bugfixes
--------

- All modules - a TLS connection that breaks while the answer is awaited is reported as a lost connection after the request was sent, where it was reported as a certificate problem.
- All modules - a timeout, a dropped connection, a TLS failure or a compressed answer that is cut short while the answer of the API is read is now reported as a failed task with a connection error that says, for a request that changes something, that it may have been applied. It used to end the module with a Python traceback or with advice about certificates, which also lost the result of anything the task had already changed.
- All modules - an API error whose body cannot be read is reported with its HTTP status, where the module ended with a Python traceback.
- configure role - a ``pq_mlkem_mode`` that is not off, permissive or strict is refused in pre-flight, in preview and in apply, before anything is changed; it used to be refused at "Apply settings". A number, a list or a mapping is refused as well, so a ``0`` is not applied as off (https://github.com/netbirdio/ansible-netbird/issues/136).
- configure role - a policy whose config leaves ``description`` out keeps its description, as networks, posture checks and nameserver groups already did in the role. A description written as null is treated as left out on every ansible-core version. The preview no longer reports a left-out description or ``search_domains_enabled`` as a change (https://github.com/netbirdio/ansible-netbird/issues/111).
- configure role - a pre-flight failure is no longer reported as a failure "after partial apply" when the role had applied a config earlier in the same play.
- configure role - an empty ``pq_mlkem_mode`` (null, an empty or a whitespace-only string) is omitted at "Apply settings" like the pre-flight reads it, instead of being passed to netbird_account where Ansible rejects it against the module's choices after groups and posture checks may already have been written. A stated value is passed as the same canonical mode the pre-flight read — trimmed and lowercased, with a bare YAML off (boolean false) as the off it means — so ' STRICT ' no longer passes the pre-flight only to be rejected at "Apply settings" (https://github.com/netbirdio/ansible-netbird/issues/136).
- configure role - the pre-flight check failed with a ``TypeError`` when a policy rule's ``ports`` was a single number, and read a comma-separated string one character at a time. ``ports`` is now read the way ``netbird_policy`` reads it, so ``443``, ``"443"`` and ``"443,80"`` pass, and an invalid port is reported by rule name (https://github.com/netbirdio/ansible-netbird/issues/112).
- configure role - the pre-flight refuses a config that states ``pq_mlkem_mode`` permissive or strict when the server does not report the setting, in preview and in apply, before anything is changed. The refusal used to surface only at "Apply settings", after posture checks and groups had already been written, and never in a preview (https://github.com/netbirdio/ansible-netbird/issues/136).
- configure role - the preview no longer reports a change for a service target whose config leaves ``direct_upstream`` out, matching what an apply now does.
- export role - a DNS route is exported with its ``domains`` only, without the placeholder ``network`` the API reports for it (https://github.com/netbirdio/ansible-netbird/issues/117).
- export role - a name, a description or other text that holds a double quote, a backslash or a line break is now written so that it is read back as it was. Before, the exported file could not be loaded, or the text changed. Group, posture check and peer names in lists are now quoted too, so a name such as ``yes`` or ``123`` stays text, and a character outside the Basic Multilingual Plane, such as an emoji, is kept in agent network names (https://github.com/netbirdio/ansible-netbird/issues/129).
- netbird_account - a task that states ``pq_mlkem_mode`` off is accepted on a server older than NetBird 0.85.0 as a no-op instead of failing. A 0.85.0 server reports off by default, so an export taken from one could not be applied to an older server. permissive and strict still require 0.85.0 or later (https://github.com/netbirdio/ansible-netbird/issues/136).
- netbird_api - import ``urllib`` names from the Python standard library instead of ``ansible.module_utils.six``, which ansible-core deprecates and removes in 2.24. Every module loads this client, so all of them would have failed to import there (https://github.com/netbirdio/ansible-netbird/issues/73).
- netbird_dns - ``ns_type`` now accepts only ``udp``, the one value the API supports, so another value fails before any request instead of with a 422.
- netbird_dns - a nameserver's documented defaults for ``ns_type`` (``udp``) and ``port`` (``53``) are now applied. A nameserver given with only ``ip`` was sent without them and the API rejected it (https://github.com/netbirdio/ansible-netbird/issues/74).
- netbird_dns - nameservers that share an ``ip`` and differ by ``port`` are no longer reported as changed when a task lists them in a different order from the API. They were compared after sorting on ``ip`` alone, so the task sent an update although nothing differed (https://github.com/netbirdio/ansible-netbird/issues/81).
- netbird_dns - updating a nameserver group reset ``description``, ``groups``, ``domains``, ``enabled``, ``primary`` and ``search_domains_enabled`` to the module defaults when the task left them out, which enabled a disabled group or was rejected by the API. The options no longer have argument defaults, so an option the task does not state keeps its current value, and ``nameservers`` may be left out of an update. The defaults applied when creating a nameserver group are unchanged (https://github.com/netbirdio/ansible-netbird/issues/111).
- netbird_dns_zone - updating a zone reset ``enabled``, ``enable_search_domain`` and ``distribution_groups`` to the module defaults when the task left them out. They now keep the zone's current values. The defaults applied when creating a zone are unchanged (https://github.com/netbirdio/ansible-netbird/issues/111).
- netbird_idp - ``adfs`` is an accepted ``type`` (https://github.com/netbirdio/ansible-netbird/issues/101).
- netbird_idp - a task that states a different ``type`` for an existing identity provider fails with a message that says the type cannot be changed, where it used to fail with an internal error from the API (https://github.com/netbirdio/ansible-netbird/issues/101).
- netbird_idp - an update sent only the options the task stated, which the API rejects because it requires ``name``, ``type`` and ``client_id`` on every update. An update now sends the current identity provider with the stated options laid over it. ``client_secret`` is sent only when stated, and the stored secret is kept otherwise (https://github.com/netbirdio/ansible-netbird/issues/101).
- netbird_info - ``resource=cities`` lists the cities of the country given in ``country_code``. The option was documented but nothing read it (https://github.com/netbirdio/ansible-netbird/issues/118).
- netbird_invite - ``role`` now accepts ``network_admin``, ``auditor`` and ``billing_admin`` in addition to ``admin`` and ``user``.
- netbird_invite - creating an invite without ``name`` now fails in the module with a clear message, before the create request is sent. The API requires a name for an invite.
- netbird_invite - when an invite for the email already exists and its ``name``, ``role`` or ``auto_groups`` differ from the values the task states, the module now warns and names the fields, instead of reporting the invite as unchanged without comment (https://github.com/netbirdio/ansible-netbird/issues/108).
- netbird_network - a router declared with ``enabled=false`` is now disabled by the run that creates it. The API creates every router enabled, so the router stayed enabled until the task ran a second time (https://github.com/netbirdio/ansible-netbird/issues/116).
- netbird_network, netbird_posture_check - updating one without ``description`` cleared its description. The option no longer has an argument default, so an unstated description keeps its current value. A posture check update that does not state ``checks`` sends the current checks, where it used to send none (https://github.com/netbirdio/ansible-netbird/issues/111).
- netbird_peer - ``approval_required=true`` for an approved peer now fails in the module. The API accepts the request and leaves the peer approved, so the task reported a change on every run (https://github.com/netbirdio/ansible-netbird/issues/119).
- netbird_peer - an update sent only the options the task stated, and the API reset the others, clearing the peer name and turning off ``ssh_enabled``, ``login_expiration_enabled`` and ``inactivity_expiration_enabled``. Options a task does not state now keep their current value (https://github.com/netbirdio/ansible-netbird/issues/85).
- netbird_policy - spaces around the ports in a comma-separated ``ports`` string are removed (https://github.com/netbirdio/ansible-netbird/issues/112).
- netbird_policy - updating a policy no longer clears ``authorized_groups`` on its ``netbird-ssh`` rules. A rule that does not state it keeps the value of the existing rule with the same name (https://github.com/netbirdio/ansible-netbird/issues/87).
- netbird_policy - updating a policy without ``description`` or ``enabled`` cleared the description and enabled a disabled policy. Both now keep the policy's current value. An update that does not state ``rules`` or ``source_posture_checks`` sends the current ones, where the API used to reject it for having no rules (https://github.com/netbirdio/ansible-netbird/issues/111).
- netbird_route - a route can now be created with ``domains`` and no ``network``. A task that gives both fails in the module instead of at the API, and a new route with neither names both options (https://github.com/netbirdio/ansible-netbird/issues/117).
- netbird_route - updating a route reset ``description``, ``metric``, ``masquerade``, ``enabled`` and ``keep_route`` to the module defaults, and an update that stated no ``groups``, ``network`` or peer, such as disabling a route by ``route_id``, failed. The options no longer have argument defaults, so an option the task does not state keeps the route's current value on update, and the full current route is sent because the API replaces it on PUT. The defaults applied when creating a route are unchanged, and creating a route without ``groups`` now fails with a clear message (https://github.com/netbirdio/ansible-netbird/issues/89).
- netbird_route - updating a route reset its ``skip_auto_apply`` to ``false``, because the module never sent the field and the API stores ``false`` when an update leaves it out. An update that does not state ``skip_auto_apply`` now keeps the route's current value (https://github.com/netbirdio/ansible-netbird/issues/88).
- netbird_service - a target that leaves ``direct_upstream`` out is no longer sent with ``true``. The proxy then dialed the target's address itself instead of through its tunnel, so a peer or resource target answered ``504`` on a private-mode proxy cluster, and the create failed on any other cluster. A new target is now created with the API's default, off, and an existing target (same ``target_id``, ``port`` and ``path``, and same ``host`` for a subnet target) keeps the value it has. A new ``cluster`` target still gets ``true``, which the API requires. A task that relied on the old default to create a directly dialed target must now state ``direct_upstream=true``, and a target created with the old default keeps ``true`` until a task states ``direct_upstream=false`` (https://github.com/netbirdio/ansible-netbird/issues/114).
- netbird_service - an update no longer clears settings the module has no option for. The service's ``access_restrictions``, its ``auth.header_auths`` (the server keeps the stored value of each enabled one) and the ``request_timeout``, ``session_idle_timeout`` and ``custom_headers`` options of a target that matches a current one are now carried over from the current service (https://github.com/netbirdio/ansible-netbird/issues/86).
- netbird_token - ``state=absent`` with ``token_id`` reports no change for a token that is already gone, in a real run and in check mode, instead of failing (https://github.com/netbirdio/ansible-netbird/issues/121).
- netbird_token - creating a token without ``expires_in`` sent a request the API rejects. The module now fails with a message that names the option and the 1 to 365 day range, and a value outside the range fails before the token is created. The documentation no longer promises a default expiration (https://github.com/netbirdio/ansible-netbird/issues/99).
- netbird_user - ``role`` now accepts ``billing_admin`` where the NetBird API supports it (https://github.com/netbirdio/ansible-netbird/issues/100).
- netbird_user - an update that did not state ``role`` set the user's role to ``user``, and one that did not state ``is_blocked`` unblocked a blocked user. Both are now kept from the current user when left out, and a new user is still created with the ``user`` role when ``role`` is not given (https://github.com/netbirdio/ansible-netbird/issues/84).
- netbird_user - the task fails when the API answers an update without the requested ``is_blocked`` value, instead of reporting a change on every run. NetBird Cloud does not block service users (https://github.com/netbirdio/ansible-netbird/issues/120).
- preview - a nameserver group's nameservers are compared by ``ip``, ``ns_type`` and ``port``, as ``netbird_dns`` compares them. Only ``ip`` was compared, so a port change previewed as no change and was then applied (https://github.com/netbirdio/ansible-netbird/issues/80).
- preview - a network's resources and a nameserver group's ``search_domains_enabled`` are compared (https://github.com/netbirdio/ansible-netbird/issues/103).
- preview - a network's routers are no longer reported as removed when the config leaves ``routers`` out. An apply only syncs routers when the config states them (https://github.com/netbirdio/ansible-netbird/issues/109).
- preview - a policy is compared on its posture checks and on every rule field ``netbird_policy`` compares (protocol, ports, port ranges, action, direction, enabled, sources, destinations, resources and ``authorized_groups``). It was compared on its description, enabled flag and number of rules only, so a changed rule previewed as no change and was then applied (https://github.com/netbirdio/ansible-netbird/issues/102).
- preview - groups, posture checks, setup keys, DNS zones and their records, and service domains are compared on the fields an apply acts on. They were only checked for existence, so a changed item previewed as no change (https://github.com/netbirdio/ansible-netbird/issues/103).

New Modules
-----------

- community.ansible_netbird.netbird_an_model_info - List the models an agent\-network provider credential can reach
- community.ansible_netbird.netbird_event_stream - Manage NetBird event\-streaming integrations
- community.ansible_netbird.netbird_idp_sync - Manage NetBird IdP sync integrations
- community.ansible_netbird.netbird_notification_channel - Manage NetBird notification channels
- community.ansible_netbird.netbird_proxy_token - Manage NetBird self\-hosted proxy access tokens

v1.5.0
======

Release Summary
---------------

Feature release. ``netbird_service`` gains per-target ``access_action`` (``inherit``, ``bypass`` or ``block``) for per-path authentication on HTTP services; it needs NetBird management v0.81.0 or later with every reverse proxy upgraded. Also fixes removing or re-pathing a target whose action is ``bypass`` or ``block``, exports that dropped ``direct_upstream`` and ``proxy_protocol``, and the configure pre-flight rejecting a setup key with ``expires_in`` 0.

Upgrading - if you manage services with the export and configure roles, re-export after upgrading and preview before applying. Exports made with 1.4.x leave out ``direct_upstream`` where it is off, so applying one turns it on and the proxy reaches those backends from its own host instead of through the NetBird tunnel (1.4.x already did this; files exported before the upgrade still have the gap). New exports record each target's ``access_action``, so applying an export undoes action changes made in the dashboard since it was taken. Using ``netbird_service`` directly needs no change.

Minor Changes
-------------

- export role - services export ``targets[].access_action`` for every target the server reports it on, so applying an export reverts actions changed in the dashboard since.
- netbird_service - added ``targets[].access_action`` (``inherit``, ``bypass`` or ``block``) for per-path authentication on HTTP services, available on NetBird management v0.81.0 and later. When omitted, a target keeps the action it already has, so an action set in the dashboard is not reset; set it, ``inherit`` included, to enforce it. Requesting ``bypass`` or ``block`` from a server that does not support it fails; a new service is created with its targets disabled and they are enabled only once the server reports the requested actions, so a server that would drop them never serves the new routes. ``bypass`` or ``block`` on a TCP, UDP or TLS service or on enabled targets sharing a path, and ``bypass`` on a private service, are refused before anything is written. The actions are enforced by the reverse proxy, so every proxy in the service's cluster must be upgraded too (https://github.com/netbirdio/ansible-netbird/issues/70).

Bugfixes
--------

- configure role - a setup key with ``expires_in: 0`` no longer fails the value pre-flight (https://github.com/netbirdio/ansible-netbird/pull/69). The API and dashboard use 0 to mean "never expires", but the pre-flight required a positive integer, so such a key could not be applied. Negative and non-integer values are still rejected.
- export role - services now always export ``targets[].direct_upstream``. The API omits it when false while ``netbird_service`` defaults it to true, so applying an export switched tunnel-dialed targets to direct dialing, or failed on proxy clusters that do not allow direct upstreams.
- export role - services now export ``targets[].proxy_protocol`` when it is enabled. It was not exported, so applying an export turned it off.
- netbird_service - removing or re-pathing a target whose access action is ``bypass`` or ``block`` failed with ``include access_action when removing or changing controlled target location``. Such a change now sends every target's action explicitly, so it applies. Other updates leave the actions out and the server keeps them, so an action changed in the dashboard while the task runs is not overwritten.
- preview - service target options are compared at the value an apply sends. A boolean option the API omits reads as false, and one a config leaves out reads as the ``netbird_service`` default, so a config without ``direct_upstream`` now previews the switch to direct dialing instead of reporting no change. A target without ``enabled`` reads as enabled, so a config that would re-enable a disabled target previews that too.
- preview - services with several path-routed targets on the same resource and port were reported as changed on an unedited export, because the targets were matched by resource and port only. Targets are now matched by path and subnet host as well, and targets that still share all of these are paired one-to-one.

v1.4.1
======

Release Summary
---------------

Patch release. Fixes netbird_an_provider silently skipping API key
rotation: providing api_key on an existing provider now forces the
update, since the sealed key can never be compared.

Bugfixes
--------

- netbird_an_provider - providing ``api_key`` on an existing provider now forces the update so the key is actually rotated. The API seals the key and never returns it, so it is excluded from change detection; previously a task passing only a new ``api_key`` reported ``ok`` and sent nothing, silently skipping the rotation. Omit ``api_key`` after creation to keep runs idempotent.

v1.4.0
======

Release Summary
---------------

Feature release adding two new resource areas. Agent-network (AI gateway)
support arrives with dedicated modules for settings, providers, and
guardrails, including first-time bootstrap of non-provisioned accounts and
full export/preview/apply integration. Reverse-proxy services gain service
domains and proxy-cluster management. Also fixes a shallow-merge bug that
could drop account extra settings on partial updates, and stops injecting
empty sources/destinations into resource-targeted policy rules.

Major Changes
-------------

- Full agent-network (AI gateway) management. Five new modules (``netbird_an_settings``, ``netbird_an_provider``, ``netbird_an_policy``, ``netbird_an_guardrail``, ``netbird_an_budget_rule``), nine new ``netbird_info`` resource types, 22 new API helpers, name-to-ID resolution for providers/guardrails/groups in AN policies and budget rules, drift detection in the diff filter, and end-to-end integration in the configure role (preview, apply, strict-mode sweep) and export role (clean + raw output). Covers the full ``/api/agent-network/*`` surface.
- Full reverse-proxy service domain and proxy cluster management. Two new modules (``netbird_service_domain``, ``netbird_proxy_cluster``), two new ``netbird_info`` resource types (``service_domains``, ``proxy_clusters``), six new API helpers, service ``access_groups`` name resolution, service drift detection in the diff filter, and end-to-end integration in the configure role (preview, apply, strict-mode sweep) and export role (clean + raw output with group-ID-to-name resolution). Includes integration tests covering domain lifecycle, proxy cluster noop delete, and service auth variants (bearer, password, PIN). Completes the ``/api/reverse-proxies/*`` surface started in 1.3.0.

Minor Changes
-------------

- config_skeleton/services.yml - added config-as-code skeleton for services and service domains.
- configure role - agent-network resources are loaded from ``agent_network.yml`` (optional file) and applied in dependency order: guardrails and providers first, then policies and budget rules (which reference providers and groups by name).
- defaults/main.yml - added ``netbird_services``, ``netbird_service_domains``, and ``netbird_proxy_clusters_absent`` variables with documented examples.
- export role - agent-network resource exports are gated with ``ignore_errors`` so the role works on servers without the agent-network API.
- export role - service and service-domain API fetches are gated so the role does not 404 on management servers without the reverse-proxy API.
- export role - service auth metadata (bearer_auth enabled flags and distribution_groups) is preserved in the exported config.
- netbird_an_budget_rule - omitting one sub-limit (e.g. ``budget_limit``) when updating ``limits`` now preserves the existing sub-limit instead of clearing it. Same carry-forward applies to ``target_groups``, ``target_users``, and ``enabled``.
- netbird_an_provider - ``api_key`` is marked ``no_log`` and excluded from change detection (the API seals it and never returns it).
- netbird_an_provider, netbird_an_policy, netbird_an_budget_rule - ``enabled``, ``description``, and other optional fields have no argspec default. Omitting them on update carries the current value forward instead of silently resetting it. The API does a full replace on PUT, so every field must be present in the body; the modules handle this internally.
- netbird_info - added ``an_settings``, ``an_providers``, ``an_catalog_providers``, ``an_policies``, ``an_guardrails``, ``an_budget_rules``, ``an_access_logs``, ``an_access_log_sessions``, ``an_usage_overview``, and ``an_consumption`` resource types. ``an_access_logs`` and ``an_access_log_sessions`` are paginated (max 100 per page); the response envelope includes ``total_records`` and ``total_pages``.
- netbird_service_domain - a ``target_cluster`` change now emits ``module.warn()`` explaining the delete-and-recreate consequences (new ID, validation reset, bound services may break).

Security Fixes
--------------

- tasks/services.yml - the raw ``ansible.builtin.uri`` task for cluster deletion has been replaced by the new ``netbird_proxy_cluster`` module, which inherits ``no_log: true`` on ``api_token`` from the shared argument spec. The previous task interpolated ``Authorization: Token ...`` in headers, leaking the PAT under ``-vvvv``.
- tests/integration/test_services.yml - test services with known credentials (passwords, PINs) are no longer left running on the live tenant after the test completes.

Bugfixes
--------

- configure role - a policy rule targeting a resource (``source_resource``/``destination_resource``) no longer fails with ``422 specify either destinations or destination resources, not both`` (https://github.com/netbirdio/ansible-netbird/issues/67). The resolver stamped ``sources: []`` and ``destinations: []`` onto every rule, so a rule defined only with the resource form reached the API carrying both a resource reference and an empty group list, which the API rejects. Group references are now only resolved (and only present) when the rule actually defines them.
- defaults/main.yml - the ``mode: tcp`` example no longer includes ``path`` and ``protocol: http``, which are L7 options the API rejects for TCP services.
- export role - guarded the ``type`` attribute in ``selectattr`` filters for service domains so entries without a type field do not cause template errors.
- export role - password_auth and pin_auth blocks are no longer exported with empty secrets. An export-then-apply round-trip previously sent ``password: ""`` / ``pin: ""`` to the API, silently producing unauthenticated services. Only bearer_auth (no secrets) is now exported; a YAML comment flags the omission.
- netbird_account - a task setting only one ``extra_*`` option (e.g. ``extra_network_traffic_logs_enabled``) no longer silently resets every other ``extra`` setting (``extra_peer_approval_enabled``, ``extra_user_approval_required``, ``extra_network_traffic_packet_counter_enabled``, ``extra_network_traffic_logs_groups``) to its zero value. The account settings PUT is full-replace with no server-side nil-check on ``extra``'s subfields, and the module only merged the desired update against the current settings one level deep, so a request naming a single ``extra_*`` key replaced the whole nested object instead of merging into it. ``extra`` is now merged at the subkey level against the current settings, the same pattern already used for netbird_group's full-replace fields.
- netbird_service_domain - ``find_domain_by_name`` now filters to ``type == 'custom'``, skipping free/proxy entries that have an empty ``id``. Matching one of those issued ``DELETE /domains/`` with no ID path segment.
- netbird_service_domain - ``validate: true`` now triggers validation on existing unvalidated domains. Previously it only fired on the create path, where DNS was not yet configured, and was silently ignored on re-runs when the domain already existed.
- netbird_service_domain - a failed re-create on cluster change now rolls back to the original cluster instead of leaving the domain deleted. The create response is also validated before proceeding.
- tests/integration/test_services.yml - fixed ``lookup('env')`` defaults that never applied and converted string values to proper types. Conditional blocks now always run so later phases that depend on their resources are not skipped.

New Modules
-----------

- community.ansible_netbird.netbird_an_budget_rule - Manage NetBird agent\-network budget rules
- community.ansible_netbird.netbird_an_guardrail - Manage NetBird agent\-network guardrails
- community.ansible_netbird.netbird_an_policy - Manage NetBird agent\-network policies
- community.ansible_netbird.netbird_an_provider - Manage NetBird agent\-network AI providers
- community.ansible_netbird.netbird_an_settings - Manage NetBird agent\-network settings
- community.ansible_netbird.netbird_proxy_cluster - Remove NetBird self\-hosted reverse\-proxy clusters
- community.ansible_netbird.netbird_service_domain - Manage NetBird reverse\-proxy custom domains

v1.3.0
======

Release Summary
---------------

Correctness and safety release. Name lookups now refuse ambiguous
matches instead of guessing, network resources are identified by
name with in-place address updates, and setup keys warn about
states they cannot change (including one-way revocation) with
opt-in rotation for keys that can no longer enrol peers. Group
deletion can resolve ``auto_groups`` pins, routes expose
``access_control_groups``, reverse-proxy services support peer and
cluster targets with working TCP/UDP/TLS modes, and a DNS zone's
name defaults to its domain. Breaking: a network router's
``masquerade`` now defaults to ``true``, matching the dashboard,
and the collection requires ansible-core 2.15 / Python 3.9.

Minor Changes
-------------

- configure role - a ``netbird_dns_zones`` entry may now carry a ``domain`` with no ``name``, matching the module. Previously the unguarded ``item.name`` failed such an entry on an undefined variable before the module ran - in the zone task, and again in the strict-mode orphan sweep, which failed the whole pass.
- configure role and netbird_diff - the preview and strict paths now identify a zone entry the same way the module does. A domain-only entry was previously read as a zone named '', so the preview reported it as new and reported the real zone as orphaned - which a strict run would then have deleted.
- netbird_api (module_utils) - ``create_network_router`` now defaults ``masquerade`` to ``true`` as well, so the helper agrees with the module that calls it. ``netbird_network`` always passes the value explicitly, so this changes nothing on its own.
- netbird_api (module_utils) - ``unpin_group`` refuses the whole sweep, before writing anything, when the API reports no role for a user owner. The user PUT is full-replace and ``update_user`` drops a ``None`` role from the payload, so the API would read the role as empty and answer 422 "invalid user role" - a message saying nothing about the group being unpinned, arrived at after editing any earlier owners. It is the one field with no safe fallback.
- netbird_dns_zone - ``name`` now defaults to ``domain`` when omitted, and a zone can be declared from a domain alone. A zone's name and its domain are the same thing in every case that works, so the only correct combination is now also the one you get for free.
- netbird_dns_zone - a zone not found by name is now looked up by ``domain`` before being created. A zone whose name has drifted from its domain is exactly what the new default exists to heal, and it is invisible to a name lookup, so declaring it from its domain alone would have created a second zone for the same domain -- and ``state: absent`` would have reported success having deleted nothing.
- netbird_dns_zone - an ambiguous domain now fails the task instead of returning the first match. Duplicate domains are exactly what the missing fallback used to create, so they are the likely state of an affected tenant, and picking one would rename or delete an arbitrary member of the pair.
- netbird_dns_zone - warn when ``name`` is set to something other than ``domain``. The API permits it, but consumers that resolve zones by name, including the NetBird Kubernetes operator, cannot find such a zone.
- netbird_group - ``state=absent`` on a group referenced by a setup key's or a user's ``auto_groups`` now fails with a message naming every owner holding it, by email. The API's own 400 names only the first blocking reference it finds, in a fixed order, and identifies a user by raw ID, so a group held by three owners took three round trips to unpick. The new ``unpin_auto_groups=true`` option removes the group from those owners first and then deletes it, returning the owners it touched in ``unpinned``. It is opt-in because peers enrolled through those owners stop receiving the group. Either setting costs two extra list calls per ``state=absent``, since the owners must be found before the delete is attempted.
- netbird_group - a failure after unpinning now carries the ``unpinned`` list, holding what was actually edited before the error, and an owner's own update failing is re-raised naming that owner. Between them they describe the whole partial state: the list says what succeeded, the message says what broke. That covers both a delete still refused by a policy or route referencing the group, and a failure partway through the sweep; either way the operator would otherwise have to reconstruct what changed from the API.
- netbird_group - in check mode the warning now says what *would* be unpinned rather than reporting it in the past tense, since nothing is written.
- netbird_network - documented that renaming a resource is a replacement rather than an edit. The new name matches nothing that exists, so the resource is deleted and recreated with a new ID, and policy rules referencing the old one by ``destination_resource`` need reapplying. A named resource's address can be changed freely; an unnamed resource is identified by its address, so changing that is a replacement as well.
- netbird_network - documented what ``masquerade`` actually does on a router, and when disabling it is appropriate, rather than only naming the field.
- netbird_route - added the ``access_control_groups`` option, which gates which peers may reach the routed CIDR. It had no module surface, so any routed ACL required a raw API call alongside the module. Omitting the option preserves whatever the route already has; pass an empty list to clear it. A change to it is picked up by the change comparator, so it is applied rather than dropped.
- netbird_service - ``targets[].host`` is no longer required. It is optional in the API (``ServiceTarget.Host`` is ``*string, omitempty``), and a peer target is addressed by ``target_id`` with no backend address of its own, so requiring it made that target type impossible to express. The key is now omitted from the payload when unset rather than sent empty.
- netbird_service - added ``cluster`` to the ``targets[].target_type`` choices, completing the API's enum (subnet, host, domain, peer, cluster).
- netbird_service - added ``targets[].proxy_protocol``, which sends a PROXY Protocol v2 header so a TCP or TLS backend can see the original client address. It is compared by the change detector like the other target options.
- netbird_setup_key - a key matched by ``name`` that cannot enrol a peer, because it is revoked, expired or out of uses, now warns instead of reporting the desired state as met. Previously the task returned ``changed: false`` and the failure surfaced later, at enrolment, with nothing connecting the two events.
- netbird_setup_key - added ``rotate_when_invalid``, which replaces such a key rather than only warning about it. Off by default, and requires ``name``, since that is what the replacement is created with. The replacement is created before the invalid key is deleted, so a failed create leaves the old key in place. It has no effect when ``revoked: true`` is the desired state, where an unusable key is what was asked for.
- netbird_setup_key - warn when a task asks to change a parameter the API fixes at creation time (``name``, ``key_type``, ``usage_limit``, ``ephemeral``, ``allow_extra_dns_labels``) on a key that already exists. The API ignores the request, so the module no longer implies it applied.
- routes tasks and export role - ``access_control_groups`` is now passed through by ``tasks/routes.yml`` and emitted by the route export template. Without both, the option existed on the module but could not be reached from the config-as-code path, and exporting a route that carried an ACL produced a config file which did not record it.

Breaking Changes / Porting Guide
--------------------------------

- The collection now requires ansible-core 2.15 or newer and Python 3.9 or newer (previously ansible-core 2.12 / Python 3.6). This aligns the declared support floor with the modules' existing Python 3.6+ syntax and is set consistently across ``galaxy.yml``, ``meta/runtime.yml``, ``meta/main.yml``, ``README.md`` and ``tests/config.yml``.
- netbird_network - the ``masquerade`` sub-option of ``routers`` now defaults to ``true`` instead of ``false``, matching the dashboard, which enables masquerading on every routing peer it creates, and matching ``netbird_route``, which already defaulted to ``true``. Read this as a change to existing routers, not only to new ones: the default is applied by the argspec, so a router declared without an explicit ``masquerade`` now compares unequal to one the old default created, and the very next run of the module updates it. Traffic then leaves with the router's own source address instead of the original client's. Any playbook relying on the old default must set ``masquerade: false`` explicitly before upgrading. This ships in 1.3.0 rather than waiting for a major release: the collection is young, the old default produced routers that silently did not route, and this entry is the warning.

Bugfixes
--------

- all modules that match an object by name - an ambiguous name now fails the task instead of silently returning the first match. The NetBird API does not enforce unique names, so a lookup can legitimately match more than one object, an IdP-synced group colliding with a hand-made one being the usual way it happens. Taking the first match meant reading, diffing and rewriting an object the task never identified, reported as an ordinary ``changed: true``. The failure names the count and says to disambiguate by id. Affects ``netbird_dns``, ``netbird_dns_zone``, ``netbird_group``, ``netbird_idp``, ``netbird_network``, ``netbird_policy``, ``netbird_posture_check``, ``netbird_setup_key``, ``netbird_token`` and ``netbird_user``.
- config_skeleton/networks.yml - corrected the guidance on a router's ``peer``. A comment claimed it must be a peer ID and that peers are not name-resolvable; both halves are false, since ``netbird_resolve`` resolves a router's ``peer`` by name and raises on an unknown one. The commented examples below it used ID-shaped placeholders and said to find them via export or the UI, so the file taught the same thing twice - and the config-as-code guide's networks example taught it a third time, fixed the same way. It is what new users copy from, and following it meant threading opaque IDs through every network definition.
- netbird_network - a resource whose ``address`` changed is now detected as needing an update. It was previously the identity, so a change to it could not be an update; the comparator did not look at it, and without that the edit would now be dropped.
- netbird_network - network resources are now matched by ``name``, falling back to ``address`` only for resources that have none. Keying on address had two silent consequences: two resources sharing an address, which the API allows and which is how one host is exposed under two names with different distribution groups, collapsed into one before any request was made; and editing an address became a delete-and-recreate, so the resource ID churned and anything holding it, such as a policy rule's ``destination_resource``, pointed at an object that no longer existed.
- netbird_network - two resources resolving to the same identity now fail the task, on both sides of the comparison. Dict construction resolves a collision by keeping the last one, and a shadowed resource on the server side also drops out of the delete sweep, so it survived every run unmanaged while the task reported success.
- netbird_service - ``targets[].path_rewrite`` is no longer sent for TCP, UDP and TLS services unless explicitly set. It defaulted to ``preserve`` and was sent unconditionally, but the API rejects any value on those modes ("path_rewrite is not supported for L4 services"), so every non-HTTP service this module built was refused. HTTP services still default to ``preserve``, so their behaviour is unchanged.
- netbird_service - a change to a ``cluster`` target's ``host`` is now detected. ``host`` is excluded from the target match key for non-subnet types because ``replaceHostByLookup`` overwrites it on every read path, but it skips cluster targets, whose upstream address rides on ``target_id`` - so a cluster host is stored and returned verbatim and is the operator's to manage. It is also the one type where host is both required and meaningful, and editing it was silently ignored. Peer, host and domain targets are deliberately still excluded: that rewrite is unconditional, so comparing their host would report drift against a value no playbook set and no PUT could settle.
- netbird_setup_key - a key addressed by ``key_id`` with a different ``name`` no longer reports ``changed: true`` on every run. The API's update accepts only ``revoked`` and ``auto_groups``, so the "update" never renamed anything; the mismatch is now reported with the other creation-fixed parameters instead.
- netbird_setup_key - a task naming a revoked key no longer fails. ``revoked`` defaults to ``false``, so the module asked to un-revoke it without the playbook ever mentioning the field, and the API refuses that ("can't un-revoke a revoked setup key") - the task died on a 422 about something it had not asked for. The current value is now carried forward, with a warning saying revocation cannot be undone. Revoking an unrevoked key, the permitted direction, is unchanged.

New Modules
-----------

- community.ansible_netbird.netbird_service - Manage NetBird reverse\-proxy services

v1.2.0
======

Release Summary
---------------

Quality-focused release: tightens reference validation across the
configure role, prevents silent drops on partial-update fields,
and fixes several round-trip / export consistency issues.

Security Fixes
--------------

- roles (configure, export): add ``no_log: true`` to raw ``ansible.builtin.uri`` tasks that interpolate ``Authorization: Token ...`` headers, preventing bearer-token leak under ``-vvvv`` (PR #36).

Bugfixes
--------

- configure role: normalise a relative ``config_dir`` against the controller CWD so ``include_vars: dir:`` resolves correctly (PR #35).
- configure role: raise on unresolved group / peer / posture_check references instead of silently dropping them; add hostname aliases for peer lookup (PR #33).
- export role / netbird_dns: null-guard DNS nameserver ``domains`` and ``groups`` on export and update so the dashboard does not crash on legacy ``null`` state.
- export role: export peer-based policy sources via ``sourceResource`` fallback so peer-resource-bound policies survive round-trip (PR #31).
- netbird_dns: heal DNS nameserver group ``domains=null`` to ``[]`` at the module layer when applying config (PR #34).

v1.1.0
======

Minor Changes
-------------

- netbird_account: add support for the ``extra_*``, ``auto_update_*``, ``peer_expose_*``, ``lazy_connection_enabled``, ``network_range``, and ``dns_domain`` settings.
- netbird_dns_zone: new module for managing DNS zones.
- netbird_idp: add ``pocketid`` as a supported identity-provider type.

v1.0.0
======

Release Summary
---------------

Initial release of community.ansible_netbird. Provides modules to
manage NetBird groups, peers, policies, networks, setup keys, DNS
nameservers and zones, posture checks, users / service users,
invites, identity providers, tokens, accounts, and routes (legacy).
Includes ``configure`` and ``export`` roles for IaC workflows.
