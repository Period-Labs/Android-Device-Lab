# Android Device Lab

Reusable engineering knowledge and tools for repurposing Android devices, reproducible device analysis, and reliable unattended operation.

## Principles

- Preserve transferable methods, specifications, tools, and technical findings applicable to a device model, chipset, platform, or firmware release.
- Distinguish model-specific knowledge from instance-specific data. The former is valuable when reusable by other owners of equivalent devices; the latter stays private.
- Preserve stock firmware and prefer supported device-management paths.
- Distinguish observations, hypotheses, and validated results.
- Prefer minimal, reversible changes and obtain explicit owner approval before destructive or security-sensitive operations.

## Repository layout

- `docs/`: device-independent research methods, design principles, and operational procedures.
- `devices/<vendor>/<model>/`: reviewed model-specific technical notes, compatibility findings, known limitations, and reproducible validation methods. Identify the applicable firmware and evidence scope; this is a knowledge base, not an inventory of owned devices.
- `tools/`: reusable analysis and operations tools with synthetic test fixtures.

## Publication policy

Publish only reviewed, reusable knowledge. Model names, public firmware versions, hardware specifications, documented platform restrictions, and sanitized technical conclusions are allowed. Do not publish instance-specific configurations, operational histories, raw test records, firmware images, extracted proprietary binaries, raw disassembly, raw logs, identifiers, credentials, private network details, or local paths. Review source licensing and evidence before publication. All repository documentation, issue titles, pull requests, and commit messages must be in English.
