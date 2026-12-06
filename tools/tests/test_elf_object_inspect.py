"""Tests for elf_object_inspect. All inputs are synthetic."""

import struct

import pytest

import elf_object_inspect as eoi
import synthetic_elf as se
from helpers import run_tool


def module_parts(comb=None, n_limits=(2, 2)):
    # Two limit tables in .rodata: {3: STATION}{1: ADHOC|AP} and {1: STATION}{1: MONITOR}
    limits_a = struct.pack("<HHHH", 3, 1 << 2, 1, (1 << 1) | (1 << 3))
    limits_b = struct.pack("<HHHH", 1, 1 << 2, 1, 1 << 6)
    strings = b"\0example: concurrency enabled\0other\0"
    # Two 24-byte combinations; pointers are zero and filled by relocations.
    if comb is None:
        comb = (struct.pack("<QIHBBBB6x", 0, 1, 3, n_limits[0], 0, 0, 0)
                + struct.pack("<QIHBBBB6x", 0, 2, 2, n_limits[1], 1, 0, 0))
    sections = [
        (".text", se.SHF_ALLOC | se.SHF_EXECINSTR, b"\x00" * 32),
        (".rodata", se.SHF_ALLOC, limits_a + limits_b),
        (".rodata.str1.1", se.SHF_ALLOC | se.SHF_MERGE | se.SHF_STRINGS, strings),
        (".data", se.SHF_ALLOC | se.SHF_WRITE, comb),
    ]
    symbols = [
        ("limits_a", ".rodata", 0, 8, se.STT_OBJECT, se.STB_LOCAL),
        ("limits_b", ".rodata", 8, 8, se.STT_OBJECT, se.STB_LOCAL),
        ("example_combination", ".data", 0, len(comb), se.STT_OBJECT, se.STB_LOCAL),
        ("first_func", ".text", 0, 16, se.STT_FUNC, se.STB_GLOBAL),
        ("second_func", ".text", 16, 16, se.STT_FUNC, se.STB_GLOBAL),
    ]
    relocations = [
        (".data", 0, ".rodata", 0),
        (".data", 24, "limits_b", 0),           # via a named symbol
        (".text", 20, ".rodata.str1.1", 1),     # second_func uses the string
        (".text", 8, ".rodata.str1.1", 10),     # first_func uses its tail
    ]
    return sections, symbols, relocations


def write(tmp_path, data, name="synthetic.ko"):
    path = tmp_path / name
    path.write_bytes(data)
    return str(path)


def make_module(tmp_path, **kwargs):
    sections, symbols, relocations = module_parts()
    return write(tmp_path, se.build(sections, symbols, relocations, **kwargs))


def test_iface_combination_decoding(tmp_path):
    rc, combos = run_tool(eoi, [make_module(tmp_path), "iface-comb", "example_combination"])
    assert rc == 0
    assert [c["num_different_channels"] for c in combos] == [1, 2]
    assert combos[0]["limits_symbol"] == "limits_a"
    assert combos[0]["limits"][0] == {"max": 3, "types_mask": 4, "types": ["STATION"]}
    assert combos[0]["limits"][1]["types"] == ["ADHOC", "AP"]
    assert combos[1]["limits_symbol"] == "limits_b"
    assert combos[1]["limits"][1]["types"] == ["MONITOR"]
    assert combos[1]["beacon_int_infra_match"] is True


def test_iface_combination_x86_64(tmp_path):
    ko = make_module(tmp_path, machine=62, reloc_type=1)
    rc, combos = run_tool(eoi, [ko, "iface-comb", "example_combination"])
    assert rc == 0 and combos[1]["limits_symbol"] == "limits_b"


def test_iface_combination_pre_3_10_layout(tmp_path):
    comb = (struct.pack("<QIHBB", 0, 1, 3, 2, 0) + struct.pack("<QIHBB", 0, 2, 2, 2, 1))
    sections, symbols, relocations = module_parts(comb=comb)
    relocations[1] = (".data", 16, "limits_b", 0)
    ko = write(tmp_path, se.build(sections, symbols, relocations))
    rc, combos = run_tool(eoi, [ko, "iface-comb", "example_combination",
                                "--layout", "lp64-pre-v3.10"])
    assert rc == 0 and [c["limits_symbol"] for c in combos] == ["limits_a", "limits_b"]
    # The same bytes decoded with the wrong layout are rejected, not guessed.
    rc, _ = run_tool(eoi, [ko, "iface-comb", "example_combination"])
    assert rc == 2


def test_symbol_dump_includes_relocations(tmp_path):
    rc, syms = run_tool(eoi, [make_module(tmp_path), "symbols", "^example_"])
    assert rc == 0 and len(syms) == 1
    targets = [(r["at"], r["target"]) for r in syms[0]["relocations"]]
    assert targets == [(0, ".rodata"), (24, "limits_b")]


def test_string_xref_includes_tail_references(tmp_path):
    rc, hits = run_tool(eoi, [make_module(tmp_path), "xref", "concurrency"])
    assert rc == 0
    assert hits[0]["string"] == "example: concurrency enabled"
    assert hits[0]["referenced_by"] == ["first_func+0x8", "second_func+0x4"]


def test_string_xref_unreferenced(tmp_path):
    rc, hits = run_tool(eoi, [make_module(tmp_path), "xref", "other"])
    assert rc == 0 and hits[0]["referenced_by"] == []


# --- rejected inputs ----------------------------------------------------------

def patched(tmp_path, offset, value):
    data = bytearray(se.build(*module_parts()))
    data[offset:offset + len(value)] = value
    return write(tmp_path, bytes(data), "patched.ko")


@pytest.mark.parametrize("offset,value,message", [
    (4, b"\x01", "ELF64"),                 # ELFCLASS32
    (5, b"\x02", "little-endian"),         # big-endian
    (16, struct.pack("<H", 2), "ET_REL"),  # ET_EXEC
    (0, b"NOPE", "not an ELF"),
])
def test_rejects_unsupported_headers(tmp_path, capsys, offset, value, message):
    rc, _ = run_tool(eoi, [patched(tmp_path, offset, value), "symbols", "."])
    assert rc == 2 and message in capsys.readouterr().err


def test_rejects_rel_sections(tmp_path, capsys):
    ko = make_module(tmp_path, rel=True)
    rc, _ = run_tool(eoi, [ko, "symbols", "."])
    assert rc == 2 and "only RELA" in capsys.readouterr().err


def test_iface_comb_rejects_unsupported_machine(tmp_path, capsys):
    ko = make_module(tmp_path, machine=40)  # ARM (32-bit machine number)
    rc, _ = run_tool(eoi, [ko, "iface-comb", "example_combination"])
    assert rc == 2 and "e_machine" in capsys.readouterr().err


def test_iface_comb_rejects_wrong_relocation_type(tmp_path, capsys):
    sections, symbols, relocations = module_parts()
    relocations[0] = (".data", 0, ".rodata", 0, se.R_AARCH64_PREL32)
    ko = write(tmp_path, se.build(sections, symbols, relocations))
    rc, _ = run_tool(eoi, [ko, "iface-comb", "example_combination"])
    assert rc == 2 and "relocation type" in capsys.readouterr().err


def test_iface_comb_rejects_size_not_multiple_of_stride(tmp_path, capsys):
    sections, symbols, relocations = module_parts()
    symbols[2] = ("example_combination", ".data", 0, 40, se.STT_OBJECT, se.STB_LOCAL)
    ko = write(tmp_path, se.build(sections, symbols, relocations))
    rc, _ = run_tool(eoi, [ko, "iface-comb", "example_combination"])
    assert rc == 2 and "stride" in capsys.readouterr().err


@pytest.mark.parametrize("n_limits,message", [((3, 2), "overruns symbol"),
                                              ((200, 2), "outside section"),
                                              ((0, 2), "n_limits is 0")])
def test_iface_comb_rejects_bad_limit_counts(tmp_path, capsys, n_limits, message):
    sections, symbols, relocations = module_parts(n_limits=n_limits)
    ko = write(tmp_path, se.build(sections, symbols, relocations))
    rc, _ = run_tool(eoi, [ko, "iface-comb", "example_combination"])
    assert rc == 2 and message in capsys.readouterr().err


def test_iface_comb_unrelocated_pointer_is_unresolved(tmp_path):
    sections, symbols, relocations = module_parts()
    ko = write(tmp_path, se.build(sections, symbols, relocations[1:]))
    rc, combos = run_tool(eoi, [ko, "iface-comb", "example_combination"])
    assert rc == 0 and combos[0]["limits"] is None and combos[1]["limits"]
