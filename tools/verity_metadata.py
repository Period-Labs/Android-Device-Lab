#!/usr/bin/env python3
"""Locate and decode legacy (Verified Boot 1.0) dm-verity metadata in a
partition image.

Images built for Verified Boot 1.0 append a hash tree and a metadata block
after the filesystem. The metadata block starts with a 32-bit magic, a
version, a 256-byte RSA signature, a table length, and the dm-verity table
text (AOSP reference: system/extras libfec/fec_private.h and
verity/build_verity_metadata.py). This tool reports where the filesystem
ends (for ext4), where metadata blocks are, and the decoded table. It reads
the image only.

What the output means, and what it does not:
- `magic` reports which marker the image carries ("enabled" 0xB001B001 or
  "disabled" "VOFF"). It describes the image, not the device. Whether the
  device enforces dm-verity for the partition at runtime must be confirmed
  separately (see docs/verified-boot-and-recovery-assessment.md).
- `signature_nonzero` only says the signature field is not all zero. The
  signature is not verified.
- Malformed values are reported in `errors` instead of being decoded.

Exit status: 0 decoded without errors, 1 metadata or filesystem errors
reported, 2 unusable input or arguments.
"""

import argparse
import json
import mmap
import re
import struct
import sys

MAGIC_ENABLED = 0xB001B001
MAGIC_DISABLED = 0x46464F56  # "VOFF": verity explicitly disabled
HEADER_SIZE = 268            # magic, version, 256-byte signature, length
METADATA_SIZE = 8 * 4096     # reserved metadata area in the reference format
MAX_TABLE_LENGTH = METADATA_SIZE - HEADER_SIZE
MIN_TABLE_LENGTH = 20
EXT4_SUPER_OFFSET = 1024
EXT4_MAGIC = 0xEF53
EXT4_MAX_LOG_BLOCK = 6       # 1024 << 6 = 64 KiB
TABLE_FIELDS = ("version", "data_device", "hash_device", "data_block_size",
                "hash_block_size", "num_data_blocks", "hash_start_block",
                "algorithm", "root_digest", "salt")
HEX = re.compile(r"^(?:[0-9a-fA-F]{2})+$")


def ext4_size(buf):
    """Return (size in bytes or None, error or None). (None, None) if not ext4."""
    if len(buf) < EXT4_SUPER_OFFSET + 1024:
        return None, None
    sb = buf[EXT4_SUPER_OFFSET:EXT4_SUPER_OFFSET + 1024]
    if struct.unpack_from("<H", sb, 0x38)[0] != EXT4_MAGIC:
        return None, None
    blocks_lo = struct.unpack_from("<I", sb, 0x04)[0]
    log_block = struct.unpack_from("<I", sb, 0x18)[0]
    blocks_hi = struct.unpack_from("<I", sb, 0x150)[0]
    incompat = struct.unpack_from("<I", sb, 0x60)[0]
    if log_block > EXT4_MAX_LOG_BLOCK:
        return None, "ext4 superblock: invalid log block size %d" % log_block
    blocks = blocks_lo | ((blocks_hi << 32) if incompat & 0x80 else 0)
    if blocks == 0:
        return None, "ext4 superblock: zero block count"
    size = blocks * (1024 << log_block)
    if size > len(buf):
        return size, "ext4 filesystem (%d bytes) extends past the image end" % size
    return size, None


def _power_of_two(value, minimum=512):
    return value >= minimum and value & (value - 1) == 0


def parse_table(text):
    """Return (table dict, list of errors)."""
    parts = text.split()
    if len(parts) < len(TABLE_FIELDS):
        return {"raw": text}, ["table has %d fields, expected at least %d"
                               % (len(parts), len(TABLE_FIELDS))]
    table = dict(zip(TABLE_FIELDS, parts))
    errors = []
    for key in ("version", "data_block_size", "hash_block_size",
                "num_data_blocks", "hash_start_block"):
        try:
            table[key] = int(table[key], 10)
        except ValueError:
            errors.append("%s is not a decimal integer: %r" % (key, table[key]))
    if errors:
        return {"raw": text}, errors
    if table["version"] not in (0, 1):
        errors.append("unknown table version %d" % table["version"])
    for key in ("data_block_size", "hash_block_size"):
        if not _power_of_two(table[key]):
            errors.append("%s %d is not a power of two >= 512" % (key, table[key]))
    if table["num_data_blocks"] <= 0:
        errors.append("num_data_blocks must be positive")
    if table["hash_start_block"] < 0:
        errors.append("hash_start_block must not be negative")
    if not re.match(r"^[a-z0-9]+$", table["algorithm"]):
        errors.append("invalid algorithm name %r" % table["algorithm"])
    if not HEX.match(table["root_digest"]):
        errors.append("root_digest is not hex")
    if table["salt"] != "-" and not HEX.match(table["salt"]):
        errors.append("salt is not hex or '-'")
    table["optional_args"] = parts[len(TABLE_FIELDS):]
    return table, errors


def decode_header(buf, offset):
    magic, version = struct.unpack_from("<II", buf, offset)
    table_len = struct.unpack_from("<I", buf, offset + 264)[0]
    entry = {"offset": offset,
             "magic": "enabled" if magic == MAGIC_ENABLED else "disabled",
             "header_version": version, "table_length": table_len,
             "signature_nonzero": any(buf[offset + 8:offset + 264])}
    errors = []
    if version != 0:
        errors.append("unknown header version %d" % version)
    if not MIN_TABLE_LENGTH <= table_len <= MAX_TABLE_LENGTH:
        errors.append("table length %d outside [%d, %d]"
                      % (table_len, MIN_TABLE_LENGTH, MAX_TABLE_LENGTH))
    elif offset + HEADER_SIZE + table_len > len(buf):
        errors.append("table extends past the image end (truncated image?)")
    else:
        raw = bytes(buf[offset + HEADER_SIZE:offset + HEADER_SIZE + table_len])
        try:
            text = raw.decode("ascii").strip("\0 \n")
        except UnicodeDecodeError:
            errors.append("table is not ASCII")
        else:
            entry["table"], table_errors = parse_table(text)
            errors.extend(table_errors)
    entry["errors"] = errors
    return entry


def scan(buf, start=0, alignment=4096):
    if alignment <= 0:
        raise ValueError("alignment must be positive")
    if start < 0:
        raise ValueError("start must not be negative")
    found = []
    offset = start - (start % alignment)
    limit = len(buf) - HEADER_SIZE
    while offset <= limit:
        if struct.unpack_from("<I", buf, offset)[0] in (MAGIC_ENABLED, MAGIC_DISABLED):
            found.append(decode_header(buf, offset))
        offset += alignment
    return found


def positive_int(text):
    value = int(text, 0)
    if value <= 0:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return value


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("image", help="raw (non-sparse) partition image")
    p.add_argument("--alignment", type=positive_int, default=4096,
                   help="scan granularity in bytes (default: 4096)")
    p.add_argument("--from-start", action="store_true",
                   help="scan the whole image instead of only after the filesystem")
    args = p.parse_args(argv)
    try:
        with open(args.image, "rb") as fh:
            if fh.seek(0, 2) < HEADER_SIZE:
                raise ValueError("image is smaller than one metadata header")
            with mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ) as buf:
                fs_end, fs_error = ext4_size(buf)
                usable = fs_end is not None and fs_error is None
                start = fs_end if usable and not args.from_start else 0
                result = {"image_size": len(buf), "ext4_filesystem_bytes": fs_end,
                          "trailing_bytes": len(buf) - fs_end if usable else None,
                          "scan_start": start, "errors": [fs_error] if fs_error else [],
                          "metadata": scan(buf, start, args.alignment),
                          "note": "image markers only; runtime enforcement and the "
                                  "signature are not verified"}
    except (OSError, ValueError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    json.dump(result, sys.stdout, indent=2)
    sys.stdout.write("\n")
    bad = result["errors"] or any(m["errors"] for m in result["metadata"])
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
