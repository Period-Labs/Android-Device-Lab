# Unattended Android router operation

These procedures cover running an Android phone as an unattended router: it takes an upstream connection, shares it through a hotspot, and stays reachable for remote maintenance. They are written for any device and are parameterized. Actual device configuration, logs, test results, and operational records stay outside this repository.

| Document | Scope |
|---|---|
| [boot-and-hotspot-recovery.md](boot-and-hotspot-recovery.md) | What runs after an unattended reboot, how services and remote access come back, and what limits hotspot restoration |
| [connectivity-checks-and-recovery.md](connectivity-checks-and-recovery.md) | Layered, parameterized health checks and a rate-limited recovery ladder |
| [battery-and-stability.md](battery-and-stability.md) | Battery and charging monitoring for permanently powered devices, and a stability test method |
| [backup-and-restore.md](backup-and-restore.md) | Backup and restore of router configuration without secrets or device data in the repository |

## Status labels

Every statement carries one of these labels.

| Label | Meaning |
|---|---|
| **Platform limitation** | A limit of the platform itself, taken from reference sources or documentation (evidence level *Reference*). A vendor build can lift or tighten it, so check the device |
| **Reference** | Documented or source-visible platform behavior that is not a limitation (evidence level *Reference*) |
| **Proposed** | A method suggested here that has **not** been validated as general behavior |
| **Validated (general)** | Shown to hold across devices, with the evidence summarized here |

**No statement in these documents is currently labeled Validated (general).** By policy, this repository holds no device test records. Validation runs locally on a device, with the owner's approval. A method can be relabeled only after it has been reviewed and generalized, and only with a description of the evidence (for example, "held on N devices from M vendors over T days"). The results themselves are not published.

Reference statements cite AOSP sources pinned to tag `android-10.0.0_r47` and AOSP or Android developer documentation read on 2026-12-06. Later Android versions changed several of these areas; recheck the sources for the target version.

## Approval model

The repository rules apply. Read-only inspection is the default. The owner must approve explicitly before anyone:

- unlocks, flashes, roots, or resets the device
- changes security settings
- reboots the device

Approve each automated recovery action separately, and record the approval locally. A reboot step, for example, must stay disabled in the recovery configuration until the owner enables it for unattended use.

## Tools

| Tool | Use |
|---|---|
| `tools/connectivity_probe.py` | Run read-only health checks from a JSON configuration |
| `tools/recovery_ladder.py` | Decide the next recovery action from probe results, with cooldowns, budgets, and owner escalation. It never executes anything |
| `tools/battery_monitor.py` | Parse `dumpsys battery` samples and summarize them against thresholds |

Example configurations in `tools/examples/` use only placeholders, documentation address ranges (RFC 5737), and reserved names (RFC 2606).
