#!/usr/bin/env python3
"""Parse battery state samples and summarize them against thresholds.

Subcommands:
  parse      Convert `dumpsys battery` text (from a file or stdin) into one
             JSON line, suitable for appending to a local JSONL log.
  summarize  Read a JSONL log of samples and report ranges, time spent at
             high charge, sampling gaps, and threshold violations.

Collecting the text is up to the operator, for example
`adb shell dumpsys battery` from a host. Both subcommands only read.

The field meanings follow the AOSP reference (Android 10 `BatteryService`
dump and health HAL 1.0 types): temperature is in tenths of a degree
Celsius and voltage in millivolts. Vendors can change the dump, so
unknown or missing fields are reported as null, not guessed.

Exit status: 0 success (and no violations), 1 threshold violations found,
2 unusable input.
"""

import argparse
import json
import re
import statistics
import sys
import time

STATUS = {1: "unknown", 2: "charging", 3: "discharging", 4: "not-charging", 5: "full"}
HEALTH = {1: "unknown", 2: "good", 3: "overheat", 4: "dead", 5: "over-voltage",
          6: "unspecified-failure", 7: "cold"}
LINE = re.compile(r"^\s*([A-Za-z][A-Za-z ]*):\s*(.*?)\s*$")


def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _bool(value):
    return {"true": True, "false": False}.get(value)


def parse_dumpsys(text, timestamp=None):
    if "Current Battery Service state" not in text:
        raise ValueError("not `dumpsys battery` output")
    fields = {}
    for line in text.splitlines():
        m = LINE.match(line)
        if m:
            fields.setdefault(m.group(1).strip().lower(), m.group(2))
    level, scale = _int(fields.get("level")), _int(fields.get("scale"))
    temp, status, health = (_int(fields.get(k)) for k in ("temperature", "status", "health"))
    plugged = [name for name, key in (("ac", "ac powered"), ("usb", "usb powered"),
                                      ("wireless", "wireless powered"))
               if _bool(fields.get(key))]
    return {
        "timestamp": timestamp,
        "percent": round(100 * level / scale, 1) if level is not None and scale else None,
        "status": STATUS.get(status),
        "health": HEALTH.get(health),
        "plugged": plugged,
        "present": _bool(fields.get("present")),
        "temperature_c": temp / 10 if temp is not None else None,
        "voltage_mv": _int(fields.get("voltage")),
        # "dumpsys battery set/unplug" overrides are active: values may be simulated
        "updates_stopped": "UPDATES STOPPED" in text,
    }


def summarize(samples, max_temp_c=None, min_percent=None, high_percent=None,
              max_high_fraction=None, expected_interval_s=None):
    if not samples:
        raise ValueError("no samples")
    samples = sorted(samples, key=lambda s: s.get("timestamp") or 0)
    temps = [s["temperature_c"] for s in samples if s.get("temperature_c") is not None]
    percents = [s["percent"] for s in samples if s.get("percent") is not None]
    times = [s["timestamp"] for s in samples if s.get("timestamp") is not None]
    out = {"samples": len(samples),
           "span_s": times[-1] - times[0] if len(times) > 1 else 0,
           "temperature_c": _range(temps), "percent": _range(percents),
           "status_counts": _counts(s.get("status") for s in samples),
           "health_counts": _counts(s.get("health") for s in samples),
           "unplugged_samples": sum(1 for s in samples if not s.get("plugged")),
           "simulated_samples": sum(1 for s in samples if s.get("updates_stopped")),
           "violations": []}
    v = out["violations"]
    if max_temp_c is not None and temps and max(temps) > max_temp_c:
        v.append("temperature above %.1f C in %d samples"
                 % (max_temp_c, sum(1 for t in temps if t > max_temp_c)))
    if min_percent is not None and percents and min(percents) < min_percent:
        v.append("charge below %.1f%% (minimum %.1f%%)" % (min_percent, min(percents)))
    if high_percent is not None and percents:
        fraction = sum(1 for p in percents if p >= high_percent) / len(percents)
        out["fraction_at_or_above_high_percent"] = round(fraction, 3)
        if max_high_fraction is not None and fraction > max_high_fraction:
            v.append("%.0f%% of samples at or above %.1f%% charge (limit %.0f%%)"
                     % (100 * fraction, high_percent, 100 * max_high_fraction))
    bad_health = {k: n for k, n in out["health_counts"].items() if k not in ("good", None)}
    if bad_health:
        v.append("battery health reported as %s" % ", ".join(sorted(map(str, bad_health))))
    if expected_interval_s:
        gaps = [(a, b) for a, b in zip(times, times[1:]) if b - a > 2 * expected_interval_s]
        out["gaps"] = [{"from": a, "to": b, "seconds": b - a} for a, b in gaps]
        if gaps:
            v.append("%d sampling gaps longer than %d s (outage, reboot, or collector stop)"
                     % (len(gaps), 2 * expected_interval_s))
    return out


def _range(values):
    if not values:
        return None
    return {"min": min(values), "max": max(values),
            "mean": round(statistics.fmean(values), 2)}


def _counts(values):
    counts = {}
    for value in values:
        counts[value] = counts.get(value, 0) + 1
    return counts


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    pa = sub.add_parser("parse")
    pa.add_argument("input", nargs="?", default="-", help="dumpsys text file (default stdin)")
    pa.add_argument("--timestamp", type=int, help="epoch seconds (default: now)")
    su = sub.add_parser("summarize")
    su.add_argument("log", help="JSONL file of parsed samples")
    su.add_argument("--max-temp-c", type=float)
    su.add_argument("--min-percent", type=float)
    su.add_argument("--high-percent", type=float)
    su.add_argument("--max-high-fraction", type=float)
    su.add_argument("--expected-interval-s", type=int)
    args = p.parse_args(argv)
    try:
        if args.cmd == "parse":
            fh = sys.stdin if args.input == "-" else open(args.input, encoding="utf-8")
            with fh:
                text = fh.read()
            ts = int(time.time()) if args.timestamp is None else args.timestamp
            json.dump(parse_dumpsys(text, ts), sys.stdout)
            sys.stdout.write("\n")
            return 0
        with open(args.log, encoding="utf-8") as fh:
            samples = [json.loads(line) for line in fh if line.strip()]
        result = summarize(samples, args.max_temp_c, args.min_percent, args.high_percent,
                           args.max_high_fraction, args.expected_interval_s)
    except (OSError, ValueError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    json.dump(result, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 1 if result["violations"] else 0


if __name__ == "__main__":
    sys.exit(main())
