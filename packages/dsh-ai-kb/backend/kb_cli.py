#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""ai-kb JSON CLI for the DSH Host plugin.

Reads one JSON object from stdin, writes one JSON object to stdout.
Commands: init | search | overview | stats | deposit

Env:
  AI_KB_HOME  data dir (defaults to this backend directory)
"""
import contextlib
import io
import json
import os
import shutil
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kb  # noqa: E402


def _excerpt(text, chars):
    text = (text or "").strip()
    if len(text) <= chars:
        return text
    return text[:chars] + "…"


def _search(payload):
    query = (payload.get("query") or "").strip()
    if not query:
        return {"ok": False, "error": "query 不能为空"}
    project = payload.get("project") or None
    try:
        k = max(1, min(int(payload.get("k") or 5), 50))
    except (TypeError, ValueError):
        k = 5
    try:
        chars = max(80, min(int(payload.get("chars") or 700), 4000))
    except (TypeError, ValueError):
        chars = 700
    mode = (payload.get("mode") or "hybrid").strip().lower()
    q = kb.expand_query(query)
    note = None

    with contextlib.redirect_stdout(io.StringIO()):
        if mode == "keyword":
            rows = kb._keyword_rows_for_hybrid(q, project, limit=60)[:k]
            hits = [
                {
                    "project": r[1],
                    "path": r[2],
                    "title": r[3] or "",
                    "score": 0.0,
                    "excerpt": _excerpt(r[4], chars),
                }
                for r in rows
            ]
        elif mode == "semantic":
            ok_sem, why_sem = kb._semantic_available()
            if not ok_sem:
                rows = kb._keyword_rows_for_hybrid(q, project, limit=60)[:k]
                hits = [
                    {
                        "project": r[1],
                        "path": r[2],
                        "title": r[3] or "",
                        "score": 0.0,
                        "excerpt": _excerpt(r[4], chars),
                    }
                    for r in rows
                ]
                note = "语义检索不可用（%s），已回退关键词" % why_sem
            else:
                rows = kb._semantic_ranked(q, project, limit=60)[:k]
                hits = [
                    {
                        "project": r[1],
                        "path": r[2],
                        "title": r[3] or "",
                        "score": round(float(r[5]), 4),
                        "excerpt": _excerpt(r[4], chars),
                    }
                    for r in rows
                ]
        else:
            kw_rows = kb._keyword_rows_for_hybrid(q, project, limit=60)
            try:
                sem_rows = kb._semantic_ranked(q, project, limit=60)
                degraded = False
            except Exception:
                sem_rows = []
                degraded = True
            merged = kb._rrf_merge(kw_rows, sem_rows, k=k, query=q)
            hits = [
                {
                    "project": info[0],
                    "path": info[1],
                    "title": info[2] or "",
                    "score": round(float(score), 4),
                    "excerpt": _excerpt(info[3], chars),
                }
                for _id, score, info in merged
            ]
            if degraded and hits:
                return {"ok": True, "query": query, "expanded": q, "hits": hits,
                        "note": "semantic unavailable; keyword candidates only"}
    result = {"ok": True, "query": query, "expanded": q, "hits": hits}
    if note:
        result["note"] = note
    if not hits:
        result["note"] = "资料库里没有找到"
    return result


def _overview(payload):
    project = payload.get("project") or None
    try:
        max_groups = max(1, min(int(payload.get("max_groups") or 10), 30))
    except (TypeError, ValueError):
        max_groups = 10
    with contextlib.redirect_stdout(io.StringIO()):
        text = kb.overview_text(project, max_groups)
    return {"ok": True, "text": text}


def _stats(_payload):
    with contextlib.redirect_stdout(io.StringIO()):
        c = kb.db()
        rows = c.execute(
            "SELECT project, COUNT(*), COUNT(DISTINCT path) FROM docs GROUP BY project ORDER BY 2 DESC"
        ).fetchall()
        total = c.execute("SELECT COUNT(*), COUNT(DISTINCT path) FROM docs").fetchone()
        c.close()
    return {
        "ok": True,
        "total_files": total[1],
        "total_chunks": total[0],
        "projects": [
            {"project": p, "chunks": n, "files": f} for p, n, f in rows
        ],
    }


def _deposit(payload):
    project = (payload.get("project") or "").strip()
    title = (payload.get("title") or "").strip()
    content = payload.get("content") or ""
    if not project or not title or not content.strip():
        return {"ok": False, "error": "project/title/content 都不能为空"}
    total = kb.db().execute("SELECT COUNT(*) FROM docs").fetchone()[0]
    path, chunks, vecs, warn = kb.deposit_note(project, title, content, allow_new=(total == 0))
    out = {"ok": True, "path": path, "chunks": chunks, "vecs": vecs}
    if warn:
        out["warn"] = warn
    return out


def _sync(_payload):
    if not os.path.isdir(kb.INBOX_DIR):
        return {"ok": True, "projects": [], "note": "inbox 不存在：%s" % kb.INBOX_DIR}
    projects = []
    for name in sorted(os.listdir(kb.INBOX_DIR)):
        d = os.path.join(kb.INBOX_DIR, name)
        if not os.path.isdir(d) or name.startswith("_") or name.startswith("."):
            continue
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            kb.cmd_add(SimpleNamespace(project=name, paths=[d]))
        projects.append({"project": name, "output": buf.getvalue().strip()[-400:]})
    return {"ok": True, "projects": projects}


def _rm(payload):
    raw = (payload.get("path") or "").strip()
    if not raw:
        return {"ok": False, "error": "path 不能为空"}
    p = raw if os.path.isabs(raw) else os.path.join(kb.AI_KB_HOME, raw)
    p = os.path.abspath(p)
    inbox = os.path.abspath(kb.INBOX_DIR)
    if p != inbox and not p.startswith(inbox + os.sep):
        return {"ok": False, "error": "只能删除 inbox 下的笔记：%s" % p}
    c = kb.db()
    ids = [r[0] for r in c.execute(
        "SELECT id FROM docs WHERE path=? OR path=?", (raw, p)).fetchall()]
    if not ids:
        c.close()
        return {"ok": False, "error": "not indexed: %s" % p}
    for i in ids:
        c.execute("DELETE FROM docs_fts WHERE rowid=?", (i,))
    c.execute("DELETE FROM docs WHERE path=? OR path=?", (raw, p))
    try:
        for i in range(0, len(ids), 500):
            batch = ids[i:i + 500]
            c.execute("DELETE FROM vecs WHERE id IN (%s)" % ",".join("?" * len(batch)), batch)
        c.execute("UPDATE embed_meta SET count=(SELECT COUNT(*) FROM vecs) WHERE id=1")
    except Exception:
        pass
    c.commit()
    c.close()
    moved = None
    if os.path.exists(p):
        trash = os.path.join(inbox, "_trash")
        os.makedirs(trash, exist_ok=True)
        dest = os.path.join(trash, os.path.basename(p))
        n = 2
        while os.path.exists(dest):
            dest = os.path.join(trash, "%s-%d%s" % (os.path.splitext(os.path.basename(p))[0], n,
                                                     os.path.splitext(p)[1]))
            n += 1
        shutil.move(p, dest)
        moved = dest
    return {"ok": True, "removed": len(ids), "moved_to": moved}


def _import(payload):
    project = (payload.get("project") or "notes").strip() or "notes"
    source = (payload.get("source") or "").strip()
    title = (payload.get("title") or "").strip()
    if not source:
        return {"ok": False, "error": "source 不能为空（URL 或本地文件路径）"}
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = kb.cmd_import(SimpleNamespace(project=project, source=source, title=title))
    output = buf.getvalue().strip()
    saved = None
    for line in output.splitlines():
        if line.startswith("saved: "):
            saved = line[7:].strip()
    if rc not in (0, None):
        return {"ok": False, "error": output[-400:] or "import failed"}
    return {"ok": True, "project": project, "source": source,
            "saved": saved, "output": output[-400:]}


def main():
    if len(sys.argv) < 2:
        print(json.dumps({"ok": False, "error": "missing command"}, ensure_ascii=False))
        return 2
    cmd = sys.argv[1]
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
    except Exception as e:
        print(json.dumps({"ok": False, "error": "bad stdin json: %s" % e}, ensure_ascii=False))
        return 2

    try:
        if cmd == "init":
            with contextlib.redirect_stdout(io.StringIO()):
                kb.db().close()
            model_ok, model_why = kb.ensure_embed_model(quiet=True)
            out = {"ok": True, "data_dir": kb.AI_KB_HOME,
                   "model": "ready" if model_ok else model_why}
        elif cmd == "search":
            out = _search(payload)
        elif cmd == "overview":
            out = _overview(payload)
        elif cmd == "stats":
            out = _stats(payload)
        elif cmd == "deposit":
            out = _deposit(payload)
        elif cmd == "sync":
            out = _sync(payload)
        elif cmd == "rm":
            out = _rm(payload)
        elif cmd == "import":
            out = _import(payload)
        else:
            out = {"ok": False, "error": "unknown command: %s" % cmd}
    except Exception as e:
        out = {"ok": False, "error": "%s: %s" % (type(e).__name__, e)}
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())



