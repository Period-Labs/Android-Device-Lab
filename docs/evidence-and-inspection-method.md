# Evidence levels and read-only inspection method

This document defines how to analyze an Android device and its firmware without changing the device, and how to grade the resulting claims. It applies to any device and Android version.

## Evidence levels

Tag every finding with one level. Never upgrade a level without new evidence.

| Level | Meaning | Typical sources |
|---|---|---|
| Confirmed | Observed directly in the binary or on the running device | Decoded data structures, disassembly with resolved relocations, `getprop`, `mount`, logcat lines |
| Source-matched | Behavior inferred from source code that is shown to match the shipped binary | Matching log strings, symbol names, function call graphs, and data layouts between source and binary |
| Reference | Behavior of a public reference implementation (for example a pinned AOSP tag or kernel release), read from its source or documentation, **not** checked against the shipped binary | Pinned source links, platform documentation |
| Assumption | Reasoned from indirect evidence | Platform conventions, behavior of similar builds |
| Unverified | Cannot be checked with the current permissions or tools | Requires root, a state change, or a test that has not been approved |

Rules:

- Source code alone is not evidence of shipped behavior. Vendors modify AOSP. A claim read only from reference source is graded **Reference**. It becomes **Source-matched** only after at least two independent matches with the binary, such as log strings and call graph structure.
- Cite reference behavior with a pinned link (a release tag or commit, not a branch head), so that the cited text cannot change later. Documentation pages that are not versioned are cited with the date they were read.
- A missing string or symbol is weak evidence. Code can be reached through function tables, inlined, or compiled out. Searching only by name can miss real call paths (see "Function tables" below).
- Record limitations next to each conclusion, not in a separate section that readers may skip.

## Read-only inspection workflow

1. **Establish identity.** Record the build fingerprint, kernel version, and security patch level. Confirm that each local firmware file comes from the build that is running on the device.
   - Compare hashes of files that the shell user can read (for example configuration files and SELinux policy) with the same files extracted from the image.
   - For files that cannot be read, compare indirect identifiers such as the inode numbers that appear in SELinux audit messages with the inode numbers in the image (`debugfs -R 'stat <path>'`).
2. **Collect runtime state** with a fixed allowlist of read-only commands. See `tools/adb_readonly_inventory.py`. Store the output outside any repository.
3. **Extract firmware locally.**
   - ext4 images can be read without mounting by using `debugfs -R 'dump <path> <out>'`.
   - Block-based OTA payloads (`*.new.dat.br` and `*.transfer.list`) can be converted to raw images.
   - Treat every extracted file as untrusted input. Keep it in its own directory, run interpreters in isolated mode (`python3 -I`), and do not execute it.
4. **Analyze statically.**
   - For relocatable objects such as kernel modules, resolve relocations before you interpret data (`tools/elf_object_inspect.py`).
   - For stripped user-space binaries, check for a `.gnu_debugdata` section. It contains an xz-compressed ELF with a symbol table (MiniDebugInfo) that often restores local function names.
5. **Match against source.** Fetch the source tree that the vendor most likely used (AOSP release branch or the SoC vendor's release tag) and compare it with the binary. See [Source-to-binary matching](#source-to-binary-matching).
6. **Grade and record** each finding with an evidence level and its limitations.

### Operations that require explicit owner approval

Unlocking, flashing, rooting, factory reset, changes to security settings, rebooting, and toggling radios or hotspots all change device state. Plan them as gated steps and get explicit approval first. Commands that only print state, such as `getprop`, `dumpsys`, `logcat -d`, `ls`, `cat` of world-readable files, and `adb pull` of readable files, do not need approval. Their output still contains identifiers and must stay private.

## Static analysis techniques

### Relocatable objects (kernel modules)

Pointers inside data objects of a `.ko` are zero in the file. The real targets are stored in `.rela.*` sections as `(offset, symbol or section, addend)`. Decode the data only after you apply these relocations. Literal pools in code work the same way: a `ldr xN, =literal` load points to a relocated 64-bit slot, so the referenced string or object is found from the relocation, not from the instruction.

Configuration registries in drivers are often tables of `{name pointer, type, flags, offset, size, default, min, max}`. If you decode such a table, you can map configuration offsets that appear in disassembly back to configuration key names and default values.

### Function tables

Vendor libraries often export one initializer that fills a struct of function pointers. Callers then invoke `table[slot]` indirectly, so a function can be called even though its name never appears in the caller.

To find out which functions are reachable:

1. Decode the initializer to get the function stored in each slot.
2. Find the loads in the caller that use those slot offsets. Account for the table's offset inside its containing object.
3. Compare the struct definition in every source tree that you might rebuild from. An extra or missing field shifts every later slot. This breaks the ABI silently and can overrun the table. `tools/c_struct_fnptr.py` detects differences in slot-name order. A match from it is necessary but does not prove ABI compatibility; confirm the layout with a compiler-based check for the target.

### Source-to-binary matching

- Extract string literals from candidate source files and check which ones are present in the binary. Logging macros, file paths, and error messages give the strongest signal.
- Strings that are missing from the binary but present in the source suggest a different source revision, or code that was compiled out.
- Compare compile-time feature selections by decoding the data that those selections produce, for example statically initialized tables. Do not infer them from the build system defaults.

## Publication hygiene

- Keep device-specific results, identifiers, raw logs, firmware, proprietary binaries, and disassembly outside shared repositories.
- Generalize a finding before you publish it. Describe the method and the platform behavior, and state which evidence level applies to other devices. In most cases that level is "assumption until checked".
