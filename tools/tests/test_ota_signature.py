"""Tests for ota_signature. All keys and packages are generated per test.

The OpenSSL tests are skipped when the `openssl` binary is missing, unless
REQUIRE_OPENSSL=1 is set (as in CI), in which case they fail instead.
"""

import io
import os
import shutil
import struct
import subprocess
import zipfile

import pytest

import ota_signature
from helpers import run_tool

openssl = shutil.which("openssl")


def _openssl(*args):
    subprocess.run([openssl, *args], check=True, capture_output=True)


def _new_key(tmp_path, name):
    key, cert = tmp_path / (name + ".key.pem"), tmp_path / (name + ".cert.pem")
    _openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key),
             "-out", str(cert), "-days", "1", "-subj", "/CN=synthetic-" + name)
    return key, cert


@pytest.fixture()
def signing_key(tmp_path):
    if not openssl:
        if os.environ.get("REQUIRE_OPENSSL") == "1":
            pytest.fail("openssl is required but not available")
        pytest.skip("openssl not available")
    return _new_key(tmp_path, "test")


def unsigned_zip(payload=b"synthetic payload\n"):
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w") as zf:
        zf.writestr("payload.bin", payload)
    data = raw.getvalue()
    assert data[-22:-18] == b"PK\x05\x06" and data[-2:] == b"\0\0"
    return data


def make_signed_zip(tmp_path, key, cert, payload=b"synthetic payload\n"):
    signed = unsigned_zip(payload)[:-2]
    content = tmp_path / "content.bin"
    content.write_bytes(signed)
    sig = tmp_path / "signature.der"
    _openssl("cms", "-sign", "-binary", "-noattr", "-md", "sha256", "-outform", "DER",
             "-in", str(content), "-signer", str(cert), "-inkey", str(key), "-out", str(sig))
    signature = sig.read_bytes()
    comment_size = len(signature) + 6
    footer = struct.pack("<HHH", comment_size, 0xFFFF, comment_size)
    package = tmp_path / "package.zip"
    package.write_bytes(signed + struct.pack("<H", comment_size) + signature + footer)
    return package


def test_signature_verified(tmp_path, signing_key):
    key, cert = signing_key
    package = make_signed_zip(tmp_path, key, cert)
    with zipfile.ZipFile(package) as zf:  # still a readable archive
        assert zf.read("payload.bin") == b"synthetic payload\n"
    rc, result = run_tool(ota_signature, [str(package), str(cert)])
    assert rc == 0 and result["signature_verified"] is True
    assert "not checked" in result["scope"]


def test_streams_multi_chunk_content(tmp_path, signing_key):
    key, cert = signing_key
    payload = os.urandom(300_000)  # stored deflated; random data stays large
    package = make_signed_zip(tmp_path, key, cert, payload)
    result = ota_signature.verify(str(package), str(cert), chunk_size=4096)
    assert result["signature_verified"] is True
    assert result["signed_bytes"] > 300_000


def test_wrong_certificate_and_tampering(tmp_path, signing_key):
    key, cert = signing_key
    package = make_signed_zip(tmp_path, key, cert)
    _, other_cert = _new_key(tmp_path, "other")
    rc, result = run_tool(ota_signature, [str(package), str(other_cert)])
    assert rc == 1 and result["signature_verified"] is False
    data = bytearray(package.read_bytes())
    data[40] ^= 0xFF
    package.write_bytes(bytes(data))
    assert ota_signature.verify(str(package), str(cert))["signature_verified"] is False


def test_missing_openssl_is_an_error(tmp_path):
    package = tmp_path / "p.zip"
    package.write_bytes(b"\0" * 64)
    rc, result = run_tool(ota_signature, [str(package), "cert.pem",
                                          "--openssl", "definitely-not-openssl"])
    assert rc == 2 and "openssl not found" in result["error"]


# --- malformed footers (no OpenSSL needed) -----------------------------------

def with_footer(sig_start, marker, comment_size, comment=None, base=None):
    """Return an archive whose comment is `comment` and ends with the footer."""
    data = base if base is not None else unsigned_zip()
    body = data[:-2]
    if comment is None:
        comment = b"\x30" * (comment_size - 6)
    comment += struct.pack("<HHH", sig_start, marker, comment_size)
    return body + struct.pack("<H", len(comment)) + comment


@pytest.mark.parametrize("data,message", [
    (b"PK", "too small"),
    (unsigned_zip(), "marker"),
    (with_footer(100, 0xFFFF, 50), "exceeds comment size"),
    (with_footer(6, 0xFFFF, 50), "no room"),
    (with_footer(0, 0xFFFF, 50), "no room"),
    (with_footer(20, 0xFFFE, 50), "marker"),
    (b"\0" * 40 + struct.pack("<HHH", 20, 0xFFFF, 60000), "exceeds the file"),
    (b"\0" * 100 + struct.pack("<HHH", 20, 0xFFFF, 50), "End of Central Directory"),
    (with_footer(20, 0xFFFF, 50, comment=b"PK\x05\x06" + b"\x30" * 40), "inside the comment"),
])
def test_malformed_footers(data, message):
    with pytest.raises(ota_signature.FooterError) as exc:
        ota_signature.split_signed_package(data)
    assert message in str(exc.value)


def test_comment_length_mismatch():
    data = bytearray(with_footer(20, 0xFFFF, 50))
    eocd = len(data) - 50 - 22
    struct.pack_into("<H", data, eocd + 20, 49)
    with pytest.raises(ota_signature.FooterError) as exc:
        ota_signature.split_signed_package(bytes(data))
    assert "comment length" in str(exc.value)


def test_malformed_package_exit_status(tmp_path):
    package = tmp_path / "bad.zip"
    package.write_bytes(unsigned_zip())
    rc, result = run_tool(ota_signature, [str(package), "cert.pem"])
    if not openssl:
        assert rc == 2 and "openssl" in result["error"]
    else:
        assert rc == 2 and "marker" in result["error"]


def test_split_returns_signed_range():
    data = with_footer(20, 0xFFFF, 50)
    signed, signature = ota_signature.split_signed_package(data)
    assert signed == data[:len(data) - 50 - 2]
    assert len(signature) == 14 and signature == data[-20:-6]
