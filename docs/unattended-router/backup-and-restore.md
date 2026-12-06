# Backup and restore without secrets

A router's configuration has to survive a device replacement, a factory reset, or an approved firmware change. This document defines a generic procedure. **The backup itself never goes into this repository**: it holds device-specific data and often secrets. Everything here is **Proposed** unless labeled otherwise (see the [README](README.md#status-labels)).

## 1. Classify before you copy

Make a local inventory of everything the router depends on. Put each item in exactly one class.

| Class | Examples | Handling |
|---|---|---|
| Secret | Private keys (SSH host and user keys, VPN or remote access node keys), auth tokens, Wi-Fi and hotspot passphrases, recovery codes | Never in a repository or in plain backups. Prefer **re-issuing** to restoring: generate new keys and re-enroll the device. If a secret must be restored, store it only in an encrypted vault that the owner controls |
| Device-specific | Serial numbers, hardware addresses, IMEI, interface names, local addresses, logs | Local private storage only. Usually not needed for a restore |
| Configuration | Settings values, app list, start scripts, probe and ladder configuration (without secrets), the list of authorized public keys | Back up to private storage. A generalized template (with placeholders) may be proposed for this repository after review |
| Reproducible | Apps from their original source, public documentation | Do not back up. Record where each item comes from and its version |

Public keys (for example an `authorized_keys` list) are not secrets, but they identify people and devices. Treat them as configuration in private storage, not as repository content.

## 2. Collecting configuration (read-only steps)

| Item | Read-only method | Notes |
|---|---|---|
| Installed third-party apps | `adb shell pm list packages -3` | Reinstall from the original source. Do not copy APKs between devices, for licensing reasons and because they can be tampered with |
| System settings | `adb shell settings list global`, `... secure`, `... system` | These lists include device-specific values. Keep only the keys the router depends on (for example the hotspot timeout setting), and record why each one matters |
| App-private configuration | Export from inside the app, or a tar archive that the app itself creates in shared storage | The shell user cannot read other apps' private data without root |
| Shared storage files | `adb pull` of specific paths | Pull only what is listed in the inventory |

`adb backup` does not include apps that opt out of backup (`android:allowBackup="false"`). Reference: from Android 12, it also excludes the app data of apps that target Android 12 or later [R1]. Do not rely on it as the only backup mechanism.

## 3. Restore order

Restoring writes to the device. Every step changes device state and needs the owner's approval.

1. Base platform: update to the intended supported build, then set the encryption and boot authentication policy (see [boot-and-hotspot-recovery.md](boot-and-hotspot-recovery.md#1-what-can-run-before-anyone-unlocks-the-device)).
2. Network: the upstream connection, then the hotspot settings. Re-enter passphrases from the vault or set new ones.
3. Remote access: install the agent, enroll the device again with new credentials, and set the always-on VPN if you use it.
4. Shell environment: install packages, restore the start scripts and the configuration files, and generate a **new** SSH host key. Restore the authorized public keys.
5. Monitoring: restore the probe and ladder configuration with every ladder step disabled. Then enable the steps one at a time, as in the [validation procedure](connectivity-checks-and-recovery.md#4-validation-procedure-proposed).
6. Restore only the settings in the inventory. Apply each one individually and check its value afterward.

## 4. Verifying the backup (Proposed)

- Store each backup with a hash manifest, in two places, and encrypt it when it contains anything beyond the configuration class.
- At least once, rehearse a full restore on a spare device or after an approved reset. Measure the time it takes, and record the missing items locally.
- After a restore, run the connectivity probe and the boot checks before you consider the router back in service.
- Never commit backups, manifests that contain device identifiers, or restore logs to this repository.

## Sources

- [R1] Android developers, [Behavior changes: apps targeting Android 12](https://developer.android.com/about/versions/12/behavior-changes-12) (ADB backup restriction), read on 2026-12-06.
