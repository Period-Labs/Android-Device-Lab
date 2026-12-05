#!/usr/bin/env python3
"""Verify the whole-file signature of a signed Android OTA package.

Android recovery verifies OTA packages using a PKCS#7 signature stored in the
ZIP archive comment, followed by a 6-byte footer:

  [signature_start: u16][0xFFFF][comment_size: u16]

The signed data is the archive up to, but excluding, the 2-byte comment
length field of the End of Central Directory record.

Use the certificate from the device itself (for example the PEM files inside
/system/etc/security/otacerts.zip, obtained read-only) to check that a
package was signed by the same key the device trusts. OpenSSL performs the
cryptographic check; certificate chain validation is skipped because release
keys are normally self-signed.
"""

import argparse
import json
import os
import struct
import subprocess
import sys
import tempfile

EOCD_MAGIC = b"PK\x05\x06"
EOCD_SIZE = 22


class FooterError(ValueError):
    pass


def split_signed_package(data):
    """Return (signed_data, signature_der) or raise FooterError."""
    if len(data) < EOCD_SIZE + 6:
        raise FooterError("file too small")
    sig_start, marker, comment_size = struct.unpack("<HHH", data[-6:])
    if marker != 0xFFFF:
        raise FooterError("no whole-file signature footer (marker != 0xFFFF)")
    if sig_start > comment_size:
        raise FooterError("signature_start exceeds comment size")
    eocd = len(data) - comment_size - EOCD_SIZE
    if eocd < 0 or data[eocd:eocd + 4] != EOCD_MAGIC:
        raise FooterError("End of Central Directory not found where expected")
    if struct.unpack_from("<H", data, eocd + 20)[0] != comment_size:
        raise FooterError("EOCD comment length does not match footer")
    # A second EOCD signature inside the comment could be used to confuse
    # parsers; recovery rejects such packages, so do the same.
    if EOCD_MAGIC in data[eocd + 4:]:
        raise FooterError("unexpected EOCD signature inside the comment")
    signed = data[:len(data) - comment_size - 2]
    signature = data[len(data) - sig_start:len(data) - 6]
    return signed, signature


def verify(package, certificate, openssl="openssl"):
    with open(package, "rb") as fh:
        data = fh.read()
    signed, signature = split_signed_package(data)
    with tempfile.TemporaryDirectory() as tmp:
        content = os.path.join(tmp, "content.bin")
        sig = os.path.join(tmp, "signature.der")
        with open(content, "wb") as fh:
            fh.write(signed)
        with open(sig, "wb") as fh:
            fh.write(signature)
        proc = subprocess.run(
            [openssl, "cms", "-verify", "-binary", "-inform", "DER", "-in", sig,
             "-content", content, "-certfile", certificate, "-nointern",
             "-noverify", "-out", os.devnull],
            capture_output=True, text=True)
    return {"package": os.path.basename(package),
            "signed_bytes": len(signed),
            "signature_bytes": len(signature),
            "valid": proc.returncode == 0,
            "openssl": (proc.stderr or proc.stdout).strip()}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("package", help="signed OTA .zip")
    p.add_argument("certificate", help="PEM certificate trusted by the device")
    p.add_argument("--openssl", default="openssl")
    args = p.parse_args(argv)
    try:
        result = verify(args.package, args.certificate, args.openssl)
    except FooterError as exc:
        result = {"package": os.path.basename(args.package), "valid": False,
                  "error": str(exc)}
    json.dump(result, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0 if result.get("valid") else 1


if __name__ == "__main__":
    sys.exit(main())
