# Tools

Reusable analysis tools. All of them read their inputs only. None of them writes to a device. Tests use synthetic fixtures generated at test time.

| Tool | Purpose |
|---|---|
| `elf_object_inspect.py` | Inspect relocatable ELF objects such as kernel modules. Dump symbols with resolved relocations (`symbols`), find functions that reference a string (`xref`), and decode cfg80211 interface combination tables (`iface-comb`) |
| `verity_metadata.py` | Find and decode Verified Boot 1.0 dm-verity metadata appended to a partition image |
| `ota_signature.py` | Verify the whole-file signature of a signed OTA ZIP against a certificate (uses `openssl cms`) |
| `c_struct_fnptr.py` | List and compare function-pointer slots of a C struct across headers to detect HAL ABI mismatches |
| `adb_readonly_inventory.py` | Collect a read-only device inventory over ADB from a fixed command allowlist, with identifier redaction, into a directory outside any repository |

## Setup

```
python3 -m venv .venv
.venv/bin/pip install -r tools/requirements.txt
.venv/bin/python -m pytest tools/tests
```

`ota_signature.py` and its tests require the `openssl` command line tool.

## Handling untrusted inputs

Firmware and extracted files are untrusted. Keep them outside the repository, in their own directory, and run the tools with `python3 -I` so that the interpreter does not import modules from the input directory. Do not commit inputs or outputs. They contain proprietary or device-specific data.
