"""Tests for adb_readonly_inventory. No device or adb binary is used."""

import os
import stat

import pytest

import adb_readonly_inventory as inv


def fake_runner(results):
    """Return a runner that answers by allowlist name; default success."""
    calls = []

    def run(cmd):
        calls.append(cmd)
        name = next(k for k, v in inv.ALLOWLIST.items() if v == cmd[-1])
        return results.get(name, (0, "output of %s\n" % name))
    run.calls = calls
    return run


def test_inventory_commands_are_read_only():
    forbidden = ("setprop", "settings put", "reboot", "dd ", " rm ", "svc ", ">",
                 "pm install", "am ", "cmd ", "mount -o", "chmod", "chown")
    for cmd in inv.ALLOWLIST.values():
        assert not any(f in " %s " % cmd.replace("2>&1", "") for f in forbidden), cmd


def test_redaction_is_partial():
    text = ("[ro.serialno]: [ABC123]\n[ro.build.version.release]: [10]\n"
            "link/ether 02:11:22:33:44:55 brd ff:ff:ff:ff:ff:ff\n"
            "inet 198.51.100.7/24\n")
    out = inv.redact("getprop", text)
    assert "ABC123" not in out and "02:11:22" not in out
    assert "[ro.build.version.release]: [10]" in out
    assert "198.51.100.7" in out  # documented limitation: addresses are kept
    assert "partial" in inv.__doc__ and "never safe to publish" in inv.__doc__


def test_successful_run_writes_private_files(tmp_path):
    out = tmp_path / "inventory"
    runner = fake_runner({})
    assert inv.main(["--out", str(out), "--only", "uname", "id"], runner=runner) == 0
    assert stat.S_IMODE(os.stat(out).st_mode) == 0o700
    for name in ("uname", "id"):
        assert stat.S_IMODE(os.stat(out / (name + ".txt")).st_mode) == 0o600
    assert (out / "uname.txt").read_text() == "output of uname\n"
    assert runner.calls[0][:2] == ["adb", "shell"]


def test_serial_is_passed(tmp_path):
    runner = fake_runner({})
    inv.main(["--out", str(tmp_path / "o"), "--serial", "emulator-5554", "--only", "id"],
             runner=runner)
    assert runner.calls[0][:4] == ["adb", "-s", "emulator-5554", "shell"]


def test_failed_command_gives_nonzero_status(tmp_path, capsys):
    runner = fake_runner({"id": (1, "permission denied\n")})
    rc = inv.main(["--out", str(tmp_path / "o"), "--only", "uname", "id"], runner=runner)
    assert rc == 1
    assert "1 of 2 commands failed" in capsys.readouterr().err
    assert (tmp_path / "o" / "id.txt").read_text() == "permission denied\n"


def test_adb_missing_gives_nonzero_status(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    assert inv.main(["--out", str(tmp_path / "o"), "--only", "id"]) == 1
    assert "failed to start adb" in (tmp_path / "o" / "id.txt").read_text()


@pytest.mark.parametrize("kind", ["dir", "file", "symlink"])
def test_refuses_output_inside_repository(tmp_path, kind):
    repo = tmp_path / "repo"
    repo.mkdir()
    git = repo / ".git"
    if kind == "dir":
        git.mkdir()
    elif kind == "file":  # linked worktree or submodule
        git.write_text("gitdir: ../elsewhere\n")
    else:
        git.symlink_to(tmp_path / "missing")
    with pytest.raises(SystemExit) as exc:
        inv.main(["--out", str(repo / "sub" / "out"), "--dry-run"])
    assert exc.value.code == 2


def test_refuses_symlink_into_repository(tmp_path):
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    link = tmp_path / "innocent"
    link.symlink_to(repo)
    with pytest.raises(SystemExit):
        inv.main(["--out", str(link / "out")], runner=fake_runner({}))
    assert not (repo / "out").exists()


def test_output_file_symlink_is_replaced_not_followed(tmp_path):
    out = tmp_path / "o"
    out.mkdir(mode=0o700)
    victim = tmp_path / "victim.txt"
    victim.write_text("keep\n")
    (out / "id.txt").symlink_to(victim)
    assert inv.main(["--out", str(out), "--only", "id"], runner=fake_runner({})) == 0
    assert victim.read_text() == "keep\n"
    assert not (out / "id.txt").is_symlink()
    assert (out / "id.txt").read_text() == "output of id\n"


def test_refuses_shared_output_directory(tmp_path):
    out = tmp_path / "o"
    out.mkdir()
    os.chmod(out, 0o755)
    with pytest.raises(SystemExit):
        inv.main(["--out", str(out), "--only", "id"], runner=fake_runner({}))
    assert not (out / "id.txt").exists()


def test_dry_run_writes_nothing(tmp_path, capsys):
    out = tmp_path / "o"
    assert inv.main(["--out", str(out), "--dry-run", "--only", "id"]) == 0
    assert not out.exists()
    assert capsys.readouterr().out.strip() == "adb shell id"
