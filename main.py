#!/usr/bin/env python3
"""Sandbox entrypoint for the predicted-predictions-week-01 entry.

The grading sandbox only needs one thing from this program: the
PREDICTED.json binding receipt, copied byte for byte into the output
folder.  The live paper-trading logic lives in bot.py and is run
separately on a schedule; nothing here talks to the network.
"""

import os
import shutil
import sys


def candidate_sources():
    """Places the receipt may live, most specific first."""
    here = os.path.dirname(os.path.abspath(__file__))
    return [
        os.path.join("/bot", "PREDICTED.json"),
        os.path.join(here, "PREDICTED.json"),
        os.path.join(os.getcwd(), "PREDICTED.json"),
    ]


def find_source():
    for path in candidate_sources():
        if os.path.isfile(path):
            return path
    return None


def _writable(folder):
    """True when folder exists (or can be made) and accepts a probe file."""
    try:
        os.makedirs(folder, exist_ok=True)
        probe = os.path.join(folder, ".write-probe-%d" % os.getpid())
        with open(probe, "wb") as fh:
            fh.write(b"probe")
        os.remove(probe)
        return True
    except OSError:
        return False


def pick_output_dir():
    """Prefer /output; fall back to a local output folder beside cwd."""
    if _writable("/output"):
        return "/output"
    local = os.path.join(os.getcwd(), "output")
    if _writable(local):
        print("note: /output unavailable, using %s" % local, file=sys.stderr)
        return local
    print("no writable output folder (/output or ./output)", file=sys.stderr)
    return None


def main():
    source = find_source()
    if source is None:
        print("PREDICTED.json not found in /bot, next to main.py, or cwd",
              file=sys.stderr)
        return 1
    out_dir = pick_output_dir()
    if out_dir is None:
        return 1
    dest = os.path.join(out_dir, "PREDICTED.json")
    if os.path.abspath(source) != os.path.abspath(dest):
        shutil.copyfile(source, dest)
    print("copied %s -> %s (%d bytes)" % (source, dest, os.path.getsize(dest)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
