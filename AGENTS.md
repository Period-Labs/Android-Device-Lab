# Agent instructions

- Use English for all repository documents, issues, pull requests, and commit messages.
- Read the device report and operating procedures before starting work. Record evidence, assumptions, limitations, and validation status separately.
- Keep device-specific research under `devices/<vendor>/<model>/`; promote reusable methods to `docs/` and reusable scripts to `tools/` only after review.
- Default to read-only device inspection. Do not unlock, flash, root, reset, alter security settings, or reboot devices without explicit owner approval. Use supported maintenance paths. If a supported installation path cannot be established, record a blocker rather than attempting unverified methods.
- Do not commit firmware, proprietary binaries, raw disassembly, unreviewed logs, secrets, device identifiers, private addresses, or local absolute paths. Review source licensing and sanitize evidence before publication.
- Do not treat a proposed change as verified. Document test scope and rollback requirements. Use a branch and draft pull request for changes requiring review.
