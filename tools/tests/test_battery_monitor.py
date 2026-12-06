"""Tests for battery_monitor. Dumpsys text is synthetic."""

import io
import json

import pytest

import battery_monitor as bm
from helpers import run_tool

DUMPSYS = """Current Battery Service state:
  AC powered: false
  USB powered: true
  Wireless powered: false
  Max charging current: 500000
  Max charging voltage: 5000000
  Charge counter: 1000000
  status: 2
  health: 2
  present: true
  level: 87
  scale: 100
  voltage: 4123
  temperature: 312
  technology: Li-ion
"""


def test_parse_dumpsys():
    sample = bm.parse_dumpsys(DUMPSYS, timestamp=100)
    assert sample == {"timestamp": 100, "percent": 87.0, "status": "charging",
                      "health": "good", "plugged": ["usb"], "present": True,
                      "temperature_c": 31.2, "voltage_mv": 4123, "updates_stopped": False}


def test_parse_flags_simulated_values_and_unknown_fields():
    text = DUMPSYS.replace("Current Battery Service state:\n",
                           "Current Battery Service state:\n  (UPDATES STOPPED -- use 'reset' "
                           "to restart)\n").replace("status: 2", "status: 99")
    sample = bm.parse_dumpsys(text, 1)
    assert sample["updates_stopped"] is True and sample["status"] is None


def test_parse_rejects_other_text():
    with pytest.raises(ValueError):
        bm.parse_dumpsys("hello")


def test_parse_cli_reads_stdin(monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO(DUMPSYS))
    rc, sample = run_tool(bm, ["parse", "--timestamp", "5"])
    assert rc == 0 and sample["timestamp"] == 5 and sample["percent"] == 87.0


def sample(ts, percent, temp, health="good", plugged=("usb",)):
    return {"timestamp": ts, "percent": percent, "temperature_c": temp, "status": "charging",
            "health": health, "plugged": list(plugged), "updates_stopped": False}


def write_log(tmp_path, samples):
    path = tmp_path / "battery.jsonl"
    path.write_text("".join(json.dumps(s) + "\n" for s in samples))
    return str(path)


def test_summary_without_violations(tmp_path):
    log = write_log(tmp_path, [sample(t * 60, 80, 30.0) for t in range(10)])
    rc, result = run_tool(bm, ["summarize", log, "--max-temp-c", "40", "--min-percent", "20",
                               "--expected-interval-s", "60"])
    assert rc == 0 and result["violations"] == [] and result["gaps"] == []
    assert result["span_s"] == 540 and result["temperature_c"]["max"] == 30.0


def test_summary_reports_violations(tmp_path):
    samples = [sample(0, 100, 30.0), sample(60, 100, 44.5), sample(600, 100, 35.0),
               sample(660, 15, 30.0, health="overheat", plugged=())]
    log = write_log(tmp_path, samples)
    rc, result = run_tool(bm, ["summarize", log, "--max-temp-c", "40", "--min-percent", "20",
                               "--high-percent", "95", "--max-high-fraction", "0.5",
                               "--expected-interval-s", "60"])
    assert rc == 1
    text = " | ".join(result["violations"])
    for fragment in ("temperature above 40.0 C in 1", "charge below 20.0%",
                     "75% of samples at or above 95.0%", "overheat", "1 sampling gaps"):
        assert fragment in text
    assert result["unplugged_samples"] == 1


def test_summary_rejects_empty_log(tmp_path):
    rc, _ = run_tool(bm, ["summarize", write_log(tmp_path, [])])
    assert rc == 2
