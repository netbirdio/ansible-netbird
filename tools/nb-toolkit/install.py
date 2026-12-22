"""Install or remove this release for the current Linux user."""
import argparse
import os
from pathlib import Path
import shutil
import tempfile

SOURCE = Path(__file__).resolve().parent
PREFIX = Path.home() / ".local"
RELEASE = PREFIX / "share/nb-toolkit/releases/0.0.8.2"
COMMANDS = ("nb-toolkit", "nb_groups", "nb_peers", "nb_policies", "nb_networks", "nb_dns", "nb_login", "nb_logout")
FILES = ["LICENSE", "README.md", "bin/nb-toolkit"] + [
    f"lib/netbird_{module}.py" for module in
    "auth bulk cli compare delta deploy dns edit inventory keyring live offline snapshot store".split()
]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--uninstall", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    target = RELEASE / "bin/nb-toolkit"
    links = [PREFIX / "bin" / name for name in COMMANDS]

    def owned(link):
        return link.is_symlink() and os.readlink(link) == str(target)

    if RELEASE.is_symlink():
        parser.error(f"Unexpected link at {RELEASE}")
    if RELEASE.exists():
        expected = set(FILES) | {"bin", "lib"}
        entries = list(RELEASE.rglob("*"))
        if (any(p.is_symlink() for p in entries)
                or {str(p.relative_to(RELEASE)) for p in entries} != expected
                or any((RELEASE / f).read_bytes() != (SOURCE / f).read_bytes() for f in FILES)):
            parser.error(f"Release contents differ. Inspect {RELEASE} before continuing.")

    if args.uninstall:
        for link in links:
            if owned(link):
                link.unlink()
        if RELEASE.exists():
            for name in FILES:
                (RELEASE / name).unlink()
            for folder in ("bin", "lib", "."):
                (RELEASE / folder).rmdir()
        print("Removed toolkit commands and release. Configuration and history retained.")
        return

    for link in links:
        if os.path.lexists(link) and not owned(link):
            parser.error(f"Existing command at {link}. Move it aside before installing.")
    (PREFIX / "bin").mkdir(parents=True, exist_ok=True)
    if not RELEASE.exists():
        RELEASE.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=RELEASE.parent) as tmp:
            stage = Path(tmp) / "release"
            for name in FILES:
                dest = stage / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(SOURCE / name, dest)
            (stage / "bin/nb-toolkit").chmod(0o700)
            stage.rename(RELEASE)
    for link in links:
        if not owned(link):
            link.symlink_to(target)
    print(f"Installed {RELEASE}")


if __name__ == "__main__":
    main()
