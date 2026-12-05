"""Retrieval regression gate.

Builds a temporary knowledge base from eval/fixtures, runs eval/queries.json
through the CLI, and fails when Top-1 or Top-3 drops below the threshold.

Usage:
    python eval/run_eval.py
    python eval/run_eval.py --min-top1 0.75 --min-top3 0.92
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
HEADER_RE = re.compile(r"^\[(\d+)\][^\n|]*\|\s*([^|\n]+?)\s*$", re.M)
PATH_RE = re.compile(r"^\s{4}(.+\.(?:md|txt|py|json|yaml|yml))\s*$", re.M)


def run(cmd: list[str], env: dict[str, str]) -> str:
    proc = subprocess.run(
        cmd,
        cwd=ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            "command failed (%s): %s\n%s" % (proc.returncode, " ".join(cmd), proc.stdout)
        )
    return proc.stdout


def parse_hits(text: str) -> list[str]:
    paths = [p.strip() for p in PATH_RE.findall(text)]
    if paths:
        return paths
    return [name.strip() for _, name in HEADER_RE.findall(text)]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-top1", type=float, default=0.75)
    ap.add_argument("--min-top3", type=float, default=0.92)
    ap.add_argument("--k", type=int, default=5)
    args = ap.parse_args()

    queries = json.loads((HERE / "queries.json").read_text(encoding="utf-8"))
    fixtures = sorted((HERE / "fixtures").glob("*.md"))
    if not queries or not fixtures:
        print("eval: missing queries.json or fixtures/*.md")
        return 2

    tmp = tempfile.mkdtemp(prefix="ai-kb-eval-")
    env = os.environ.copy()
    env["AI_KB_HOME"] = tmp
    env["PYTHONIOENCODING"] = "utf-8"
    env.pop("AI_KB_EMBED_MODEL", None)

    try:
        run([sys.executable, "kb.py", "init"], env)
        for fixture in fixtures:
            run([sys.executable, "kb.py", "add", "eval", str(fixture)], env)

        rows = []
        hits1 = hits3 = 0
        rr = 0.0
        for item in queries:
            q = item["query"]
            expect = item["expect"]
            out = run(
                [sys.executable, "kb.py", "search", q, "-k", str(args.k)], env
            )
            hits = parse_hits(out)
            rank = next(
                (
                    i + 1
                    for i, path in enumerate(hits[: args.k])
                    if any(name in path for name in expect)
                ),
                None,
            )
            if rank == 1:
                hits1 += 1
            if rank and rank <= 3:
                hits3 += 1
            if rank:
                rr += 1.0 / rank
            rows.append((q, expect[0], rank, hits[:3]))

        n = len(rows)
        top1 = hits1 / n
        top3 = hits3 / n
        mrr = rr / n
        print("\nretrieval eval: %d queries" % n)
        for q, expect, rank, top in rows:
            status = "OK " if rank == 1 else ("~  " if rank and rank <= 3 else "MISS")
            print("  %s top=%-4s expect=%-20s q=%s" % (status, rank or "-", expect, q))
        print(
            "\nTop-1 %.1f%% (min %.1f%%)  Top-3 %.1f%% (min %.1f%%)  MRR %.3f"
            % (top1 * 100, args.min_top1 * 100, top3 * 100, args.min_top3 * 100, mrr)
        )

        failed = top1 < args.min_top1 or top3 < args.min_top3
        print("RESULT:", "FAIL" if failed else "PASS")
        return 1 if failed else 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
