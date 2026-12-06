"""Build minimal synthetic ELF64 relocatable objects for tests.

The objects mimic the layout of a Linux kernel module (ET_REL with RELA
sections) without containing any real firmware or driver code.
"""

import struct

ET_REL = 1
EM_AARCH64 = 183
SHT_PROGBITS, SHT_SYMTAB, SHT_STRTAB, SHT_RELA, SHT_REL = 1, 2, 3, 4, 9
SHF_WRITE, SHF_ALLOC, SHF_EXECINSTR, SHF_MERGE, SHF_STRINGS, SHF_INFO_LINK = (
    0x1, 0x2, 0x4, 0x10, 0x20, 0x40)
STB_LOCAL, STB_GLOBAL = 0, 1
STT_NOTYPE, STT_OBJECT, STT_FUNC, STT_SECTION = 0, 1, 2, 3
R_AARCH64_ABS64 = 257
R_AARCH64_PREL32 = 261


class _StrTab:
    def __init__(self):
        self.data = bytearray(b"\0")
        self.index = {"": 0}

    def add(self, name):
        if name not in self.index:
            self.index[name] = len(self.data)
            self.data += name.encode() + b"\0"
        return self.index[name]


def build(sections, symbols, relocations, machine=EM_AARCH64,
          reloc_type=R_AARCH64_ABS64, rel=False):
    """Return the bytes of an ELF64 little-endian relocatable object.

    sections:    list of (name, flags, bytes)
    symbols:     list of (name, section_name, value, size, type, bind)
    relocations: list of (section_name, offset, target, addend[, type]) where
                 target is either a symbol name or a section name; type
                 defaults to reloc_type
    rel:         emit SHT_REL sections (addend dropped) instead of SHT_RELA
    """
    shstr, strtab = _StrTab(), _StrTab()
    sec_names = [s[0] for s in sections]
    sec_index = {name: i + 1 for i, name in enumerate(sec_names)}

    # Symbol table: null, one section symbol per section, local symbols,
    # then global symbols.
    syms = [(0, 0, 0, 0, 0)]  # name, info, shndx, value, size
    sym_index = {}
    for name in sec_names:
        sym_index[name] = len(syms)
        syms.append((0, (STB_LOCAL << 4) | STT_SECTION, sec_index[name], 0, 0))
    ordered = ([s for s in symbols if s[5] == STB_LOCAL]
               + [s for s in symbols if s[5] != STB_LOCAL])
    first_global = len(syms) + sum(1 for s in symbols if s[5] == STB_LOCAL)
    for name, sec, value, size, typ, bind in ordered:
        sym_index[name] = len(syms)
        syms.append((strtab.add(name), (bind << 4) | typ, sec_index[sec], value, size))
    symtab = b"".join(struct.pack("<IBBHQQ", n, info, 0, shndx, value, size)
                      for n, info, shndx, value, size in syms)

    rela_by_sec = {}
    for sec, off, target, addend, *typ in relocations:
        info = (sym_index[target] << 32) | (typ[0] if typ else reloc_type)
        entry = (struct.pack("<QQ", off, info) if rel
                 else struct.pack("<QQq", off, info, addend))
        rela_by_sec.setdefault(sec, bytearray()).extend(entry)

    # Section header entries: (name, type, flags, data, link, info, align, entsize)
    shdrs = []
    for name, flags, data in sections:
        shdrs.append((name, SHT_PROGBITS, flags, bytes(data), 0, 0, 8, 0))
    n_base = len(shdrs)
    symtab_idx = n_base + 1 + len(rela_by_sec)
    for sec, data in rela_by_sec.items():
        shdrs.append(((".rel" if rel else ".rela") + sec, SHT_REL if rel else SHT_RELA,
                      SHF_INFO_LINK, bytes(data), symtab_idx, sec_index[sec], 8,
                      16 if rel else 24))
    shdrs.append((".symtab", SHT_SYMTAB, 0, symtab, symtab_idx + 1, first_global, 8, 24))
    shdrs.append((".strtab", SHT_STRTAB, 0, bytes(strtab.data), 0, 0, 1, 0))
    shdrs.append((".shstrtab", SHT_STRTAB, 0, b"", 0, 0, 1, 0))
    for h in shdrs:
        shstr.add(h[0])
    shdrs[-1] = shdrs[-1][:3] + (bytes(shstr.data),) + shdrs[-1][4:]

    out = bytearray(64)
    offsets = []
    for h in shdrs:
        while len(out) % 8:
            out += b"\0"
        offsets.append(len(out))
        out += h[3]
    while len(out) % 8:
        out += b"\0"
    shoff = len(out)
    out += b"\0" * 64  # null section header
    for (name, typ, flags, data, link, info, align, entsize), off in zip(shdrs, offsets):
        out += struct.pack("<IIQQQQIIQQ", shstr.index[name], typ, flags, 0, off,
                           len(data), link, info, align, entsize)
    ident = b"\x7fELF" + bytes([2, 1, 1, 0]) + b"\0" * 8
    struct.pack_into("<16sHHIQQQIHHHHHH", out, 0, ident, ET_REL, machine, 1, 0, 0,
                     shoff, 0, 64, 0, 0, 64, len(shdrs) + 1, len(shdrs))
    return bytes(out)
