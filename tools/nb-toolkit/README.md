# NetBird Ansible Toolkit 0.0.8.2 (beta)

This software is 100% vibecoded

Developed with OpenAI Codex (ChatGPT). MIT licensed. This independent Linux CLI
aims to contribute reusable improvements to [ansible-netbird](https://github.com/netbirdio/ansible-netbird).
The upstream collection applies managed YAML. Peer commands use the live API. The beta
has offline regression coverage. End-to-end deployment and recovery still
need validation on a disposable instance before production use.

**[Full command reference](docs/commands.md)** · [Bulk peers](docs/commands.md#bulk-peers) · [DNS options](docs/commands.md#dns) ·
[Editing and batches](docs/commands.md#edit) · [History and recovery](docs/commands.md#history-restore-and-recover) ·
[Automation and exit codes](docs/commands.md#automation-and-exit-status)

[Offline simulation](docs/commands.md#offline-simulation) uses a saved JSON dump
for inventory, YAML plans and peer changes. Try it after installation from the checkout.

    nb_peers --file examples/snapshot.json --group Readers set --addresses=192.0.2.2..8 --check

Use `--save-as NEW.json` in place of `--check` to create a separate simulation
outside Git. Select the original file to roll back. Keep each dump private.
For offline plans managing agent network settings, capture a new dump with
0.0.8.2 or later. Earlier dumps omit this endpoint.

The reference is in the source checkout. Start with the
[offline practice workflow](docs/commands.md#practice-editing-and-restoring-yaml)
to try a batch edit and preview a restore without contacting NetBird.
See [CONTRIBUTING.md](CONTRIBUTING.md) for upstream review and privacy checks.

## Install on a Linux controller

Activate the controller's Python environment first. Use Python 3.9+ with a
compatible Ansible Core 2.15+ and its normal PyYAML dependency. No extra Python
packages are required. Check for the separately installed upstream collection.

    ansible-galaxy collection list community.ansible_netbird

If missing, install the version used for offline playbook syntax checks.

    ansible-galaxy collection install https://github.com/netbirdio/ansible-netbird/releases/download/v1.6.0/community-ansible_netbird-1.6.0.tar.gz

From the root of a source checkout containing this toolkit, run the
following as the configuration owner without sudo. Keep the checkout for
removal. Linux memfd support and /proc are required for the Ansible credential
handoff. The toolkit is excluded from the installed collection archive.

    cd tools/nb-toolkit
    python3 -B install.py
    export PATH="$HOME/.local/bin:$PATH"
    nb-toolkit --version
    nb-toolkit doctor
    nb_dns --file examples/snapshot.json --trace app.example.test

The installer copies only the program, license and README into
`~/.local/share/nb-toolkit/releases/0.0.8.2` and links eight commands
in `~/.local/bin`. It refuses conflicting commands, including links to a
development checkout. Inspect those links before moving them aside.
Activate the same controller environment in new shells.

### Upgrade and removal

Clear any cached login with `nb-toolkit logout`. From the unchanged
tools/nb-toolkit directory of the installed version, run the following
before installing a newer version.

    python3 -B install.py --uninstall

Removal preserves configuration, backups, history, the source checkout, and
the shared Ansible environment. It leaves unrelated commands alone and stops
if installed files have changed. Empty parent directories may remain.

## Typical usage

Use `nb_groups`, `nb_peers`, `nb_policies`, `nb_networks` or `nb_dns` with
the same options as the corresponding subcommand. For example, `nb_dns --audit`
runs `nb-toolkit dns --audit`. Help shows the full command name.

## Authentication

The toolkit ignores NETBIRD_API_TOKEN and NETBIRD_API_URL. Remove any old exports
from your shell startup files. Check for older Bash functions with
`type -a nb_login nb_logout nb_groups`. Use the absolute executable path or the full
`nb-toolkit` command if a shell function takes precedence.

### First use

Run as the account that will manage NetBird. Create credentials offline.

    ~/.local/bin/nb_login --setup

Enter the HTTPS management origin (for example https://management.example.test,
without /api), a NetBird personal access token and a strong new Vault password.
Token and password entry are hidden. The encrypted file contains both api_url
and api_token, keeping the token paired with its intended server. The default
location is ~/.config/nb-toolkit/credentials.vault (0600). The parent directory
must be private (0700). Keep it separate from managed YAML, Git and state.
Setup refuses to replace an existing Vault. For rotation, use
`ansible-vault edit ~/.config/nb-toolkit/credentials.vault` with a trusted editor.
Uninstall retains the Vault. Revoking a token is a separate NetBird operation.

    nb-toolkit doctor
    nb_login
    nb-toolkit doctor --online

Doctor checks controller versions, both playbook syntaxes, Vault header and
permissions, and local YAML when present. It does not unlock credentials by
default. The optional online check and login read the groups endpoint and
require permission to list groups. Neither verifies write permissions.

### Login once per Linux session

    nb_login
    nb_login --status
    nb_groups
    nb_dns --list
    nb-toolkit plan --fresh
    nb_logout

Only explicit `nb_login` (or `nb-toolkit login`) starts a cache. It prompts,
checks group access and returns to the normal shell when an isolated Linux
session keyring is usable. No keyctl command or Python package is required.
The optional backend uses the system libkeyutils.so.1 via ctypes. A missing
library, shared user keyring, or denied keyring operation triggers the
toolkit prompt instead. Standalone online commands without a cached login
unlock the Vault per invocation, or prompt for the origin and token when
no Vault exists. Local YAML commands and offline DNS snapshots need no login.

The kernel holds the token, its origin and cache metadata. The Vault password
is never cached. A change to the Vault path or contents prevents reuse.
Processes sharing the session keyring can use the credential. Separate SSH
logins are isolated when the host gives them distinct session keyrings.
PAM with pam_keyinit force revoke normally revokes the ring at logout.
Otherwise the ring can survive while processes retain it, including terminal
multiplexers. Use `nb_logout` or `nb-toolkit logout` before disconnecting.
This clears the toolkit key only. It cannot cancel an in-flight command or
revoke the server token.

The default has no idle expiry. Use `nb_login --idle-timeout 30` for a
30-minute idle limit. Loading cached credentials for an online command
renews that interval. The offline `nb_login --status` and `nb-toolkit doctor`
report local cache state without renewing it or checking server validity.
Use `nb-toolkit doctor --online` for a read-only API check.

Use `nb_login --shell` for the original private nb> prompt. It bypasses the
cache and leaves any existing cached login unchanged. Enter toolkit commands
such as `groups`, `dns --list` and `plan --fresh`. Exit with `exit` or Ctrl-D.
Deployment approval is still required in both modes.

### Unattended reads

Use a dedicated service user with minimal permissions. Have a trusted secret
provider supply an absolute path to a temporary, owner-only regular password
file (0600) outside Git, credentials, YAML and state. Do not store the Vault
password alongside the encrypted file. Put global flags before the command.

    nb-toolkit --non-interactive --vault-password-file /run/secrets/nb-vault-password groups

Unattended reads bypass the interactive cache. Missing credentials or invalid
files fail closed. Non-interactive mode refuses interactive login, apply, peer writes and restore --write or --live. Local edit and recovery commands can
still change YAML. Never put a token or password on the command line.

For collection calls the toolkit encrypts temporary extra variables with a
one-use key passed through an inherited Linux memory file descriptor. Use a
trusted controller and Ansible plugins. Protect process memory, logs, exports
and deployment state separately. Vault protects the credential file at rest.

## Configuration

Use a complete configuration in the
collection's exported YAML layout under ~/.config/netbird-ansible. Alternatively
set NB_CONFIG_DIR to an absolute path outside Git. To start from live data run
`nb-toolkit export` and inspect the directory it prints before selecting it.
Work on a separate copy to preserve the export.

The default paths honor XDG_CONFIG_HOME and XDG_STATE_HOME. Keep all real YAML,
operation files, credentials, logs, dumps, plan output and history outside Git.
The CLI refuses Git working trees as configuration and state roots. Use a separate
configuration and XDG_STATE_HOME per deployment. State is private plaintext.
Protect it and arrange offline backups. No automatic pruning.

## Review and deploy

    nb-toolkit plan --fresh --json
    nb-toolkit apply
    nb-toolkit history --json

Plan is optional. The JSON schema version is 1. Fields include source, target,
config_sha256, cached, age_seconds, pending, count and changes. Each change has
file, section, action, name, before and desired. A successful preview exits zero
whether or not changes exist. Check pending in automation. Credential-like fields
are masked, but output can still contain sensitive operational data.

The API reader fetches managed sections concurrently, including network children
and DNS records. Ordinary previews can reuse a result for 300 seconds. Changes to
the YAML, target, token or toolkit modules invalidate it. Use --fresh to bypass
the cache or --full for a collection export. Additional nonempty unsupported
sections trigger the slower export path automatically. Invalid API responses stop
planning. Empty ordinary lists manage nothing. The DNS disabled management group
selection may explicitly be empty.

Apply always reads fresh state. No changes means no confirmation or write.
Type APPLY after reviewing the target and differences. The toolkit reads the
configuration and live data again, repeating review if the proposed changes or
their previous values changed. It saves the exact reviewed YAML, observed
sections, plan and sparse delta, then runs configure_netbird once with commit
enabled and strict disabled. Changes are scoped to objects or settings, not
individual API fields. Redacted desired credentials require separate management.

A fresh comparison follows even a failed playbook exit. A nonzero playbook exit,
remaining differences, changed local YAML or unavailable verification means
failure. Inspect history and run plan --fresh before retrying. The local lock
serializes toolkit commands sharing a state directory. It cannot prevent an
external writer during deployment. Ansible can partially succeed. Verification
checks managed fields, not reachability or DNS propagation.

## Edit YAML locally

    nb-toolkit edit group Readers
    nb-toolkit edit resolver Primary --from-zone Internal
    nb-toolkit edit record www --parent Internal --set '{"type":"A","content":"192.0.2.10","ttl":300}'
    nb-toolkit edit resource Web --parent Office --set '{"address":"www.example.test"}'
    nb-toolkit edit rule HTTPS --parent WebAccess --set '{"ports":["443"]}'
    nb-toolkit edit group Retired --remove
    nb-toolkit edit --batch ~/.config/netbird-edits.yml

The examples assume existing parents and resolver. Use names, including the
zone name rather than its domain. Kinds are group, policy, network, zone,
resolver, rule, resource and record. Nested items require --parent. For multiple
records with the same name, add e.g. --match '{"type":"A","content":"192.0.2.1"}'.
Use --from-zone to copy the current distribution_groups into resolver groups.

Set merges top-level fields and replaces supplied lists. Provide all required
collection fields on creation. The editor validates structure and identity,
not every collection constraint or reference. Review the resulting plan.
Top-level remove sets state to absent. Child remove edits the parent's list.
The collection may retain omitted children in non-strict mode. Verification
reports any remaining difference. Confirm group references before removal.

A batch is a YAML list of the same operations. Each sees earlier edits.
For example, given an existing zone, group and resolver

    - kind: zone
      name: Internal
      set:
        distribution_groups: [Readers, Operators]
    - kind: resolver
      name: Primary
      from_zone: Internal

All operations are staged in memory before writing. One version protects the
batch. Writes replace individual files atomically. A recovery journal protects
against interrupted multi-file edits. Changed files are reserialized and lose
comments and custom formatting. No edit contacts NetBird. Run apply once when ready.

## History and recovery

    nb-toolkit history
    nb-toolkit restore VERSION_ID
    nb-toolkit restore VERSION_ID --write
    nb-toolkit recover

For bulk peer history, see [live reversal](docs/commands.md#bulk-peers).
For YAML versions, restore checks the snapshot SHA-256 and configuration
path, then shows a diff. --write additionally requires RESTORE and saves the
current YAML first. Restoration replaces the full managed YAML file set,
including removing files added since that version. Other files are untouched.
Recover rolls back an interrupted local edit from the pending journal.

Edit and restore versions contain the previous YAML. An apply version contains
the proposed YAML and the observed live sections before deployment. To return to
a known deployment choose an earlier verified version, review the restored YAML
and run plan --fresh, then apply. Objects created since that version require
explicit removal. There is no automatic live rollback. A first deployment has no
earlier verified version. Use a separate full export for broader recovery.

Inspect ~/.local/state/netbird-ansible/versions/VERSION_ID for snapshot.json,
history.json and, for deployments, delta/, apply.log and verification.json when
available. A started or interrupted entry is inconclusive. Check live state.

## DNS names and configured access

`nb_dns --list` groups names by the **source of an enabled allow
rule**. Scripts that need the alpha.3 DNS visibility list should use
`nb_dns --list --distribution`.

    nb_dns --list
    nb_dns --list --group Readers
    nb_dns --list --peer client
    nb_dns --list --access
    nb_dns --list --group Readers --access --json
    nb_dns --list --access --file examples/snapshot.json

The last command uses a synthetic snapshot and prints

    [Readers]
      app.example.test
        tcp 443  Web/HTTPS  <- Readers  via peer server

The catalogue follows enabled A and AAAA records and in-snapshot CNAME chains.
It matches peer addresses, enabled domain resources and host or subnet resources
with enabled routers. A destination can have several grants, including a
broader subnet rule. The list retains each name once per source group.
`--access` shows the protocol, ports, policy, rule and target for each match.
`--peer` combines the named peer's source groups. Group listings also show
configured grants for groups without current members.

DNS distribution and network authorization are independent. Compare them with

    nb_dns --list --distribution --group Readers
    nb_dns --list --group Readers --access
    nb_dns --distribution
    nb_dns --trace app.example.test
    nb_dns --audit

The distribution list requires at least one eligible peer. The access list
does not require the source group to receive the zone. A listed grant cannot
confirm DNS resolution, posture compliance, live connectivity or application
authorization. Several services can share an IP and port. An IP grant cannot
distinguish their hostnames. Separate legacy routes, proxy settings and
external firewalls are outside this calculation. Absence from the list does
not prove a denial.

Unresolved names and shared IP warnings go to stderr. Use `--json` for
structured results including `groups`, `unresolved`, `shared_addresses` and,
with `--access`, grant details. Partial snapshots exit with status 2.

## Inventory and testing

    nb-toolkit peers
    nb-toolkit groups
    nb-toolkit networks
    nb-toolkit policies
    nb-toolkit dns --distribution
    nb-toolkit dns --audit
    nb-toolkit audit
    nb-toolkit dump

Use filters before `set` and settings after it. Inspect by address or ID.
Use one ID for individual settings. Writes require interactive approval.

    nb_peers -a 192.0.2.10
    nb_peers --group Servers
    nb_peers --id=PEER_ID
    nb_peers --id=PEER_ID set --address=192.0.2.20 --rename=worker-01
    nb_peers --id=PEER_ID set --group Servers --login-expiration=false

The last command adds the peer to Servers, keeps its other memberships and
disables login expiration. These are separate live writes without YAML
rollback. See [peer changes and recovery](docs/commands.md#set-peer).

**Use one writer for group changes.** Peer updates, bulk operations, live
reversals and YAML deployments share a local lock in the toolkit state directory.
Other controllers, dashboard users and automation can still edit the same group.
NetBird accepts the full member and resource lists. A change made after the
last read and before the update can be lost even if verification succeeds.
Pause competing writers before approving group changes.

### Bulk peers (beta)

Inspect a group, preview the changes, then omit `--check` to review and approve.
Use an IPv4 range inside the account network. Test on a disposable instance first.

    nb_peers --group ABCD --exclude Servers
    nb_peers --group ABCD --exclude Servers set --addresses=192.0.2.20..40 --check
    nb_peers --group ABCD set --login-expiration=false --check
    nb_peers --group ABCD set --group Readers --check

Already compliant addresses stay in place. Occupied IPs are skipped, including
offline peers. Each bulk operation saves private history before writing.
Failures can leave partial changes. Read [bulk selection, allocation and recovery](docs/commands.md#bulk-peers)
before approving. Direct API changes do not update managed YAML.

## Offline verification

Run offline tests from the checkout in the Ansible environment

    PYTHONPATH=lib python3 -B -m unittest discover -s tests
    bin/nb-toolkit dns --file examples/snapshot.json --trace app.example.test

CI installs only ansible-core for the offline suite. All examples and regression fixtures must remain synthetic.
Keep upstream proposals focused on reusable changes. MIT license. The Ansible
collection is installed separately.

## Contributing upstream

Start with a small, independently testable module and synthetic regression cases.
For example, compare a DNS zone before and after reordering distribution groups
and check that a real membership change still produces a delta. Keep controller
installation, local state and CLI shortcuts separate from collection changes.
Never commit real configuration, exports, tokens, private infrastructure details
or personal metadata. Review staged content and author and committer identities
before committing. Ignore rules alone cannot enforce this.
