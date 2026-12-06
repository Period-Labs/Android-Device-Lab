#!/usr/bin/env python3
"""Check the whole-file signature of a signed Android OTA package.

Non-A/B recovery verifies OTA packages using a PKCS#7 signature stored in the
ZIP archive comment, followed by a 6-byte footer:

  [signature_start: u16][0xFFFF][comment_size: u16]

The signed data is the archive up to, but excluding, the 2-byte comment
length field of the End of Central Directory (EOCD) record. The footer
checks below follow the AOSP reference verifier (bootable/recovery,
install/verifier.cpp in Android 10).

What this tool establishes: whether the signature over the package is a
valid signature by the key in the supplied certificate. OpenSSL performs the
cryptographic check. Certificate chain validation is skipped because release
keys are normally self-signed, so the result is only as meaningful as the
choice of certificate (use the one the device trusts, for example from
/system/etc/security/otacerts.zip, obtained read-only).

What it does not establish: that a given recovery will accept or install
the package. A recovery also applies its own policy: which keys it trusts,
which key and digest types its version supports, package metadata
(device and build preconditions, timestamps, anti-rollback), the updater
and its compatibility checks, and the package type (A/B payloads are
verified differently). Report the two as separate results.

The package is streamed; only the tail (at most 64 KiB + 22 bytes) is held
in memory. Exit status: 0 signature verified, 1 not verified, 2 malformed
package or tool error.
"""

import argparse
import io
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile

EOCD_MAGIC = b"PK\x05\x06"
EOCD_SIZE = 22
FOOTER_SIZE = 6
CHUNK_SIZE = 1 << 20
SCOPE = ("cryptographic signature check against the supplied certificate only; "
         "acceptance by a target recovery (trusted keys, supported algorithms, "
         "metadata preconditions, anti-rollback, updater compatibility) is not checked")


class FooterError(ValueError):
    pass


def locate_signature(fh, length=None):
    """Validate the footer and EOCD of an open package.

    Returns (signed_length, signature_der). Raises FooterError for malformed
    or unsigned packages.
    """
    if length is None:
        length = fh.seek(0, os.SEEK_END)
    if length < EOCD_SIZE + FOOTER_SIZE:
        raise FooterError("file too small")
    fh.seek(length - FOOTER_SIZE)
    footer = fh.read(FOOTER_SIZE)
    if len(footer) != FOOTER_SIZE:
        raise FooterError("short read of footer")
    sig_start, marker, comment_size = struct.unpack("<HHH", footer)
    if marker != 0xFFFF:
        raise FooterError("no whole-file signature footer (marker != 0xFFFF)")
    if sig_start > comment_size:
        raise FooterError("signature_start %d exceeds comment size %d"
                          % (sig_start, comment_size))
    if sig_start <= FOOTER_SIZE:
        raise FooterError("signature_start %d leaves no room for a signature" % sig_start)
    eocd_size = comment_size + EOCD_SIZE
    if length < eocd_size:
        raise FooterError("comment size %d exceeds the file" % comment_size)
    fh.seek(length - eocd_size)
    eocd = fh.read(eocd_size)
    if len(eocd) != eocd_size:
        raise FooterError("short read of EOCD")
    if eocd[:4] != EOCD_MAGIC:
        raise FooterError("End of Central Directory not found where expected")
    if struct.unpack_from("<H", eocd, 20)[0] != comment_size:
        raise FooterError("EOCD comment length does not match footer")
    # A second EOCD signature inside the record or comment could make
    # parsers disagree about the archive layout; the reference verifier
    # rejects such packages, so do the same.
    if EOCD_MAGIC in eocd[4:]:
        raise FooterError("unexpected EOCD signature inside the comment")
    signed_length = length - comment_size - 2
    signature = eocd[eocd_size - sig_start:eocd_size - FOOTER_SIZE]
    return signed_length, signature


def split_signed_package(data):
    """Bytes convenience wrapper around locate_signature (for small inputs)."""
    signed_length, signature = locate_signature(io.BytesIO(data), len(data))
    return data[:signed_length], signature


def _stream(fh, dest, length, chunk_size):
    fh.seek(0)
    remaining = length
    while remaining:
        chunk = fh.read(min(chunk_size, remaining))
        if not chunk:
            raise FooterError("file shrank while reading")
        dest.write(chunk)
        remaining -= len(chunk)


def verify(package, certificate, openssl="openssl", chunk_size=CHUNK_SIZE):
    """Return a result dict. Raises FooterError for malformed packages."""
    if shutil.which(openssl) is None:
        raise RuntimeError("openssl not found: %s" % openssl)
    with open(package, "rb") as fh, tempfile.TemporaryDirectory() as tmp:
        signed_length, signature = locate_signature(fh)
        sig = os.path.join(tmp, "signature.der")
        with open(sig, "wb") as out:
            out.write(signature)
        err_path = os.path.join(tmp, "stderr.txt")
        with open(err_path, "w+") as err:
            # The signed content is streamed to OpenSSL on stdin, so the
            # package is never duplicated in memory or on disk.
            proc = subprocess.Popen(
                [openssl, "cms", "-verify", "-binary", "-inform", "DER", "-in", sig,
                 "-content", "/dev/stdin", "-certfile", certificate, "-nointern",
                 "-noverify", "-out", os.devnull],
                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=err)
            try:
                _stream(fh, proc.stdin, signed_length, chunk_size)
            except BrokenPipeError:
                pass  # OpenSSL stopped reading; its exit status reports why
            finally:
                try:
                    proc.stdin.close()
                except BrokenPipeError:
                    pass
            returncode = proc.wait()
            err.seek(0)
            message = err.read().strip()
    return {"package": os.path.basename(package),
            "signed_bytes": signed_length,
            "signature_bytes": len(signature),
            "signature_verified": returncode == 0,
            "scope": SCOPE,
            "openssl": message}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("package", help="signed OTA .zip")
    p.add_argument("certificate", help="PEM certificate to verify against")
    p.add_argument("--openssl", default="openssl")
    args = p.parse_args(argv)
    try:
        result = verify(args.package, args.certificate, args.openssl)
        status = 0 if result["signature_verified"] else 1
    except (FooterError, RuntimeError, OSError) as exc:
        result = {"package": os.path.basename(args.package), "signature_verified": False,
                  "error": str(exc), "scope": SCOPE}
        status = 2
    json.dump(result, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return status


if __name__ == "__main__":
    sys.exit(main())
