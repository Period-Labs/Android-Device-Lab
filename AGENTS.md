# Agent instructions

- Use English for all repository documents, issues, pull requests, and commit messages.
- Store only generalized knowledge and reusable tools. Device-specific reports, implementation plans, configuration, operational history, and test evidence must remain outside this repository. Do not create per-device directories or a device registry.
- Promote transferable methods to `docs/` and reusable scripts to `tools/` after review. Use synthetic fixtures and parameterized inputs rather than device-specific data or hardcoded identifiers.
- Distinguish confirmed general behavior, assumptions, and limitations. Do not present an untested proposal as verified.
- Default to read-only device inspection. Obtain explicit owner approval before unlocking, flashing, rooting, resetting, changing security settings, or rebooting a device. Use supported maintenance paths; record a blocker locally if no supported installation path exists.
- Do not commit firmware, proprietary binaries, raw disassembly, device-specific findings, raw logs, secrets, device identifiers, private addresses, or local absolute paths. Review licensing and sanitize all material before publication.
- Review changes using a branch and draft pull request. Never import local reports verbatim.
