#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""ai-kb MCP server (stdio JSON-RPC, no external deps).

Exposes the local knowledge base at $AI_KB_HOME/kb.db as MCP tools:
  search  - query the knowledge base
  add     - import files/directories into a project partition
  stats   - per-project statistics
  list    - list indexed files

Run: python kb_mcp.py
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kb  # noqa: E402  (same directory)

SERVER_NAME = "ai-kb"
SERVER_VERSION = "1.1.0"
PROTOCOL = "2024-11-05"

TOOLS = [
    {
        "name": "search",
        "description": (
            "Search the local document knowledge base. Use this BEFORE reading large documents: "
            "query once, then read only the returned excerpts. Query words are split by spaces and "
            "combined with OR; results are ranked by how many words hit. Returns the source path "
            "plus the matching excerpt for each hit."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "space-separated keywords"},
                "project": {"type": "string", "description": "optional partition filter (comma separated allowed)"},
                "k": {"type": "integer", "description": "max results, default 5", "default": 5},
                "chars": {"type": "integer", "description": "max chars per excerpt, default 700", "default": 700},
                "mode": {"type": "string", "enum": ["hybrid", "keyword", "semantic"],
                         "description": "hybrid (default, keyword+semantic RRF), keyword (literal only), or semantic (vectors only)", "default": "hybrid"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "add",
        "description": (
            "Import text files or directories into a project partition of the knowledge base. "
            "Recurses directories, skips unchanged files (SHA1), chunks by markdown headings/paragraphs. "
            "Use this when the user says to index a new folder or doc."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "project": {"type": "string", "description": "partition name, e.g. notes"},
                "paths": {"type": "array", "items": {"type": "string"}, "description": "absolute file or directory paths"},
            },
            "required": ["project", "paths"],
        },
    },
    {
        "name": "stats",
        "description": "Show per-project file/chunk counts and database size.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "list",
        "description": "List indexed files (optionally for one project).",
        "inputSchema": {
            "type": "object",
            "properties": {"project": {"type": "string"}},
        },
    },
]


def _esc_like(s):
    """Escape LIKE wildcards so user input is matched literally."""
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def do_search(query, project=None, k=5, chars=700, mode="hybrid"):
    if mode == "semantic":
        return _do_semantic(query, project, k, chars)
    if mode == "keyword":
        return _do_keyword(query, project, k, chars)
    return _do_hybrid(query, project, k, chars)


def _do_keyword(query, project=None, k=5, chars=700):
    c = kb.db()
    # normalize hostile / out-of-range arguments instead of failing
    try:
        k = max(1, min(int(k), 50))
    except (TypeError, ValueError):
        k = 5
    try:
        chars = max(80, min(int(chars), 20000))
    except (TypeError, ValueError):
        chars = 700
    query = (query or "")[:2000]
    words = [w for w in re.split(r"\s+", query.strip()) if w][:20]
    if not words:
        c.close()
        return "empty query"
    proj_where, proj_params = "", []
    if project:
        parts = [p for p in project.split(",") if p]
        proj_where = " AND d.project IN (%s)" % ",".join("?" * len(parts))
        proj_params = parts
    conds, params = [], []
    for w in words:
        conds.append("(d.body LIKE ? ESCAPE '\\' OR d.title LIKE ? ESCAPE '\\')")
        params += ["%" + _esc_like(w) + "%", "%" + _esc_like(w) + "%"]
    sql = ("SELECT d.project,d.path,d.title,d.body FROM docs d WHERE (" + " OR ".join(conds) + ")" +
           proj_where + " LIMIT 500")
    rows = c.execute(sql, params + proj_params).fetchall()
    if not rows and len(words) > 1:
        like = "%" + _esc_like(query.replace(" ", "")) + "%"
        sql = ("SELECT d.project,d.path,d.title,d.body FROM docs d WHERE (d.body LIKE ? ESCAPE '\\' OR d.title LIKE ? ESCAPE '\\')" +
               proj_where + " LIMIT 500")
        rows = c.execute(sql, [like, like] + proj_params).fetchall()
    if not rows:
        c.close()
        return "No hits. Try shorter keywords or omit the project filter."

    def score(r):
        body, title = r[3], r[2] or ""
        hit = sum(1 for w in words if w in body or w in title)
        return (-hit, len(body))

    rows = sorted(rows, key=score)[:k]
    out = ["%d hits:" % len(rows)]
    for i, (proj, path, title, body) in enumerate(rows, 1):
        out.append("\n[%d] %s | %s\n%s\n%s" % (i, proj, os.path.basename(path), path,
                                               body if len(body) <= chars else body[:chars] + "…"))
    c.close()
    return "\n".join(out)


def _do_hybrid(query, project=None, k=5, chars=700):
    """Keyword + semantic fusion (weighted RRF); bare identifiers fall back to keyword."""
    q = (query or "").strip()
    if not q:
        return "empty query"
    try:
        k = max(1, min(int(k), 50))
    except (TypeError, ValueError):
        k = 5
    try:
        chars = max(80, min(int(chars), 20000))
    except (TypeError, ValueError):
        chars = 700
    bare = q.replace("_", "").replace("-", "").replace(".", "")
    if len(q.split()) == 1 and len(q) <= 48 and bare and all(ord(c) < 128 for c in bare):
        return _do_keyword(q, project, k, chars)

    kw = kb._keyword_rows_for_hybrid(q, project)
    sem = kb._semantic_ranked(q, project) if kb._semantic_available()[0] else []
    if not kw and not sem:
        return "no hits"
    merged = kb._rrf_merge(kw, sem, k=max(k, 10), query=q)
    out = ["%d hits (hybrid rrf):" % min(len(merged), k)]
    for i, (rid, score, (proj, path, title, body)) in enumerate(merged[:k], 1):
        excerpt = body if len(body) <= chars else body[:chars] + "…"
        out.append("\n[%d] rrf=%.4f  %s | %s\n%s\n%s" % (i, score, proj, os.path.basename(path), path, excerpt))
    return "\n".join(out)


def _do_semantic(query, project=None, k=5, chars=700):
    """Vector search using kb's in-process vector cache (matrix multiply)."""
    import numpy as np

    ok, why = kb._semantic_available()
    if not ok:
        return ("semantic search unavailable (%s); fell back to keyword\n" % why) + \
               _do_keyword(query, project, k, chars)
    if not (query or "").strip():
        return "empty query"
    try:
        k = max(1, min(int(k), 50))
    except (TypeError, ValueError):
        k = 5
    try:
        chars = max(80, min(int(chars), 20000))
    except (TypeError, ValueError):
        chars = 700

    c = kb.db()
    try:
        c.execute("CREATE TABLE IF NOT EXISTS vecs(id INTEGER PRIMARY KEY, v BLOB NOT NULL)")
    except Exception:
        pass
    ok_meta, why_meta, _fp = kb._ensure_embed_meta(c, rebuild_if_changed=False)
    if not ok_meta:
        c.close()
        return "semantic search blocked: %s" % why_meta

    ids, mat = kb._load_vectors(c)
    if ids is None or mat is None:
        c.close()
        return "no vectors yet; run: python kb.py embed"

    qv = kb._encode([query])[0].astype(np.float32)
    if mat.shape[1] != qv.shape[0]:
        c.close()
        return "dimension mismatch (%d vs %d)" % (mat.shape[1], qv.shape[0])

    sims = mat @ qv
    top_idx = np.argsort(-sims)[: max(k * 4, 50)]
    top_ids = [int(ids[i]) for i in top_idx]
    ph = ",".join("?" * len(top_ids))
    proj_where, proj_params = "", []
    if project:
        parts = [p for p in project.split(",") if p]
        proj_where = " AND project IN (%s)" % ",".join("?" * len(parts))
        proj_params = parts
    rows = c.execute(
        "SELECT id, project, path, body FROM docs WHERE id IN (%s)%s" % (ph, proj_where),
        top_ids + proj_params).fetchall()
    c.close()
    if not rows:
        return "no hits (partition missing or not embedded)"
    id2row = {r[0]: r for r in rows}
    out = []
    for idx in top_idx:
        rid = int(ids[idx])
        r = id2row.get(rid)
        if r is not None:
            out.append((float(sims[idx]), r[1], r[2], r[3]))
    out = out[:k]
    lines = ["%d hits (semantic, cosine):" % len(out)]
    for i, (score, proj, path, body) in enumerate(out, 1):
        excerpt = body if len(body) <= chars else body[:chars] + "…"
        lines.append("\n[%d] %.4f  %s | %s\n%s\n%s" % (i, score, proj, os.path.basename(path), path, excerpt))
    return "\n".join(lines)

def do_add(project, paths):
    c = kb.db()
    nf = nc = sk = 0
    for fp in kb.iter_files(paths):
        raw = kb.read_text(fp)
        if raw is None:
            continue
        if not raw.strip():
            continue
        import hashlib
        import time
        h = hashlib.sha1(raw.encode("utf-8", "ignore")).hexdigest()
        old = c.execute("SELECT DISTINCT fhash FROM docs WHERE path=?", (fp,)).fetchall()
        if old and all(r[0] == h for r in old):
            sk += 1
            continue
        # 删除旧行时必须同步清理 FTS 索引，否则会留下 dangling 行
        old_ids = [r[0] for r in c.execute("SELECT id FROM docs WHERE path=?", (fp,)).fetchall()]
        for oid in old_ids:
            c.execute("DELETE FROM docs_fts WHERE rowid=?", (oid,))
        c.execute("DELETE FROM docs WHERE path=?", (fp,))
        chunks = kb.split_chunks(raw)
        now = time.time()
        for i, (title, body) in enumerate(chunks):
            cur = c.execute("""INSERT INTO docs(project,path,chunk_no,title,body,fhash,mtime,added)
                               VALUES(?,?,?,?,?,?,?,?)""",
                            (project, fp, i, title, body, h, os.path.getmtime(fp), now))
            c.execute("INSERT INTO docs_fts(rowid,title,body) VALUES(?,?,?)", (cur.lastrowid, title, body))
        nf += 1
        nc += len(chunks)
    c.commit()
    c.close()
    return "imported: %d files, %d chunks (skipped unchanged: %d)" % (nf, nc, sk)


def do_stats():
    c = kb.db()
    rows = c.execute("SELECT project, COUNT(DISTINCT path), COUNT(*) FROM docs GROUP BY project ORDER BY 3 DESC").fetchall()
    if not rows:
        c.close()
        return "kb is empty."
    out = ["%-14s %8s %10s" % ("project", "files", "chunks")]
    for proj, files, chunks in rows:
        out.append("%-14s %8d %10d" % (proj, files, chunks))
    tot = c.execute("SELECT COUNT(DISTINCT path), COUNT(*), SUM(LENGTH(body)) FROM docs").fetchone()
    out.append("-" * 34)
    out.append("%-14s %8d %10d (%.1f wan chars)" % ("TOTAL", tot[0], tot[1], (tot[2] or 0) / 10000.0))
    out.append("DB: %s (%.1f MB)" % (kb.DB_PATH, os.path.getsize(kb.DB_PATH) / 1048576.0))
    c.close()
    return "\n".join(out)


def do_list(project=None):
    c = kb.db()
    if project:
        rows = c.execute("SELECT project,path,COUNT(*) FROM docs WHERE project=? GROUP BY path ORDER BY path",
                         (project,)).fetchall()
    else:
        rows = c.execute("SELECT project,path,COUNT(*) FROM docs GROUP BY project,path ORDER BY project,path").fetchall()
    if not rows:
        c.close()
        return "nothing indexed"
    out = "\n".join("%-11s %4d  %s" % (p, n, f) for p, f, n in rows)
    c.close()
    return out


def call_tool(name, args):
    if not isinstance(args, dict):
        args = {}
    # 首次使用/跨天时补一次自动备份（只是两次 stat，开销可忽略；不依赖定时任务）
    try:
        kb._auto_backup_if_stale(quiet=True)
    except Exception:
        pass
    if name == "search":
        mode = args.get("mode")
        if not mode:
            mode = "semantic" if args.get("semantic") else "hybrid"
        return do_search(args.get("query"), args.get("project"), args.get("k", 5), args.get("chars", 700), mode)
    if name == "add":
        paths = args.get("paths")
        if not isinstance(paths, list) or not paths:
            return "error: 'paths' must be a non-empty array of absolute paths"
        project = args.get("project")
        if not project:
            return "error: 'project' is required"
        return do_add(project, paths)
    if name == "stats":
        return do_stats()
    if name == "list":
        return do_list(args.get("project"))
    raise ValueError("unknown tool: " + str(name))


def respond(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def handle(msg):
    mid = msg.get("id")
    method = msg.get("method")
    if method == "initialize":
        # 回显客户端请求的协议版本（若没给则用默认），避免宿主升级协议版本后握手失败
        params = msg.get("params") or {}
        want = params.get("protocolVersion") or PROTOCOL
        respond({"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": want,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION}}})
    elif method == "tools/list":
        respond({"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}})
    elif method == "tools/call":
        params = msg.get("params") or {}
        name = params.get("name")
        args = params.get("arguments") or {}
        try:
            text = call_tool(name, args)
            respond({"jsonrpc": "2.0", "id": mid, "result": {
                "content": [{"type": "text", "text": text}], "isError": False}})
        except Exception as e:
            respond({"jsonrpc": "2.0", "id": mid, "result": {
                "content": [{"type": "text", "text": "error: %r" % (e,)}], "isError": True}})
    elif method == "ping":
        respond({"jsonrpc": "2.0", "id": mid, "result": {}})
    elif method in ("notifications/initialized", "notifications/cancelled"):
        pass
    elif mid is not None:
        respond({"jsonrpc": "2.0", "id": mid,
                 "error": {"code": -32601, "message": "method not found: %s" % method}})


def main():
    # MCP stdio must be UTF-8 regardless of the Windows console code page
    try:
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception:
            continue
        if isinstance(msg, list):
            for m in msg:
                if isinstance(m, dict):
                    handle(m)
        elif isinstance(msg, dict):
            handle(msg)


if __name__ == "__main__":
    main()

