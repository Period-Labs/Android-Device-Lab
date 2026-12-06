# Agent instructions

- Use English for all repository documents, issues, pull requests, and commit messages.
- Preserve generalized knowledge and reusable tools, as well as reviewed model-, chipset-, platform-, and firmware-specific technical knowledge that other owners can reuse. Distinguish model-specific knowledge from instance-specific data.
- Store model-specific technical notes under `devices/<vendor>/<model>/`. Include applicable firmware versions, evidence provenance, reproducible checks, limitations, and verification status. A finding from one unit must not be represented as proven across every unit. Do not maintain an inventory of owned devices.
- Keep owner-specific configurations, operational histories, raw test records, device identifiers, and local implementation work records outside this repository. Never import local reports verbatim.
- Promote transferable methods to `docs/` and reusable scripts to `tools/` after review. Use synthetic fixtures and parameterized inputs rather than instance-specific data or hardcoded identifiers.
- Distinguish confirmed behavior, assumptions, and limitations. Do not present an untested proposal as verified.
- Default to read-only device inspection. Obtain explicit owner approval before unlocking, flashing, rooting, resetting, changing security settings, or rebooting a device. Use supported maintenance paths; document a blocker if no supported installation path exists. Do not explore bypasses.
- Do not commit firmware, proprietary binaries, raw disassembly, raw logs, secrets, unique device identifiers, private addresses, or local absolute paths. Review licensing and sanitize all material before publication.
- Review changes using a branch and draft pull request. Keep generic methods separate from model-specific findings.
