# Analyzing Wi-Fi STA + SoftAP concurrency (Android 10, HIDL Wi-Fi HAL)

Goal: decide whether a device can keep a Wi-Fi station (STA) connection as its upstream while it serves a Wi-Fi hotspot (SoftAP), and find the layer that prevents it if it cannot. The method separates four layers: framework, Wi-Fi HAL, kernel driver, and firmware. Each layer can allow or block the combination on its own.

Platform statements below refer to AOSP `android10-release` (Apache License 2.0) and are graded **source-matched**. Vendor builds can differ, so verify each statement against the target binary.

## 1. Framework: who decides

- `WifiController` / `ActiveModeWarden` start SoftAP without stopping client mode. The framework does not decide exclusivity by itself.
- `HalDeviceManager` asks the HAL which *chip modes* and *interface combinations* are available. If no combination in the current mode contains both STA and AP, it must change the chip mode. During that change, interfaces of lower priority can be deleted. `allowedToDeleteIfaceTypeForRequestedType` allows an AP request to delete an existing STA interface. **So the classic "hotspot turns Wi-Fi off" behavior usually comes from the HAL's advertised combinations, not from a framework policy.**
- Check: run `logcat` while a hotspot starts and look for chip reconfiguration and interface removal.

## 2. Wi-Fi HAL (`android.hardware.wifi@1.x-service`)

### Chip modes

`wifi_feature_flags.cpp` builds a static table of chip modes at compile time:

| Build selection | Mode IDs | Combinations |
|---|---|---|
| none (default "V1") | `0` (STA mode), `1` (AP mode) | mode 0: `{STA:1, P2P:1}` (or `{P2P or NAN}` with Aware); mode 1: `{AP:1}` |
| `WIFI_HIDL_FEATURE_DUAL_INTERFACE` | `3` | `{STA:1, AP:1}` or `{STA:1, P2P:1}` (variants for Aware and disabled AP) |
| `WIFI_HAL_INTERFACE_COMBINATIONS="..."` | `3` | as given |

How to determine what a binary advertises without running it:

1. Restore symbol names (MiniDebugInfo) and locate the static initializer for the feature-flags translation unit (`_GLOBAL__sub_I_wifi_feature_flags.cpp`).
2. Decode the mode IDs and the `IfaceType` values (`STA=0, AP=1, P2P=2, NAN=3`) that it stores. Mode ID 0 or 1 means the V1 layout. Mode ID 3 means the dual-interface or explicit-combination layout.
3. Confirm at runtime with the log line `Configured chip in mode N`.

### AP interface naming and creation

- In AOSP, `allocateApIfaceName()` starts at index 1 when STA+AP concurrency is allowed and dual AP is not. It starts at index 0 otherwise.
- `getWlanIfaceName(idx)` resolves names in this order:
  - `wifi.interface` (idx 0) or `wifi.concurrent.interface` (idx 1)
  - `wifi.interface.<idx>`
  - `wlan<idx>`
- In V1 mode, the AP therefore reuses `wlan0`, and the driver changes the type of the existing interface.
- **Stock AOSP Android 10 does not create the AP netdev.** It only assigns a name. The kernel must already have that interface.
- **Some vendor trees add on-demand creation.** For example, a HAL can call a vendor legacy-HAL function that sends `NL80211_CMD_NEW_INTERFACE` when `if_nametoindex(name) == 0`, and `NL80211_CMD_DEL_INTERFACE` when the AP interface is removed. To check, look for `if_nametoindex` and add-interface log strings in `createApIfaceInternal`, and follow the function-table slot it calls.

### Legacy HAL ABI

The HIDL service calls the vendor legacy HAL (`libwifi-hal.so`) through the `wifi_hal_fn` function table. Vendor trees can insert fields. Before you rebuild the HIDL service from any tree:

- Compare that tree's `wifi_hal_fn` with the slots that the vendor initializer fills (`tools/c_struct_fnptr.py` for headers, plus disassembly of the initializer).
- If the counts differ, the rebuild calls the wrong functions and can overflow the table. Build from the tree whose header matches. Do not use plain AOSP in that case.
- Record the symbols that the service imports from `libwifi-hal.so`. These form the ABI contract that the rebuilt binary must keep.

### Unused data

The legacy HAL exposes `wifi_get_concurrency_matrix` (feature-set combinations from the driver), but the Android 10 HIDL HAL does not call it. A driver that advertises an `INFRA | SOFT_AP` entry there does not change framework behavior.

## 3. Kernel driver (cfg80211)

- Decode `struct ieee80211_iface_combination` arrays and their limit tables after you apply relocations (`tools/elf_object_inspect.py iface-comb`). The layout depends on the kernel version; Linux 3.17 and later use 24 bytes on 64-bit.
- **Drivers often change these tables at init time** based on configuration. For example, they set `num_different_channels` to 2 when multi-channel concurrency is enabled, or register the combinations only when a "concurrency advertised" option is set. Find the init code that writes into the table and map the configuration offsets it checks to key names and defaults. The static values in the file may not be the ones in effect.
- Check the type mapping in `add_virtual_intf`/`del_virtual_intf`. Confirm that `NL80211_IFTYPE_AP` maps to a SoftAP adapter and that deletion releases all session state.
- Check channel policy for STA+AP. Some drivers force the SoftAP onto the STA operating channel (single-channel concurrency, SCC) when both run, and follow STA channel changes with an extended channel switch announcement (ECSA). Others allow multi-channel concurrency (MCC). Find the code path that selects the SoftAP channel when a station session exists.
- Check session limits, for example a maximum number of concurrent active sessions.

### Pitfall: permanently created AP interfaces and power saving

Some drivers count every opened interface as a concurrent session. When an AP-type interface exists, they disable station power-save (BMPS/IMPS-style idle modes), even if the AP is not started. Creating the AP interface at boot through a driver configuration option can therefore increase idle power draw permanently. Prefer on-demand creation and deletion. Check this by locating the power-save gating function and the conditions it evaluates. Grade: confirmed for at least one legacy driver family; an assumption for others.

## 4. Firmware

Firmware capability bits are usually reported in kernel logs at driver start. Check which capability bits the driver tests before it starts a SoftAP. If none relate to concurrency, firmware support can only be confirmed by a test on the device (record it as *unverified* until then).

## 5. Tethering path (Android 10)

- `Tethering.enableWifiIpServingLocked(ifname, mode)` tracks the SoftAP interface with an explicit `TETHERING_WIFI` type. **Adding the interface name to `config_tether_wifi_regexs` is not required for SoftAP tethering in Android 10.** The regex list is used for automatic tracking of interfaces that appear or come up, and for type lookups. This applies only if the vendor has not modified the Tethering code. Confirm on the device.
- `IpServer` assigns `192.168.43.<random>/24` to Wi-Fi tethering. There is no conflict avoidance in Android 10. If the upstream network uses the same subnet, tethering fails.
- Starting with `enableLegacyDhcpServer=false`, the DHCP server runs in NetworkStack. netd sets up NAT (`MASQUERADE` on the upstream interface) and IP forwarding.
- netd rejects NAT when the downstream and upstream interfaces are the same (`enableNat wlan0 wlan0`). STA+AP therefore requires two separate network interfaces. A single interface cannot do both.
- Upstream selection: with `chooseUpstreamAutomatically=true`, the default network, including Wi-Fi, can be the upstream. Check `dumpsys connectivity` (Tethering section) for the configuration that is in effect.

## 6. SELinux

Creating interfaces from the HAL needs the following permissions:

- `net_admin` capability
- `netlink_generic_socket`
- the socket ioctl `SIOCGIFINDEX` (part of the platform's unprivileged socket ioctl set)

Interface names are not labeled individually, so a new interface normally inherits generic labels. Check the device's compiled policy (`plat_sepolicy.cil`, `vendor_sepolicy.cil`) instead of assuming.

## Decision checklist

| Question | Where to look | Blocks STA+AP if |
|---|---|---|
| Does the HAL advertise `{STA, AP}` in one mode? | HAL static initializer, `Configured chip in mode` | No such combination exists |
| Can the AP interface exist next to STA? | HAL AP-creation path, driver virtual-interface handler | The HAL does not create it and the kernel lacks it |
| Does cfg80211 allow STA + AP? | Driver combination tables after init | No combination allows both |
| Which channel policy applies? | Driver SoftAP channel selection | Only matters for performance and validation |
| Do NAT and DHCP work? | Tethering / IpServer / netd | Same interface for upstream and downstream, or subnet conflict |
| Can the fix be deployed? | Verified Boot state, supported update paths | No supported way to write the partition (see `verified-boot-and-recovery-assessment.md`) |
