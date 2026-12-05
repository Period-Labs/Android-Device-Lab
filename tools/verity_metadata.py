#!/usr/bin/env python3
"""Locate and decode legacy (Verified Boot 1.0) dm-verity metadata in a
partition image.

Images built for Verified Boot 1.0 append a hash tree and a metadata block
after the filesystem. The metadata block starts with a 32-bit magic, a
version, a 256-byte RSA signature, a table length, and the dm-verity table
text. This tool reports where the filesystem ends (for ext4), where metadata
blocks are, and the decoded table. It reads the image only.

A metadata block can be present in an image even when the device does not
enable dm-verity for that partition at runtime. Confirm runtime behaviour
separately (see docs/verified-boot-and-recovery-assessment.md).
"""

import argparse
import json
import mmap
import struct
import sys

MAGIC_ENABLED = 0xB001B001
MAGIC_DISABLED = 0x46464F56  # "VOFF": verity explicitly disabled
EXT4_SUPER_OFFSET = 1024
EXT4_MAGIC = 0xEF53
TABLE_FIELDS = ("version", "data_device", "hash_device", "data_block_size",
                "hash_block_size", "num_data_blocks", "hash_start_block",
                "algorithm", "root_digest", "salt")


def ext4_size(buf):
    """Return the ext4 filesystem size in bytes, or None if not ext4."""
    if len(buf) < EXT4_SUPER_OFFSET + 1024:
        return None
    sb = buf[EXT4_SUPER_OFFSET:EXT4_SUPER_OFFSET + 1024]
    if struct.unpack_from("<H", sb, 0x38)[0] != EXT4_MAGIC:
        return None
    blocks_lo = struct.unpack_from("<I", sb, 0x04)[0]
    log_block = struct.unpack_from("<I", sb, 0x18)[0]
    blocks_hi = struct.unpack_from("<I", sb, 0x150)[0]
    incompat = struct.unpack_from("<I", sb, 0x60)[0]
    blocks = blocks_lo | ((blocks_hi << 32) if incompat & 0x80 else 0)
    return blocks * (1024 << log_block)


def parse_table(text):
    parts = text.split()
    if len(parts) < len(TABLE_FIELDS):
        return {"raw": text}
    table = dict(zip(TABLE_FIELDS, parts))
    for key in ("version", "data_block_size", "hash_block_size",
                "num_data_blocks", "hash_start_block"):
        table[key] = int(table[key])
    table["optional_args"] = parts[len(TABLE_FIELDS):]
    return table


def scan(buf, start=0, alignment=4096):
    found = []
    offset = start - (start % alignment)
    limit = len(buf) - 268
    while offset <= limit:
        magic = struct.unpack_from("<I", buf, offset)[0]
        if magic in (MAGIC_ENABLED, MAGIC_DISABLED):
            version = struct.unpack_from("<I", buf, offset + 4)[0]
            table_len = struct.unpack_from("<I", buf, offset + 264)[0]
            entry = {"offset": offset,
                     "state": "enabled" if magic == MAGIC_ENABLED else "disabled",
                     "version": version, "table_length": table_len,
                     "signature_present": any(buf[offset + 8:offset + 264])}
            if 0 < table_len < 4096 and offset + 268 + table_len <= len(buf):
                text = bytes(buf[offset + 268:offset + 268 + table_len]).decode(
                    "ascii", errors="replace").strip("\0 \n")
                entry["table"] = parse_table(text)
                found.append(entry)
        offset += alignment
    return found


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("image", help="raw (non-sparse) partition image")
    p.add_argument("--alignment", type=int, default=4096,
                   help="scan granularity in bytes (default: 4096)")
    p.add_argument("--from-start", action="store_true",
                   help="scan the whole image instead of only after the filesystem")
    args = p.parse_args(argv)
    with open(args.image, "rb") as fh, mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ) as buf:
        fs_end = ext4_size(buf)
        start = 0 if args.from_start or fs_end is None else fs_end
        result = {"image_size": len(buf), "ext4_filesystem_bytes": fs_end,
                  "trailing_bytes": None if fs_end is None else len(buf) - fs_end,
                  "metadata": scan(buf, start, args.alignment)}
    json.dump(result, sys.stdout, indent=2)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
