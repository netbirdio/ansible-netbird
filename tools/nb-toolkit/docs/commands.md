# NetBird Ansible Toolkit command reference

**0.0.8.2 beta** · [Installation and upgrades](../README.md#install-on-a-linux-controller) · [Contribution guide](../CONTRIBUTING.md)

Use this guide from the Linux account that owns the configuration. Activate
the Ansible controller environment first. Examples use synthetic names.
Replace uppercase placeholders with your values. Square brackets in usage
lines mean optional arguments. A vertical bar separates alternatives.

## Find a command

| Task | Commands | Effects |
|---|---|---|
| [Check the controller](#controller-checks) | `doctor`, `--version`, `--help` | Offline unless you request `--online` |
| [Authenticate](#login-and-logout) | `login`, `logout` | Local Vault or session changes, login checks group access |
| [Inspect inventory](#inventory) | `groups`, `peers`, `peer`, `networks`, `policies` | Live reads or [offline simulation](#offline-simulation) |
| [Investigate names and permissions](#dns) | `dns` | Live reads or offline with `--file` |
| [Review or capture live state](#audit-dump-and-export) | `audit`, `dump`, `export` | Live reads, export writes local YAML |
| [Edit desired state](#edit) | `edit` | Writes local YAML and creates a version on change |
| [Review changes](#plan) | `plan` | Reads managed state, can use or update the local cache |
| [Deploy changes](#apply) | `apply` | **Can change live NetBird** after approval |
| [Inspect or recover versions](#history-restore-and-recover) | `history`, `restore`, `recover` | `--write` and recovery can replace files. `--live` reverses bulk API writes |
| [Bulk peer changes](#bulk-peers) | `nb_peers --group NAME set` | Live API or [offline simulation](#offline-simulation), use `--check` for preview |
| [Change a peer directly](#set-peer) | `nb_peers --id=ID set` | **Can change a live peer** outside YAML management |
| [Automate checks](#automation-and-exit-status) | Global options and JSON output | Includes exit codes and limits |

For hands-on examples, try the [offline DNS snapshot](#try-the-synthetic-snapshot)
or [practice editing and restoring YAML](#practice-editing-and-restoring-yaml).

## Command syntax

```text
nb-toolkit [--non-interactive] [--vault-password-file PATH] COMMAND [OPTIONS]
nb-toolkit --version
nb-toolkit [COMMAND] --help
```

Put global options **before** the command. Put command options after it.
Use the full command when passing global options. A shortcut inserts its
command before any arguments you supply.

| Shortcut | Equivalent |
|---|---|
| `nb_login` | `nb-toolkit login` |
| `nb_logout` | `nb-toolkit logout` |
| `nb_groups` | `nb-toolkit groups` |
| `nb_peers` | `nb-toolkit peers` |
| `nb_networks` | `nb-toolkit networks` |
| `nb_policies` | `nb-toolkit policies` |
| `nb_dns` | `nb-toolkit dns` |

If an old shell function takes precedence, check `type -a nb_login nb_logout`.
Use `nb-toolkit login` or the full path `~/.local/bin/nb_login` to bypass it.

## Controller checks

```bash
nb-toolkit --version
nb-toolkit --help
nb-toolkit dns -h
nb-toolkit doctor
nb-toolkit doctor --online
```

`-h` and `--help` work at both levels. An argument-free subcommand still
accepts help. `doctor` reports Python, Ansible Core and PyYAML versions,
checks Linux credential handoff support, syntax-checks both upstream
playbooks, reports local authentication status and reads YAML if present.

- **No managed YAML directory configured** means inventory can still work.
  Select an existing configuration before editing or planning.
- **Vault encrypted** means its file header and access checks passed.
  The offline check does not decrypt it.
- **Cached authentication active** describes a local credential. Add
  `--online` to read groups and check API access. This cannot confirm write
  permissions or validate every policy endpoint.
- If a playbook is missing, run `ansible-galaxy collection list community.ansible_netbird`
  in the same environment. See the [installation guide](../README.md#install-on-a-linux-controller).

## Login and logout

```text
nb_login [--setup | --status | --idle-timeout MINUTES | --shell]
nb_logout
```

Choose at most one login option.

| Invocation | What happens |
|---|---|
| `nb_login --setup` | Offline first use. Prompts for the HTTPS origin without `/api`, a personal access token and a new Vault password twice. Refuses an existing Vault. |
| `nb_login` | Prompts again even with a cached login, checks group access and attempts to cache the token for the current login session. |
| `nb_login --status` | Reports local keyring availability, Vault and cache state without a network call or timeout renewal. |
| `nb_login --idle-timeout 30` | Starts a login with a 30-minute idle timeout. Loading cached credentials renews the interval. Zero, the default, disables idle expiry. |
| `nb_login --shell` | Opens a private `nb>` prompt. Bypasses and leaves any pre-existing kernel cache unchanged. |
| `nb_logout` | Clears the toolkit credential from this session keyring. Does not revoke the server token, delete the Vault or interrupt running commands. |

Standalone online commands reuse the cached login when available. Otherwise
they unlock the Vault for one invocation. Without a Vault they prompt for the
origin and token. Only explicit login populates the cache. Changing the Vault
path or contents prevents reuse. The CLI ignores legacy `NETBIRD_API_URL`
and `NETBIRD_API_TOKEN` environment values.

The optional Linux cache uses the system's libkeyutils and an isolated
session keyring. Other processes sharing the keyring can use the credential.
Logout cleanup depends on the host. Use `nb_logout` before disconnecting.

If caching is unavailable, login opens the same private prompt as `--shell`.
Enter these lines **inside** the prompt.

```text
groups
nb_dns --list --group Readers
dns --trace app.example.test
exit
```

The prompt accepts toolkit commands, quoted arguments and inventory shortcuts.
It does not run general shell commands, expand `~` or process pipes. Use
absolute file paths. At this prompt `exit`, `quit`, `logout` or Ctrl-D ends
the private session. Run `nb_logout` from Bash to clear a separate cached login.

## Inventory

These live reads require no managed YAML directory. Groups, networks and
policies print tables. `nb_peers` also lists a table, optionally filtered by
`--group NAME` and `--exclude NAME`. Use `--id ID` or `-a IP` to inspect one
peer as JSON. See [single-peer settings](#set-peer) and [bulk peers](#bulk-peers)
for live changes.

| Command | How to read it |
|---|---|
| `nb_groups` | Group names and IDs, peer and resource counts, and peer members. Membership alone does not establish a grant. |
| `nb_peers` | IPv4 address, name, connected state, peer ID and groups. Use `--group NAME` to filter. |
| `nb_peers --id=ID` or `nb_peers -a IP` | Inspect one peer as JSON by ID or unique IPv4 address. |
| `nb_networks` | Three tables for networks, routers and resources. Match network names across tables and inspect router and resource enablement. |
| `nb_policies` | One row per rule. ACTIVE requires both policy and rule enabled. Check ACTION, direction, protocol and ports. Individual ports and ranges appear together, for example `443, 8000-8010`. ANY means no listed port restriction. |

## DNS

Three questions often have different answers.

| Question | Command |
|---|---|
| Which names are associated with policy grants for Readers? | `nb_dns --list --group Readers --access` |
| Which zone records are distributed to Readers? | `nb_dns --list --distribution --group Readers` |
| Which peers are eligible to receive each zone or resolver? | `nb_dns --distribution --group Readers` |

### Try the synthetic snapshot

Run from the source checkout. These examples need neither a Vault nor an API.

```bash
bin/nb-toolkit dns --file examples/snapshot.json --list --access
bin/nb-toolkit dns --file examples/snapshot.json --list --peer client --json
bin/nb-toolkit dns --file examples/snapshot.json --trace app.example.test
bin/nb-toolkit dns --file examples/snapshot.json --distribution
```

The first command prints

```text
[Readers]
  app.example.test
    tcp 443  Web/HTTPS  <- Readers  via peer server
```

The record maps to a peer called server. The HTTPS rule in policy Web grants
Readers TCP port 443. This output says nothing about HTTP responses or whether
the application will accept a particular user.

### DNS options

```text
nb_dns [FILTER] [--file PATH] [--group NAME] [--peer NAME] [--json]
       [--list [--access | --distribution]]
nb_dns [FILTER] [--file PATH] [--group NAME] [--peer NAME] [--json]
       [--kind KIND] [--names] [--trace FQDN] [--audit] [--distribution] [--access]
```

| Argument | Meaning |
|---|---|
| `FILTER` | Optional case-insensitive substring of the DNS name. For example, `nb_dns --list app`. |
| `--file PATH` | Read a toolkit JSON snapshot instead of querying NetBird. Use `-` for standard input. A playbook YAML export and a plan JSON document have different schemas. |
| `--list` | Sorted, deduplicated names grouped by source group of matching enabled accept rules. Includes configured groups that have no current members. |
| `--access` | Add grant details. With `--list` these include protocol, ports, policy, rule, source group and target path. |
| `--distribution` | Show zone and resolver recipients. With `--list`, switch to the alpha.3 record list by distribution group with at least one eligible peer. Offline peers count. Peers excluded from DNS management do not. |
| `--group NAME` | Exact case-insensitive source group in the grant list. In other views it selects a DNS distribution group. |
| `--peer NAME` | In the grant list, combine memberships of exactly one matching peer. With `--group`, narrow the union to that source. In distribution views select eligible recipients by name. |
| `--trace FQDN` | Match the full name, ignoring case and a final dot. Includes access details and findings. Uses configuration data without sending a DNS query. |
| `--audit` | Only rows with findings, such as a missing enabled router, a CNAME conflict or no eligible recipient. |
| `--names` | Print unique lowercase names without zone or forwarding rows. Excludes explicitly disabled entries. This is an inventory view. |
| `--kind KIND` | Restrict inventory to `record`, `zone`, `forward`, `peer`, `alias`, `resource`, `route` or `proxy`. |
| `--json` | Emit structured output. Takes precedence over `--names`. Check `complete` and `errors` before using results. |

With `--list`, omit `--trace`, `--names`, `--kind` and `--audit`. Choose at
most one of `--access` and `--distribution`. In inventory mode filters
intersect. For example, `--distribution` limits rows to zones and forwarders,
so combining it with `--kind record` produces no rows.

```bash
nb_dns --kind record --names
nb_dns --kind forward --group Readers
nb_dns --audit --json
nb_dns --list --peer client --access
nb_dns --list --distribution --peer client
nb_dns --trace app.example.test
```

**Interpreting a grant.** The listing matches enabled A and AAAA records,
in-snapshot CNAME chains and domain resources to peer, host or subnet paths.
Routed resources require an enabled router. Check every path, including
broader subnets. Multiple hostnames may share an IP and port. Posture checks,
proxy rules, legacy routes, external firewalls and application authorization
can change actual access. Missing matches do not prove a denial.

With `--list --json`, read `groups`, `unresolved` and `shared_addresses`.
Add `--access` for the `access` mapping by group or peer and then hostname.
The distribution list has `groups` without those grant details. Ordinary
inventory JSON uses `rows`, `disabled_management_groups` and `finished_at`.
Text warnings can appear on stderr even when the command succeeds.

## Audit, dump and export

| Command | Output and use |
|---|---|
| `nb-toolkit audit` | Reviews account settings, broad policy rules, duplicate addresses, peer flags, privileged users and valid setup keys. Also lists unverified endpoints. |
| `nb-toolkit dump` | Writes a JSON inventory snapshot to stdout. Useful for repeated offline DNS analysis. Known secret fields are filtered, but inventory remains sensitive. |
| `nb-toolkit export` | Runs the collection export playbook, prints the local destination and saves a full YAML export under the state directory's backups folder. Check the exit status before trusting the directory. |

For a private snapshot outside the checkout, run in Bash.

```bash
(
  umask 077
  report_dir=$(mktemp -d "$HOME/nb-review.XXXXXXXX") || exit 1
  printf 'Report directory: %s\n' "$report_dir"
  nb-toolkit dump > "$report_dir/snapshot.json" &&
    nb_dns --file "$report_dir/snapshot.json" --list --access
)
```

Keep reports outside Git. A dump cannot be restored as YAML. To use an
export for management, preserve the original and select a **separate copy**
outside the state directory with `NB_CONFIG_DIR`.

## Files and configuration

| Setting | Default and purpose |
|---|---|
| `NB_CONFIG_DIR` | `~/.config/netbird-ansible`. Absolute directory containing the managed YAML tree. It must exist before editing. |
| `XDG_CONFIG_HOME` | Defaults to `~/.config`. Controls the default YAML location and `nb-toolkit/credentials.vault`. Changing only `NB_CONFIG_DIR` leaves the Vault in place. |
| `XDG_STATE_HOME` | Defaults to `~/.local/state`. The toolkit uses its `netbird-ansible` subdirectory for versions, backups, logs, lock, journal and plan cache. |

Use separate roots for credentials, configuration and state, outside Git.
Use separate state per deployment. Keep batch files outside the managed YAML
tree. The toolkit reads .yml and .yaml recursively and rejects symlinks.
State can contain plaintext snapshots and is not automatically pruned.

## Edit

**Local write.** Each successful change immediately updates managed YAML.
Comments and custom formatting in changed files can be lost. No NetBird
connection or confirmation is required. Use `plan` to review live differences.

```text
nb-toolkit edit KIND NAME [--parent NAME] [--match MAPPING]
                [--set MAPPING] [--from-zone ZONE] [--remove]
nb-toolkit edit --batch PATH
```

Use configured names, including the **zone name** for record parents.
The editor reuses the file containing the section. The paths below apply
when creating a missing top-level section.

| Kind | Parent or default file | Example |
|---|---|---|
| `group` | `access_control/groups.yml` | `nb-toolkit edit group Readers` |
| `policy` | `access_control/policies.yml` | `nb-toolkit edit policy Web --set '{"enabled":true}'` |
| `network` | `networks.yml` | `nb-toolkit edit network Office --set '{"description":"Lab"}'` |
| `zone` | `dns/zones.yml` | `nb-toolkit edit zone Internal --set '{"distribution_groups":["Readers"]}'` |
| `resolver` | `dns/nameservers.yml` | `nb-toolkit edit resolver Primary --from-zone Internal` |
| `record` | Existing zone | `nb-toolkit edit record app --parent Internal --set '{"type":"A","content":"192.0.2.2"}'` |
| `resource` | Existing network | `nb-toolkit edit resource Site --parent Office --set '{"address":"192.0.2.2/32"}'` |
| `rule` | Existing policy | `nb-toolkit edit rule HTTPS --parent Web --set '{"ports":["443"]}'` |

These are independent edits. Partial field examples assume existing objects.
An unknown name can create an object. Check spelling and supply the full
collection-required fields when creating one. The editor checks structure
and identity but cannot validate all collection constraints.

| Option | Behavior |
|---|---|
| `--set MAPPING` | YAML or JSON mapping. Replaces each supplied field, including an entire nested list or mapping. Omitted fields stay unchanged. Only groups can be created by name alone. |
| `--parent NAME` | Required for a child. The parent must exist and cannot be marked absent. |
| `--match MAPPING` | Additional exact field matches for records with the same name. Multiple matches fail. Zero matches can create a record on an edit. |
| `--from-zone ZONE` | Resolver only. Copies the current nonempty zone distribution list into resolver groups once. Do not also set `groups`. |
| `--remove` | Requires an existing item. Omit set fields. Marks a top-level item absent or removes a child from its parent's YAML list. |
| `--batch PATH` | Use alone. Reads a nonempty YAML list of edits and saves one version for the entire changed batch. Later operations see earlier ones. |

Do not put `name`, `state` or `id` inside a set or match mapping. A record needs
both type and content after merging. To update just one existing address,
include the current value in the selector.

```bash
nb-toolkit edit record app --parent Internal \
  --match '{"type":"A","content":"192.0.2.2"}' --set '{"ttl":120}'
```

A child removed from YAML may survive non-strict application. Review the
plan and verification results before assuming deletion. For example,
`nb-toolkit edit group Retired --remove` stages a top-level deletion.
Check references before applying it.

### Practice editing and restoring YAML

Run this block from the checkout in Bash. It creates a private temporary
directory, prints its location and leaves it available for inspection. The
subshell keeps your normal paths intact. It makes **no network requests**.
The restore command here only previews a diff.

```bash
(
  set -eu
  umask 077
  lab=$(mktemp -d)
  printf 'Practice directory: %s\n' "$lab"
  export NB_CONFIG_DIR="$lab/yaml" XDG_STATE_HOME="$lab/state"
  mkdir "$NB_CONFIG_DIR"
  cat > "$lab/changes.yml" <<'YAML'
- kind: group
  name: Readers
- kind: zone
  name: Internal
  set:
    domain: example.test
    enabled: true
    distribution_groups: [Readers]
- kind: record
  parent: Internal
  name: app
  set:
    type: A
    content: 192.0.2.2
    ttl: 60
YAML
  bin/nb-toolkit edit --batch "$lab/changes.yml"
  change=$(bin/nb-toolkit edit record app --parent Internal --set '{"ttl":120}')
  printf '%s\n' "$change"
  bin/nb-toolkit history
  version=${change##* }  # ID printed by the second edit
  bin/nb-toolkit restore "$version"
)
```

Expect two saved edit versions. The preview for the second edit changes TTL from 120
back to 60. The managed file still contains 120. In batch files, use the
keys `kind`, `name`, `parent`, `set`, `match`, `from_zone` and `remove`.
Use a YAML boolean for `remove`.

## Offline simulation

Use a private, complete schema 1 JSON dump. The following commands run from the
toolkit checkout with the synthetic example. They never log in, call NetBird,
run Ansible or write deployment history. Keep real dumps and their derivatives
outside Git. They can contain identities, addresses and private policy data.

```bash
(
  set -eu
  umask 077
  lab=$(mktemp -d)
  echo "$lab"
  source_file=examples/snapshot.json
  nb_groups --file "$source_file"
  nb_peers --file "$source_file" --group Readers
  nb_peers --file "$source_file" --group Readers set --addresses=192.0.2.2..8 --check
  nb_peers --file "$source_file" --group Readers set --addresses=192.0.2.2..8 --save-as "$lab/next.json"
  nb_peers --file "$lab/next.json" --id client
  nb_peers --file "$source_file" --id client
)
```

The server occupies .2, so the simulated client moves from .1 to .3.
To roll back, read the previous file again. Each step takes one input and
can create one new private JSON file. Existing files are never replaced.
Saved copies carry `simulated: true` and retain the original capture time.
They model peer IP, name, login expiration and group additions. They leave
DNS records, routes, connection flags and other captured data unchanged.
Recheck explicit references after an IP change. A simulation cannot verify
connectivity, server validation, or concurrent changes.

* Place `--file PATH` before `set`. Use either `--check` for a preview
  or `--save-as NEW.json` to keep the result. Single ID settings, filters,
  exclusions and bulk allocation use the existing peer rules.
* `groups`, `peers`, `peer`, `networks`, `policies`, `audit` and `dns`
  accept `--file PATH`. DNS retains its partial snapshot reporting.
* `nb-toolkit plan --file PATH [--json]` compares local managed YAML
  with captured API data. Use a separate copy of YAML and a private
  XDG_STATE_HOME for edit and restore practice. Plans use no preview cache.
  Missing endpoints or sections that require a full export stop comparison.
  For YAML managing agent network settings, capture a fresh dump with
  version 0.0.8.2 or later. Older dumps lack this section. Full dumps include
  only the creation timestamp and settings used by the planner. A denied
  request or malformed response marks the dump incomplete. A 404 or null
  response follows the live planner's unconfigured state.
* Offline mode is per command. Omitting `--file` resumes normal behavior.
  There is no offline `apply`. YAML changes are reviewed as differences,
  and simulated peer changes are saved separately from YAML versions.

## Plan

```text
nb-toolkit plan [--fresh | --full | --file PATH] [--json]
```

| Invocation | When to use it |
|---|---|
| `nb-toolkit plan` | Routine preview. Can reuse a preview younger than 300 seconds if the YAML, origin, token and toolkit code still match. Remote changes alone do not invalidate the cache. |
| `nb-toolkit plan --fresh` | Bypass the cache, read current state and cache the successful preview. Use after someone else makes changes. |
| `nb-toolkit plan --full` | Force an Ansible export for comparison. Clears the old preview and does not cache this result. May take much longer. |
| `nb-toolkit plan --fresh --json` | Machine-readable current preview. Inspect `pending`, `count` and `changes`. |

The fast path queries managed sections through the API. Unsupported nonempty
sections trigger export fallback. A full plan still compares the managed
sections. It does not turn on strict deletion. Empty ordinary lists manage
nothing. An empty DNS disabled-management group selection can clear that setting.

JSON schema 1 includes `source` (api, export or snapshot), `target`, `config_sha256`,
`cached`, `age_seconds`, `pending`, `count` and `changes`. Each change has
`file`, `section`, `action`, `name`, `before` and `desired`. Redaction does
not make this output safe to publish. The count is a change count, not the
number of HTTP requests.

### How the planner prepares an approved change

The plan identifies the original YAML file. Apply writes a separate
configuration layout under the private version directory. It groups changes
by the paths the configure role reads, including required empty settings,
network, access control and DNS inputs. Sections without a supported destination
stop planning. Services use domain identity even when their display names differ.

The API planner resolves peer, policy and resource references on demand.
For NetBird SSH rules, omit `authorized_groups` to leave grants unmanaged.
An explicit map manages the complete set of grants, including removals.
Both forced exports and automatic fallback compare the managed YAML files.
The collection also writes API responses under `raw/`. These reference files
are excluded from comparison. Keep them outside your managed YAML directory.

User order within a group is insignificant. Even with `--full`, the planner
checks managed grants against the live API because export-generated names
can collide with real rule names. If the rule count changes between reads
or a rule matched by position has a different exported name, the planner
stops. Wait for other edits to finish and rerun `nb-toolkit plan --full`.
If it repeats, inspect the rule names and ordering before any apply.

Resolver domain order is insignificant. On an uninitialized account, matching
agent-network defaults are accepted only if the API returns their values.
A null response or HTTP 404 provides no defaults to compare. Omit
`netbird_an_settings` from management or bootstrap separately with
`proxy_address` or `endpoint` through the upstream settings module. The
configure role does not pass these arguments.

When a changed agent-network policy references a declared provider or
guardrail, the generated configuration also includes that declaration for
preflight resolution. The preview lists unchanged dependencies separately.
Keep provider secrets outside the managed YAML.

## Apply

**Live write.** `nb-toolkit apply` has no flags for automatic approval or
selecting a saved plan. It always obtains a fresh review. A prior plan is optional.

1. Check the management origin and every change. With no changes it exits
   without writing. If desired credentials are redacted, resolve them separately.
2. Type `APPLY` to proceed. The toolkit checks YAML and live state again.
   If the review changes, inspect the replacement before approving.
3. The toolkit saves a version and runs the upstream configure playbook once
   with commit enabled, strict disabled and only changed objects or settings.
   Individual objects can contain several fields.
4. It compares again even after a nonzero playbook exit. If this fails,
   inspect `nb-toolkit history` and run `nb-toolkit plan --fresh` before retrying.
   A playbook can partially succeed.

The local lock coordinates toolkit commands sharing a state directory.
Other administrators and API clients can still make changes. Verification
checks managed configuration, not traffic or DNS propagation.

## History, restore and recover

```text
nb-toolkit history [--json]
nb-toolkit restore VERSION_ID [--write | --live]
nb-toolkit recover
```

- `history` lists version ID, operation kind, status and available change
  count and target. `--json` returns an array of metadata records. Copy the
  exact ID from the history for this deployment. IDs sort by UTC second.
  Within one second their random suffixes do not indicate creation order.
- `restore VERSION_ID` checks the snapshot checksum and original configuration
  path, then prints the YAML diff or a proposed bulk reversal. Treat the diff as private.
- `restore VERSION_ID --write` asks for `RESTORE`, saves the previous YAML
  on change and replaces the managed YAML set. This can **delete YAML files
  added after the snapshot**. Other files are untouched.
- `restore VERSION_ID --live` is only for [bulk peer history](#bulk-peers).
- `recover` rolls back interrupted local edits or restores using the pending
  journal. It writes without a confirmation prompt. If it reports intervening
  manual changes, inspect `pending.json` and preserve the files before proceeding.

An edit or restore version stores **prior YAML**. An apply version stores
**the reviewed desired YAML** plus observed live sections. Restoring an
apply version does not undo that deployment. To revisit an earlier desired
configuration, preview a previously verified version, review its local restore,
then plan afresh. Objects created later may require explicit removal.

| History status | Interpretation |
|---|---|
| `saved`, `rolled-back` | Local write completed or interrupted local changes reverted. |
| `completed` | All bulk API writes were verified. |
| `verified` | The playbook succeeded and no managed difference remained. |
| `started`, `interrupted`, `aborted` | Inspect the version before relying on it. No verified completion. |
| `apply-failed`, `verification-error` | The playbook reported failure or the subsequent check failed. |
| `drift`, `local-change` | Differences remain or the local configuration changed during deployment. |

## Set-peer

**Direct live writes outside YAML management.** Inspect the peer first.
Use `nb_peers` or the equivalent `nb-toolkit peers`.

```bash
nb_peers -a 192.0.2.10
nb_peers --id=PEER_ID
nb_peers --id=PEER_ID set --address=192.0.2.20 --rename=worker-01
nb_peers --id=PEER_ID --group Servers set --login-expiration=true
nb_peers --id=PEER_ID set --group Servers --login-expiration=false
```

Filters go before `set`. A change requires one `--id`. The fourth example
requires existing membership in Servers. The fifth adds the peer to Servers
and preserves other memberships. Group names must match exactly and uniquely.

After `set`, combine any of these settings. Omitted values stay unchanged.

| Option | Effect |
| --- | --- |
| `--address IPV4` | Change the peer IPv4 address. Choose an available address in the account network. |
| `--rename NAME` | Change the peer name. |
| `--login-expiration true\|false` | Enable or disable login expiration for this peer. |
| `--group NAME` | Join one existing group. This may grant access immediately. |

Review the old and new values before typing `APPLY`. The toolkit rereads
the peer and target group and verifies writes. Settings are saved first.

**Coordinate group writes.** The same local state directory serializes
single-peer writes, bulk writes, live reversals and toolkit deployments.
A busy lock stops a competing command. Other state directories, dashboard
users and independent automation bypass the lock. NetBird's
[group update API](https://docs.netbird.io/api/resources/groups) replaces
the full member and resource lists. An intervening change after the last
read can be overwritten even when the final read matches the approved list.
Pause competing writers for the duration of the operation.

If either step fails, inspect the peer and group before retrying. To undo
settings, use the same ID with the old values. Remove a newly added membership
through NetBird if needed. YAML history and restore cannot undo these writes.
Reconcile any group membership managed in YAML before the next deployment.

Older scripts can still use `nb-toolkit peer ID` and `nb-toolkit set-peer ID IPV4 [NAME]`.

## Bulk peers

Place filters before `set` and settings after it. The following examples use
synthetic groups and addresses. Start on a disposable account. Authentication
and API reads are required even for `--check`.

```bash
nb_peers --group ABCD
nb_peers --group ABCD --exclude Servers
nb_peers --group ABCD set --addresses=192.0.2.20..40 --check
nb_peers --group ABCD --exclude Servers set --login-expiration=false --check
nb_peers --group ABCD set --group Readers --check
nb_peers --group ABCD set --addresses=192.0.2.20..192.0.2.40 --login-expiration=true --check
```

- Select one existing group by exact name. Optionally exclude one group.
  Membership in both groups excludes the peer. Empty or incomplete selections
  stop the operation. An additional `--id` limits it to the individual workflow.
- After `set`, `--group Readers` adds selected peers to Readers in one group
  update. Other memberships, existing members and group resources are retained.
  Consider the access this grants. Reconcile any managed YAML separately.
- `--address` and `--rename` require an individual ID. Use `--addresses`
  for group allocation. The inclusive range must fit inside the account's
  IPv4 network, excluding network and broadcast addresses. The API must return
  one account and, for allocation, its `settings.network_range`.
- Peers already in range keep their addresses. All occupied IPs are skipped,
  even for excluded or offline peers. Remaining peers, ordered by numeric
  current IP then ID, receive the lowest free addresses first. Insufficient
  capacity stops the whole plan before writes. This creates no persistent pool.
  Repeating a compliant request performs no writes.
- `--check` also works on single-peer changes. Omit it for an interactive
  preview and type `APPLY` once. The toolkit refreshes the plan, saves a private
  snapshot and rereads each object before and after its write. Peer settings
  precede the group update. Address changes can interrupt connections.
  Follow the [group concurrency precautions](#set-peer) for updates and live reversal.

### Recover a bulk operation

```bash
nb-toolkit history
nb-toolkit history --json
nb-toolkit restore VERSION_ID
nb-toolkit restore VERSION_ID --live
```

History records `peer-update` and `peer-restore` operations. Counts refer to
API writes. A group update counts once. If a write fails, subsequent writes stop.
Compare attempted and verified counts. A lost response can leave a change live.
Inspect the affected peers before retrying or reversing the operation.

Plain restore previews attempted writes in reverse order offline. Only
`--live` connects for reversal. It checks the management URL and account ID,
skips already restored objects and refuses conflicting settings, membership
changes or occupied previous addresses. Review the refreshed preview and
type `RESTORE` to proceed. Reversal creates its own version and can also stop
partway. No automatic rollback occurs. Keep state private outside Git.
`--write` remains exclusive to YAML. Single-ID changes have no bulk history.

## Automation and exit status

`--non-interactive` disables toolkit credential prompts and refuses interactive
login, apply, peer writes and restore with `--write` or `--live`. Peer previews with `--check` are allowed. It **does not prevent local
writes** by edit or recover. For online reads, provide a Vault and an absolute
`--vault-password-file` path to an owner-only regular file outside Git,
credentials, YAML and state. Use a secret provider. The file contains the
Vault password. Never pass the password or API token as a command argument.

```bash
nb-toolkit --non-interactive --vault-password-file /run/secrets/nb-vault-password plan --fresh --json
```

| Exit | Meaning |
|---|---|
| 0 | Command completed. A successful plan may contain changes. Audit findings alone do not cause failure. |
| 1 | Common failure or declined confirmation. Read stderr and check history for writes. |
| 2 | Invalid arguments or a partial DNS, audit or dump snapshot. Inspect errors before consuming output. |
| 130 | Keyboard interrupt handled by the CLI. Check history if a write was in progress. |

Other nonzero codes can come from the export playbook. Check the process
status before parsing stdout. When using Bash pipelines, enable `set -o pipefail`
so a failing producer is visible to the caller.
