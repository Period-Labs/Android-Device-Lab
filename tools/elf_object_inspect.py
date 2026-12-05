#!/usr/bin/env python3
"""Inspect relocatable ELF objects (for example, Linux kernel modules).

Data objects in relocatable files often contain pointers that are zero in the
file and only become meaningful once relocations are applied. This tool
resolves RELA entries so that symbol contents can be interpreted statically.

Subcommands:
  symbols   Dump matching symbols, their bytes, and relocations inside them.
  xref      Find which functions reference a string literal.
  iface-comb  Decode a cfg80211 `struct ieee80211_iface_combination` array.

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


class RelocatableObject:
    def __init__(self, path):
        self._fh = open(path, "rb")
        self.elf = ELFFile(self._fh)
        self.sections = list(self.elf.iter_sections())
        symtab = self.elf.get_section_by_name(".symtab")
        if symtab is None:
            raise SystemExit("no .symtab: the object is stripped")
        self.symbols = list(symtab.iter_symbols())
        self.relocs = self._load_relocations()
        self.functions = sorted(
            (s["st_value"], s["st_size"], s.name, s["st_shndx"])
            for s in self.symbols
            if s["st_info"]["type"] == "STT_FUNC" and isinstance(s["st_shndx"], int))

    def _target_name(self, symtab, index):
        sym = symtab.get_symbol(index)
        if sym.name:
            return sym.name
        if isinstance(sym["st_shndx"], int):
            return self.sections[sym["st_shndx"]].name
        return "?"

    def _load_relocations(self):
        relocs = {}
        for sec in self.sections:
            if not isinstance(sec, RelocationSection):
                continue
            symtab = self.sections[sec["sh_link"]]
            table = relocs.setdefault(sec["sh_info"], {})
            for r in sec.iter_relocations():
                addend = r["r_addend"] if r.is_RELA() else 0
                table[r["r_offset"]] = (r["r_info_type"],
                                        self._target_name(symtab, r["r_info_sym"]),
                                        addend)
        return relocs

    def section_index(self, name):
        for i, s in enumerate(self.sections):
            if s.name == name:
                return i
        raise KeyError(name)

    def find_symbol(self, name):
        for s in self.symbols:
            if s.name == name and isinstance(s["st_shndx"], int):
                return s
        raise KeyError(name)

    def symbol_bytes(self, sym):
        sec = self.sections[sym["st_shndx"]]
        return sec.data()[sym["st_value"]:sym["st_value"] + sym["st_size"]]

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
                {"at": off, "type": t, "target": tgt, "addend": add}
                for off, (t, tgt, add) in obj.relocations_in(
                    s["st_shndx"], s["st_value"], s["st_size"]).items()]
        out.append(entry)
    return out


def cmd_xref(obj, args):
    needle = args.string.encode()
    results = []
    for shndx, sec in enumerate(obj.sections):
        if not sec.name.startswith(".rodata") or sec["sh_type"] == "SHT_NOBITS":
            continue
        data = sec.data()
        pos = data.find(needle)
        while pos != -1:
            start = data.rfind(b"\0", 0, pos) + 1
            end = data.index(b"\0", pos) if b"\0" in data[pos:] else len(data)
            refs = []
            for target_shndx, table in obj.relocs.items():
                for off, (_, tgt, add) in table.items():
                    if tgt == sec.name and add == start:
                        refs.append(obj.function_containing(target_shndx, off))
            results.append({"section": sec.name, "offset": start,
                            "string": data[start:end].decode(errors="replace"),
                            "referenced_by": sorted(refs)})
            pos = data.find(needle, end)
    return results


def decode_iface_limits(data, count):
    limits = []
    for i in range(count):
        max_ifaces, types = struct.unpack_from("<HH", data, i * 4)
        limits.append({
            "max": max_ifaces,
            "types_mask": types,
            "types": [n for bit, n in sorted(NL80211_IFTYPES.items()) if types & (1 << bit)],
        })
    return limits


def cmd_iface_comb(obj, args):
    """Decode an ieee80211_iface_combination array.

    Layout (Linux 3.17 or later, 64-bit): limits pointer (8),
    num_different_channels (u32), max_interfaces (u16), n_limits (u8),
    beacon_int_infra_match (u8), radar_detect_widths (u8),
    radar_detect_regions (u8), padding to 24 bytes. Use --entry-size if the
    target kernel uses a different layout.
    """
    sym = obj.find_symbol(args.symbol)
    data = obj.symbol_bytes(sym)
    relocs = obj.relocations_in(sym["st_shndx"], sym["st_value"], sym["st_size"])
    out = []
    for i in range(len(data) // args.entry_size):
        base = i * args.entry_size
        num_ch, max_if, n_limits, beacon_match = struct.unpack_from("<IHBB", data, base + 8)
        entry = {"index": i, "num_different_channels": num_ch,
                 "max_interfaces": max_if, "n_limits": n_limits,
                 "beacon_int_infra_match": bool(beacon_match)}
        reloc = relocs.get(base)
        if reloc:
            _, target, addend = reloc
            shndx = obj.section_index(target) if target.startswith(".") else None
            if shndx is None:
                lsym = obj.find_symbol(target)
                shndx, addend = lsym["st_shndx"], lsym["st_value"] + addend
            limit_sym = obj.symbol_at(shndx, addend)
            raw = obj.sections[shndx].data()[addend:addend + 4 * n_limits]
            entry["limits_symbol"] = limit_sym.name if limit_sym else None
            entry["limits"] = decode_iface_limits(raw, n_limits)
        else:
            entry["limits"] = None  # pointer not relocated: cannot resolve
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
    c.add_argument("--entry-size", type=int, default=24)
    args = p.parse_args(argv)
    obj = RelocatableObject(args.object)
    handler = {"symbols": cmd_symbols, "xref": cmd_xref, "iface-comb": cmd_iface_comb}
    json.dump(handler[args.cmd](obj, args), sys.stdout, indent=2)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
