#!/usr/bin/env python3
"""List and compare the function-pointer slots of a C struct across headers.

Vendor HAL interfaces are often a struct of function pointers that one
library fills in and another library calls by slot (for example the legacy
Wi-Fi HAL `wifi_hal_fn` table). If two source trees declare the struct with
a different number or order of fields, a component rebuilt from one tree
calls the wrong function or overruns the table.

Scope: this is a narrow, textual slot-name comparison. It answers only
"do both headers declare the same function-pointer field names in the same
order?". It does NOT establish ABI compatibility. Parameter and return
types, calling conventions, pointer size and alignment of the target ABI,
and build-time configuration are not checked. Use a compiler-based check
(for example `offsetof` assertions built for the target) before relying on a
layout.

The result is reported as indeterminate, rather than guessed, when either
header contains preprocessor directives inside the struct (conditional
fields change the layout per build), members that are not single function
pointers (data members, nested aggregates, multiple declarators), or no
function pointers at all.

Exit status: 0 slot names match, 1 slot names differ, 2 indeterminate or
input error.
"""

import argparse
import json
import re
import sys

FNPTR = re.compile(r"\(\s*\*\s*(\w+)\s*\)\s*\(")
SCOPE = ("slot-name order only; not an ABI compatibility check (types, calling "
         "convention, target pointer size and build configuration are not compared)")


def strip_comments(text):
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    return re.sub(r"//[^\n]*", "", text)


def _match_brace(text, open_index):
    depth = 0
    for i in range(open_index, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return i
    raise KeyError("unbalanced braces")


def struct_body(text, name):
    """Return the body of `typedef struct {...} name;` or `struct name {...}`."""
    text = strip_comments(text)
    m = re.search(r"\bstruct\s+%s\s*\{" % re.escape(name), text)
    if m:
        start = m.end() - 1
        return text[start + 1:_match_brace(text, start)]
    m = re.search(r"\}\s*%s\s*;" % re.escape(name), text)
    if not m:
        raise KeyError("struct %s not found" % name)
    end = m.start()
    depth = 0
    for i in range(end, -1, -1):
        if text[i] == "}":
            depth += 1
        elif text[i] == "{":
            depth -= 1
            if depth == 0:
                return text[i + 1:end]
    raise KeyError("unbalanced braces for %s" % name)


def split_members(body):
    """Split a struct body into top-level declarations."""
    members, depth, current = [], 0, []
    for ch in body:
        if ch in "({[":
            depth += 1
        elif ch in ")}]":
            depth -= 1
        if ch == ";" and depth == 0:
            members.append(" ".join("".join(current).split()))
            current = []
        else:
            current.append(ch)
    tail = " ".join("".join(current).split())
    if tail:
        members.append(tail)
    return [m for m in members if m]


def has_top_level_comma(decl):
    depth = 0
    for ch in decl:
        if ch in "({[":
            depth += 1
        elif ch in ")}]":
            depth -= 1
        elif ch == "," and depth == 0:
            return True
    return False


def parse_struct(text, name):
    body = struct_body(text, name)
    directives = sorted({line.strip() for line in body.splitlines()
                         if line.strip().startswith("#")})
    body = "\n".join(line for line in body.splitlines()
                     if not line.strip().startswith("#"))
    slots, others = [], []
    for decl in split_members(body):
        names = FNPTR.findall(decl)
        if len(names) == 1 and "{" not in decl and not has_top_level_comma(decl):
            slots.append({"index": len(slots), "name": names[0], "declaration": decl})
        else:
            others.append(decl)
    reasons = []
    if directives:
        reasons.append("preprocessor directives inside the struct")
    if others:
        reasons.append("members that are not single function pointers")
    if not slots:
        reasons.append("no function-pointer members found")
    return {"count": len(slots), "slots": slots, "other_members": others,
            "preprocessor": directives, "determinate": not reasons,
            "indeterminate_reasons": reasons}


def function_pointer_slots(text, name, pointer_size=8):
    """Return (slots, parse result). Offsets assume every member is one pointer."""
    parsed = parse_struct(text, name)
    for slot in parsed["slots"]:
        slot["offset_if_all_pointers"] = (slot["index"] * pointer_size
                                          if parsed["determinate"] else None)
    return parsed["slots"], parsed


def compare(a, b):
    """Compare two parse results. Returns a dict with a narrow status."""
    a_slots, b_slots = a["slots"], b["slots"]
    name_diffs, decl_diffs = [], []
    for i in range(max(len(a_slots), len(b_slots))):
        sa = a_slots[i] if i < len(a_slots) else None
        sb = b_slots[i] if i < len(b_slots) else None
        na, nb = sa and sa["name"], sb and sb["name"]
        if na != nb:
            name_diffs.append({"index": i, "a": na, "b": nb})
        elif sa["declaration"] != sb["declaration"]:
            decl_diffs.append({"index": i, "a": sa["declaration"], "b": sb["declaration"]})
    if not (a["determinate"] and b["determinate"]):
        status = "indeterminate"
    elif name_diffs:
        status = "slot-names-differ"
    else:
        status = "slot-names-match"
    return {"status": status, "scope": SCOPE, "slot_name_differences": name_diffs,
            "declaration_text_differences": decl_diffs}


EXIT = {"slot-names-match": 0, "slot-names-differ": 1, "indeterminate": 2}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("struct", help="struct or typedef name, e.g. wifi_hal_fn")
    p.add_argument("header", help="header file")
    p.add_argument("other", nargs="?", help="second header to compare against")
    p.add_argument("--pointer-size", type=int, default=8,
                   help="pointer size used for the informational offsets (default 8)")
    args = p.parse_args(argv)
    if args.pointer_size <= 0:
        p.error("--pointer-size must be positive")
    results = {}
    try:
        for key, path in (("a", args.header), ("b", args.other)):
            if path is None:
                continue
            with open(path, encoding="utf-8", errors="replace") as fh:
                _, results[key] = function_pointer_slots(fh.read(), args.struct,
                                                         args.pointer_size)
    except KeyError as exc:
        json.dump({"status": "indeterminate", "error": str(exc.args[0])}, sys.stdout, indent=2)
        sys.stdout.write("\n")
        return 2
    if "b" in results:
        results.update(compare(results["a"], results["b"]))
        status = results["status"]
    else:
        results["scope"] = SCOPE
        status = "slot-names-match" if results["a"]["determinate"] else "indeterminate"
    json.dump(results, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return EXIT[status]


if __name__ == "__main__":
    sys.exit(main())
