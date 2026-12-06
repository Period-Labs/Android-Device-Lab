# Connectivity checks and recovery procedures

This document defines layered health checks for an Android router and a recovery ladder that escalates slowly, has limits, and ends with notifying the owner, never with an endless reboot loop. Everything here is **Proposed** unless labeled otherwise (see the [README](README.md#status-labels)).

## 1. Check layers

Checks run from the bottom up. The lowest failing layer tells you where to act. Each check is a parameter in a local configuration file; none is built into the tools.

| Layer | Question | Example check (`tools/connectivity_probe.py` type) | Typical parameters |
|---|---|---|---|
| L1 upstream link | Is the upstream interface up? | `file`: `/sys/class/net/<upstream>/operstate` equals `up` | Interface name |
| L2 downstream link | Is the hotspot interface up? | `file`: `/sys/class/net/<hotspot>/operstate` | Interface name |
| L3 local network | Can the upstream gateway or resolver be reached? | `tcp` to the gateway's DNS port (optional check) | Address, port |
| L4 name resolution | Does DNS resolve? | `dns` lookup of a stable name | Hostname |
| L5 internet | Does an HTTP request return the expected status without a redirect? | `http` with `expect_status` | URL, expected statuses |
| L6 remote access | Can the maintenance path be reached? | `tcp` to the remote access peer or relay | Address, port |

Notes:

- The probe does not follow HTTP redirects, so a captive portal shows up as a failure instead of a false success. Reference: the platform's own HTTP validation probe also does not follow redirects [C1].
- Interface names vary by device and Android version. Discover them read-only (`ip link`, `dumpsys wifi`), then record them only in local configuration.
- Mark checks as `"required": false` when they are diagnostic only. In that case the probe reports them but does not count them toward failure.
- Downstream client counts and DHCP leases usually cannot be read without privileges. Treat the downstream health signal as "interface up and tethering active", and confirm from a client device during validation.
- Run the probe at a fixed interval, for example every 60 seconds. Keep its JSON output only in private local storage, because it contains device and network details.

## 2. Recovery ladder

The ladder is a list of actions, from least to most disruptive, defined by the owner in a JSON file (see `tools/examples/recovery-ladder.example.json`). `tools/recovery_ladder.py` decides which action is due and records the decision. The owner's wrapper script executes the action. The tool itself never changes device state.

Example ladder:

| Order | Example action | What it changes | Approval |
|---|---|---|---|
| 1 | Restart the remote access agent | One app's process | Owner approves once for unattended use |
| 2 | Reconnect the Wi-Fi client (or the mobile data upstream) | Radio and network state | Owner approves once for unattended use |
| 3 | Restart the hotspot | Downstream clients are disconnected. Starting the hotspot can be impossible without privileges (see [boot-and-hotspot-recovery.md](boot-and-hotspot-recovery.md#3-hotspot-restoration)) | Owner approves once for unattended use |
| 4 | Reboot | Everything. After a reboot, FBE devices may wait for the first unlock | **Disabled by default.** The owner must enable it explicitly |
| — | Notify the owner | Nothing on the device | Always allowed |

Policy that the tool implements, verified by its tests (behavior of the tool, not of any device):

- A passing probe resets the failure episode.
- Each step has a failure threshold (`after_failures`). Steps run at most once per episode, in order.
- A global cooldown (`cooldown_s`) after any action gives it time to take effect.
- Each step has a budget (`max_per_window` within `window_s`). If the budget is used up, the tool does **not** skip ahead to a more disruptive step. It escalates to the owner instead.
- When every enabled step has run and failures continue, the tool escalates once, then holds. It never loops.

## 3. Wrapper responsibilities (Proposed)

The owner-written wrapper connects the probe, the ladder, and the actions:

1. Run the probe and save its JSON output to a local file.
2. Run the ladder tool with that file. Read the decision.
3. Execute only actions on an explicit allowlist that maps action names to commands. Treat an unknown action name as an error. Never pass a name to a shell as code.
4. Log every decision and action locally, with timestamps. Rotate the log.
5. Send notifications through a channel that does not depend on the failing path when possible. For example, use a second network or an SMS gateway, or queue the notification and deliver it when connectivity returns.
6. Hold a lock so that two copies of the wrapper never run at the same time.

## 4. Validation procedure (Proposed)

Run with owner approval, on the device, with results kept locally:

1. Baseline: run the probe for at least 24 hours with no recovery actions enabled (every step `"enabled": false`). Record its false-positive rate.
2. For each failure layer, cause the failure in a controlled way (for example, disconnect the upstream network at the upstream router) and confirm that the probe reports the expected layer.
3. Enable one ladder step at a time. Confirm that it fixes the matching failure and that cooldowns and budgets work as configured.
4. Do not test reboot steps until the owner has explicitly approved them. Then confirm that every boot-time component comes back (see [boot-and-hotspot-recovery.md](boot-and-hotspot-recovery.md#2-bringing-services-back-after-boot)).

## Sources

- [C1] [`NetworkMonitor` (NetworkStack) at `android-10.0.0_r47`](https://android.googlesource.com/platform/packages/modules/NetworkStack/+/refs/tags/android-10.0.0_r47/src/com/android/server/connectivity/NetworkMonitor.java). Its HTTP validation probe disables redirect following (`setInstanceFollowRedirects`) except for PAC probes.
