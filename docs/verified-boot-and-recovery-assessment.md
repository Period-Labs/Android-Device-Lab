# Verified Boot, write constraints, and recovery assessment

Before you plan any firmware change, find out:

1. how the device verifies its partitions
2. whether a *supported* way exists to write the partition you need to change
3. how to return the device to stock

Only read-only steps are described as checks. Every step that changes the device requires explicit owner approval.

## How to read this document

- Statements marked **Reference** describe AOSP reference behavior or AOSP documentation (see [evidence levels](evidence-and-inspection-method.md#evidence-levels) and [Sources](#sources)). Bootloaders, recoveries, and OTA formats are vendor-implemented, so each statement must be checked for the target device.
- Statements marked **Practice** are planning rules for this repository, not platform facts.
- "Typical" means commonly seen. It is not a guarantee for any specific vendor.

## 1. Identify the Verified Boot scheme (read-only)

| Observation | Usually indicates |
|---|---|
| `ro.boot.vbmeta.*` properties and a `vbmeta` partition are present | Android Verified Boot 2.0 (AVB) |
| No `vbmeta`, `/verity_key` present in the root filesystem, `ro.boot.veritymode` set | Verified Boot 1.0 with dm-verity |
| `ro.boot.verifiedbootstate` | Reference [V1]: `green` = locked, booting an image signed with the OEM key; `yellow` = locked with a custom root of trust; `orange` = unlocked. The bootloader sets the value, so check the vendor's documentation |
| `ro.boot.flash.locked` | `1` usually means the bootloader reports itself locked |
| `ro.oem_unlock_supported`, `sys.oem_unlock_allowed` | Whether the platform declares OEM unlock support and whether the developer option is enabled. **Neither means that a working unlock path exists** |

These properties are reported by the bootloader and the build. They help you plan, but they do not prove how the bootloader actually enforces verification.

### Runtime dm-verity versus image metadata

An image can carry verity metadata even when the device mounts the partition without dm-verity. Check both:

- **Runtime:** in `cat /proc/mounts`, a partition mounted from `/dev/block/dm-N` (or `/dev/root` backed by dm) is behind device-mapper. A partition mounted directly from `/dev/block/mmcblkXpY` is not. Device-mapper alone does not prove that verity is in use, because other targets exist. Where possible, confirm with `ro.boot.veritymode` and the `verity` target type.
- **Image:** `tools/verity_metadata.py <image>` finds Verified Boot 1.0 metadata after the filesystem and decodes the dm-verity table (data blocks, hash algorithm, root digest, salt). Reference [V3]: magic `0xB001B001` marks verity metadata, and `0x46464F56` ("VOFF") marks metadata with verity disabled. **These markers describe the image only.** The tool does not verify the metadata signature, and it cannot show whether the bootloader or `fs_mgr` enforces verity on a device.

If the runtime mount does not use dm-verity, a modified filesystem on that partition is not checked by dm-verity at runtime. Other checks can still apply, such as bootloader checks, vendor integrity services, or OTA preconditions. **This does not make the partition writable.** It only removes one obstacle that applies after writing.

## 2. Write constraints for a partition

These are the typical paths that can change a partition:

| Path | Typical requirements | Supported for owners? |
|---|---|---|
| Signed OTA applied by recovery or update_engine | A package signed with a key the device trusts. In practice, only the vendor can produce it | Yes, but the content is limited to vendor-provided builds |
| `fastboot flash` | An unlocked bootloader, on most devices. Some partitions may be flashable while locked; check the vendor's documentation | Only if the vendor provides an unlock method or documents the exception |
| Writes from a running system | Root and a writable mount | Requires unlocking in practice |
| Low-level download modes (for example SoC emergency download) | Vendor-signed programmers and tools | **Practice:** not a supported maintenance path for owners. Do not use it |

**Practice:** record a **BLOCKED** status when no supported path can write the required partition. Do not substitute unverified or third-party methods.

## 3. Bootloader unlock: confirming a supported method (Practice)

1. Check the vendor's official documentation and support channels for an unlock method for the exact model. Get a written answer when possible.
2. Check whether the method depends on a vendor online service, such as an unlock app that contacts a server. These services can be withdrawn without notice. Older models are affected most often.
3. If you cannot confirm a supported, currently working method, mark the project **BLOCKED** and stop. Do not research or run bypasses, third-party unlock tools, unofficial APKs, or emergency download modes.
4. If a supported method exists, list its consequences before you request approval. Typical consequences (check the vendor's terms):
   - userdata is wiped, so all owner configuration must be recreated
   - hardware-backed keys are invalidated
   - DRM level may drop
   - boot warnings appear
   - warranty terms may apply

## 4. OTA packages versus factory images

| Type | Typical contents | Applied by | Locked bootloader |
|---|---|---|---|
| Full block-based OTA (non-A/B) | `*.new.dat.br` and transfer lists, `boot.img`, firmware updates, updater, signature in the ZIP comment | Stock recovery | Usually yes, if the package is signed with a key the device trusts |
| A/B OTA | `payload.bin` and properties | update_engine | Usually yes; verified differently from the whole-file signature below |
| Incremental OTA | Patches against a specific source build | Recovery or update_engine | Usually yes, if signed, and only from the matching source build |
| Factory or fastboot images | Raw partition images and a flash script | fastboot | Usually requires an unlocked bootloader |
| Raw "download mode" packages | Partition table, programmer, all images | Vendor service tools | Not an owner maintenance path |

Full OTAs typically do **not** contain `recovery.img` (it is often regenerated on the device from a patch), userdata, or device-unique partitions (calibration, radio NV, persist). Inspect the package to see what it actually contains. Do not plan operations that would overwrite partitions that no available package can restore.

### Checking an OTA package's signature offline

Extract the OTA certificate that the device trusts, for example the PEM files inside `/system/etc/security/otacerts.zip`, which the shell user can usually read. Then run:

```
python3 -I tools/ota_signature.py package.zip releasekey.x509.pem
```

The tool checks the whole-file signature format that the reference non-A/B recovery uses [V2]. Its result answers one narrow question: is the package signed by the key in this certificate? It does **not** show whether a particular recovery will accept or install the package. Recovery acceptance also depends on:

- the keys that recovery trusts
- the key and digest types that the recovery version supports
- package metadata (device and build preconditions, timestamps, anti-rollback)
- updater compatibility checks
- the package type

Record the signature result and the expected recovery acceptance separately.

Reject packages that fail verification, including mirrors whose ZIP comment was rewritten. A rewritten comment breaks the whole-file signature even if the payload is unchanged.

## 5. Recovery path: conditions for it to work (Practice)

The table lists preconditions to establish before any change. It does not guarantee that a path works on a given device.

| Scenario | Candidate recovery path | Preconditions to establish |
|---|---|---|
| Bootloader locked, nothing modified | Apply the signed full OTA through stock recovery | A package of the same or newer build that passes the signature check. Confirmation that the device's recovery accepts it (anti-rollback and metadata rules) |
| Bootloader unlocked, one partition modified | Flash the stock image of that partition | A stock image extracted from a verified package, with a recorded hash. A rehearsal done before you test any modified image |
| Bootloader unlocked, unknown state | Flash all stock partitions that the OTA covers, then verify the fingerprint | All images available. Device-unique partitions untouched |
| Return to locked state | Relock only after **every** modified partition is stock again | A supported relock command. On many devices, relocking with modified partitions leaves the device unbootable |

Keep the hashes of every recovery artifact, store copies in two places, and rehearse the single-partition restore before you deploy any change.

## 6. Preserving owner configuration (Practice)

Unlocking and some recovery operations wipe userdata. Before you request approval, list everything that the owner depends on that lives in userdata. This includes:

- encryption and boot-time authentication settings
- remote access agents
- auto-start configuration
- SSH keys

Also define how each item will be restored. If these items cannot be restored, treat that as a reason to stop, the same as a technical blocker.

## Sources

- [V1] AOSP documentation, [Verified Boot: Boot flow](https://source.android.com/docs/security/features/verifiedboot/boot-flow) and [dm-verity](https://source.android.com/docs/security/features/verifiedboot/dm-verity). These pages are not versioned; they were read on 2026-12-06.
- [V2] [`bootable/recovery` `install/verifier.cpp`](https://android.googlesource.com/platform/bootable/recovery/+/refs/tags/android-10.0.0_r47/install/verifier.cpp) at `android-10.0.0_r47` (footer and EOCD checks).
- [V3] [`system/extras` `libfec/fec_private.h`](https://android.googlesource.com/platform/system/extras/+/refs/tags/android-10.0.0_r47/libfec/fec_private.h) and [`verity/build_verity_metadata.py`](https://android.googlesource.com/platform/system/extras/+/refs/tags/android-10.0.0_r47/verity/build_verity_metadata.py) at `android-10.0.0_r47` (metadata magic values, header layout, 32 KiB metadata area).
- AOSP documentation, [Signing builds for release](https://source.android.com/docs/core/ota/sign_builds), read on 2026-12-06.
