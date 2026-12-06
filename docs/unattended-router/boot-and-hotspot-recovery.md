# Boot-time service recovery and hotspot restoration

After a power loss or reboot, an unattended router must get back to a working state without anyone at the screen: upstream connected, hotspot serving, and remote access reachable. This document lists the supported mechanisms, their limits, and the decisions the owner has to make. Status labels are defined in the [README](README.md#status-labels).

## 1. What can run before anyone unlocks the device

The storage encryption mode decides what can start after a reboot.

| Encryption mode | Boot behavior without user input | Status |
|---|---|---|
| Full-disk encryption (FDE) with the default password (no "secure startup") | `/data` is decrypted automatically during boot, and the full framework and apps start [B1] | Reference |
| FDE with a boot PIN, pattern, or password ("secure startup") | The framework starts only far enough to ask for the password. No app runs until someone enters it [B1] | Platform limitation |
| File-based encryption (FBE) | The device boots into Direct Boot mode. Only components marked as encryption-aware run until the user unlocks once. Other apps wait for the first unlock [B2] | Platform limitation |

Notes:

- Reference: devices that launch with Android 10 or later must use FBE. Android 10 to 12 support FDE only on devices that upgraded from Android 9 or earlier [B1, B3].
- Reference: with FBE, encryption-aware components receive `ACTION_LOCKED_BOOT_COMPLETED`, and other components receive `ACTION_BOOT_COMPLETED` only after the user unlocks [B2]. Most remote access agents and boot-script launchers are not encryption-aware, so on an FBE device they do not start until the first unlock.
- Assumption: we know of no supported Android 10 mechanism that lets a third party skip the first unlock after a reboot on FBE. Note this in the owner's risk assessment.
- Changing the encryption or boot authentication setting is a security setting change. It needs explicit owner approval, and weakening it is the owner's decision. Read the current state only: `getprop ro.crypto.state` and `getprop ro.crypto.type`. Whether FDE secure startup is enabled appears in the device's security settings.

## 2. Bringing services back after boot

| Mechanism | What it does | Limits | Status |
|---|---|---|---|
| Always-on VPN | The system starts a `VpnService`-based app at boot and keeps it running [B4]. Remote access agents that are VPN apps can use it | One always-on VPN per user. In the reference code it starts when the user is unlocked [B11]. On FBE, that means after the first unlock | Reference |
| Boot broadcast receivers (boot-script launchers) | An app with a `BOOT_COMPLETED` receiver runs owner-defined start scripts | By default, broadcasts are not delivered to stopped apps: apps never launched, or force-stopped [B12]. On FBE, they start only after the first unlock [B2] | Reference |
| Battery optimization exemption | Keeps background work of the selected apps from being deferred | Doze and App Standby restrict only unplugged devices. On a permanently powered router they mostly do not apply [B5]. Vendor task killers can still stop apps | Reference; vendor behavior is an assumption |
| Vendor auto-start or "protected apps" settings | Allows or blocks background start on some vendor builds | Vendor-specific and not documented by AOSP | Assumption |

Proposed procedure:

1. Inventory every component that must be running after boot (remote access, SSH server, health probe, recovery wrapper). For each one, record which mechanism starts it and whether it needs the first unlock.
2. Prefer the always-on VPN setting for the remote access path. It is managed by the system, so it does not depend on a launcher app.
3. Start everything else from one boot script that is idempotent: it checks whether each component is already running, then starts what is missing.
4. Make the probe and the recovery wrapper the last items, so that they observe the state the other services produce.
5. Test with a reboot only after the owner approves it. Record locally the time from power-on until each component is up.

## 3. Hotspot restoration

| Statement | Status |
|---|---|
| In the AOSP 10 reference, the Wi-Fi client setting is restored at boot from a saved toggle [B6]. No code path was found that restarts the hotspot after boot. Expect the hotspot to stay off until it is started again | Platform limitation (reference reading; vendors can add an option) |
| Starting tethering programmatically uses `ConnectivityManager.startTethering`, a `@SystemApi` that requires `TETHER_PRIVILEGED` [B7]. Normal apps cannot call it | Platform limitation |
| The Android 10 shell command sets do not start a hotspot: `svc` covers power, data, Wi-Fi client, USB, NFC, Bluetooth, and system-server; `cmd wifi` has no SoftAP command [B8] | Platform limitation |
| The local-only hotspot available to normal apps (`startLocalOnlyHotspot`) does not forward upstream traffic. Only the tethered state sets up NAT [B9]. It cannot serve as a router | Platform limitation |
| The reference SoftAP turns itself off after a timeout with no clients, if "turn off hotspot automatically" is enabled. The default is enabled, with a 10-minute delay [B10] | Reference |

Options, in order of preference:

1. **Vendor option (Proposed).** Some vendor builds offer a setting that keeps or restores the hotspot. Check the device's settings read-only.
2. **Manual restart after a reboot (Proposed).** Accept that a reboot needs one person to start the hotspot. Make the router's recovery ladder notify the owner instead of rebooting automatically.
3. **Accessibility-based UI automation (Proposed, fragile).** An automation app taps the hotspot toggle in Settings after boot. This breaks when the UI or language changes, it needs the screen to be reachable (an issue with FBE and lock screens), and it gives broad accessibility permissions to an app. Treat it as a last resort and review its permissions.
4. **Privileged component in the system image (Proposed).** This needs a writable system partition, which brings in the blocker rules of [verified-boot-and-recovery-assessment.md](../verified-boot-and-recovery-assessment.md). Owner approval is required.

Disable the automatic hotspot timeout for router use (a settings change that needs owner approval). Record the setting in the configuration inventory ([backup-and-restore.md](backup-and-restore.md)).

## Sources

- [B1] AOSP documentation, [Full-disk encryption](https://source.android.com/docs/security/features/encryption/full-disk)
- [B2] Android developers, [Support Direct Boot mode](https://developer.android.com/privacy-and-security/direct-boot)
- [B3] AOSP documentation, [Encryption](https://source.android.com/docs/security/features/encryption)
- [B4] Android developers, [VPN: Always-on VPN](https://developer.android.com/develop/connectivity/vpn)
- [B5] Android developers, [Optimize for Doze and App Standby](https://developer.android.com/training/monitoring-device-state/doze-standby)
- [B6] [`WifiController.java`](https://android.googlesource.com/platform/frameworks/opt/net/wifi/+/refs/tags/android-10.0.0_r47/service/java/com/android/server/wifi/WifiController.java) (`android-10.0.0_r47`)
- [B7] [`ConnectivityManager.java`](https://android.googlesource.com/platform/frameworks/base/+/refs/tags/android-10.0.0_r47/core/java/android/net/ConnectivityManager.java) (`startTethering`)
- [B8] [`Svc.java`](https://android.googlesource.com/platform/frameworks/base/+/refs/tags/android-10.0.0_r47/cmds/svc/src/com/android/commands/svc/Svc.java), [`WifiShellCommand.java`](https://android.googlesource.com/platform/frameworks/opt/net/wifi/+/refs/tags/android-10.0.0_r47/service/java/com/android/server/wifi/WifiShellCommand.java)
- [B9] [`IpServer.java`](https://android.googlesource.com/platform/frameworks/base/+/refs/tags/android-10.0.0_r47/services/net/java/android/net/ip/IpServer.java) (`LocalHotspotState` versus `TetheredState`)
- [B10] [`SoftApManager.java`](https://android.googlesource.com/platform/frameworks/opt/net/wifi/+/refs/tags/android-10.0.0_r47/service/java/com/android/server/wifi/SoftApManager.java), [`config.xml`](https://android.googlesource.com/platform/frameworks/base/+/refs/tags/android-10.0.0_r47/core/res/res/values/config.xml) (`config_wifi_framework_soft_ap_timeout_delay`)
- [B11] [`ConnectivityService.java`](https://android.googlesource.com/platform/frameworks/base/+/refs/tags/android-10.0.0_r47/services/core/java/com/android/server/ConnectivityService.java) (`onUserUnlocked` starts always-on VPN)
- [B12] [`ActivityManagerService.java`](https://android.googlesource.com/platform/frameworks/base/+/refs/tags/android-10.0.0_r47/services/core/java/com/android/server/am/ActivityManagerService.java) (`FLAG_EXCLUDE_STOPPED_PACKAGES` added to broadcasts by default)

Documentation pages are not versioned; they were read on 2026-12-06.
