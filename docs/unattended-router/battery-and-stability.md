# Battery and charging monitoring, and stability testing

An unattended router is usually powered all the time. This document covers what to monitor, which risks are specific to continuous charging, and how to run a stability test whose results stay local. Status labels are defined in the [README](README.md#status-labels).

## 1. What to monitor (read-only)

| Signal | Source | Notes | Status |
|---|---|---|---|
| Charge level, status, health, temperature, voltage, power source | `dumpsys battery` (over ADB or from the shell user) | Temperature is in tenths of a degree Celsius and voltage in millivolts [P1, P2]. Parse it with `tools/battery_monitor.py parse` | Reference |
| Simulated values | `dumpsys battery` prints `(UPDATES STOPPED ...)` while `dumpsys battery set` or `unplug` overrides are active [P1] | The parser flags this as `updates_stopped`; exclude such samples from analysis | Reference |
| Kernel power-supply attributes | `/sys/class/power_supply/*/` | Names, units, and readability vary by device and kernel. Discover them read-only first | Assumption |
| Thermal throttling | Thermal zones in `/sys/class/thermal/`, `dumpsys thermalservice` | Availability varies. Use it as context, not as a pass/fail signal | Assumption |
| Uptime and reboots | `/proc/uptime`; gaps in the sample log | A gap that is longer than twice the sampling interval suggests an outage, a reboot, or a collector stop | Proposed |

Collect a sample at a fixed interval, for example every 5 minutes, and append each parsed line to a local JSONL file:

```
adb shell dumpsys battery | python3 -I tools/battery_monitor.py parse >> <private-dir>/battery.jsonl
```

Then summarize it against thresholds that the owner chooses:

```
python3 -I tools/battery_monitor.py summarize <private-dir>/battery.jsonl \
  --max-temp-c <limit> --min-percent <limit> \
  --high-percent <level> --max-high-fraction <fraction> --expected-interval-s 300
```

The tool does not prescribe threshold values. Choose them from the device manufacturer's guidance. The summary reports violations; it does not decide whether the device is safe.

## 2. Continuous charging risks

- Assumption (general lithium-ion behavior, not device-specific): keeping a cell at a high charge level and a high temperature for long periods speeds up aging. In the worst case the cell can swell. A router that sits at 100% around the clock is that case.
- Proposed mitigations, from least to most invasive:
  1. Use the vendor's charge-limit or "battery care" option, if the device has one (check read-only, enable with owner approval).
  2. Place the device where heat can escape. Avoid closed boxes, direct sun, and stacking on other electronics. Record the ambient conditions locally.
  3. Cycle the charge with an external timer or smart outlet, so the level moves between bounds instead of staying full. This changes power availability and must be designed so that the device never runs flat. Validate it locally before relying on it.
  4. Kernel-level charge control usually needs root. That is out of scope unless the owner approves the related unlock and root steps (see [verified-boot-and-recovery-assessment.md](../verified-boot-and-recovery-assessment.md)).
- Proposed: inspect the device physically at a fixed interval for swelling (back cover gap, screen lift). Take it out of service immediately if you find any. A monitoring tool cannot detect swelling.

## 3. Stability test methodology (Proposed)

Define the pass criteria **before** the test, keep all records locally, and publish only generalized conclusions.

1. **Test plan.** Write down the device state (build, settings that affect the test), the configuration used for the probe and the ladder, sampling intervals, the test duration, and the pass criteria. Typical criteria:
   - the share of probe intervals that pass
   - the longest outage
   - the number of recovery actions taken, by type
   - the maximum battery temperature
   - unexpected reboots
2. **Phase A, baseline (for example 24 hours).** Normal operation, recovery steps disabled. Measure the probe's false failures and the natural outage rate.
3. **Phase B, endurance (for example 72 hours or more).** Normal operation with the approved recovery steps enabled. Add realistic load from at least one downstream client.
4. **Phase C, fault injection (each fault needs owner approval).** Cause these faults in a controlled way and observe recovery:
   - upstream loss
   - hotspot interruption
   - power loss and return
   - a reboot, only if the owner approves it

   For each fault, measure the time until all probe layers pass again.
5. **Analysis.** Summarize the probe results, the ladder decisions, and the battery log against the pass criteria. List every deviation and its explanation.
6. **Record.** Keep the raw data locally. If a conclusion generalizes (for example "the hotspot does not come back after a reboot on N of N tested builds"), propose a wording for these documents. Give the evidence summary only; do not include device data.

## Sources

- [P1] [`BatteryService.java`](https://android.googlesource.com/platform/frameworks/base/+/refs/tags/android-10.0.0_r47/services/core/java/com/android/server/BatteryService.java) at `android-10.0.0_r47` (dump format)
- [P2] [`health/1.0/types.hal`](https://android.googlesource.com/platform/hardware/interfaces/+/refs/tags/android-10.0.0_r47/health/1.0/types.hal) at `android-10.0.0_r47` (status and health values; voltage in millivolts, temperature in tenths of a degree Celsius)
