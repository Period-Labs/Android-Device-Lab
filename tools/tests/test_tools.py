"""Tests for the reusable tools. All inputs are synthetic."""

import io
import json
import os
import shutil
import struct
import subprocess
import sys
import zipfile
from contextlib import redirect_stdout

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import adb_readonly_inventory  # noqa: E402
import c_struct_fnptr  # noqa: E402
import elf_object_inspect  # noqa: E402
import ota_signature  # noqa: E402
import synthetic_elf as se  # noqa: E402
import verity_metadata  # noqa: E402


def run_json(module, argv):
    buf = io.StringIO()
    with redirect_stdout(buf):
        module.main(argv)
    return json.loads(buf.getvalue())


# --- elf_object_inspect ------------------------------------------------------

def make_module(tmp_path):
    # Two limit tables in .rodata: {3: STATION}{1: ADHOC|AP} and {1: STATION}{1: MONITOR}
    limits_a = struct.pack("<HHHH", 3, 1 << 2, 1, (1 << 1) | (1 << 3))
    limits_b = struct.pack("<HHHH", 1, 1 << 2, 1, 1 << 6)
    rodata = limits_a + limits_b
    strings = b"\0example: concurrency enabled\0other\0"
    # Two 24-byte combinations; pointers are zero and filled by relocations.
    comb = (struct.pack("<QIHBBBB6x", 0, 1, 3, 2, 0, 0, 0)
            + struct.pack("<QIHBBBB6x", 0, 2, 2, 2, 1, 0, 0))
    text = b"\x00" * 32
    sections = [
        (".text", se.SHF_ALLOC | se.SHF_EXECINSTR, text),
        (".rodata", se.SHF_ALLOC, rodata),
        (".rodata.str1.1", se.SHF_ALLOC | se.SHF_MERGE | se.SHF_STRINGS, strings),
        (".data", se.SHF_ALLOC | se.SHF_WRITE, comb),
    ]
    symbols = [
        ("limits_a", ".rodata", 0, 8, se.STT_OBJECT, se.STB_LOCAL),
        ("limits_b", ".rodata", 8, 8, se.STT_OBJECT, se.STB_LOCAL),
        ("example_combination", ".data", 0, 48, se.STT_OBJECT, se.STB_LOCAL),
        ("first_func", ".text", 0, 16, se.STT_FUNC, se.STB_GLOBAL),
        ("second_func", ".text", 16, 16, se.STT_FUNC, se.STB_GLOBAL),
    ]
    relocations = [
        (".data", 0, ".rodata", 0),
        (".data", 24, "limits_b", 0),           # via a named symbol
        (".text", 20, ".rodata.str1.1", 1),     # second_func uses the string
    ]
    path = tmp_path / "synthetic.ko"
    path.write_bytes(se.build(sections, symbols, relocations))
    return str(path)


def test_iface_combination_decoding(tmp_path):
    ko = make_module(tmp_path)
    combos = run_json(elf_object_inspect, [ko, "iface-comb", "example_combination"])
    assert [c["num_different_channels"] for c in combos] == [1, 2]
    assert combos[0]["limits_symbol"] == "limits_a"
    assert combos[0]["limits"][0] == {"max": 3, "types_mask": 4, "types": ["STATION"]}
    assert combos[0]["limits"][1]["types"] == ["ADHOC", "AP"]
    assert combos[1]["limits_symbol"] == "limits_b"
    assert combos[1]["limits"][1]["types"] == ["MONITOR"]
    assert combos[1]["beacon_int_infra_match"] is True


def test_symbol_dump_includes_relocations(tmp_path):
    ko = make_module(tmp_path)
    syms = run_json(elf_object_inspect, [ko, "symbols", "^example_"])
    assert len(syms) == 1
    targets = [(r["at"], r["target"]) for r in syms[0]["relocations"]]
    assert targets == [(0, ".rodata"), (24, "limits_b")]


def test_string_xref(tmp_path):
    ko = make_module(tmp_path)
    hits = run_json(elf_object_inspect, [ko, "xref", "concurrency"])
    assert hits[0]["string"] == "example: concurrency enabled"
    assert hits[0]["referenced_by"] == ["second_func+0x4"]


# --- verity_metadata ---------------------------------------------------------

def make_ext4_image(blocks=16, block_size=4096, trailing=b""):
    img = bytearray(blocks * block_size)
    sb = 1024  # superblock offset
    struct.pack_into("<I", img, sb + 0x04, blocks)
    struct.pack_into("<I", img, sb + 0x18, 2)  # 1024 << 2 = 4096
    struct.pack_into("<H", img, sb + 0x38, 0xEF53)
    return bytes(img) + trailing


def metadata_block(table, magic=0xB001B001):
    blk = bytearray(4096)
    struct.pack_into("<II", blk, 0, magic, 0)
    blk[8:264] = b"\x01" * 256
    struct.pack_into("<I", blk, 264, len(table))
    blk[268:268 + len(table)] = table.encode()
    return bytes(blk)


def test_verity_metadata_scan(tmp_path):
    table = ("1 /dev/block/by-name/example /dev/block/by-name/example 4096 4096 "
             "16 16 sha256 " + "ab" * 32 + " " + "cd" * 32)
    image = make_ext4_image(trailing=b"\0" * 8192 + metadata_block(table))
    path = tmp_path / "example.img"
    path.write_bytes(image)
    result = run_json(verity_metadata, [str(path)])
    assert result["ext4_filesystem_bytes"] == 16 * 4096
    assert result["trailing_bytes"] == 3 * 4096
    meta = result["metadata"][0]
    assert meta["state"] == "enabled" and meta["signature_present"]
    assert meta["table"]["num_data_blocks"] == 16
    assert meta["table"]["algorithm"] == "sha256"


def test_verity_disabled_magic(tmp_path):
    image = make_ext4_image(trailing=metadata_block("1 a b 4096 4096 1 1 sha256 00 00",
                                                    magic=0x46464F56))
    path = tmp_path / "off.img"
    path.write_bytes(image)
    assert run_json(verity_metadata, [str(path)])["metadata"][0]["state"] == "disabled"


# --- ota_signature -----------------------------------------------------------

openssl = shutil.which("openssl")


def _openssl(*args, **kw):
    subprocess.run([openssl, *args], check=True, capture_output=True, **kw)


@pytest.fixture()
def signing_key(tmp_path):
    if not openssl:
        pytest.skip("openssl not available")
    key, cert = tmp_path / "key.pem", tmp_path / "cert.pem"
    _openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key),
             "-out", str(cert), "-days", "1", "-subj", "/CN=synthetic-test-key")
    return key, cert


def make_signed_zip(tmp_path, key, cert, name="package.zip"):
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w") as zf:
        zf.writestr("payload.txt", "synthetic payload\n")
    data = raw.getvalue()
    assert data[-22:-18] == b"PK\x05\x06" and data[-2:] == b"\0\0"
    signed = data[:-2]
    content = tmp_path / (name + ".content")
    content.write_bytes(signed)
    sig = tmp_path / (name + ".sig")
    _openssl("cms", "-sign", "-binary", "-noattr", "-md", "sha256", "-outform", "DER",
             "-in", str(content), "-signer", str(cert), "-inkey", str(key),
             "-out", str(sig))
    signature = sig.read_bytes()
    comment_size = len(signature) + 6
    footer = struct.pack("<HHH", comment_size, 0xFFFF, comment_size)
    package = tmp_path / name
    package.write_bytes(signed + struct.pack("<H", comment_size) + signature + footer)
    return package


def test_ota_signature_valid(tmp_path, signing_key):
    key, cert = signing_key
    package = make_signed_zip(tmp_path, key, cert)
    with zipfile.ZipFile(package) as zf:  # still a readable archive
        assert zf.read("payload.txt") == b"synthetic payload\n"
    assert ota_signature.verify(str(package), str(cert))["valid"] is True


def test_ota_signature_wrong_cert_and_tamper(tmp_path, signing_key):
    key, cert = signing_key
    package = make_signed_zip(tmp_path, key, cert)
    other_key, other_cert = tmp_path / "k2.pem", tmp_path / "c2.pem"
    _openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(other_key),
             "-out", str(other_cert), "-days", "1", "-subj", "/CN=other")
    assert ota_signature.verify(str(package), str(other_cert))["valid"] is False
    data = bytearray(package.read_bytes())
    data[40] ^= 0xFF
    package.write_bytes(bytes(data))
    assert ota_signature.verify(str(package), str(cert))["valid"] is False


def test_ota_footer_missing():
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w") as zf:
        zf.writestr("a", "b")
    with pytest.raises(ota_signature.FooterError):
        ota_signature.split_signed_package(raw.getvalue())


# --- c_struct_fnptr ----------------------------------------------------------

HEADER_A = """
typedef struct {
    /* first */
    int (*init)(void *handle);
    int (*cleanup)(void *handle);
    int (*set_mode)(void *handle, int mode);
} example_fn;
"""

HEADER_B = """
typedef struct {
    int (*init)(void *handle);
    int (*cleanup)(void *handle);
#ifdef VENDOR_EXTENSION
    int (*vendor_extra)(void *handle, const char *name); // inserted
#endif
    int (*set_mode)(void *handle, int mode);
} example_fn;
"""


def test_fn_table_compare(tmp_path):
    a, b = tmp_path / "a.h", tmp_path / "b.h"
    a.write_text(HEADER_A)
    b.write_text(HEADER_B)
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = c_struct_fnptr.main(["example_fn", str(a), str(b)])
    result = json.loads(buf.getvalue())
    assert rc == 1 and result["abi_compatible"] is False
    assert result["a"]["count"] == 3 and result["b"]["count"] == 4
    assert result["differences"][0] == {"index": 2, "a": "set_mode", "b": "vendor_extra"}
    assert result["b"]["warnings"] == ["#endif", "#ifdef VENDOR_EXTENSION"]


# --- adb_readonly_inventory --------------------------------------------------

def test_inventory_commands_are_read_only():
    forbidden = ("setprop", "settings put", "reboot", "dd ", " rm ", "svc ", ">",
                 "pm install", "am ", "cmd ", "mount -o", "chmod", "chown")
    for cmd in adb_readonly_inventory.ALLOWLIST.values():
        assert not any(f in " %s " % cmd.replace("2>&1", "") for f in forbidden), cmd


def test_inventory_redaction():
    text = ("[ro.serialno]: [ABC123]\n[ro.build.version.release]: [10]\n"
            "link/ether 02:11:22:33:44:55 brd ff:ff:ff:ff:ff:ff")
    out = adb_readonly_inventory.redact("getprop", text)
    assert "ABC123" not in out and "[ro.build.version.release]: [10]" in out
    assert "02:11:22" not in out


def test_inventory_refuses_repository_output(tmp_path):
    (tmp_path / ".git").mkdir()
    with pytest.raises(SystemExit):
        adb_readonly_inventory.main(["--out", str(tmp_path / "out"), "--dry-run"])
