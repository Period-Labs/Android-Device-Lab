#!/usr/bin/env python3
"""Collect a read-only inventory of an Android device over ADB.

Only commands from a fixed allowlist are run. None of them changes device
state: no writes, no settings changes, no reboots. Output is written to a
local directory that must be outside any repository, because it contains
device-specific data.

By default, values of well-known identifier properties (serial numbers,
hardware addresses, IMEI-like values) are redacted in the saved getprop
output. Use --no-redact only for private local analysis.
"""

import argparse
import os
import re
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


def redact(name, text):
    if name == "getprop":
        lines = []
        for line in text.splitlines():
            m = IDENTIFIER_PROPS.match(line)
            lines.append("[%s]: [REDACTED]" % m.group(1) if m else line)
        text = "\n".join(lines) + "\n"
    return MAC.sub("xx:xx:xx:xx:xx:xx", text)


def adb_base(serial):
    return ["adb"] + (["-s", serial] if serial else [])


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--out", required=True, help="local output directory (outside any repository)")
    p.add_argument("--serial", help="adb device serial")
    p.add_argument("--only", nargs="*", choices=sorted(ALLOWLIST), help="subset of items")
    p.add_argument("--dry-run", action="store_true", help="print commands without running them")
    p.add_argument("--no-redact", action="store_true")
    args = p.parse_args(argv)

    out = os.path.abspath(args.out)
    probe = out
    while probe != os.path.dirname(probe):
        if os.path.isdir(os.path.join(probe, ".git")):
            p.error("refusing to write device data inside a git repository: %s" % probe)
        probe = os.path.dirname(probe)

    items = args.only or sorted(ALLOWLIST)
    for name in items:
        cmd = adb_base(args.serial) + ["shell", ALLOWLIST[name]]
        if args.dry_run:
            print(" ".join(cmd))
            continue
        os.makedirs(out, exist_ok=True)
        proc = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
        text = proc.stdout + (proc.stderr if proc.returncode else "")
        if not args.no_redact:
            text = redact(name, text)
        with open(os.path.join(out, name + ".txt"), "w") as fh:
            fh.write(text)
        print("%-22s %s" % (name, "ok" if proc.returncode == 0 else "exit %d" % proc.returncode))
    return 0


if __name__ == "__main__":
    sys.exit(main())
