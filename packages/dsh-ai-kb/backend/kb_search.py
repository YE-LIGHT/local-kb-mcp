# -*- coding: utf-8 -*-
"""Read-only search adapter for the DSH knowledge-base viewer.

Reads a single JSON request on stdin and writes a single JSON response on
stdout. It reuses the bundled backend/kb.py retrieval functions while
forcing a query-only, immutable SQLite connection; it never calls kb.py's
write commands, never builds/rebuilds indexes, and never downloads anything.
"""
import json
import os
import sqlite3
import sys
import urllib.parse


def _emit(real_stdout, obj):
    # Write bytes explicitly: isolated mode (-I) may ignore PYTHONUTF8 and use
    # the legacy ANSI code page for text stdio on Windows.
    real_stdout.buffer.write((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))
    real_stdout.buffer.flush()


def main():
    sys.dont_write_bytecode = True
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
    real_stdout = sys.stdout
    sys.stdout = sys.stderr  # keep any diagnostic prints off the JSON channel
    db = None
    try:
        raw = sys.stdin.buffer.read().decode("utf-8")
        req = json.loads(raw or "{}")
        query = str(req.get("query") or "").strip()
        mode = str(req.get("mode") or "hybrid")
        try:
            k = max(1, min(int(req.get("k", 5)), 50))
        except (TypeError, ValueError):
            k = 5
        try:
            chars = max(80, min(int(req.get("chars", 700)), 20000))
        except (TypeError, ValueError):
            chars = 700
        if not query:
            _emit(real_stdout, {"ok": False, "error": "请输入搜索内容。"})
            return
        if len(query) > 500:
            _emit(real_stdout, {"ok": False, "error": "搜索内容过长，请控制在 500 字以内。"})
            return
        if mode not in ("hybrid", "keyword", "semantic"):
            _emit(real_stdout, {"ok": False, "error": "不支持的检索模式。"})
            return

        kb_home = (os.environ.get("DSH_KB_HOME_OVERRIDE") or os.environ.get("DSH_KB_HOME") or os.environ.get("AI_KB_HOME") or os.path.join(os.path.expanduser("~"), "ai-kb")).strip()
        os.environ["AI_KB_HOME"] = kb_home
        backend_dir = os.path.dirname(os.path.abspath(__file__))
        if backend_dir not in sys.path:
            sys.path.insert(0, backend_dir)
        import kb  # importing kb.py has no write side effects; db() is patched below

        db_path = kb.DB_PATH
        wal_path = db_path + "-wal"
        if os.path.exists(wal_path) and os.path.getsize(wal_path) > 0:
            _emit(real_stdout, {"ok": False, "error": "知识库有尚未合并的 WAL 日志，无法只读检索。请先在外部完成写入并合并 WAL 后重试。"})
            return
        if not os.path.isfile(db_path):
            _emit(real_stdout, {"ok": False, "error": "未找到知识库数据库 kb.db。"})
            return
        p = os.path.abspath(db_path).replace("\\", "/")
        uri = "file:" + urllib.parse.quote(p, safe="/:") + "?mode=ro&immutable=1"
        def open_ro():
            c = sqlite3.connect(uri, uri=True, timeout=30)
            c.execute("PRAGMA query_only=ON")
            return c

        try:
            db = open_ro()
        except sqlite3.Error as exc:
            _emit(real_stdout, {"ok": False, "error": "无法以只读方式打开知识库数据库：%s" % str(exc)[:250]})
            return
        # Some kb.py helpers close the connection returned by db(); hand each
        # caller its own query-only connection instead of sharing one.
        kb.db = open_ro
        kb._DB_READONLY = True

        def excerpt(body):
            body = "" if body is None else str(body)
            return body if len(body) <= chars else body[:chars] + "…"

        def keyword_hits(q):
            q = (q or "").strip()
            words = kb._query_terms(q, 24)
            if not words:
                return []
            conds, params = [], []
            for w in words:
                conds.append("(d.body LIKE ? ESCAPE '\\' OR d.title LIKE ? ESCAPE '\\')")
                params += ["%" + kb._esc_like(w) + "%", "%" + kb._esc_like(w) + "%"]
            sql = ("SELECT d.id,d.project,d.path,d.title,d.body FROM docs d WHERE (" + " OR ".join(conds) + ") LIMIT 500")
            rows = db.execute(sql, params).fetchall()
            if not rows and len(words) > 1:
                like = "%" + kb._esc_like(q.replace(" ", "")) + "%"
                sql = ("SELECT d.id,d.project,d.path,d.title,d.body FROM docs d WHERE (d.body LIKE ? ESCAPE '\\' OR d.title LIKE ? ESCAPE '\\') LIMIT 500")
                rows = db.execute(sql, [like, like]).fetchall()
            if not rows:
                return []

            def score(r):
                body, title = (r[4] or ""), (r[3] or "")
                hit = sum(1 for w in words if w in body or w in title)
                return (-hit, len(body))

            rows = sorted(rows, key=score)[:k]
            return [(int(r[0]), r[1], r[2], r[3] or "", r[4] or "") for r in rows]

        def semantic_hits(q, limit):
            ids, mat = kb._load_vectors(db)
            if ids is None or mat is None:
                return []
            import numpy as np
            qv = kb._encode([q])[0].astype(np.float32)
            if mat.shape[1] != qv.shape[0]:
                raise ValueError("向量维度不匹配，无法进行语义检索。")
            sims = mat @ qv
            top_idx = np.argsort(-sims)[: max(limit * 4, 50)]
            top_ids = [int(ids[i]) for i in top_idx]
            ph = ",".join("?" * len(top_ids))
            rows = db.execute(
                "SELECT id,project,path,title,body FROM docs WHERE id IN (%s)" % ph, top_ids
            ).fetchall()
            id2row = {int(r[0]): r for r in rows}
            out = []
            for idx in top_idx:
                rid = int(ids[idx])
                r = id2row.get(rid)
                if r is not None:
                    out.append((rid, r[1], r[2], r[3] or "", r[4] or "", float(sims[idx])))
            return out[:limit]

        hits = []
        note = ""
        q = kb.expand_query(query).strip()
        if mode == "keyword":
            for rid, proj, path, title, body in keyword_hits(q):
                hits.append({"chunkId": rid, "project": proj, "path": path, "title": title, "excerpt": excerpt(body)})
        elif mode == "semantic":
            ok_avail, why_avail = kb._semantic_available()
            if not ok_avail:
                note = "语义检索不可用，已回退为关键词检索。"
                for rid, proj, path, title, body in keyword_hits(q):
                    hits.append({"chunkId": rid, "project": proj, "path": path, "title": title, "excerpt": excerpt(body)})
            else:
                ok_meta, why_meta, _fp = kb._ensure_embed_meta(db, rebuild_if_changed=False)
                if not ok_meta:
                    raise RuntimeError("语义检索不可用：%s" % why_meta)
                for rid, proj, path, title, body, score in semantic_hits(q, k):
                    hits.append({"chunkId": rid, "project": proj, "path": path, "title": title,
                                 "excerpt": excerpt(body), "score": score})
        else:
            q_raw = q
            bare = q_raw.replace("_", "").replace("-", "").replace(".", "")
            if len(q_raw.split()) == 1 and len(q_raw) <= 48 and bare and all(ord(c) < 128 for c in bare):
                note = "单标识符查询使用关键词检索。"
                for rid, proj, path, title, body in keyword_hits(q_raw):
                    hits.append({"chunkId": rid, "project": proj, "path": path, "title": title, "excerpt": excerpt(body)})
            else:
                howto = any(w in q_raw for w in ("怎么", "如何", "为什么", "咋"))
                kw, fb = kb._keyword_rows_for_hybrid(q_raw, None, with_meta=True, allow_fallback=howto)
                sem_ok, _why = kb._semantic_available()
                sem = kb._semantic_ranked(q_raw, None) if sem_ok else []
                if not sem_ok:
                    note = "语义检索组件不可用，本次为关键词检索结果。"
                if not kw and not sem:
                    hits = []
                else:
                    merged = kb._rrf_merge(
                        kw, sem, k=max(k, 10), query=q_raw,
                        w_kw=(1.2 if (fb and howto) else None), boost_unique=(fb and howto),
                    )
                    for rid, score, meta in merged[:k]:
                        proj, path, title, body = meta
                        hits.append({"chunkId": int(rid), "project": proj, "path": path, "title": title or "",
                                     "excerpt": excerpt(body), "score": float(score)})
        terms = kb._query_terms(query, 24)
        _emit(real_stdout, {"ok": True, "hits": hits, "note": note, "terms": [str(t) for t in terms if t]})
    except Exception as exc:  # return a clean error to the host; no traceback or partial data
        _emit(real_stdout, {"ok": False, "error": "检索失败：%s" % str(exc)[:300]})
    finally:
        try:
            if db is not None:
                db.close()
        except Exception:
            pass
        sys.stdout = real_stdout


if __name__ == "__main__":
    main()
