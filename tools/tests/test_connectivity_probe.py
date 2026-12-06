"""Tests for connectivity_probe. Only loopback servers are used."""

import http.server
import json
import os
import socket
import threading

import pytest

import connectivity_probe as cp
from helpers import run_tool

EXAMPLES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "examples")


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_HEAD(self):
        code = {"/ok": 204, "/redirect": 302}.get(self.path, 404)
        self.send_response(code)
        if code == 302:
            self.send_header("Location", "http://127.0.0.1:1/elsewhere")
        self.end_headers()

    do_GET = do_HEAD

    def log_message(self, *args):
        pass


@pytest.fixture(scope="module")
def http_port():
    server = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_address[1]
    server.shutdown()


def closed_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def write_config(tmp_path, checks, **extra):
    path = tmp_path / "checks.json"
    path.write_text(json.dumps(dict(extra, checks=checks)))
    return str(path)


def test_all_checks_pass(tmp_path, http_port):
    state = tmp_path / "operstate"
    state.write_text("up\n")
    config = write_config(tmp_path, [
        {"name": "tcp", "type": "tcp", "host": "127.0.0.1", "port": http_port},
        {"name": "dns", "type": "dns", "hostname": "localhost"},
        {"name": "http", "type": "http", "url": "http://127.0.0.1:%d/ok" % http_port},
        {"name": "link", "type": "file", "path": str(state), "expect": "up"},
    ], defaults={"timeout": 2})
    rc, result = run_tool(cp, [config])
    assert rc == 0 and result["ok"] is True
    assert [c["ok"] for c in result["checks"]] == [True] * 4
    assert result["checks"][2]["detail"] == "status 204"


def test_redirect_is_not_followed(tmp_path, http_port):
    config = write_config(tmp_path, [
        {"name": "portal", "type": "http", "url": "http://127.0.0.1:%d/redirect" % http_port}])
    rc, result = run_tool(cp, [config])
    assert rc == 1 and result["failed_required"] == ["portal"]
    assert result["checks"][0]["detail"] == "status 302"


def test_failures_and_optional_checks(tmp_path):
    state = tmp_path / "operstate"
    state.write_text("down\n")
    config = write_config(tmp_path, [
        {"name": "closed", "type": "tcp", "host": "127.0.0.1", "port": closed_port(),
         "timeout": 1, "required": False},
        {"name": "link", "type": "file", "path": str(state), "expect": "up"},
        {"name": "missing", "type": "file", "path": str(tmp_path / "nope"), "required": False},
    ])
    rc, result = run_tool(cp, [config])
    assert rc == 1
    assert result["failed_required"] == ["link"]
    assert result["failed_optional"] == ["closed", "missing"]


def test_optional_failure_does_not_fail_run(tmp_path):
    config = write_config(tmp_path, [
        {"name": "closed", "type": "tcp", "host": "127.0.0.1", "port": closed_port(),
         "timeout": 1, "required": False}])
    rc, result = run_tool(cp, [config])
    assert rc == 0 and result["ok"] is True


@pytest.mark.parametrize("checks,message", [
    ([{"type": "tcp", "host": "h", "port": 1}], "no name"),
    ([{"name": "a", "type": "ping", "host": "h"}], "unknown type"),
    ([{"name": "a", "type": "tcp", "host": "h"}], "lacks field"),
    ([{"name": "a", "type": "tcp", "host": "h", "port": 70000}], "invalid port"),
    ([{"name": "a", "type": "dns", "hostname": "h", "timeout": 0}], "invalid timeout"),
    ([{"name": "a", "type": "http", "url": "ftp://h/"}], "http or https"),
    ([{"name": "a", "type": "dns", "hostname": "h"}] * 2, "duplicate"),
])
def test_invalid_configuration(tmp_path, capsys, checks, message):
    rc, _ = run_tool(cp, [write_config(tmp_path, checks)])
    assert rc == 2 and message in capsys.readouterr().err


def test_only_selects_checks(tmp_path, capsys):
    config = write_config(tmp_path, [{"name": "a", "type": "dns", "hostname": "localhost"},
                                     {"name": "b", "type": "tcp", "host": "127.0.0.1",
                                      "port": closed_port(), "timeout": 1}])
    rc, result = run_tool(cp, [config, "--only", "a"])
    assert rc == 0 and [c["name"] for c in result["checks"]] == ["a"]
    rc, _ = run_tool(cp, [config, "--only", "zzz"])
    assert rc == 2 and "unknown check names" in capsys.readouterr().err


def test_example_configuration_is_valid():
    with open(os.path.join(EXAMPLES, "connectivity-checks.example.json")) as fh:
        checks = cp.load_config(json.load(fh))
    assert len(checks) == 6
