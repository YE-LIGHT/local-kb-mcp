#!/usr/bin/env python
"""Regression: recent inbox notes outrank older ones for the same query."""
import os
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
KB = ROOT / "kb.py"


def run(home, *args):
    env = dict(os.environ, AI_KB_HOME=str(home))
    return subprocess.run(
        [sys.executable, "-X", "utf8", str(KB), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace", env=env,
        check=True,
    ).stdout


def main():
    with tempfile.TemporaryDirectory() as td:
        home = pathlib.Path(td)
        inbox = home / "inbox" / "test"
        inbox.mkdir(parents=True)
        body = "# Note\n\nZEBRAFRESH is a marker used for ranking tests.\n"
        old = inbox / "old.md"
        new = inbox / "new.md"
        old.write_text(body, encoding="utf-8")
        new.write_text(body, encoding="utf-8")
        os.utime(old, (0, 0))

        run(home, "init")
        run(home, "add", "test", str(inbox))
        out = run(home, "search", "ZEBRAFRESH", "-k", "2")
        lines = [l for l in out.splitlines() if l.startswith("[1]") or l.startswith("[2]")]
        print("\n".join(lines))
        ok = bool(lines) and "new.md" in lines[0]
        print("RESULT:", "PASS" if ok else "FAIL")
        return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
