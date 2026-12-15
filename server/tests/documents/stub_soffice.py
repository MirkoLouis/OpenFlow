"""Executable stand-ins for soffice, written to a temp directory."""

from pathlib import Path

# hang: starts a background sleeper (its pid goes to child.pid beside the script), then sleeps.
HANG_SCRIPT = """#!/bin/sh
sleep 600 &
echo $! > "$(dirname "$0")/child.pid"
sleep 600
"""
# crash: exits non-zero after writing to stderr.
CRASH_SCRIPT = """#!/bin/sh
echo "boom" >&2
exit 1
"""
# crash_with_child: leaves a background child (pid in child.pid), then exits 1.
CRASH_WITH_CHILD_SCRIPT = """#!/bin/sh
sleep 600 >/dev/null 2>&1 &
echo $! > "$(dirname "$0")/child.pid"
exit 1
"""
# no_output: exits 0 without producing a PDF.
NO_OUTPUT_SCRIPT = """#!/bin/sh
exit 0
"""

STUB_SCRIPTS = {
    "hang": HANG_SCRIPT,
    "crash": CRASH_SCRIPT,
    "crash_with_child": CRASH_WITH_CHILD_SCRIPT,
    "no_output": NO_OUTPUT_SCRIPT,
}


def write_stub(directory: Path, mode: str) -> Path:
    """Write the stub for `mode` as an executable file and return its path."""
    path = directory / f"soffice_{mode}"
    path.write_text(STUB_SCRIPTS[mode])
    path.chmod(0o755)
    return path
