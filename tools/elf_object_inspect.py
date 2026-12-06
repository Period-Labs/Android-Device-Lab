#!/usr/bin/env python3
"""Inspect relocatable ELF objects (for example, Linux kernel modules).

Data objects in relocatable files often contain pointers that are zero in the
file and only become meaningful once relocations are applied. This tool
resolves RELA entries so that symbol contents can be interpreted statically.

Supported input (anything else is rejected, not guessed):
  - ELF64, little-endian, ET_REL (relocatable object)
  - relocations in SHT_RELA sections only; objects with SHT_REL sections are
    rejected because their addends are stored in the section data
  - `iface-comb` additionally requires a machine with a known 64-bit absolute
    data relocation (AArch64 R_AARCH64_ABS64, x86-64 R_X86_64_64)

Subcommands:
  symbols     Dump matching symbols, their bytes, and relocations inside them.
  xref        Find functions that reference a string literal. Coverage is
              partial; see cmd_xref.
  iface-comb  Decode a cfg80211 `struct ieee80211_iface_combination` array
              for one explicitly selected kernel layout.

Requires pyelftools. Run with `python3 -I` when the input is untrusted.
"""

import argparse
import bisect
import json
import re
import struct
import sys

from elftools.elf.elffile import ELFFile
from elftools.elf.relocation import RelocationSection

# NL80211 interface types (include/uapi/linux/nl80211.h).
NL80211_IFTYPES = {
    1: "ADHOC", 2: "STATION", 3: "AP", 4: "AP_VLAN", 5: "WDS", 6: "MONITOR",
    7: "MESH_POINT", 8: "P2P_CLIENT", 9: "P2P_GO", 10: "P2P_DEVICE", 11: "OCB",
    12: "NAN",
}

ET_REL = 1
# e_machine -> (name, 64-bit absolute data relocation type)
ABS64_RELOCATIONS = {183: ("AArch64", 257), 62: ("x86-64", 1)}

# Layouts of struct ieee80211_iface_combination on LP64 targets. Each entry
# lists only the leading fields shared by every kernel in the range; later
# fields (radar detection, beacon interval GCD) are not decoded. Fields up
# to beacon_int_infra_match are identical in both layouts; the stride
# differs because v3.10 added members after them. Check the target kernel's
# include/net/cfg80211.h before selecting a layout.
IFACE_COMB_LAYOUTS = {
    "lp64-v3.10+": {"stride": 24, "kernels": "Linux 3.10 and later (checked up to 4.14)"},
    "lp64-pre-v3.10": {"stride": 16, "kernels": "Linux before 3.10 (checked 3.4)"},
}
IFACE_COMB_FIELDS = "<IHBB"  # at offset 8, after the 8-byte limits pointer
IFACE_LIMIT_SIZE = 4         # struct ieee80211_iface_limit { u16 max; u16 types; }


class UnsupportedInput(Exception):
    pass


def check_header(fh):
    """Validate the ELF identification and return e_machine."""
    ident = fh.read(20)
    fh.seek(0)
    if len(ident) < 20 or ident[:4] != b"\x7fELF":
        raise UnsupportedInput("not an ELF file")
    if ident[4] != 2:
        raise UnsupportedInput("only ELF64 is supported (EI_CLASS=%d)" % ident[4])
    if ident[5] != 1:
        raise UnsupportedInput("only little-endian ELF is supported (EI_DATA=%d)" % ident[5])
    e_type = struct.unpack_from("<H", ident, 16)[0]
    if e_type != ET_REL:
        raise UnsupportedInput("only relocatable objects (ET_REL) are supported (e_type=%d)"
                               % e_type)
    return struct.unpack_from("<H", ident, 18)[0]


class RelocatableObject:
    def __init__(self, path):
        self._fh = open(path, "rb")
        self.e_machine = check_header(self._fh)
        self.elf = ELFFile(self._fh)
        self.sections = list(self.elf.iter_sections())
        for sec in self.sections:
            if sec["sh_type"] == "SHT_REL":
                raise UnsupportedInput("SHT_REL section %s: only RELA is supported" % sec.name)
        symtab = self.elf.get_section_by_name(".symtab")
        if symtab is None:
            raise UnsupportedInput("no .symtab: the object is stripped")
        self.symbols = list(symtab.iter_symbols())
        self.relocs = self._load_relocations()
        self.functions = sorted(
            (s["st_value"], s["st_size"], s.name, s["st_shndx"])
            for s in self.symbols
            if s["st_info"]["type"] == "STT_FUNC" and isinstance(s["st_shndx"], int))

    def _resolve(self, symtab, index):
        """Return (name, section index or None, value) for a relocation target."""
        sym = symtab.get_symbol(index)
        shndx = sym["st_shndx"] if isinstance(sym["st_shndx"], int) else None
        if sym.name:
            return sym.name, shndx, sym["st_value"]
        if shndx is not None:
            return self.sections[shndx].name, shndx, 0
        return "?", None, 0

    def _load_relocations(self):
        relocs = {}
        for sec in self.sections:
            if not isinstance(sec, RelocationSection):
                continue
            symtab = self.sections[sec["sh_link"]]
            table = relocs.setdefault(sec["sh_info"], {})
            for r in sec.iter_relocations():
                name, shndx, value = self._resolve(symtab, r["r_info_sym"])
                table[r["r_offset"]] = {
                    "type": r["r_info_type"], "target": name, "addend": r["r_addend"],
                    # section and offset the relocation points at, when defined here
                    "target_section": shndx,
                    "target_offset": None if shndx is None else value + r["r_addend"]}
        return relocs

    def find_symbol(self, name):
        for s in self.symbols:
            if s.name == name and isinstance(s["st_shndx"], int):
                return s
        raise KeyError("symbol %s not found or undefined" % name)

    def section_data(self, shndx):
        sec = self.sections[shndx]
        if sec["sh_type"] == "SHT_NOBITS":
            raise UnsupportedInput("section %s has no file data" % sec.name)
        return sec.data()

    def symbol_bytes(self, sym):
        data = self.section_data(sym["st_shndx"])
        start, end = sym["st_value"], sym["st_value"] + sym["st_size"]
        if end > len(data):
            raise UnsupportedInput("symbol %s extends past its section" % sym.name)
        return data[start:end]

    def relocations_in(self, shndx, start, size):
        table = self.relocs.get(shndx, {})
        return {off - start: table[off] for off in sorted(table)
                if start <= off < start + size}

    def symbol_at(self, shndx, offset):
        """Return the object symbol covering section offset, if any."""
        for s in self.symbols:
            if (s["st_shndx"] == shndx and s["st_info"]["type"] == "STT_OBJECT"
                    and s["st_value"] <= offset < s["st_value"] + max(s["st_size"], 1)):
                return s
        return None

    def function_containing(self, shndx, offset):
        candidates = [f for f in self.functions if f[3] == shndx]
        starts = [f[0] for f in candidates]
        i = bisect.bisect_right(starts, offset) - 1
        if i >= 0:
            value, size, name, _ = candidates[i]
            if size == 0 or offset < value + size:
                return "%s+0x%x" % (name, offset - value)
        return "%s+0x%x" % (self.sections[shndx].name, offset)


def cmd_symbols(obj, args):
    pattern = re.compile(args.pattern)
    out = []
    for s in obj.symbols:
        if not pattern.search(s.name) or not isinstance(s["st_shndx"], int):
            continue
        sec = obj.sections[s["st_shndx"]]
        entry = {"name": s.name, "section": sec.name, "offset": s["st_value"],
                 "size": s["st_size"], "type": s["st_info"]["type"]}
        if (s["st_info"]["type"] == "STT_OBJECT" and s["st_size"]
                and sec["sh_type"] != "SHT_NOBITS"):
            entry["bytes"] = obj.symbol_bytes(s).hex()
            entry["relocations"] = [
                {"at": off, "type": r["type"], "target": r["target"], "addend": r["addend"]}
                for off, r in obj.relocations_in(
                    s["st_shndx"], s["st_value"], s["st_size"]).items()]
        out.append(entry)
    return out


def cmd_xref(obj, args):
    """Find relocations that point into NUL-terminated strings containing a substring.

    Coverage is partial. Found: relocations of any type whose resolved target
    (section symbol or defined symbol, plus addend) falls inside a matching
    string in a `.rodata*` section, including references into the tail of a
    merged string. Not found: strings outside `.rodata*`, addresses built
    without a relocation to the string, references through other data
    objects (tables of string pointers are reported as the referencing
    object's section offset, not a function), and strings split across
    sections. An empty `referenced_by` list does not prove the string is
    unused.
    """
    needle = args.string.encode()
    results = []
    for shndx, sec in enumerate(obj.sections):
        if not sec.name.startswith(".rodata") or sec["sh_type"] == "SHT_NOBITS":
            continue
        data = sec.data()
        pos = data.find(needle)
        while pos != -1:
            start = data.rfind(b"\0", 0, pos) + 1
            nul = data.find(b"\0", pos)
            end = nul if nul != -1 else len(data)
            refs = []
            for where_shndx, table in obj.relocs.items():
                for off, r in table.items():
                    if (r["target_section"] == shndx
                            and start <= r["target_offset"] <= end):
                        refs.append(obj.function_containing(where_shndx, off))
            results.append({"section": sec.name, "offset": start,
                            "string": data[start:end].decode(errors="replace"),
                            "referenced_by": sorted(refs)})
            pos = data.find(needle, end + 1)
    return results


def decode_iface_limits(data, count):
    limits = []
    for i in range(count):
        max_ifaces, types = struct.unpack_from("<HH", data, i * IFACE_LIMIT_SIZE)
        limits.append({
            "max": max_ifaces,
            "types_mask": types,
            "types": [n for bit, n in sorted(NL80211_IFTYPES.items()) if types & (1 << bit)],
        })
    return limits


def cmd_iface_comb(obj, args):
    """Decode an ieee80211_iface_combination array for the selected layout.

    Decoded fields (common to both layouts): limits pointer (8 bytes, resolved
    through its relocation), num_different_channels (u32),
    max_interfaces (u16), n_limits (u8), beacon_int_infra_match (u8).
    """
    layout = IFACE_COMB_LAYOUTS[args.layout]
    stride = layout["stride"]
    if obj.e_machine not in ABS64_RELOCATIONS:
        raise UnsupportedInput("iface-comb: unsupported e_machine %d" % obj.e_machine)
    abs64 = ABS64_RELOCATIONS[obj.e_machine][1]
    sym = obj.find_symbol(args.symbol)
    data = obj.symbol_bytes(sym)
    if not data or len(data) % stride:
        raise UnsupportedInput("symbol size %d is not a positive multiple of the %d-byte "
                               "stride of layout %s" % (len(data), stride, args.layout))
    relocs = obj.relocations_in(sym["st_shndx"], sym["st_value"], sym["st_size"])
    for off in relocs:
        if off % stride:
            raise UnsupportedInput("relocation at +%d is not at a limits pointer; the "
                                   "layout does not match the object" % off)
    out = []
    for i in range(len(data) // stride):
        base = i * stride
        num_ch, max_if, n_limits, beacon_match = struct.unpack_from(
            IFACE_COMB_FIELDS, data, base + 8)
        entry = {"index": i, "num_different_channels": num_ch,
                 "max_interfaces": max_if, "n_limits": n_limits,
                 "beacon_int_infra_match": bool(beacon_match)}
        reloc = relocs.get(base)
        if reloc is None:
            if any(data[base:base + 8]):
                raise UnsupportedInput("entry %d: nonzero limits pointer without a relocation"
                                       % i)
            entry["limits"] = None  # not relocated in this object: unresolved
            out.append(entry)
            continue
        if reloc["type"] != abs64:
            raise UnsupportedInput("entry %d: relocation type %d is not the 64-bit absolute "
                                   "type %d" % (i, reloc["type"], abs64))
        shndx, offset = reloc["target_section"], reloc["target_offset"]
        if shndx is None:
            entry["limits_symbol"] = reloc["target"]
            entry["limits"] = None  # external symbol: unresolved
            out.append(entry)
            continue
        if n_limits == 0:
            raise UnsupportedInput("entry %d: n_limits is 0" % i)
        target = obj.section_data(shndx)
        size = IFACE_LIMIT_SIZE * n_limits
        if offset < 0 or offset + size > len(target):
            raise UnsupportedInput("entry %d: limits table [%d, %d) outside section %s"
                                   % (i, offset, offset + size, obj.sections[shndx].name))
        limit_sym = obj.symbol_at(shndx, offset)
        if limit_sym is not None and limit_sym["st_size"] and (
                offset + size > limit_sym["st_value"] + limit_sym["st_size"]):
            raise UnsupportedInput("entry %d: n_limits=%d overruns symbol %s"
                                   % (i, n_limits, limit_sym.name))
        entry["limits_symbol"] = limit_sym.name if limit_sym else None
        entry["limits"] = decode_iface_limits(target[offset:offset + size], n_limits)
        out.append(entry)
    return out


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("object", help="relocatable ELF file (for example a .ko)")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("symbols")
    s.add_argument("pattern", help="regular expression for symbol names")
    x = sub.add_parser("xref")
    x.add_argument("string", help="substring of a string literal")
    c = sub.add_parser("iface-comb")
    c.add_argument("symbol", help="name of the combination array symbol")
    c.add_argument("--layout", choices=sorted(IFACE_COMB_LAYOUTS), default="lp64-v3.10+",
                   help="structure layout of the target kernel (default: lp64-v3.10+)")
    args = p.parse_args(argv)
    handler = {"symbols": cmd_symbols, "xref": cmd_xref, "iface-comb": cmd_iface_comb}
    try:
        result = handler[args.cmd](RelocatableObject(args.object), args)
    except (UnsupportedInput, KeyError) as exc:
        print("error: %s" % (exc.args[0] if exc.args else exc), file=sys.stderr)
        return 2
    json.dump(result, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
