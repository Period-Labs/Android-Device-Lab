"""Tests for c_struct_fnptr. All headers are synthetic."""

import pytest

import c_struct_fnptr as csf
from helpers import run_tool

BASE = """
typedef struct {
    /* first */
    int (*init)(void *handle);
    int (*cleanup)(void *handle);
    int (*set_mode)(void *handle, int mode);
} example_fn;
"""

INSERTED = """
typedef struct {
    int (*init)(void *handle);
    int (*cleanup)(void *handle);
    int (*vendor_extra)(void *handle, const char *name);
    int (*set_mode)(void *handle, int mode);
} example_fn;
"""

CONDITIONAL = """
typedef struct {
    int (*init)(void *handle);
    int (*cleanup)(void *handle);
#ifdef VENDOR_EXTENSION
    int (*vendor_extra)(void *handle, const char *name); // inserted
#endif
    int (*set_mode)(void *handle, int mode);
} example_fn;
"""

DATA_MEMBER = """
struct example_fn {
    int (*init)(void *handle);
    unsigned int flags;
    int (*cleanup)(void *handle);
    int (*set_mode)(void *handle, int mode);
};
"""

SIGNATURE_CHANGED = """
typedef struct {
    int (*init)(void *handle);
    long (*cleanup)(void *handle, int force);
    int (*set_mode)(void *handle, int mode);
} example_fn;
"""


def compare(tmp_path, a, b):
    pa, pb = tmp_path / "a.h", tmp_path / "b.h"
    pa.write_text(a)
    pb.write_text(b)
    return run_tool(csf, ["example_fn", str(pa), str(pb)])


def test_slot_names_match_is_not_an_abi_claim(tmp_path):
    rc, result = compare(tmp_path, BASE, BASE)
    assert rc == 0 and result["status"] == "slot-names-match"
    assert "abi_compatible" not in result
    assert "not an ABI compatibility check" in result["scope"]


def test_inserted_slot_differs(tmp_path):
    rc, result = compare(tmp_path, BASE, INSERTED)
    assert rc == 1 and result["status"] == "slot-names-differ"
    assert result["a"]["count"] == 3 and result["b"]["count"] == 4
    assert result["slot_name_differences"][0] == {"index": 2, "a": "set_mode",
                                                  "b": "vendor_extra"}


def test_conditional_fields_are_indeterminate(tmp_path):
    rc, result = compare(tmp_path, BASE, CONDITIONAL)
    assert rc == 2 and result["status"] == "indeterminate"
    assert result["b"]["preprocessor"] == ["#endif", "#ifdef VENDOR_EXTENSION"]
    assert result["b"]["indeterminate_reasons"]


def test_non_pointer_member_is_indeterminate(tmp_path):
    rc, result = compare(tmp_path, BASE, DATA_MEMBER)
    assert rc == 2 and result["status"] == "indeterminate"
    assert result["b"]["other_members"] == ["unsigned int flags"]
    assert all(s["offset_if_all_pointers"] is None for s in result["b"]["slots"])


def test_signature_changes_are_reported_but_names_match(tmp_path):
    rc, result = compare(tmp_path, BASE, SIGNATURE_CHANGED)
    assert rc == 0 and result["status"] == "slot-names-match"
    assert [d["index"] for d in result["declaration_text_differences"]] == [1]


@pytest.mark.parametrize("body", ["int a, (*b)(void);", "struct { int x; } nested;",
                                  ""])
def test_ambiguous_members_are_indeterminate(tmp_path, body):
    rc, result = compare(tmp_path, BASE, "struct example_fn { %s };" % body)
    assert rc == 2 and result["status"] == "indeterminate"


def test_missing_struct(tmp_path):
    rc, result = compare(tmp_path, BASE, "struct other { int (*x)(void); };")
    assert rc == 2 and "not found" in result["error"]


def test_single_header_listing(tmp_path):
    path = tmp_path / "a.h"
    path.write_text(BASE)
    rc, result = run_tool(csf, ["example_fn", str(path)])
    assert rc == 0
    assert [s["offset_if_all_pointers"] for s in result["a"]["slots"]] == [0, 8, 16]
