# Contributing to the NetBird Ansible collection

The toolkit is a beta used to develop and test features for
[netbirdio/ansible-netbird](https://github.com/netbirdio/ansible-netbird).
Prefer one focused GitHub pull request per independently useful change.
Follow the [collection's contribution instructions](https://github.com/netbirdio/ansible-netbird#contributing)
and code of conduct. A GitLab merge request here reviews this toolkit only.

## Suggested order

1. Add synthetic tests for DNS zone membership in the collection's preview
   filter and zone module. At upstream 1ff016c both already compare sets.
   Reordering must leave the zone unchanged. Replacing one member with another
   must trigger an update even when the count stays the same.
2. Ask maintainers whether a read-only DNS policy report belongs in a filter.
   Start from the pure data processing in lib/netbird_dns.py. Accept explicit
   inputs from the collection and return structured data. Separate distribution,
   configured grants and unknown paths. Preserve the distinction between
   shared addresses and application access.
3. Discuss additional comparison cases individually against the collection's
   existing netbird_diff filter. Reuse the collection's API and writer.
   Keep login sessions, local paths, command shortcuts, release management,
   approval prompts and backup history outside the collection.

## Before submission

- Test on a clean checkout of the actual target revision. Check for existing
  coverage, related issues and open pull requests. Include a regression case
  that would fail if the protected behavior changed.
- Use synthetic names, reserved example domains and documentation addresses.
  Never attach live inventory, configuration, exports or review output.
- Inspect the complete staged diff, filenames, branch names, both Git identities
  and all outgoing commits. Use a non-personal identity authorized for the
  project. Public hosting can still identify the submitting account.
- Keep generated review artifacts in the ignored dist/ directory. Do not copy
  upstream history into the toolkit. This checkout remains MIT licensed.
  Retain applicable copyright and license notices for reused code. Follow
  upstream file conventions for new tests in the collection.
- Run the toolkit's offline suite from its root in the controller environment.

      PYTHONPATH=lib python3 -B -m unittest discover -s tests

For collection changes, use the upstream test environment and run
`ansible-test units --docker default` from the collection root where available.
Report exactly which checks ran. A successful preview or unit test does not
verify a live deployment.

## Toolkit versioning

Count each fix as minor unless the toolkit owner explicitly classifies it as major.

A major fix increments the third component. Each minor fix increments the
fourth component from 1 through 9. Ten minor fixes carry into the third
component. Omit a zero fourth component. For example, the next minor fix
after `0.0.5.9` produces `0.0.6`. A major fix on `0.0.5.5` produces `0.0.6.5`.
This convention applies only to the optional toolkit.
