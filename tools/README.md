# Tools

Reusable analysis tools. All of them only read their inputs. None of them writes to a device. Tests use synthetic fixtures generated at test time.

| Tool | Purpose | Scope and limits |
|---|---|---|
| `elf_object_inspect.py` | Inspect relocatable ELF objects such as kernel modules. Dump symbols with resolved relocations (`symbols`), find functions that reference a string (`xref`), and decode cfg80211 interface combination tables (`iface-comb`) | ELF64 little-endian `ET_REL` with RELA only; other inputs are rejected. `iface-comb` needs an explicit kernel `--layout` and supports AArch64 and x86-64 absolute relocations. `xref` coverage is partial: an empty result does not prove a string is unused |
| `verity_metadata.py` | Find and decode Verified Boot 1.0 dm-verity metadata appended to a partition image | Reports image markers only. It does not verify the signature and cannot show runtime enforcement. Malformed values are reported as errors, not decoded |
| `ota_signature.py` | Check the whole-file signature of a signed non-A/B OTA ZIP against a certificate (uses `openssl cms`) | Cryptographic check only. Acceptance by a target recovery (trusted keys, algorithms, metadata, anti-rollback) is a separate question. The package is streamed, not loaded into memory |
| `c_struct_fnptr.py` | Compare the order of function-pointer slot names of a C struct across two headers | Textual slot-name comparison, **not** an ABI compatibility check. Conditional fields, data members, and multiple declarators give `indeterminate` |
| `adb_readonly_inventory.py` | Collect a read-only device inventory over ADB from a fixed command allowlist | Writes only to a private (0700/0600) directory outside any git repository. Redaction is partial; the output is never safe to publish |
| `connectivity_probe.py` | Run parameterized, read-only connectivity checks (TCP, DNS, HTTP without redirects, file content) from a JSON configuration | Observes only. Hosts, URLs, and interface names come from local configuration. Output contains network details and stays local |
| `recovery_ladder.py` | Decide the next recovery action from probe results, with thresholds, cooldowns, per-step budgets, and owner escalation | Decides only; the owner's wrapper executes. Exhausted budgets escalate instead of skipping to a more disruptive step. Disabled steps (for example a reboot) are never chosen |
| `battery_monitor.py` | Parse `dumpsys battery` samples and summarize them against owner-chosen thresholds | Reads text only. No threshold defaults. Flags simulated (`UPDATES STOPPED`) samples and sampling gaps |

Each tool documents its exit statuses in its module docstring. In general, 0 means success, 1 means a negative or error result in the data, and 2 means unusable input, an unsupported format, or an indeterminate result.

Example configurations for the operation tools are in `examples/`. They contain only placeholders, reserved names, and documentation address ranges.

## Setup

```
python3 -m venv .venv
.venv/bin/pip install -r tools/requirements.txt
.venv/bin/python -m pytest tools/tests
```

`ota_signature.py` and its tests need the `openssl` command line tool. Locally, the OpenSSL tests are skipped if `openssl` is missing. With `REQUIRE_OPENSSL=1`, which CI sets, they fail instead.

## Continuous integration

`.github/workflows/tools-tests.yml` runs the synthetic test suite on Ubuntu with Python 3.10 and 3.13. It uses the pinned dependencies in `tools/requirements.txt` and actions pinned to commit SHAs. The OpenSSL signature tests are mandatory in CI. CI never uses real firmware, device data, or network access beyond package installation.

## Handling untrusted inputs

Firmware and extracted files are untrusted. Keep them outside the repository, in their own directory, and run the tools with `python3 -I` so that the interpreter does not import modules from the input directory. Do not commit inputs or outputs. They contain proprietary or device-specific data.
