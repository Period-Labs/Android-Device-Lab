# Android Device Lab

Research and engineering for repurposing Android devices, reproducible device analysis, and reliable unattended operation.

## Principles

- Preserve stock firmware and prefer supported device-management paths.
- Distinguish observations, hypotheses, and validated results.
- Separate device-specific findings from reusable methods and tools.
- Prefer minimal, reversible changes and obtain explicit owner approval before destructive or security-sensitive operations.
- Do not publish firmware images, extracted proprietary binaries, credentials, device identifiers, private network details, or raw device logs.

## Repository layout

- `devices/<vendor>/<model>/`: device-specific reports, implementation plans, and operating procedures.
- `tools/`: reusable analysis and operations tools.
- `docs/`: cross-device methods and conventions.

## Device registry

| Device | Research area | Status |
| --- | --- | --- |
| ASUS Zenfone Live L1 (ZA550KL / X00RD) | Stock Android 10, unattended operation, Wi-Fi STA/AP concurrency | Unattended SSH verified in owner testing; native STA/AP modification blocked pending a supported installation path. Detailed reports await local import and review. |

## Evidence and publication

Reports must identify firmware versions, sources, reproducible checks, limitations, and outstanding validation. Local reports become repository records only after review and sanitization. All repository documentation, issue titles, and commit messages should be written in English.
