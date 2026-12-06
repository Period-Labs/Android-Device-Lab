"""Shared helpers for the tool tests."""

import io
import json
from contextlib import redirect_stdout


def run_tool(module, argv, **kwargs):
    """Run module.main(argv) and return (exit status, parsed JSON or None)."""
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = module.main(argv, **kwargs)
    out = buf.getvalue()
    try:
        return rc, json.loads(out)
    except ValueError:
        return rc, out
