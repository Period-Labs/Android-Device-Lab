# Verified Boot, write constraints, and recovery assessment

Before you plan any firmware change, find out (1) how the device verifies its partitions, (2) whether a *supported* way exists to write the partition you need to change, and (3) how to return the device to stock. Only read-only steps are described as checks. Every step that changes the device requires explicit owner approval.

## 1. Identify the Verified Boot scheme (read-only)

| Observation | Indicates |
|---|---|
| `ro.boot.vbmeta.*` properties and a `vbmeta` partition are present | Android Verified Boot 2.0 (AVB) |
| No `vbmeta`, `/verity_key` present in the root filesystem, `ro.boot.veritymode` set | Verified Boot 1.0 with dm-verity |
| `ro.boot.verifiedbootstate` | `green` = locked and stock; `orange` = unlocked; `yellow` = custom key |
| `ro.boot.flash.locked` | `1` = bootloader locked |
| `ro.oem_unlock_supported`, `sys.oem_unlock_allowed` | Whether the platform supports OEM unlock and whether the developer option is enabled. This does not mean a working unlock path exists |

### Runtime dm-verity versus image metadata

An image can carry verity metadata even when the device mounts the partition without dm-verity. Check both:

- **Runtime:** in `cat /proc/mounts`, a partition mounted from `/dev/block/dm-N` (or `/dev/root` backed by dm) is behind device-mapper. A partition mounted directly from `/dev/block/mmcblkXpY` is not.
- **Image:** `tools/verity_metadata.py <image>` finds Verified Boot 1.0 metadata after the filesystem and decodes the dm-verity table (data blocks, hash algorithm, root digest, salt). Magic `0xB001B001` means enabled. `VOFF` means explicitly disabled.

If the runtime mount does not use dm-verity, a modified filesystem on that partition does not fail verification. **This does not make the partition writable.** It only removes one obstacle that applies after writing.

## 2. Write constraints for a partition

A partition can be changed only through one of these paths:

| Path | Requirements | Supported? |
|---|---|---|
| Signed OTA applied by recovery or update_engine | A package signed with the device's OTA key. Only the vendor can produce it | Yes, but the content is limited to vendor-provided builds |
| `fastboot flash` | Unlocked bootloader | Only if the vendor provides an unlock method |
| Writes from a running system | Root plus a writable mount | Requires unlocking in practice |
| Low-level download modes (for example SoC emergency download) | Vendor-signed programmers and tools | Not a supported maintenance path for owners. Do not use it |

Record a **BLOCKED** status when no supported path can write the required partition. Do not substitute unverified or third-party methods.

## 3. Bootloader unlock: confirming a supported method

1. Check the vendor's official documentation and support channels for an unlock method for the exact model. Get a written answer when possible.
2. Check whether the method depends on a vendor online service, such as an unlock app that contacts a server. These services can be withdrawn without notice. Older models are affected most often.
3. If you cannot confirm a supported, currently working method, mark the project **BLOCKED** and stop. Do not research or run bypasses, third-party unlock tools, unofficial APKs, or emergency download modes.
4. If a supported method exists, list its consequences before you request approval:
   - userdata is wiped, so all owner configuration must be recreated
   - hardware-backed keys are invalidated
   - DRM level may drop
   - boot warnings appear
   - warranty terms may apply

## 4. OTA packages versus factory images

| Type | Typical contents | Applied by | Locked bootloader |
|---|---|---|---|
| Full block-based OTA | `*.new.dat.br` and transfer lists, `boot.img`, firmware updates, updater, signature in the ZIP comment | Stock recovery | Yes, if the package is signed with the device key |
| Incremental OTA | Patches against a specific source build | Recovery or update_engine | Yes, if signed, and only from the matching source build |
| Factory or fastboot images | Raw partition images and a flash script | fastboot | No, requires an unlocked bootloader |
| Raw "download mode" packages | Partition table, programmer, all images | Vendor service tools | Not an owner maintenance path |

Full OTAs usually do **not** contain `recovery.img`, userdata, or device-unique partitions (calibration, radio NV, persist). These partitions cannot be restored from an OTA, so never plan operations that would overwrite them.

### Verifying an OTA package offline

Extract the OTA certificate that the device trusts (for example the PEM files inside `/system/etc/security/otacerts.zip`, which the shell user can read) and run:

```
python3 -I tools/ota_signature.py package.zip releasekey.x509.pem
```

Reject packages that fail verification, including mirrors whose ZIP comment was rewritten. A rewritten comment breaks the whole-file signature even if the payload is unchanged.

## 5. Recovery path: conditions for it to work

| Scenario | Recovery path | Preconditions |
|---|---|---|
| Bootloader locked, nothing modified | Apply the signed full OTA through stock recovery | A verified package of the same or newer build. Recovery anti-rollback rules allow it |
| Bootloader unlocked, one partition modified | Flash the stock image of that partition | A stock image extracted from a verified package, with a recorded hash. A rehearsal done before you test any modified image |
| Bootloader unlocked, unknown state | Flash all stock partitions that the OTA covers, then verify the fingerprint | All images available. Device-unique partitions untouched |
| Return to locked state | Relock only after **every** modified partition is stock again | A supported relock command. Relocking with modified partitions can leave the device unbootable |

Keep the hashes of every recovery artifact, store copies in two places, and rehearse the single-partition restore before you deploy any change.

## 6. Preserving owner configuration

Unlocking and some recovery operations wipe userdata. Before you request approval, list everything that the owner depends on that lives in userdata. This includes encryption and boot-time authentication settings, remote access agents, auto-start configuration, and SSH keys. Also define how each item will be restored. If these items cannot be restored, treat that as a reason to stop, the same as a technical blocker.
