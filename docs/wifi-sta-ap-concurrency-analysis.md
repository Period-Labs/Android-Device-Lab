# Analyzing Wi-Fi STA + SoftAP concurrency (Android 10, HIDL Wi-Fi HAL)

Goal: decide whether a device can keep a Wi-Fi station (STA) connection as its upstream while it serves a Wi-Fi hotspot (SoftAP), and find the layer that prevents it if it cannot. The method separates four layers: framework, Wi-Fi HAL, kernel driver, and firmware. Each layer can allow or block the combination on its own.

## How to read this document

- Platform statements are graded **Reference** (see [evidence levels](evidence-and-inspection-method.md#evidence-levels)). They describe the AOSP reference implementation at tag `android-10.0.0_r47` or the cited upstream kernel releases, read from source. They are **not** statements about any shipped device. Vendors modify the framework, the HAL, and the driver. Before a statement is used for a device, check it against that device's binaries; only then can it be graded Source-matched or Confirmed.
- Statements about vendor drivers are graded **Assumption**. They describe patterns to look for, not behavior that applies everywhere.
- Pinned sources are listed in [Sources](#sources).

## 1. Framework: who decides (Reference)

- In the reference `WifiController`, a SoftAP start request is passed to `ActiveModeWarden.enterSoftAPMode` without stopping client mode [S4]. The reference framework does not decide exclusivity by itself.
- `HalDeviceManager` asks the HAL which *chip modes* and *interface combinations* are available [S3]. If no combination in the current mode contains both STA and AP, it must change the chip mode. During that change, interfaces of lower priority can be deleted. In the reference rules of `allowedToDeleteIfaceTypeForRequestedType`, an AP request may delete an existing STA interface. **So in the reference implementation, the "hotspot turns Wi-Fi off" behavior follows from the HAL's advertised combinations, not from a separate framework policy.** A vendor framework can differ.
- Check on a device: run `logcat` while a hotspot starts and look for chip reconfiguration and interface removal.

## 2. Wi-Fi HAL (`android.hardware.wifi@1.x-service`)

### Chip modes (Reference)

The reference `wifi_feature_flags.cpp` builds a static table of chip modes at compile time [S1]:

| Build selection | Mode IDs | Combinations |
|---|---|---|
| none (default "V1") | `0` (STA mode), `1` (AP mode) | mode 0: `{STA:1, P2P:1}` (or `{STA:1, P2P or NAN:1}` with Aware); mode 1: `{AP:1}` |
| `WIFI_HIDL_FEATURE_DUAL_INTERFACE` | `3` | `{STA:1, AP:1}` or `{STA:1, P2P:1}` (variants for Aware and for disabled AP) |
| `WIFI_HAL_INTERFACE_COMBINATIONS="..."` | `3` | as given; overrides the flags above |

How to determine what a shipped binary advertises without running it:

1. Restore symbol names (MiniDebugInfo) and locate the static initializer for the feature-flags translation unit (`_GLOBAL__sub_I_wifi_feature_flags.cpp`).
2. Decode the mode IDs and the `IfaceType` values (`STA=0, AP=1, P2P=2, NAN=3`) that it stores. Mode ID 0 or 1 matches the reference V1 layout. Mode ID 3 matches the dual-interface or explicit-combination layout. A vendor HAL can use other IDs; record what you decode, not what you expect.
3. Confirm at runtime with the log line `Configured chip in mode N` [S2].

### AP interface naming and creation

- Reference: `allocateApIfaceName()` starts at index 1 when STA+AP concurrency is allowed in the current mode and dual AP is not. It starts at index 0 otherwise [S2].
- Reference: `getWlanIfaceName(idx)` resolves names in this order: `wifi.interface` (idx 0) or `wifi.concurrent.interface` (idx 1), then `wifi.interface.<idx>`, then `wlan<idx>` [S2].
- Reference: in V1 mode the AP therefore uses index 0 (normally `wlan0`), and the driver changes the type of the existing interface.
- Reference: `createApIfaceInternal` in the AOSP 10 HAL only allocates a name; it does not ask the kernel to create a network interface [S2]. With the reference HAL, the kernel must already have the AP interface.
- Assumption: some vendor HALs add on-demand creation, for example by calling a vendor legacy-HAL function that sends `NL80211_CMD_NEW_INTERFACE` when `if_nametoindex(name) == 0`, and `NL80211_CMD_DEL_INTERFACE` when the AP interface is removed. To check a binary, look for `if_nametoindex` and add-interface log strings in `createApIfaceInternal`, and follow the function-table slot that it calls.

### Legacy HAL ABI

The HIDL service calls the vendor legacy HAL (`libwifi-hal.so`) through the `wifi_hal_fn` function table. Vendor trees can insert fields. Before you rebuild the HIDL service from any tree:

- Compare that tree's `wifi_hal_fn` declaration with the slots that the vendor initializer fills. `tools/c_struct_fnptr.py` compares only the order of slot names in two headers. A match there is necessary but not sufficient. It does not prove ABI compatibility, so also compare the initializer's disassembly and build an `offsetof`/`sizeof` check for the target.
- If the slot counts differ, the rebuild calls the wrong functions and can overflow the table. Build from the tree whose declaration matches. Do not use plain AOSP in that case.
- Record the symbols that the service imports from `libwifi-hal.so`. These form the ABI contract that the rebuilt binary must keep.

### Unused data (Reference)

The legacy HAL exposes `wifi_get_concurrency_matrix` (feature-set combinations from the driver), but the reference Android 10 HIDL HAL (`wifi/1.3/default`) does not reference it; chip modes come only from the compile-time table [S1, S2]. A driver that advertises an `INFRA | SOFT_AP` entry there does not change the advertised combinations of the reference HAL.

## 3. Kernel driver (cfg80211)

- Decode `struct ieee80211_iface_combination` arrays and their limit tables after you apply relocations (`tools/elf_object_inspect.py iface-comb`). **The layout depends on the kernel version and the target ABI.** In the upstream headers checked [S8], the leading fields (`limits` pointer, `num_different_channels`, `max_interfaces`, `n_limits`, `beacon_int_infra_match`) are the same from v3.4 to v4.14. On a 64-bit little-endian target, the array stride is 16 bytes before v3.10 and 24 bytes from v3.10, because of fields added after them. Vendor kernels can carry backports. Read the target kernel's `include/net/cfg80211.h` and select the matching `--layout`. The tool rejects layouts it does not support.
- Assumption: **drivers may change these tables at init time** based on configuration. For example, they may set `num_different_channels` to 2 when multi-channel concurrency is enabled, or register the combinations only when a "concurrency advertised" option is set. Find the init code that writes into the table and map the configuration offsets it checks to key names and defaults. The static values in the file may not be the ones in effect.
- Check the type mapping in `add_virtual_intf`/`del_virtual_intf`. Confirm that `NL80211_IFTYPE_AP` maps to a SoftAP adapter and that deletion releases all session state.
- Check channel policy for STA+AP. Some drivers force the SoftAP onto the STA operating channel (single-channel concurrency, SCC) when both run, and follow STA channel changes with an extended channel switch announcement (ECSA). Others allow multi-channel concurrency (MCC). Find the code path that selects the SoftAP channel when a station session exists.
- Check session limits, for example a maximum number of concurrent active sessions.

### Pitfall: permanently created AP interfaces and power saving (Assumption)

Some drivers count every opened interface as a concurrent session. When an AP-type interface exists, they disable station power-save (BMPS/IMPS-style idle modes), even if the AP is not started. Creating the AP interface at boot through a driver configuration option can therefore increase idle power draw permanently. Prefer on-demand creation and deletion. To check a driver, locate the power-save gating function and the conditions it evaluates. This pattern was observed in one legacy driver family during private analysis. Treat it as an assumption for every other driver until you check it.

## 4. Firmware

Firmware capability bits are usually reported in kernel logs at driver start. Check which capability bits the driver tests before it starts a SoftAP. If none relate to concurrency, firmware support can only be confirmed by a test on the device. Record it as *unverified* until then.

## 5. Tethering path (Reference, Android 10)

- `Tethering.enableWifiIpServingLocked(ifname, mode)` tracks the SoftAP interface with an explicit `TETHERING_WIFI` type [S5]. In the reference code, **adding the interface name to `config_tether_wifi_regexs` is therefore not required for SoftAP tethering**. The regex list is used for automatic tracking of interfaces that appear, and for type lookups. A vendor can change this. Confirm on the device.
- `IpServer` assigns `192.168.43.<random>/24` to Wi-Fi tethering [S6]. The reference code has no subnet conflict avoidance. If the upstream network uses the same subnet, tethering fails or routes incorrectly.
- Starting with `enableLegacyDhcpServer=false`, the DHCP server runs in NetworkStack. netd sets up NAT (`MASQUERADE` on the upstream interface) and IP forwarding.
- netd's `TetherController::enableNat` rejects identical downstream and upstream interfaces [S7]. STA+AP therefore requires two separate network interfaces. A single interface cannot do both.
- Upstream selection: with `chooseUpstreamAutomatically=true` (the reference default of `config_tether_upstream_automatic`), the default network, including Wi-Fi, can be the upstream [S5]. Check the `Tethering` section of `dumpsys connectivity` for the configuration in effect.

## 6. SELinux

Creating interfaces from the HAL needs the following permissions:

- `net_admin` capability
- `netlink_generic_socket`
- the socket ioctl `SIOCGIFINDEX`

Interface names are not labeled individually, so a new interface normally inherits generic labels. These are expectations, not reference facts. Check the device's compiled policy (`plat_sepolicy.cil`, `vendor_sepolicy.cil`) instead of assuming.

## Decision checklist

| Question | Where to look | Blocks STA+AP if |
|---|---|---|
| Does the HAL advertise `{STA, AP}` in one mode? | HAL static initializer, `Configured chip in mode` | No such combination exists |
| Can the AP interface exist next to STA? | HAL AP-creation path, driver virtual-interface handler | The HAL does not create it and the kernel lacks it |
| Does cfg80211 allow STA + AP? | Driver combination tables after init | No combination allows both |
| Which channel policy applies? | Driver SoftAP channel selection | Only matters for performance and validation |
| Do NAT and DHCP work? | Tethering / IpServer / netd | Same interface for upstream and downstream, or subnet conflict |
| Can the fix be deployed? | Verified Boot state, supported update paths | No supported way to write the partition (see [verified-boot-and-recovery-assessment.md](verified-boot-and-recovery-assessment.md)) |

## Sources

AOSP sources are pinned to tag `android-10.0.0_r47` (Apache License 2.0). They are cited, not copied.

- [S1] [`hardware/interfaces` `wifi/1.3/default/wifi_feature_flags.cpp`](https://android.googlesource.com/platform/hardware/interfaces/+/refs/tags/android-10.0.0_r47/wifi/1.3/default/wifi_feature_flags.cpp)
- [S2] [`hardware/interfaces` `wifi/1.3/default/wifi_chip.cpp`](https://android.googlesource.com/platform/hardware/interfaces/+/refs/tags/android-10.0.0_r47/wifi/1.3/default/wifi_chip.cpp)
- [S3] [`frameworks/opt/net/wifi` `HalDeviceManager.java`](https://android.googlesource.com/platform/frameworks/opt/net/wifi/+/refs/tags/android-10.0.0_r47/service/java/com/android/server/wifi/HalDeviceManager.java)
- [S4] [`frameworks/opt/net/wifi` `WifiController.java`](https://android.googlesource.com/platform/frameworks/opt/net/wifi/+/refs/tags/android-10.0.0_r47/service/java/com/android/server/wifi/WifiController.java)
- [S5] [`frameworks/base` `Tethering.java`](https://android.googlesource.com/platform/frameworks/base/+/refs/tags/android-10.0.0_r47/services/core/java/com/android/server/connectivity/Tethering.java), [`config.xml`](https://android.googlesource.com/platform/frameworks/base/+/refs/tags/android-10.0.0_r47/core/res/res/values/config.xml)
- [S6] [`frameworks/base` `IpServer.java`](https://android.googlesource.com/platform/frameworks/base/+/refs/tags/android-10.0.0_r47/services/net/java/android/net/ip/IpServer.java)
- [S7] [`system/netd` `TetherController.cpp`](https://android.googlesource.com/platform/system/netd/+/refs/tags/android-10.0.0_r47/server/TetherController.cpp)
- [S8] Linux `include/net/cfg80211.h` at [v3.4](https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git/tree/include/net/cfg80211.h?h=v3.4), [v3.10](https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git/tree/include/net/cfg80211.h?h=v3.10), [v3.18](https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git/tree/include/net/cfg80211.h?h=v3.18), [v4.9](https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git/tree/include/net/cfg80211.h?h=v4.9), [v4.14](https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git/tree/include/net/cfg80211.h?h=v4.14) (GPL-2.0; structure layout cited, no code copied)
