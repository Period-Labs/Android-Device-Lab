#!/usr/bin/env python3
"""Collect a read-only inventory of an Android device over ADB.

Only commands from a fixed allowlist are run. None of them changes device
state: no writes, no settings changes, no reboots. Output is device-specific
data, so it is written only to a private local directory outside any git
repository:

- The output path is resolved (symlinks included) and every ancestor of both
  the given and the resolved path is checked for a `.git` entry. Directories,
  files (linked worktrees, submodules) and symlinks named `.git` all count.
- The directory is created with mode 0700. An existing directory must be
  owned by the current user and must not be accessible by group or others.
- Each file is written to a new temporary file (mode 0600, O_EXCL,
  O_NOFOLLOW) and renamed into place relative to the opened directory, so a
  pre-existing symlink at the output name is replaced, never followed.

Redaction is partial and best-effort. It masks a few well-known identifier
properties and MAC-address-shaped strings only. Other identifiers (IP
addresses, SSIDs, account names, device names, log contents) remain. The
output is never safe to publish, redacted or not.

Exit status: 0 if every command succeeded, 1 if any command failed or could
not be started, 2 for usage or output-location errors.
"""

import argparse
import os
import re
import stat
import subprocess
import sys

# name -> shell command (each must be read-only)
ALLOWLIST = {
    "getprop": "getprop",
    "uname": "uname -a",
    "id": "id",
    "mounts": "cat /proc/mounts",
    "net_ifaces": "ls -l /sys/class/net/",
    "ip_link": "ip link",
    "ip_addr": "ip addr",
    "lsmod": "lsmod",
    "lshal": "lshal 2>&1",
    "block_by_name": "ls -l /dev/block/by-name/ /dev/block/platform/*/by-name/ 2>&1",
    "dumpsys_wifi": "dumpsys wifi",
    "dumpsys_connectivity": "dumpsys connectivity",
    "logcat_snapshot": "logcat -d -b all",
}

IDENTIFIER_PROPS = re.compile(
    r"^\[(ro\.serialno|ro\.boot\.serialno|ro\.boot\.isn|ro\.boot\.cpuid|"
    r"ro\.wifimac|ro\.boot\.wifimacaddr|ro\.boot\.btmacaddr|persist\..*imei.*|"
    r"ro\..*serial.*|ro\.ril\.oem\.(imei|meid).*)\]: \[.*\]$", re.I)
MAC = re.compile(r"\b([0-9a-f]{2}:){5}[0-9a-f]{2}\b", re.I)

PUBLICATION_WARNING = ("redaction is partial; the output contains device-specific "
                       "data and is not safe to publish")


class OutputLocationError(Exception):
    pass


def redact(name, text):
    """Best-effort masking of selected identifiers. Not publication-safe."""
    if name == "getprop":
        lines = []
        for line in text.splitlines():
            m = IDENTIFIER_PROPS.match(line)
            lines.append("[%s]: [REDACTED]" % m.group(1) if m else line)
        text = "\n".join(lines) + "\n"
    return MAC.sub("xx:xx:xx:xx:xx:xx", text)


def find_repository(path):
    """Return the first ancestor of `path` (given or resolved) holding `.git`."""
    for start in (os.path.abspath(path), os.path.realpath(path)):
        probe = start
        while True:
            if os.path.lexists(os.path.join(probe, ".git")):
                return probe
            parent = os.path.dirname(probe)
            if parent == probe:
                break
            probe = parent
    return None


def check_location(path):
    repo = find_repository(path)
    if repo:
        raise OutputLocationError(
            "refusing to write device data inside a git repository: %s" % repo)


def open_private_dir(path):
    """Create or open the output directory and return a directory fd."""
    check_location(path)
    real = os.path.realpath(path)
    os.makedirs(real, mode=0o700, exist_ok=True)
    fd = os.open(real, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    st = os.fstat(fd)
    problem = None
    if st.st_uid != os.getuid():
        problem = "output directory is not owned by the current user"
    elif stat.S_IMODE(st.st_mode) & 0o077:
        problem = ("output directory is accessible by group or others "
                   "(mode %o); restrict it with chmod 700" % stat.S_IMODE(st.st_mode))
    if problem is None:
        try:
            check_location(real)  # the tree may have changed after resolution
        except OutputLocationError as exc:
            problem = str(exc)
    if problem:
        os.close(fd)
        raise OutputLocationError(problem)
    return fd


def write_private(dir_fd, name, text):
    tmp = ".%s.%d.tmp" % (name, os.getpid())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600,
                 dir_fd=dir_fd)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
    except BaseException:
        try:
            os.unlink(tmp, dir_fd=dir_fd)
        except FileNotFoundError:
            pass
        raise


def adb_base(serial):
    return ["adb"] + (["-s", serial] if serial else [])


def run_command(cmd):
    """Return (exit status or None if it could not start, output text)."""
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
    except OSError as exc:
        return None, "failed to start %s: %s\n" % (cmd[0], exc.strerror or exc)
    return proc.returncode, proc.stdout + (proc.stderr if proc.returncode else "")


def main(argv=None, runner=run_command):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--out", required=True,
                   help="private local output directory (outside any repository)")
    p.add_argument("--serial", help="adb device serial")
    p.add_argument("--only", nargs="*", choices=sorted(ALLOWLIST), help="subset of items")
    p.add_argument("--dry-run", action="store_true", help="print commands without running them")
    p.add_argument("--no-redact", action="store_true",
                   help="skip the partial redaction (output is private either way)")
    args = p.parse_args(argv)

    items = args.only or sorted(ALLOWLIST)
    try:
        if args.dry_run:
            check_location(args.out)
            for name in items:
                print(" ".join(adb_base(args.serial) + ["shell", ALLOWLIST[name]]))
            return 0
        dir_fd = open_private_dir(args.out)
    except (OutputLocationError, OSError) as exc:
        p.error(str(exc))

    failed = 0
    try:
        for name in items:
            status, text = runner(adb_base(args.serial) + ["shell", ALLOWLIST[name]])
            if not args.no_redact:
                text = redact(name, text)
            write_private(dir_fd, name + ".txt", text)
            if status != 0:
                failed += 1
            print("%-22s %s" % (name, "ok" if status == 0 else
                                "not started" if status is None else "exit %d" % status))
    finally:
        os.close(dir_fd)
    print("warning: %s" % PUBLICATION_WARNING, file=sys.stderr)
    if failed:
        print("%d of %d commands failed" % (failed, len(items)), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
