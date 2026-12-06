#!/usr/bin/env python3
"""Run parameterized, read-only connectivity checks and report JSON.

The checks come from a JSON configuration file, so no host, address, or
interface name is built into the tool. Supported check types:

  tcp   {"host": ..., "port": ...}            TCP connect succeeds
  dns   {"hostname": ...}                     system resolver returns an address
  http  {"url": ..., "expect_status": [...]}  one request, redirects not followed
  file  {"path": ..., "expect": ...}          file exists (and content matches)

Every check accepts "name" (unique, required), "timeout" (seconds) and
"required" (default true; a failed optional check is reported but does not
fail the run). See tools/examples/connectivity-checks.example.json.

The probe only observes. It opens outbound connections and reads files; it
never changes device or network state. It runs anywhere Python 3 runs (a
host, or an on-device Python environment). Results may contain
device-specific details and belong in private local storage.

Exit status: 0 all required checks passed, 1 a required check failed,
2 invalid configuration.
"""

import argparse
import http.client
import json
import socket
import ssl
import sys
import time
import urllib.parse

TYPES = {"tcp": ("host", "port"), "dns": ("hostname",), "http": ("url",), "file": ("path",)}
DEFAULT_TIMEOUT = 5.0
MAX_FILE_BYTES = 4096


class ConfigError(ValueError):
    pass


def load_config(data):
    if not isinstance(data, dict) or not isinstance(data.get("checks"), list):
        raise ConfigError("configuration must be an object with a 'checks' list")
    defaults = data.get("defaults", {})
    names = set()
    checks = []
    for i, raw in enumerate(data["checks"]):
        if not isinstance(raw, dict):
            raise ConfigError("check %d is not an object" % i)
        check = dict(defaults, **raw)
        name, kind = check.get("name"), check.get("type")
        if not name or not isinstance(name, str):
            raise ConfigError("check %d has no name" % i)
        if name in names:
            raise ConfigError("duplicate check name %r" % name)
        names.add(name)
        if kind not in TYPES:
            raise ConfigError("check %r has unknown type %r" % (name, kind))
        for field in TYPES[kind]:
            if field not in check:
                raise ConfigError("check %r lacks field %r" % (name, field))
        timeout = check.setdefault("timeout", DEFAULT_TIMEOUT)
        if not isinstance(timeout, (int, float)) or timeout <= 0:
            raise ConfigError("check %r has an invalid timeout" % name)
        if kind == "tcp" and not (isinstance(check["port"], int) and 0 < check["port"] < 65536):
            raise ConfigError("check %r has an invalid port" % name)
        if kind == "http":
            scheme = urllib.parse.urlsplit(check["url"]).scheme
            if scheme not in ("http", "https"):
                raise ConfigError("check %r: url must be http or https" % name)
            check.setdefault("expect_status", [200, 204])
            check.setdefault("method", "HEAD")
        check.setdefault("required", True)
        checks.append(check)
    return checks


def check_tcp(c):
    with socket.create_connection((c["host"], c["port"]), timeout=c["timeout"]):
        return True, "connected"


def check_dns(c):
    socket.setdefaulttimeout(c["timeout"])
    try:
        infos = socket.getaddrinfo(c["hostname"], None)
    finally:
        socket.setdefaulttimeout(None)
    return bool(infos), "%d address records" % len({i[4][0] for i in infos})


def check_http(c):
    parts = urllib.parse.urlsplit(c["url"])
    conn_cls = (http.client.HTTPSConnection if parts.scheme == "https"
                else http.client.HTTPConnection)
    kwargs = {"timeout": c["timeout"]}
    if parts.scheme == "https":
        kwargs["context"] = ssl.create_default_context()
    conn = conn_cls(parts.hostname, parts.port, **kwargs)
    try:
        path = parts.path or "/"
        if parts.query:
            path += "?" + parts.query
        conn.request(c["method"], path, headers={"User-Agent": "connectivity-probe"})
        status = conn.getresponse().status
    finally:
        conn.close()
    return status in c["expect_status"], "status %d" % status


def check_file(c):
    with open(c["path"], "rb") as fh:
        content = fh.read(MAX_FILE_BYTES).decode("utf-8", errors="replace").strip()
    if "expect" not in c:
        return True, "exists"
    return content == c["expect"], "content %s" % ("matches" if content == c["expect"]
                                                    else "differs")


RUNNERS = {"tcp": check_tcp, "dns": check_dns, "http": check_http, "file": check_file}


def run_checks(checks):
    results = []
    for c in checks:
        start = time.monotonic()
        try:
            ok, detail = RUNNERS[c["type"]](c)
        except (OSError, http.client.HTTPException, ssl.SSLError, ValueError) as exc:
            ok, detail = False, "%s: %s" % (type(exc).__name__, exc)
        results.append({"name": c["name"], "type": c["type"], "required": c["required"],
                        "ok": ok, "detail": detail,
                        "elapsed_ms": round((time.monotonic() - start) * 1000)})
    return {"timestamp": int(time.time()),
            "ok": all(r["ok"] for r in results if r["required"]),
            "failed_required": [r["name"] for r in results if r["required"] and not r["ok"]],
            "failed_optional": [r["name"] for r in results if not r["required"] and not r["ok"]],
            "checks": results}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("config", help="JSON file with the checks to run")
    p.add_argument("--only", nargs="*", help="run only these check names")
    args = p.parse_args(argv)
    try:
        with open(args.config, encoding="utf-8") as fh:
            checks = load_config(json.load(fh))
        if args.only:
            unknown = set(args.only) - {c["name"] for c in checks}
            if unknown:
                raise ConfigError("unknown check names: %s" % ", ".join(sorted(unknown)))
            checks = [c for c in checks if c["name"] in args.only]
    except (OSError, ValueError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    result = run_checks(checks)
    json.dump(result, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
