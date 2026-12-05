#!/usr/bin/env python3
"""List and compare function-pointer fields of a C struct across headers.

Vendor HAL interfaces are often a struct of function pointers that one
library fills in and another library calls by offset (for example the legacy
Wi-Fi HAL `wifi_hal_fn` table). If two source trees define the struct with a
different number or order of fields, a component rebuilt from one tree will
call the wrong function or overrun the table. Comparing slot indexes before
rebuilding a component catches this ABI mismatch.

Limitations: the parser is textual. It handles comments and ignores
preprocessor directives, but reports them as warnings because conditional
fields change the layout depending on build flags. Only pointer-sized fields
(function pointers) are counted; structs that mix other members need a real
compiler-based check.
"""

import argparse
import json
import re
import sys

FNPTR = re.compile(r"\(\s*\*\s*(\w+)\s*\)\s*\(")


def struct_body(text, name):
    """Return the body of `typedef struct { ... } name;` or `struct name {...};`."""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"//[^\n]*", "", text)
    m = re.search(r"\}\s*%s\s*;" % re.escape(name), text)
    if m:
        end = m.start()
    else:
        m = re.search(r"struct\s+%s\s*\{" % re.escape(name), text)
        if not m:
            raise KeyError("struct %s not found" % name)
        end = None
        start = m.end()
    if end is not None:
        depth, i = 0, end
        while i >= 0:
            if text[i] == "}":
                depth += 1
            elif text[i] == "{":
                depth -= 1
                if depth == 0:
                    return text[i + 1:end]
            i -= 1
        raise KeyError("unbalanced braces for %s" % name)
    depth, i = 1, start
    while depth:
        depth += {"{": 1, "}": -1}.get(text[i], 0)
        i += 1
    return text[start:i - 1]


def function_pointer_slots(text, name, pointer_size=8):
    body = struct_body(text, name)
    warnings = sorted({line.strip() for line in body.splitlines()
                       if line.strip().startswith("#")})
    slots = [{"index": i, "offset": i * pointer_size, "name": field}
             for i, field in enumerate(FNPTR.findall(body))]
    return slots, warnings


def compare(a_slots, b_slots):
    diffs = []
    for i in range(max(len(a_slots), len(b_slots))):
        a = a_slots[i]["name"] if i < len(a_slots) else None
        b = b_slots[i]["name"] if i < len(b_slots) else None
        if a != b:
            diffs.append({"index": i, "a": a, "b": b})
    return diffs


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("struct", help="struct or typedef name, e.g. wifi_hal_fn")
    p.add_argument("header", help="header file")
    p.add_argument("other", nargs="?", help="second header to compare against")
    p.add_argument("--pointer-size", type=int, default=8)
    args = p.parse_args(argv)
    with open(args.header, encoding="utf-8", errors="replace") as fh:
        a_slots, a_warn = function_pointer_slots(fh.read(), args.struct, args.pointer_size)
    result = {"a": {"count": len(a_slots), "slots": a_slots, "warnings": a_warn}}
    if args.other:
        with open(args.other, encoding="utf-8", errors="replace") as fh:
            b_slots, b_warn = function_pointer_slots(fh.read(), args.struct, args.pointer_size)
        result["b"] = {"count": len(b_slots), "warnings": b_warn}
        result["differences"] = compare(a_slots, b_slots)
        result["abi_compatible"] = not result["differences"]
    json.dump(result, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0 if result.get("abi_compatible", True) else 1


if __name__ == "__main__":
    sys.exit(main())
