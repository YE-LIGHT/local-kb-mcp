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
SERVER_VERSION = "1.2.1"
PROTOCOL = "2024-11-05"
NO_HITS = "No hits in ai-kb (资料库里没有找到)."

# 连接时交给宿主的系统提示（宿主会注入 mcp:<serverName> 段），说明何时该检索本库。
SERVER_INSTRUCTIONS = (
    "本机有一个可检索的『本地资料库』（ai-kb），按项目分区存放文档、交接记录、笔记与清单。"
    "当用户的问题涉及本机项目的具体信息时——例如某个配置项/端口/命令/参数、"
    "某份文档或交接记录写了什么、过去的决定或用户原话、清单与文件内容——"
    "先用 search 检索，再依据命中的片段回答；不确定库里有没有时也先搜一次。"
    "涉及既往配置、端口、命令、历史决定或项目文档内容时，先查资料库，不要先翻目录或凭记忆猜；"
    "但用户给出明确文件路径、或询问当前工作区/代码的实时状态时，直接读文件。"
    "资料库是文档快照：若库中内容与当前文件或代码冲突，以当前文件为准并说明差异。"
    "纯通用知识、纯推理或与本机项目无关的问题，不必检索。"
    "query 写简洁关键词或自然短语即可（中文会自动切成二元组；空格分隔更精确，OR 语义）；默认 hybrid，"
    "需要精确字面匹配用 mode=keyword，换说法搜不到用 mode=semantic；"
    "不确定库里有什么分区或主题时，先调 overview 看地图，再 search；需要了解规模或文件清单时用 stats/list。"
    "只读命中片段，不要通读大文件。命中的 source 是源文件绝对路径，必要时再读原文件。"
    "记忆里的结论不能代替原文：涉及为什么、样本数量、依据或文档原文时，即使记忆已有相关条目，也要查库核对。"
    "如果检索没有命中，明确说明『资料库里没有找到』，不要凭记忆编造细节。"
    "会话里产出了可复用的操作步骤/命令/坑（不是结论、日志或验收记录）时，"
    "收尾用 deposit 存入对应项目，一次最多 2 篇；判断标准是新会话只拿这篇能否照做。"
    "deposit 会同步写向量；笔记控制在 120 行/6KB 内，超了会提示拆篇。"
)


def _partitions_hint():
    """运行时列出真实分区，避免在代码里写死用户的项目名。"""
    try:
        c = kb.db()
        rows = c.execute("SELECT project, COUNT(*) FROM docs GROUP BY project ORDER BY 2 DESC").fetchall()
        c.close()
        if not rows:
            return ""
        return "当前分区：" + "、".join("%s（%d 块）" % (p, n) for p, n in rows[:8]) + "。"
    except Exception:
        return ""

DISTILL_STATE = os.path.join(kb.AI_KB_HOME, ".distill-state.json")
INBOX_DIR = os.path.join(kb.AI_KB_HOME, "inbox")


def _distill_pending():
    """启动补扫：返回 (未入库笔记数, 已结束未沉淀单元数)。"""
    notes = 0
    try:
        if os.path.isdir(INBOX_DIR):
            c = kb.db()
            rows = c.execute(
                "SELECT path FROM docs WHERE path LIKE ?", (INBOX_DIR + os.sep + "%",)
            ).fetchall()
            indexed = set(r[0] for r in rows)
            for proj in sorted(os.listdir(INBOX_DIR)):
                pdir = os.path.join(INBOX_DIR, proj)
                if proj.startswith("_") or not os.path.isdir(pdir):
                    continue
                for dirpath, dirnames, files in os.walk(pdir):
                    dirnames[:] = [d for d in dirnames if not d.startswith("_")]
                    for fn in files:
                        p = os.path.abspath(os.path.join(dirpath, fn))
                        if p not in indexed:
                            notes += 1
    except Exception:
        pass
    units = 0
    try:
        with open(DISTILL_STATE, encoding="utf-8") as f:
            st = json.load(f)
        items = st.get("units") or []
        if isinstance(items, dict):
            items = list(items.values())
        for u in items:
            if isinstance(u, dict) and u.get("status") == "closed" and not u.get("deposited"):
                units += 1
    except Exception:
        pass
    return notes, units


TOOLS = [
    {
        "name": "search",
        "description": (
            "Search the local ai-kb document library for project-specific facts (configs, ports, "
            "commands, paths, parameters, README/handoff notes, past decisions, checklists, "
            "experiment results), especially for the user's own projects. "
            "Query: 2-5 keywords or a short natural phrase (OR-combined; Chinese phrases are segmented automatically); "
            "if the previous turn was clearly about one project, keep its name in the query, or use "
            "the project parameter to scope). Mode: hybrid (default: keyword + vector, weighted RRF), "
            "keyword (literal substring match; best for function/node/symbol names), semantic "
            "(conceptual search; falls back to keyword). Workflow: answer from excerpts first; read "
            "the top 1-2 source files only if critical details are missing; retry once with broader "
            "terms or another mode on empty results. Skip for general knowledge or pure reasoning."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "keywords or a short natural-language phrase; Chinese phrases are segmented automatically, spaces optional"},
                "project": {"type": "string", "description": "optional partition filter (comma-separated; run stats to see names)"},
                "k": {"type": "integer", "description": "max results, default 5", "default": 5},
                "chars": {"type": "integer", "description": "max chars per excerpt, default 700", "default": 700},
                "mode": {"type": "string", "enum": ["hybrid", "keyword", "semantic"],
                         "description": "hybrid (default: keyword + semantic, weighted RRF), keyword (literal substring match), semantic (vector search; falls back to keyword if embeddings are unavailable)", "default": "hybrid"},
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
        "description": "Show per-project file/chunk counts and database size. Use to see what the library covers.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "list",
        "description": "List indexed files (optionally for one project). Use to confirm whether a specific document is indexed.",
        "inputSchema": {
            "type": "object",
            "properties": {"project": {"type": "string"}},
        },
    },
    {
        "name": "overview",
        "description": (
            "Show a compact map of the knowledge base: per-partition file/chunk counts, "
            "top path groups with sample file names, and topic-word counts. Call this first "
            "when you are unsure which partition or area contains relevant documents, then "
            "use search with targeted keywords."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "project": {"type": "string", "description": "optional partition filter (run stats to see names)"},
                "max_groups": {"type": "integer", "description": "max path groups per partition, default 10", "default": 10},
            },
        },
    },
    {
        "name": "deposit",
        "description": (
            "把一篇可复用的操作笔记写进 inbox/<project>/ 并立即入库。只在会话收尾、"
            "产出了步骤/命令/参数/坑时用；不要存结论、工作日志、验收记录或临时输出。"
            "一次会话最多 2 篇，判断标准是新会话只拿这篇能否照做。project 用已有分区名，"
            "title 是短标题，content 是完整 markdown。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "project": {"type": "string", "description": "已有分区名（先用 stats/overview 查看）"},
                "title": {"type": "string", "description": "短标题，用于文件名"},
                "content": {"type": "string", "description": "完整 markdown 正文"},
            },
            "required": ["project", "title", "content"],
        },
    },
]


def _esc_like(s):
    """Escape LIKE wildcards so user input is matched literally."""
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _is_no_hits(out):
    head = (out or "")[:80]
    return head.startswith("No hits") or head.startswith("0 hits") or head.startswith("没有命中")


def do_search(query, project=None, k=5, chars=700, mode="hybrid"):
    query = kb.expand_query(query)
    fn = _do_semantic if mode == "semantic" else (_do_keyword if mode == "keyword" else _do_hybrid)
    out = fn(query, project, k, chars)
    if project and _is_no_hits(out):
        retry = fn(query, None, k, chars)
        if not _is_no_hits(retry):
            return "注意：project=%s 内没有命中，已自动回退全库搜索。\n\n%s" % (project, retry)
    return out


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
    words = kb._query_terms(query, 24)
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
        return NO_HITS + " Try shorter keywords, different wording, or omit the project filter."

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

    _howto = any(w in q for w in ('怎么', '如何', '为什么', '咋'))
    kw, fb = kb._keyword_rows_for_hybrid(q, project, with_meta=True, allow_fallback=_howto)
    sem = kb._semantic_ranked(q, project) if kb._semantic_available()[0] else []
    if not kw and not sem:
        return NO_HITS + " Try different keywords or mode=keyword."
    merged = kb._rrf_merge(kw, sem, k=max(k, 10), query=q, w_kw=(1.2 if (fb and _howto) else None), boost_unique=(fb and _howto))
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
        return NO_HITS + " No vectors yet; run: python kb.py embed, or use mode=keyword."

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
        return NO_HITS + " (partition missing or not embedded)"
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
    if name == "deposit":
        project = str(args.get("project") or "").strip()
        title = str(args.get("title") or "").strip()
        content = str(args.get("content") or "")
        if not project:
            return "error: 'project' is required"
        try:
            path, chunks, vecs, warn = kb.deposit_note(project, title, content)
        except Exception as e:
            return "deposit failed: %s" % (e,)
        msg = "deposited: %s (%d chunks, %d vectors)" % (path, chunks, vecs)
        if warn:
            msg += "\n警告：" + warn
        return msg + "\n已入库，可直接 search 到。"
    if name == "overview":
        return kb.overview_text(args.get("project"), args.get("max_groups", 10))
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
        instructions = SERVER_INSTRUCTIONS
        hint = _partitions_hint()
        if hint:
            instructions += "\n" + hint
        try:
            notes, units = _distill_pending()
            if notes or units:
                tip = []
                if notes:
                    tip.append("inbox 有 %d 篇笔记尚未入库，先跑 kb.py sync。" % notes)
                if units:
                    tip.append("有 %d 个已结束未沉淀的单元，按 docs/distill-spec.md 补写。" % units)
                instructions += "\n\n沉淀提醒：" + "".join(tip) + "能直接做的直接做，不要只提醒用户。"
        except Exception:
            pass
        respond({"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": want,
            "capabilities": {"tools": {}},
            "instructions": instructions,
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





