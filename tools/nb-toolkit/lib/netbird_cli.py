"""Linux command boundary. All deployment and editing logic lives in Python."""
import argparse
import difflib
import json
import os
from pathlib import Path
import shlex
import subprocess

import netbird_auth as auth
import sys

from netbird_deploy import apply, preview, public_plan, show
from netbird_edit import CHILDREN, KINDS, edit
from netbird_store import Store, files, parse


def arguments(argv):
    from netbird_dns import add_options
    parser = argparse.ArgumentParser(prog="nb-toolkit", allow_abbrev=False)
    parser.add_argument("--version", action="version", version="nb-toolkit 0.0.8.2")
    parser.add_argument("--non-interactive", action="store_true", help="never prompt")
    parser.add_argument("--vault-password-file", type=Path, help="private file outside Git")
    commands = parser.add_subparsers(dest="command", required=True)
    login = commands.add_parser("login", help="authenticate this login session")
    mode = login.add_mutually_exclusive_group()
    mode.add_argument("--setup", action="store_true", help="create an encrypted credential file offline")
    mode.add_argument("--status", action="store_true", help="inspect local session without renewing it")
    mode.add_argument("--shell", action="store_true", help="use the private toolkit prompt only")
    mode.add_argument("--idle-timeout", type=int, metavar="MINUTES", help="expire after inactivity (default 0)")
    commands.add_parser("logout", help="clear this login session's toolkit credential")
    doctor = commands.add_parser("doctor", help="check controller and local paths")
    doctor.add_argument("--online", action="store_true", help="also check API group access")
    peers = commands.add_parser("peers", help="list, inspect or change peers", allow_abbrev=False)

    def offline(command):
        command.add_argument("--file", type=Path, help="read a complete offline JSON dump")

    offline(peers)
    peers.add_argument("--group", dest="filter_group", action="append", metavar="GROUP", help="filter by membership")
    peers.add_argument("--exclude", action="append", metavar="GROUP", help="exclude members of this group")
    selector = peers.add_mutually_exclusive_group()
    selector.add_argument("--id", action="append", metavar="ID", help="inspect or change one peer")
    selector.add_argument("-a", action="append", metavar="IP", help="inspect by IPv4 address")
    peer_set = peers.add_subparsers(dest="action").add_parser(
        "set", allow_abbrev=False, help="change one ID or selected group members")
    peer_set.add_argument("--address", dest="ip", metavar="IP", help="set IPv4 address")
    peer_set.add_argument("--addresses", metavar="START..END", help="allocate IPv4 addresses to group members")
    output = peer_set.add_mutually_exclusive_group()
    output.add_argument("--check", action="store_true", help="preview without writing")
    output.add_argument("--save-as", type=Path, help="save a new simulated JSON dump (requires --file)")
    peer_set.add_argument("--rename", dest="name", metavar="NAME")
    peer_set.add_argument("--group", action="append", help="add to an existing group by exact name")
    peer_set.add_argument("--login-expiration", choices=["true", "false"])
    for name in ("groups", "networks", "policies"):
        offline(commands.add_parser(name, help="list " + name))
    add_options(commands.add_parser("dns", help="inspect DNS and access paths"))
    for name, help_text in dict(audit="review access and account settings",
                                dump="emit a JSON snapshot", export="save a full YAML export").items():
        command = commands.add_parser(name, help=help_text)
        if name == "audit":
            offline(command)
    inspect = commands.add_parser("peer")
    offline(inspect)
    inspect.add_argument("id")
    peer = commands.add_parser("set-peer", help="change peer IP and optional name")
    peer.add_argument("id")
    peer.add_argument("ip")
    peer.add_argument("name", nargs="?")
    plan = commands.add_parser("plan", help="preview managed changes")
    mode = plan.add_mutually_exclusive_group()
    mode.add_argument("--file", type=Path, help="compare YAML against an offline JSON dump")
    mode.add_argument("--fresh", action="store_true")
    mode.add_argument("--full", action="store_true")
    commands.add_parser("apply", help="review, apply and verify")
    history = commands.add_parser("history", help="list local versions")
    for cmd in (plan, history):
        cmd.add_argument("--json", action="store_true")
    restore = commands.add_parser("restore", allow_abbrev=False, help="preview or restore YAML or bulk peer changes")
    restore.add_argument("id")
    modes = restore.add_mutually_exclusive_group()
    modes.add_argument("--write", action="store_true", help="restore YAML only")
    modes.add_argument("--live", action="store_true", help="review and reverse a bulk peer operation online")
    commands.add_parser("recover", help="undo an interrupted edit")
    change = commands.add_parser("edit", help="stage one YAML edit or a batch")
    change.add_argument("kind", nargs="?", choices=[*KINDS, *CHILDREN])
    change.add_argument("name", nargs="?")
    change.add_argument("--parent")
    change.add_argument("--match")
    change.add_argument("--from-zone")
    change.add_argument("--set", help="YAML mapping of fields")
    change.add_argument("--remove", action="store_true")
    change.add_argument("--batch", type=Path)
    args = parser.parse_args(argv)
    if args.command == "peers":
        for field in ("id", "a", "filter_group", "exclude", "group"):
            values = getattr(args, field, None)
            if values:
                if len(values) != 1:
                    peers.error("specify each peer filter and target group only once")
                setattr(args, field, values[0])
        if any(v is not None and not v.strip() for v in (args.id, args.a, args.filter_group, args.exclude)):
            peers.error("empty peer filter")
        if args.exclude and not args.filter_group:
            peers.error("--exclude requires --group")
        if args.action:
            if args.save_as and not args.file:
                peer_set.error("--save-as requires --file before set")
            if args.file and not (args.check or args.save_as):
                peer_set.error("offline changes require --check or --save-as")
            changes = (args.ip, args.name, args.group, args.login_expiration, args.addresses)
            if any(v is not None and not v.strip() for v in changes):
                peer_set.error("empty setting")
            if args.a or not (args.id or args.filter_group) or not any(changes):
                peer_set.error("use --id or --group before set and at least one setting after it")
            if args.id and args.addresses:
                peer_set.error("use --address with --id")
            if not args.id and (args.ip or args.name):
                peer_set.error("--address and --rename require --id")
            args.command = "set-peer" if args.id else "bulk-peers"
        elif args.id or args.a:
            args.command = "peer"
    return args


def operations(args):
    op = {k: v for k, v in vars(args).items() if k not in ("command", "batch", "non_interactive", "vault_password_file")
          and v is not None and v is not False}
    if args.batch:
        if op:
            raise ValueError("Use --batch alone")
        return parse(args.batch.read_text(encoding="utf-8"))
    for k in ("set", "match"):
        if k in op:
            op[k] = parse(op[k])
    return [op]


def run(args, store):
    if args.command == "history":
        rows = [json.loads(p.read_bytes()) for p in sorted(store.versions.glob("*/history.json"))]
        if args.json:
            print(json.dumps(rows))
        else:
            for row in rows:
                count = row.get("count", "")
                if "attempted" in row:
                    count = f"{row['verified']}/{count} verified"
                print(row["id"], row["kind"], row["status"], count, row.get("target", ""))
        return 0
    if args.command == "recover":
        store.recover()
        print("No local write pending.")
        return 0
    if store.journal.exists():
        raise ValueError("Interrupted local edit. Run nb-toolkit recover first")
    if args.command == "bulk-peers":
        from netbird_bulk import bulk
        return bulk(args, store)
    if args.command == "plan":
        result = preview(store, args.fresh, args.full)
        if args.json:
            print(json.dumps(public_plan(result)))
        else:
            show(result)
        return 0
    if args.command == "apply":
        return apply(store)
    if args.command == "restore":
        saved = store.snapshot(args.id)
        if "bulk" in saved:
            from netbird_bulk import restore_bulk
            return restore_bulk(args, store, saved["bulk"])
        if args.live:
            raise ValueError("--live requires a bulk peer version")
    old = files(store.root)
    if args.command == "edit":
        new = edit(old, operations(args))
    else:
        new = saved["config"]
        for name in sorted(set(old) | set(new)):
            print("".join(difflib.unified_diff(old.get(name, "").splitlines(True),
                                               new.get(name, "").splitlines(True),
                                               "current/" + name, "saved/" + name)), end="")
        if not args.write:
            return 0
        if input("Type RESTORE to replace local YAML: ") != "RESTORE":
            return 1
    version = store.commit(args.command, old, new)
    print("Previous YAML version " + version if version else "No local changes.")
    return 0


def doctor():
    from netbird_store import sections
    import ansible
    import yaml
    print("Python", sys.version.split()[0], "Ansible Core", ansible.__version__, "PyYAML", yaml.__version__)
    if not hasattr(os, "memfd_create") or not Path("/proc/self/fd").is_dir():
        raise ValueError("Ansible credential handoff requires Linux memfd and /proc/self/fd")
    for name in ("export_netbird_config", "configure_netbird"):
        subprocess.run(["ansible-playbook", "--syntax-check", "-i", "localhost,", "-c", "local",
                        "community.ansible_netbird." + name], check=True, stdin=subprocess.DEVNULL)
    auth.status()
    config = config_path()
    if config.exists():
        from netbird_store import outside_git
        sections(files(outside_git(config)))
        print("Managed YAML readable")
    else:
        print("No managed YAML directory configured")


def login(args):
    if args.status:
        auth.status()
        return 0
    if auth.current:
        raise ValueError("Already logged in")
    if args.setup:
        auth.setup()
        return 0
    minutes = args.idle_timeout or 0
    if not 0 <= minutes <= 71582788:
        raise ValueError("Invalid idle timeout in minutes")
    from netbird_live import fetch
    fingerprint = auth.authenticate(False, args.vault_password_file, use_cache=False)
    fetch("groups")
    if not args.shell:
        ring = auth.available()
        if ring is not None:
            try:
                auth.remember(ring, fingerprint, minutes * 60)
            except OSError:
                pass
            else:
                print("Authenticated. Use nb_logout to clear this session.")
                return 0
        print("Session caching unavailable. Using the toolkit prompt.", file=sys.stderr)
    return session()


def session():
    print("Authenticated to", auth.current.url, "— enter toolkit commands or exit.")
    while True:
        try:
            argv = shlex.split(input("nb> "))
            if not argv:
                continue
            if argv[0] in ("exit", "logout", "quit"):
                return 0
            if argv[0] == "nb-toolkit":
                argv.pop(0)
            elif argv[0] in ("nb_groups", "nb_peers", "nb_policies", "nb_networks", "nb_dns"):
                argv[0] = argv[0][3:]
            dispatch(argv)
        except EOFError:
            return 0
        except SystemExit as error:
            if isinstance(error.code, str):
                print(safe_error(error), file=sys.stderr)
        except ERRORS as error:
            print(safe_error(error), file=sys.stderr)


def config_path():
    base = Path(os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config")
    return Path(os.getenv("NB_CONFIG_DIR") or base / "netbird-ansible")


def state_path():
    return Path(os.getenv("XDG_STATE_HOME") or Path.home() / ".local/state") / "netbird-ansible"


def dispatch(argv):
    from netbird_inventory import inventory
    args = arguments(argv)
    if args.command == "dns":
        from netbird_dns import display
        from netbird_snapshot import collect

        def online():
            auth.authenticate(args.non_interactive, args.vault_password_file)
            if args.list:
                return collect("dns-list" if args.distribution else "dns-access")
            return collect("dns")
        return display(args, online)
    if getattr(args, "file", None) is not None:
        from netbird_offline import simulate
        return simulate(args, config_path(), state_path())
    if args.command == "logout":
        ring = auth.available()
        if ring is None:
            raise ValueError("Session keyring unavailable. Cannot verify logout.")
        ring.clear()
        print("Session credential cleared.")
        return 0
    if args.non_interactive and (args.command == "apply"
                                 or (args.command in ("bulk-peers", "set-peer") and not getattr(args, "check", False))
                                 or (args.command == "login" and not args.status)
                                 or (args.command == "restore" and (args.write or args.live))):
        raise ValueError("This command requires interactive approval")
    if args.command == "doctor":
        doctor()
        if not args.online:
            return 0
        from netbird_live import fetch
        auth.authenticate(args.non_interactive, args.vault_password_file)
        fetch("groups")
        print("API group access OK")
        return 0
    if args.command == "login":
        return login(args)
    if args.command not in ("edit", "history", "restore", "recover"):
        auth.authenticate(args.non_interactive, args.vault_password_file)
        peer_write = args.command == "set-peer" and not getattr(args, "check", False)
        if args.command not in ("plan", "apply", "bulk-peers") and not peer_write:
            return inventory(args)
    config = config_path()
    store = Store(config, state_path())
    with (store.state / "lock").open("a") as lock:
        if os.name == "nt":
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.command == "set-peer":
            return inventory(args)
        return run(args, store)


ERRORS = (OSError, KeyError, ValueError, TypeError, EOFError, ImportError, subprocess.SubprocessError)


def safe_error(error):
    message = "Interrupted" if isinstance(error, KeyboardInterrupt) else str(error)
    if getattr(error, "recovery_error", None) is not None:
        message += f" (recovery also failed: {error.recovery_error}. Inspect pending.json)"
    if auth.current:
        message = message.replace(auth.current.token, "[redacted]")
    return "nb-toolkit: " + message


def entry():
    os.umask(0o077)
    for name in ("NETBIRD_API_TOKEN", "NETBIRD_API_URL"):
        os.environ.pop(name, None)
    try:
        return dispatch(sys.argv[1:])
    except ERRORS as error:
        sys.exit(safe_error(error))
    except KeyboardInterrupt as error:
        if getattr(error, "recovery_error", None) is not None:
            print(safe_error(error), file=sys.stderr)
        sys.exit(130)
    finally:
        auth.current = None
