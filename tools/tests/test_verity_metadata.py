"""Tests for verity_metadata. All inputs are synthetic."""

import struct

import pytest

import verity_metadata as vm
from helpers import run_tool

GOOD_TABLE = ("1 /dev/block/by-name/example /dev/block/by-name/example 4096 4096 "
              "16 16 sha256 " + "ab" * 32 + " " + "cd" * 32)


def make_ext4_image(blocks=16, block_size=4096, trailing=b"", log_block=2, size=None):
    img = bytearray(size if size is not None else blocks * block_size)
    sb = 1024  # superblock offset
    struct.pack_into("<I", img, sb + 0x04, blocks)
    struct.pack_into("<I", img, sb + 0x18, log_block)  # 1024 << 2 = 4096
    struct.pack_into("<H", img, sb + 0x38, 0xEF53)
    return bytes(img) + trailing


def metadata_block(table, magic=vm.MAGIC_ENABLED, version=0, table_length=None):
    blk = bytearray(4096)
    struct.pack_into("<II", blk, 0, magic, version)
    blk[8:264] = b"\x01" * 256
    struct.pack_into("<I", blk, 264, len(table) if table_length is None else table_length)
    blk[268:268 + len(table)] = table.encode("latin-1")
    return bytes(blk)


def run_image(tmp_path, data, *extra):
    path = tmp_path / "example.img"
    path.write_bytes(data)
    return run_tool(vm, [str(path), *extra])


def test_verity_metadata_scan(tmp_path):
    rc, result = run_image(tmp_path, make_ext4_image(
        trailing=b"\0" * 8192 + metadata_block(GOOD_TABLE)))
    assert rc == 0
    assert result["ext4_filesystem_bytes"] == 16 * 4096
    assert result["trailing_bytes"] == 3 * 4096
    meta = result["metadata"][0]
    assert meta["magic"] == "enabled" and meta["signature_nonzero"]
    assert meta["errors"] == []
    assert meta["table"]["num_data_blocks"] == 16
    assert meta["table"]["algorithm"] == "sha256"
    assert "runtime enforcement" in result["note"]


def test_verity_disabled_magic(tmp_path):
    table = "1 a b 4096 4096 1 1 sha256 00 00"
    rc, result = run_image(tmp_path, make_ext4_image(
        trailing=metadata_block(table, magic=vm.MAGIC_DISABLED)))
    assert rc == 0 and result["metadata"][0]["magic"] == "disabled"


@pytest.mark.parametrize("alignment", ["0", "-4096", "abc"])
def test_rejects_nonpositive_alignment(tmp_path, alignment):
    path = tmp_path / "x.img"
    path.write_bytes(make_ext4_image())
    with pytest.raises(SystemExit) as exc:
        vm.main([str(path), "--alignment", alignment])
    assert exc.value.code == 2


def test_scan_api_rejects_bad_arguments():
    with pytest.raises(ValueError):
        vm.scan(b"\0" * 4096, alignment=0)
    with pytest.raises(ValueError):
        vm.scan(b"\0" * 4096, start=-1)


@pytest.mark.parametrize("data", [b"", b"\0" * 100])
def test_rejects_tiny_images(tmp_path, data):
    rc, _ = run_image(tmp_path, data)
    assert rc == 2


def test_truncated_table_is_reported(tmp_path):
    block = metadata_block(GOOD_TABLE)[:300]  # header present, table cut off
    rc, result = run_image(tmp_path, make_ext4_image(trailing=block))
    assert rc == 1
    assert "past the image end" in result["metadata"][0]["errors"][0]
    assert "table" not in result["metadata"][0]


@pytest.mark.parametrize("length", [0, 5, 1 << 20])
def test_table_length_out_of_range(tmp_path, length):
    rc, result = run_image(tmp_path, make_ext4_image(
        trailing=metadata_block(GOOD_TABLE, table_length=length)))
    assert rc == 1 and "outside" in result["metadata"][0]["errors"][0]


def test_unknown_header_version(tmp_path):
    rc, result = run_image(tmp_path, make_ext4_image(
        trailing=metadata_block(GOOD_TABLE, version=7)))
    assert rc == 1 and "header version" in result["metadata"][0]["errors"][0]


@pytest.mark.parametrize("table,message", [
    ("1 /dev/a /dev/b 4096 4096", "fields"),
    ("1 a b x 4096 1 1 sha256 00 00", "decimal"),
    ("1 a b 4000 4096 1 1 sha256 00 00", "power of two"),
    ("1 a b 4096 4096 0 1 sha256 00 00", "num_data_blocks"),
    ("9 a b 4096 4096 1 1 sha256 00 00", "table version"),
    ("1 a b 4096 4096 1 1 sha256 zz 00", "root_digest"),
    ("1 a b 4096 4096 1 1 sha256 00 0", "salt"),
    ("1 a b 4096 4096 1 1 sha256 00 \xff\xff", "ASCII"),
])
def test_malformed_tables(tmp_path, table, message):
    rc, result = run_image(tmp_path, make_ext4_image(trailing=metadata_block(table)))
    assert rc == 1
    assert any(message in e for e in result["metadata"][0]["errors"]), result


def test_invalid_superblock_falls_back_to_full_scan(tmp_path):
    rc, result = run_image(tmp_path, make_ext4_image(
        log_block=31, trailing=metadata_block(GOOD_TABLE)))
    assert rc == 1 and "log block size" in result["errors"][0]
    assert result["scan_start"] == 0 and len(result["metadata"]) == 1


def test_filesystem_larger_than_image(tmp_path):
    rc, result = run_image(tmp_path, make_ext4_image(blocks=1000, size=8192))
    assert rc == 1 and "extends past" in result["errors"][0]
    assert result["trailing_bytes"] is None
