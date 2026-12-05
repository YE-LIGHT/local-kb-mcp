#!/usr/bin/env python
"""Regression: .docx import extracts text and becomes searchable."""
import os
import pathlib
import subprocess
import sys
import tempfile
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
KB = ROOT / "kb.py"
NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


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
        docx = home / "sample.docx"
        xml = (
            '<?xml version="1.0"?>'
            '<w:document xmlns:w="%s"><w:body><w:p><w:r><w:t>'
            "DOCXZEBRA import test paragraph."
            "</w:t></w:r></w:p></w:body></w:document>" % NS
        )
        with zipfile.ZipFile(docx, "w") as z:
            z.writestr("word/document.xml", xml)

        run(home, "init")
        run(home, "import", "demo", str(docx))
        out = run(home, "search", "DOCXZEBRA", "-k", "1")
        line = next((l for l in out.splitlines() if l.startswith("[1]")), "")
        print(line)
        ok = "sample.docx" in line
        print("RESULT:", "PASS" if ok else "FAIL")
        return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
