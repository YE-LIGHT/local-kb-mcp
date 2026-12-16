#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""本地 AI 资料库（SQLite，多项目分区）

用法：
  python kb.py add <project> <path...>     导入文件或目录（自动切块、去重）
  python kb.py search "<查询>" [--project P] [-k 8] [--chars 900] [--full]
  python kb.py stats                       各分区统计
  python kb.py list [--project P]          已入库文件清单
  python kb.py drop <project>              删除某分区
  python kb.py rebuild                     重建 FTS 索引（备用）

数据位置：$AI_KB_HOME/kb.db（默认=脚本所在目录；单文件，可备份/迁移）
"""
import argparse
import gzip
import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
import time
import urllib.parse
import urllib.request

# ---- 路径配置（可移植：不含任何用户私有路径）----
# AI_KB_HOME   数据目录；默认＝本脚本所在目录
# AI_KB_MIRROR 可选的异盘镜像目录；未设置则不镜像
# AI_KB_KEEP   备份保留份数；默认 7
AI_KB_HOME = (os.environ.get("AI_KB_HOME") or "").strip() or os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(AI_KB_HOME, "kb.db")
INBOX_DIR = os.path.join(AI_KB_HOME, "inbox")   # 沉淀收件箱：inbox\<项目>\*.md，kb.py sync 扫描
IMPORTS_DIR = os.path.join(AI_KB_HOME, "imports")  # 网页导入的正文快照
TEXT_EXT = {".md", ".txt", ".markdown", ".json", ".py", ".yaml", ".yml", ".csv", ".log", ".html", ".htm", ".docx", ".pdf"}
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv",
             "build", "dist", "target", "coverage"}
CHUNK = int((os.environ.get("AI_KB_CHUNK") or "480").strip() or 480)
OVERLAP = int((os.environ.get("AI_KB_OVERLAP") or "80").strip() or 80)


_DB_READONLY = False        # True = 当前进程对库无写权限，db() 返回只读降级连接
_DB_READONLY_NOTE = False   # 只读降级提示每个进程只打一次


def _db_uri(immutable=False):
    """把 DB_PATH 编成 SQLite file: URI（Windows 反斜杠转正斜杠并百分号转义）。"""
    p = os.path.abspath(DB_PATH).replace("\\", "/")
    uri = "file:" + urllib.parse.quote(p, safe="/:") + "?mode=ro"
    return uri + "&immutable=1" if immutable else uri


def _db_readonly():
    """无写权限（如 workspace-write 沙箱）时的只读降级，只供查询。

    先试普通 mode=ro：WAL 库需要可写的 -shm，沙箱里通常会失败；
    再试 immutable=1：跳过锁/共享内存，直接读主库文件（静置时即完整快照）。
    有未合并的 -wal 内容时绝不 immutable（会漏读），直接报错。
    """
    global _DB_READONLY, _DB_READONLY_NOTE
    try:
        c = sqlite3.connect(_db_uri(), uri=True, timeout=30)
        c.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
    except sqlite3.Error as first_err:
        wal = DB_PATH + "-wal"
        if os.path.exists(wal) and os.path.getsize(wal) > 0:
            raise sqlite3.OperationalError(
                "kb.db 只读打开失败（-wal 未合并，普通只读连接被拒）：%r" % (first_err,))
        try:
            c = sqlite3.connect(_db_uri(immutable=True), uri=True, timeout=30)
            c.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
        except sqlite3.Error:
            raise first_err
    _DB_READONLY = True
    if not _DB_READONLY_NOTE:
        _DB_READONLY_NOTE = True
        try:
            sys.stderr.write("（kb.py：当前进程对 %s 无写权限，已切换为只读查询；写入请用 aikb_* Host 工具）\n"
                             % AI_KB_HOME)
            sys.stderr.flush()
        except Exception:
            pass
    return c


def _no_write_access(e):
    msg = str(e).lower()
    return any(s in msg for s in ("unable to open database file", "readonly", "read-only", "read only"))


def _db_rw():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    # timeout = busy_timeout：多进程并发写时排队等待而不是立刻报 "database is locked"
    c = sqlite3.connect(DB_PATH, timeout=30)
    try:
        try:
            c.execute("PRAGMA journal_mode=WAL")   # 读写不互斥，跨进程并发更稳
            c.execute("PRAGMA busy_timeout=30000")
            c.execute("PRAGMA synchronous=NORMAL")
        except sqlite3.Error:
            pass
        c.execute("""CREATE TABLE IF NOT EXISTS docs(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        project TEXT NOT NULL,
        path TEXT NOT NULL,
        chunk_no INTEGER NOT NULL,
        title TEXT,
        body TEXT NOT NULL,
        fhash TEXT NOT NULL,
        mtime REAL,
        added REAL
    )""")
        c.execute("""CREATE VIRTUAL TABLE IF NOT EXISTS docs_fts USING fts5(
        title, body, content='docs', content_rowid='id', tokenize='trigram')""")
        c.execute("CREATE INDEX IF NOT EXISTS idx_docs_project ON docs(project)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_docs_path ON docs(path)")
        c.commit()
        return c
    except BaseException:
        try:
            c.close()
        except Exception:
            pass
        raise


def db():
    try:
        return _db_rw()
    except sqlite3.OperationalError as e:
        if not _no_write_access(e):
            raise   # 锁等待超时等真实故障照旧抛出，不静默降级成旧快照
        return _db_readonly()


def read_docx(fp):
    """Extract paragraphs from a .docx without third-party dependencies."""
    import zipfile
    import xml.etree.ElementTree as ET
    try:
        with zipfile.ZipFile(fp) as z:
            xml = z.read("word/document.xml")
    except (OSError, KeyError, zipfile.BadZipFile):
        return None
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return None
    paras = []
    for p in root.iter(ns + "p"):
        text = "".join(t.text or "" for t in p.iter(ns + "t"))
        if text.strip():
            paras.append(text)
    return "\n\n".join(paras)


def read_pdf(fp):
    """Extract text from a .pdf when pypdf is installed; otherwise skip."""
    try:
        from pypdf import PdfReader
    except ImportError:
        print("  skip(pdf) %s — install optional dependency: pip install pypdf" % os.path.basename(fp))
        return None
    try:
        reader = PdfReader(fp)
        pages = [(p.extract_text() or "") for p in reader.pages]
    except Exception as e:
        print("  skip(pdf) %s — %s" % (os.path.basename(fp), repr(e)[:60]))
        return None
    return "\n\n".join(p for p in pages if p.strip())


def html_to_text(html):
    """Turn a fetched HTML page into readable paragraphs (stdlib only)."""
    import html as _html
    h = re.sub(r"(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", html or "")
    h = re.sub(r"(?i)<br\s*/?>|</(p|div|li|tr|h[1-6]|section|article)>", "\n", h)
    h = re.sub(r"(?s)<[^>]+>", " ", h)
    h = _html.unescape(h).replace("\xa0", " ")
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in h.splitlines()]
    lines = [ln for ln in lines if ln]
    return "\n\n".join(lines)


def read_text(fp):
    """Read a text file robustly: strip NULs, skip binaries, fall back GBK.

    Returns None when the file looks binary (should be skipped).
    """
    ext = os.path.splitext(fp)[1].lower()
    if ext == ".docx":
        return read_docx(fp)
    if ext == ".pdf":
        return read_pdf(fp)
    try:
        raw = open(fp, "rb").read()
    except OSError:
        return None
    if not raw:
        return ""
    if b"\x00" in raw:
        nul_ratio = raw.count(b"\x00") / float(len(raw))
        if nul_ratio > 0.01:
            return None  # binary
        raw = raw.replace(b"\x00", b"")
    for enc in ("utf-8", "gbk", "gb18030", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "ignore")


def split_chunks(text, size=CHUNK, overlap=OVERLAP):
    text = text.replace("\r\n", "\n")
    paras = re.split(r"\n(?=#{1,6}\s)|\n{2,}", text)
    chunks, cur = [], ""
    for p in paras:
        p = p.strip("\n")
        if not p.strip():
            continue
        # 单段本身超长（例如单换行的长文本）时先硬切，保证块大小有上界
        while len(p) > size:
            if cur:
                chunks.append(cur)
                cur = ""
            chunks.append(p[:size])
            p = p[size - overlap:]
            if not p.strip():
                break
        if not p.strip():
            continue
        if len(cur) + len(p) + 1 > size and cur:
            chunks.append(cur)
            cur = cur[-overlap:] + "\n" + p
        else:
            cur = (cur + "\n" + p) if cur else p
    if cur.strip():
        chunks.append(cur)
    out = []
    for ch in chunks:
        ch = ch.strip()
        if len(ch) < 20:
            continue
        first = ch.split("\n", 1)[0][:80]
        out.append((first, ch))
    return out


def iter_files(paths):
    for p in paths:
        p = os.path.abspath(p)
        if os.path.isfile(p):
            if os.path.splitext(p)[1].lower() in TEXT_EXT:
                try:
                    if os.path.getsize(p) <= 8 * 1024 * 1024:
                        yield p
                except OSError:
                    pass
        elif os.path.isdir(p):
            for root, dirs, files in os.walk(p):
                dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
                for fn in files:
                    fp = os.path.join(root, fn)
                    if os.path.splitext(fn)[1].lower() in TEXT_EXT:
                        try:
                            if os.path.getsize(fp) > 8 * 1024 * 1024:
                                continue
                        except OSError:
                            continue
                        yield fp


def cmd_add(a):
    c = db()
    total_files = total_chunks = skipped = 0
    for fp in iter_files(a.paths):
        raw = read_text(fp)
        if raw is None:
            print("  skip(binary) %s" % os.path.basename(fp))
            continue
        if not raw.strip():
            continue
        h = hashlib.sha1(raw.encode("utf-8", "ignore")).hexdigest()
        old = c.execute("SELECT DISTINCT fhash FROM docs WHERE path=?", (fp,)).fetchall()
        if old and all(r[0] == h for r in old):
            skipped += 1
            continue
        # 删除旧行时必须同步清理 FTS 索引，否则会留下 dangling 行
        old_ids = [r[0] for r in c.execute("SELECT id FROM docs WHERE path=?", (fp,)).fetchall()]
        for oid in old_ids:
            c.execute("DELETE FROM docs_fts WHERE rowid=?", (oid,))
        c.execute("DELETE FROM docs WHERE path=?", (fp,))
        chunks = split_chunks(raw)
        mtime = os.path.getmtime(fp)
        now = time.time()
        for i, (title, body) in enumerate(chunks):
            cur = c.execute("""INSERT INTO docs(project,path,chunk_no,title,body,fhash,mtime,added)
                               VALUES(?,?,?,?,?,?,?,?)""",
                            (a.project, fp, i, title, body, h, mtime, now))
            c.execute("INSERT INTO docs_fts(rowid,title,body) VALUES(?,?,?)", (cur.lastrowid, title, body))
        total_files += 1
        total_chunks += len(chunks)
        print("  + %-66s %3d chunks" % (os.path.basename(fp), len(chunks)))
    c.commit()
    print("\nimported: %d files, %d chunks (skipped unchanged: %d)" % (total_files, total_chunks, skipped))
    if total_files:
        _auto_backup_if_stale(background=False)


def _slug(text, limit=48):
    s = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", text or "").strip("-")
    return (s[:limit].strip("-") or "import")


def _ssl_context():
    """Return a verifying TLS context.

    Order: AI_KB_CA_FILE -> bundled cacert.pem -> certifi -> OS trust store.
    Set AI_KB_INSECURE_TLS=1 only to opt into skipping verification explicitly.
    """
    import ssl

    env = os.environ.get("AI_KB_CA_FILE")
    if env and os.path.exists(env):
        return ssl.create_default_context(cafile=env)
    bundled = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cacert.pem")
    if os.path.exists(bundled):
        return ssl.create_default_context(cafile=bundled)
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        pass
    try:
        import truststore
        return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    except Exception:
        pass
    if os.environ.get("AI_KB_INSECURE_TLS") == "1":
        print("warning: AI_KB_INSECURE_TLS=1, TLS verification is disabled", file=sys.stderr)
        return ssl._create_unverified_context()
    raise RuntimeError(
        "no CA certificate bundle available. Set AI_KB_CA_FILE to a PEM file, "
        "install certifi, or set AI_KB_INSECURE_TLS=1 to skip verification."
    )


def _fetch_url(url, timeout=30):
    """Fetch a URL with certificate verification."""
    req = urllib.request.Request(url, headers={"User-Agent": "ai-kb/1.0"})
    return urllib.request.urlopen(req, timeout=timeout, context=_ssl_context())


_CIVITAI_RE = re.compile(r"https?://(?:www\.)?civitai\.com/models/(\d+)", re.I)


def _civitai_markdown(url):
    """Build a readable markdown note for a Civitai model via its public API."""
    m = _CIVITAI_RE.search(url)
    if not m:
        return None
    api = "https://civitai.com/api/v1/models/%s" % m.group(1)
    with _fetch_url(api, timeout=30) as r:
        data = json.loads(r.read(4 * 1024 * 1024).decode("utf-8", "replace"))
    name = (data.get("name") or "Civitai model").strip()
    lines = []
    fields = [
        ("Type", data.get("type")),
        ("Creator", (data.get("creator") or {}).get("username")),
        ("Base model", ", ".join(data.get("baseModels") or [])),
        ("NSFW", data.get("nsfw")),
    ]
    stats = data.get("stats") or {}
    if stats:
        fields.append(("Stats", "downloads %s, likes %s, comments %s" % (
            stats.get("downloadCount"), stats.get("thumbsUpCount"), stats.get("commentCount"))))
    lic = []
    for k in ("allowNoCredit", "allowCommercialUse", "allowDerivatives", "allowDifferentLicense"):
        if k in data:
            lic.append("%s=%s" % (k, data.get(k)))
    if lic:
        fields.append(("License", ", ".join(lic)))
    for k, v in fields:
        if v not in (None, "", []):
            lines.append("- **%s**: %s" % (k, v))
    tags = [t for t in (data.get("tags") or []) if isinstance(t, str)]
    if tags:
        lines.append("- **Tags**: %s" % ", ".join(tags))
    desc = html_to_text(data.get("description") or "")
    if desc.strip():
        lines += ["", "## Description", "", desc.strip()]
    versions = data.get("modelVersions") or []
    for v in versions[:3]:
        lines += ["", "## Version %s" % (v.get("name") or v.get("id")), ""]
        lines.append("- Base model: %s" % v.get("baseModel"))
        if v.get("publishedAt"):
            lines.append("- Published: %s" % v.get("publishedAt"))
        tw = [t for t in (v.get("trainedWords") or []) if t]
        if tw:
            lines.append("- **Trigger words**: `%s`" % "` / `".join(tw))
        files = v.get("files") or []
        for f in files[:5]:
            size = f.get("sizeKB")
            size_mb = ("%.2f MB" % (size / 1024.0)) if isinstance(size, (int, float)) else size
            lines.append("- File: %s (%s, %s)" % (f.get("name"), f.get("type"), size_mb))
            if f.get("downloadUrl"):
                lines.append("  - Download: %s" % f.get("downloadUrl"))
    return name, "\n".join(lines).strip() + "\n"


def _strip_fragment(s):
    return re.sub(r"\s+", " ", html_to_text(str(s))).strip()


def _structured_text(page):
    """Extract article text from JSON-LD or Next.js __NEXT_DATA__ payloads."""
    parts = []
    for m in re.finditer(r'(?is)<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', page):
        try:
            obj = json.loads(m.group(1))
        except Exception:
            continue
        stack = [obj]
        while stack:
            cur = stack.pop()
            if isinstance(cur, dict):
                for k, v in cur.items():
                    if isinstance(v, str) and k in ("articleBody", "description", "text") and len(v) >= 80:
                        parts.append(_strip_fragment(v))
                    else:
                        stack.append(v)
            elif isinstance(cur, list):
                stack.extend(cur)
    m = re.search(r'(?is)<script[^>]+id=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script>', page)
    if m:
        try:
            obj = json.loads(m.group(1))
        except Exception:
            obj = None
        stack = [obj]
        seen = 0
        while stack and seen < 8:
            cur = stack.pop()
            if isinstance(cur, dict):
                for k, v in cur.items():
                    if isinstance(v, str) and k in ("articleBody", "content", "body", "description") and len(v) >= 80:
                        t = _strip_fragment(v)
                        if t and t not in parts:
                            parts.append(t)
                            seen += 1
                    elif isinstance(v, (dict, list)):
                        stack.append(v)
            elif isinstance(cur, list):
                stack.extend(cur)
    out = "\n\n".join(p for p in parts if p)
    return out[:40000]


def cmd_import(a):
    """Import a URL (HTML → markdown) or a local .docx/.pdf into a project."""
    src = (a.source or "").strip()
    title = (getattr(a, "title", "") or "").strip()
    if re.match(r"^https?://", src, re.I):
        import html as _html
        civitai = _CIVITAI_RE.search(src)
        if civitai:
            try:
                title, body = _civitai_markdown(src)
            except Exception as e:
                print("civitai api failed: %s" % repr(e)[:120])
                return 1
        else:
            try:
                with _fetch_url(src) as r:
                    raw = r.read(10 * 1024 * 1024)
                    charset = r.headers.get_content_charset() or "utf-8"
            except Exception as e:
                print("fetch failed: %s" % repr(e)[:120])
                return 1
            page = raw.decode(charset, "ignore")
            if not title:
                m = re.search(r"(?is)<title[^>]*>(.*?)</title>", page)
                title = _html.unescape(m.group(1)).strip() if m else src
            body = html_to_text(page)
            structured = _structured_text(page)
            if structured and len(structured) >= 300:
                body = structured + ("\n\n" + body if len(structured) < 1500 else "")
        if not body.strip():
            print("no readable text extracted from %s" % src)
            return 1
        outdir = os.path.join(IMPORTS_DIR, a.project)
        os.makedirs(outdir, exist_ok=True)
        out = os.path.join(outdir, "%s-%s.md" % (time.strftime("%Y-%m-%d"), _slug(title)))
        with open(out, "w", encoding="utf-8") as f:
            f.write("# %s\n\nSource: %s\n\n%s\n" % (title, src, body))
        print("saved: %s" % out)
        return cmd_add(argparse.Namespace(project=a.project, paths=[out]))
    if not os.path.exists(src):
        print("source not found: %s" % src)
        return 1
    return cmd_add(argparse.Namespace(project=a.project, paths=[src]))



QUERY_SYNONYMS = {
    "训练了多少张图": "训练集",
    "训练多少张": "训练集",
    "多少张训练": "训练集",
    "训练了几轮": "epoch",
    "读不到词": "词库",
    "词库多大": "词条",
    "端口号": "端口",
}


def expand_query(q):
    """把口语问法补一个库里常用的词，不替换原查询。"""
    q = (q or "").strip()
    extra = []
    for k, v in QUERY_SYNONYMS.items():
        if k in q and v not in q and v not in extra:
            extra.append(v)
    return q + (" " + " ".join(extra) if extra else "")


def _is_cjk(ch):
    return "\u4e00" <= ch <= "\u9fff"


def _query_terms(q, max_terms=24):
    """把查询拆成检索词：保留原词，中文段额外补相邻二元组。

    FTS/LIKE 都是字面子串匹配；中文没有空格时整句会被当成一个长串，
    只有原文完整包含整句才命中。补二元组后，"知识库沉淀笔记"这种问法
    可以命中同时含有"知识/沉淀/笔记"的片段，再由命中词数排序。
    """
    terms = []
    for w in re.split(r"\s+", (q or "").strip()):
        if not w:
            continue
        terms.append(w)
        if any(_is_cjk(c) for c in w):
            for i in range(len(w) - 1):
                a, b = w[i], w[i + 1]
                if _is_cjk(a) and _is_cjk(b):
                    terms.append(w[i:i + 2])
    seen, out = set(), []
    for t in terms:
        if t not in seen:
            seen.add(t)
            out.append(t)
    return out[:max_terms]


def _esc_like(s):
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def cmd_search(a):
    if not os.path.exists(DB_PATH):
        print("数据库文件不存在：%s（可执行 kb.py restore <备份文件> 恢复）" % DB_PATH)
        return
    a.query = expand_query(getattr(a, "query", ""))
    # 默认就是混合检索（--hybrid 保留为显式同义写法）；--keyword 强制纯字面
    _use_hybrid = not getattr(a, "keyword", False) and not getattr(a, "semantic", False)
    if _use_hybrid:
        q_raw = (a.query or "").strip()
        if not q_raw:
            print("empty query")
            return
        # 单个 ASCII 标识符（函数名/节点名/参数名，如 EmptySD3LatentImage）：
        # 嵌入模型对它没有优势，混合反而会稀释精确匹配，直接走关键词。
        _bare = q_raw.replace("_", "").replace("-", "").replace(".", "")
        if len(q_raw.split()) == 1 and len(q_raw) <= 48 and _bare and all(ord(c) < 128 for c in _bare):
            a.keyword = True
            a.semantic = False
            return cmd_search(a)
        else:
            _howto = any(w in q_raw for w in ('怎么', '如何', '为什么', '咋'))
            kw, _fb = _keyword_rows_for_hybrid(q_raw, a.project, with_meta=True, allow_fallback=_howto)
            sem = _semantic_ranked(q_raw, a.project) if _semantic_available()[0] else []
            if not kw and not sem:
                print("没有命中。")
                return
            merged = _rrf_merge(kw, sem, k=max(a.k, 10), query=q_raw,
                                w_kw=(1.2 if (_fb and _howto) else None), boost_unique=(_fb and _howto))
            print("混合检索（关键词 + 语义 RRF）命中 %d 条：\n" % min(len(merged), a.k))
            for i, (rid, score, (proj, path, title, body)) in enumerate(merged[:a.k], 1):
                print("=" * 78)
                print("[%d] rrf=%.4f  %s | %s" % (i, score, proj, os.path.basename(path)))
                print("    %s" % path)
                print("-" * 78)
                print(body if a.full else body[:a.chars])
                if not a.full and len(body) > a.chars:
                    print("…（共 %d 字，--full 看全文）" % len(body))
                print()
            return
    if getattr(a, "semantic", False):
        if not (a.query or "").strip():
            print("empty query")
            return
        rows = _semantic_rows(a.query, a)
        if rows is None:
            return
        min_score = float(getattr(a, "min_score", 0.0) or 0.0)
        if min_score > 0:
            rows = [r for r in rows if r[0] >= min_score]
            if not rows:
                print("没有达到相似度阈值 %.2f 的结果（库中可能没有相关内容）。" % min_score)
                return
        print("语义检索（余弦相似度）命中 %d 条%s：\n" % (
            min(len(rows), a.k), ("（阈值 ≥%.2f）" % min_score) if min_score > 0 else ""))
        for i, (score, rid, proj, path, title, body) in enumerate(rows[:a.k], 1):
            print("=" * 78)
            print("[%d] %.4f  %s | %s" % (i, score, proj, os.path.basename(path)))
            print("    %s" % path)
            print("-" * 78)
            print(body if a.full else body[:a.chars])
            if not a.full and len(body) > a.chars:
                print("…（共 %d 字，--full 看全文）" % len(body))
            print()
        return
    c = db()
    q = a.query.strip()
    q_low = q.lower()
    words = _query_terms(q)
    proj_where, proj_params = "", []
    if a.project:
        proj_where = " AND d.project IN (%s)" % ",".join("?" * len(a.project.split(",")))
        proj_params = a.project.split(",")

    conds, params = [], []
    for w in words:
        conds.append("(d.body LIKE ? ESCAPE '\\' OR d.title LIKE ? ESCAPE '\\')")
        params += ["%" + _esc_like(w) + "%", "%" + _esc_like(w) + "%"]
    sql = ("SELECT d.project,d.path,d.title,d.body FROM docs d WHERE (" + " OR ".join(conds) + ")" + proj_where +
           " LIMIT 500")
    rows = c.execute(sql, params + proj_params).fetchall()

    if not rows and len(words) > 1:
        like = "%" + _esc_like(q.replace(" ", "")) + "%"
        sql = ("SELECT d.project,d.path,d.title,d.body FROM docs d WHERE (d.body LIKE ? ESCAPE '\\' OR d.title LIKE ? ESCAPE '\\')" +
               proj_where + " LIMIT 500")
        rows = c.execute(sql, [like, like] + proj_params).fetchall()

    if not rows:
        print("没有命中。试试更短的关键词，或去掉 --project 限制。")
        return

    def score(r):
        body, title = r[3], r[2] or ""
        hit = sum(1 for w in words if w in body or w in title)
        exact = 1.0 if q_low and (q_low in body.lower() or q_low in title.lower()) else 0.0
        bonus = _path_weight(r[1]) - 1.0 + _note_freshness(r[1]) - 1.0
        return (-(hit + 3.0 * exact + 2.0 * bonus +
                  _entity_bonus(words, r[1], title)), len(body))

    rows = sorted(rows, key=score)[: a.k]
    print("命中 %d 条（按命中词数排序）：\n" % len(rows))
    for i, (proj, path, title, body) in enumerate(rows, 1):
        print("=" * 78)
        print("[%d] %s | %s" % (i, proj, os.path.basename(path)))
        print("    %s" % path)
        print("-" * 78)
        print(body if a.full else body[: a.chars])
        if not a.full and len(body) > a.chars:
            print("…（共 %d 字，--full 看全文）" % len(body))
        print()


def cmd_stats(a):
    if not os.path.exists(DB_PATH):
        print("数据库文件不存在：%s（可执行 kb.py restore <备份文件> 恢复）" % DB_PATH)
        return
    c = db()
    rows = c.execute("SELECT project, COUNT(DISTINCT path), COUNT(*) FROM docs GROUP BY project ORDER BY 3 DESC").fetchall()
    if not rows:
        print("kb is empty.")
        return
    print("%-16s %8s %10s" % ("project", "files", "chunks"))
    for proj, files, chunks in rows:
        print("%-16s %8d %10d" % (proj, files, chunks))
    tot = c.execute("SELECT COUNT(DISTINCT path), COUNT(*), SUM(LENGTH(body)) FROM docs").fetchone()
    print("-" * 36)
    print("%-16s %8d %10d  (%.1f wan chars)" % ("TOTAL", tot[0], tot[1], (tot[2] or 0) / 10000))
    print("\nDB:", DB_PATH, "(%.1f MB)" % (os.path.getsize(DB_PATH) / 1048576))


def cmd_list(a):
    if not os.path.exists(DB_PATH):
        print("数据库文件不存在：%s（可执行 kb.py restore <备份文件> 恢复）" % DB_PATH)
        return
    c = db()
    if a.project:
        rows = c.execute("SELECT project,path,COUNT(*) FROM docs WHERE project=? GROUP BY path ORDER BY path",
                         (a.project,)).fetchall()
    else:
        rows = c.execute("SELECT project,path,COUNT(*) FROM docs GROUP BY project,path ORDER BY project,path").fetchall()
    for proj, path, n in rows:
        print("%-12s %4d  %s" % (proj, n, path))


def overview_text(project=None, max_groups=10):
    """Compact topic map: per project, top path clusters plus root-file samples."""
    if not os.path.exists(DB_PATH):
        return "数据库文件不存在：%s（可执行 kb.py restore <备份文件> 恢复）" % DB_PATH
    c = db()
    where, params = "", []
    if project:
        where, params = " WHERE project=?", [project]
    rows = c.execute("SELECT project,path,COUNT(*) FROM docs" + where + " GROUP BY project,path", params).fetchall()
    trows = c.execute("SELECT DISTINCT project,path,title FROM docs" + where, params).fetchall()
    c.close()
    if not rows:
        return "kb is empty."
    topics = {}
    hints = ["配置", "端口", "命令", "参数", "脚本", "文档", "说明", "手册",
             "笔记", "清单", "接口", "流程", "测试", "数据", "日志", "部署",
             "训练", "评测", "示例", "模板"]
    for proj, path, title in trows:
        hay = (path + " " + (title or "")).lower()
        for term in hints:
            if term.lower() in hay:
                topics.setdefault(proj, {}).setdefault(term, set()).add(path)
    by = {}
    for proj, path, chunks in rows:
        by.setdefault(proj, []).append((path, chunks))
    groups_limit = max(1, int(max_groups or 10))
    out = ["ai-kb overview · %d files / %d chunks" % (len(rows), sum(r[2] for r in rows))]
    for proj in sorted(by):
        items = by[proj]
        paths = [p for p, _ in items]
        try:
            root = os.path.commonpath(paths)
        except ValueError:
            root = os.path.dirname(paths[0])
        if any(p == root for p in paths) or os.path.isfile(root):
            root = os.path.dirname(root)
        groups = {}
        for p, ch in items:
            try:
                rel = os.path.relpath(p, root)
            except ValueError:
                rel = p
            parts = rel.split(os.sep)
            g = "(根目录)" if len(parts) == 1 or rel.startswith("..") else parts[0]
            gs = groups.setdefault(g, {"files": 0, "chunks": 0, "samples": []})
            gs["files"] += 1
            gs["chunks"] += ch
            if len(parts) == 1:
                gs["samples"].append(os.path.splitext(parts[0])[0])
        out.append("[%s] %d files / %d chunks" % (proj, len(items), sum(ch for _, ch in items)))
        shown = sorted(groups.items(), key=lambda kv: -kv[1]["files"])[:groups_limit]
        for g, gs in shown:
            out.append("  %-28s %4d files %7d chunks" % (g, gs["files"], gs["chunks"]))
            if gs["samples"]:
                out.append("     e.g. " + ", ".join(sorted(gs["samples"])[:4]))
        tops = sorted(((t, len(ps)) for t, ps in topics.get(proj, {}).items() if ps),
                      key=lambda kv: -kv[1])[:6]
        if tops:
            out.append("  topics: " + " · ".join("%s %d" % (t, n) for t, n in tops))
        if len(groups) > len(shown):
            out.append("  … 另有 %d 组" % (len(groups) - len(shown)))
    out.append("\n（完整文件清单：kb.py list [--project <name>]）")
    return "\n".join(out)


def cmd_overview(a):
    print(overview_text(a.project, a.max_groups))


def cmd_drop(a):
    c = db()
    ids = [r[0] for r in c.execute("SELECT id FROM docs WHERE project=?", (a.project,)).fetchall()]
    for i in ids:
        c.execute("DELETE FROM docs_fts WHERE rowid=?", (i,))
    c.execute("DELETE FROM docs WHERE project=?", (a.project,))
    c.commit()
    print("dropped project %s: %d chunks" % (a.project, len(ids)))


def cmd_rm(a):
    """按文件路径删除索引块（含 FTS 与向量），用于沉淀纠错/撤回。"""
    c = db()
    target = os.path.abspath(a.path)
    ids = [r[0] for r in c.execute(
        "SELECT id FROM docs WHERE path=? OR path=?", (a.path, target)).fetchall()]
    if not ids:
        c.close()
        print("not indexed: %s" % a.path)
        return
    for i in ids:
        c.execute("DELETE FROM docs_fts WHERE rowid=?", (i,))
    c.execute("DELETE FROM docs WHERE path=? OR path=?", (a.path, target))
    # 向量表可能还没建（没跑过 embed），且 SQLite 变量有上限，分批删
    try:
        for i in range(0, len(ids), 500):
            batch = ids[i:i + 500]
            c.execute("DELETE FROM vecs WHERE id IN (%s)" % ",".join("?" * len(batch)), batch)
        c.execute("UPDATE embed_meta SET count=(SELECT COUNT(*) FROM vecs) WHERE id=1")
    except sqlite3.Error:
        pass
    c.commit()
    c.close()
    print("removed: %d chunks from %s" % (len(ids), target))


def cmd_sync(a):
    """扫描 inbox 下各项目目录，按目录名作为分区入库；跳过 _ 开头的目录。"""
    if not os.path.isdir(INBOX_DIR):
        print("inbox 不存在：%s" % INBOX_DIR)
        return
    projects = 0
    for name in sorted(os.listdir(INBOX_DIR)):
        d = os.path.join(INBOX_DIR, name)
        if not os.path.isdir(d) or name.startswith("_") or name.startswith("."):
            continue
        print("[%s] %s" % (name, d))

        class NS:
            pass
        ns = NS()
        ns.project = name
        ns.paths = [d]
        cmd_add(ns)
        projects += 1
    if projects == 0:
        print("inbox 里没有可入库的项目目录（_ 开头会跳过）")


def deposit_note(project, title, content, allow_new=False):
    """把一篇可复用笔记写进 inbox/<project>/ 并立即入库（含向量）；返回 (path, chunks, vecs, warn)。"""
    c = db()
    projs = [r[0] for r in c.execute("SELECT DISTINCT project FROM docs").fetchall()]
    if project not in projs:
        if not allow_new:
            c.close()
            raise ValueError("未知项目：%s（可选：%s）" % (project, ", ".join(sorted(projs))))
        if not re.match(r"^[A-Za-z0-9_\u4e00-\u9fff-]{1,32}$", project) or project[0] in "._":
            c.close()
            raise ValueError("非法项目名：%s" % project)
    raw = (content or "").strip()
    if not raw:
        c.close()
        raise ValueError("content 为空")
    d = os.path.join(INBOX_DIR, project)
    os.makedirs(d, exist_ok=True)
    date = time.strftime("%Y-%m-%d")
    slug = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", (title or "note").strip()).strip("-")[:48] or "note"
    fp = os.path.join(d, "%s-%s.md" % (date, slug))
    n = 2
    while os.path.exists(fp):
        fp = os.path.join(d, "%s-%s-%d.md" % (date, slug, n))
        n += 1
    lines = raw.count("\n") + 1
    nbytes = len(raw.encode("utf-8"))
    warn = ""
    if lines > 120 or nbytes > 6000:
        warn = ("note is %d lines / %.1fKB (soft limit 120 lines / 6KB); "
                "split into 2 shorter notes and deposit separately" % (lines, nbytes / 1024.0))
    with open(fp, "w", encoding="utf-8") as f:
        f.write(raw + "\n")
    h = hashlib.sha1(raw.encode("utf-8", "ignore")).hexdigest()
    chunks = split_chunks(raw)
    if not chunks:
        os.remove(fp)
        c.close()
        raise ValueError("content 太短或没有可检索的段落（至少写几行正文再 deposit）")
    now = time.time()
    ids = []
    for i, (t, b) in enumerate(chunks):
        cur = c.execute("""INSERT INTO docs(project,path,chunk_no,title,body,fhash,mtime,added)
                           VALUES(?,?,?,?,?,?,?,?)""",
                        (project, fp, i, t, b, h, os.path.getmtime(fp), now))
        ids.append(cur.lastrowid)
        c.execute("INSERT INTO docs_fts(rowid,title,body) VALUES(?,?,?)", (cur.lastrowid, t, b))
    c.commit()
    vec_n = 0
    try:
        ok, _why = _semantic_available()
        if ok and ids:
            c.execute("CREATE TABLE IF NOT EXISTS vecs(id INTEGER PRIMARY KEY, v BLOB NOT NULL)")
            _nvec = c.execute("SELECT COUNT(*) FROM vecs").fetchone()[0]
            ok_meta, _why_meta, _fp = _ensure_embed_meta(c, rebuild_if_changed=(_nvec == 0))
            if ok_meta:
                vecs = _encode([b for _t, b in chunks], batch=32)
                c.executemany("INSERT OR REPLACE INTO vecs(id, v) VALUES(?, ?)",
                              [(ids[j], vecs[j].tobytes()) for j in range(len(ids))])
                c.execute("UPDATE embed_meta SET count=(SELECT COUNT(*) FROM vecs) WHERE id=1")
                c.commit()
                vec_n = len(ids)
    except Exception:
        try:
            c.rollback()
        except Exception:
            pass
    c.close()
    try:
        _auto_backup_if_stale()
    except Exception:
        pass
    return fp, len(chunks), vec_n, warn


def cmd_rebuild(a):
    c = db()
    c.execute("DELETE FROM docs_fts")
    rows = c.execute("SELECT id,title,body FROM docs").fetchall()
    for i, t, b in rows:
        c.execute("INSERT INTO docs_fts(rowid,title,body) VALUES(?,?,?)", (i, t, b))
    c.commit()
    print("fts rebuilt: %d chunks" % len(rows))


# ---------------- backup / restore ----------------
BACKUP_DIR = os.path.join(AI_KB_HOME, "backup")
MIRROR_DIR = (os.environ.get("AI_KB_MIRROR") or "").strip()   # 可选的异盘镜像，默认关闭
_keep_raw = (os.environ.get("AI_KB_KEEP") or "").strip()
KEEP = int(_keep_raw) if _keep_raw.isdigit() else 4


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for blk in iter(lambda: f.read(8 << 20), b""):
            h.update(blk)
    return h.hexdigest()


def _db_signature():
    """库内容指纹：块数 + 文件字节数，用来判断自上次备份后有没有变化。"""
    try:
        c = sqlite3.connect(DB_PATH, timeout=10)
        n = c.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
        c.close()
        return n, os.path.getsize(DB_PATH)
    except Exception:
        return None, None


def _manifest_last():
    mf = os.path.join(BACKUP_DIR, "manifest.jsonl")
    if not os.path.exists(mf):
        return None
    last = None
    for line in open(mf, encoding="utf-8"):
        try:
            last = json.loads(line)
        except Exception:
            pass
    return last


def _manifest_lookup(name):
    mf = os.path.join(BACKUP_DIR, "manifest.jsonl")
    if not os.path.exists(mf):
        return None
    for line in open(mf, encoding="utf-8"):
        try:
            rec = json.loads(line)
        except Exception:
            continue
        if rec.get("file") == name:
            return rec.get("sha256")
    return None


def _backup_files(d=BACKUP_DIR):
    """列出真正可用的备份：排除临时文件（.tmp / _pre / _restore_tmp）。"""
    if not os.path.isdir(d):
        return []
    out = []
    for f in os.listdir(d):
        if not f.startswith("kb-"):
            continue
        if ".tmp" in f or f.startswith("kb-pre-restore-") and False:
            continue
        if f.endswith(".db.gz") or f.endswith(".db"):
            out.append(f)
    return sorted(out, key=lambda f: os.path.getmtime(os.path.join(d, f)), reverse=True)


_BACKUP_LOCK = os.path.join(AI_KB_HOME, "backup", ".backup.lock")


def _acquire_backup_lock():
    """跨进程互斥：拿不到锁说明另一个进程正在备份，直接放弃。"""
    os.makedirs(BACKUP_DIR, exist_ok=True)
    for _ in range(2):
        try:
            fd = os.open(_BACKUP_LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode())
            os.close(fd)
            return True
        except FileExistsError:
            try:  # 陈旧锁（>10 分钟）认为失效
                if time.time() - os.path.getmtime(_BACKUP_LOCK) > 180:
                    os.remove(_BACKUP_LOCK)
                    continue
            except OSError:
                pass
            return False
        except OSError:
            return False
    return False


def _release_backup_lock():
    try:
        os.remove(_BACKUP_LOCK)
    except OSError:
        pass


def cmd_backup(a):
    force = getattr(a, "force", False)
    quiet = getattr(a, "quiet", False)

    def say(*args):
        if not quiet:
            print(*args)

    if not os.path.exists(DB_PATH):
        say("no database at %s" % DB_PATH)
        return
    probe = db()   # 触发只读降级检测（沙箱里 backup 需要写 backup/ 与锁文件）
    probe.close()
    if _DB_READONLY:
        raise PermissionError("只读降级模式下不能执行 backup（需要写权限）")

    # 清理上次被中断留下的临时文件（>1 小时）
    try:
        for f in os.listdir(BACKUP_DIR):
            if ".tmp" in f:
                p = os.path.join(BACKUP_DIR, f)
                if time.time() - os.path.getmtime(p) > 3600:
                    os.remove(p)
                    say("cleaned stale temp: %s" % f)
    except OSError:
        pass

    if not _acquire_backup_lock():
        say("another backup is running — skipped")
        return
    try:
        _do_backup(force, say)
    finally:
        _release_backup_lock()


def _do_backup(force, say):

    # 0) 变化检测：内容和上次备份完全一致就跳过
    if not force:
        last = _manifest_last()
        if last:
            cur_n, cur_sz = _db_signature()
            if cur_n == last.get("docs") and cur_sz == last.get("raw_size"):
                say("unchanged since %s — skipped" % last.get("file"))
                return

    # 1) 完整性检查（坏库不能备份成"好的"）
    c = sqlite3.connect(DB_PATH, timeout=30)
    try:
        ok = c.execute("PRAGMA integrity_check").fetchone()[0]
    except sqlite3.Error as e:
        ok = "error: %r" % (e,)
    if ok != "ok":
        say("integrity_check FAILED (%s) — aborting backup" % ok)
        c.close()
        return
    # 2) checkpoint 把 WAL 合并回主库
    try:
        c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    except sqlite3.Error:
        pass
    n_docs = c.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
    c.close()
    raw_size = os.path.getsize(DB_PATH)

    # 3) 复制 + gzip 压缩（level 1，速度快，体积约降 60%）
    os.makedirs(BACKUP_DIR, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    tmp_raw = os.path.join(BACKUP_DIR, "kb-%s-%d.tmp.db" % (stamp, os.getpid()))
    dst = os.path.join(BACKUP_DIR, "kb-%s.db.gz" % stamp)
    shutil.copy2(DB_PATH, tmp_raw)
    tmp_gz = dst + ".tmp"
    with open(tmp_raw, "rb") as fi, gzip.open(tmp_gz, "wb", compresslevel=1) as fo:
        shutil.copyfileobj(fi, fo, 8 << 20)
    os.remove(tmp_raw)
    os.replace(tmp_gz, dst)   # 原子替换：中断时不会留下"看起来完整"的半成品
    digest = _sha256(dst)
    gz_size = os.path.getsize(dst)
    with open(os.path.join(BACKUP_DIR, "manifest.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps({"file": os.path.basename(dst), "sha256": digest, "docs": n_docs,
                            "size": gz_size, "raw_size": raw_size, "ts": stamp},
                           ensure_ascii=False) + "\n")
    say("backup -> %s  (%.1f MB compressed from %.1f MB, %d chunks)" % (
        os.path.basename(dst), gz_size / 1048576, raw_size / 1048576, n_docs))

    # 4) 异盘镜像（只有配置了 AI_KB_MIRROR 才做）
    if MIRROR_DIR:
        try:
            os.makedirs(MIRROR_DIR, exist_ok=True)
            shutil.copy2(dst, os.path.join(MIRROR_DIR, os.path.basename(dst)))
            say("mirror -> %s" % MIRROR_DIR)
        except Exception as e:
            say("mirror failed (non-fatal): %r" % (e,))

    # 5) 轮转：两个目录各保留最近 KEEP 份（pre-restore 快照不占名额，
    #    它由 restore 自己维护"只留最新一份"）
    for d in ([BACKUP_DIR] + ([MIRROR_DIR] if MIRROR_DIR else [])):
        files = [f for f in _backup_files(d) if not f.startswith("kb-pre-restore-") and ".tmp" not in f]
        for old in files[KEEP:]:
            try:
                os.remove(os.path.join(d, old))
            except OSError:
                pass


def _auto_backup_if_stale(hours=24, quiet=True, background=True):
    """距上次备份超过 N 小时、且库内容有变化时才备份。

    在每次 MCP 调用时被触发（开销只是两次 stat），因此电脑关机后
    重新开机第一次使用就会补一次备份，不依赖定时任务。
    """
    try:
        files = _backup_files()
        if files:
            newest = max(os.path.getmtime(os.path.join(BACKUP_DIR, f)) for f in files)
            if time.time() - newest < hours * 3600:
                return
        last = _manifest_last()
        cur_n, cur_sz = _db_signature()
        if last and cur_n == last.get("docs") and cur_sz == last.get("raw_size"):
            return  # 没有任何变化，不必再备份一份
        # 压缩 200MB+ 要十几秒，放到后台线程，避免阻塞 MCP 工具调用
        args = argparse.Namespace(force=False, quiet=True)
        if background:
            import threading
            threading.Thread(target=cmd_backup, args=(args,), daemon=True).start()
        else:
            cmd_backup(args)
    except Exception as e:
        if not quiet:
            print("[auto-backup] skipped: %r" % (e,))


def cmd_backups(a):
    files = _backup_files()
    if not files:
        print("no backups yet")
        return
    print("%-26s %9s  %s" % ("file", "size", "mirror"))
    total = 0
    for f in files:
        p = os.path.join(BACKUP_DIR, f)
        sz = os.path.getsize(p) / 1048576
        total += sz
        mirrored = bool(MIRROR_DIR) and os.path.exists(os.path.join(MIRROR_DIR, f))
        print("%-26s %7.1fMB  %s" % (f, sz, "yes" if mirrored else "-"))
    print("-" * 44)
    print("total: %.1f MB%s" % (total, (" (mirror: " + MIRROR_DIR + ")") if MIRROR_DIR else " (mirror disabled)"))
    print("\nrestore: kb.py restore <file> [--from-mirror]")
    print("target db:", DB_PATH)


def _safe_backup_path(name, base):
    """只允许 base 目录内的纯文件名，挡住 ../ 和绝对路径穿越。"""
    if not name or name in (".", ".."):
        return None
    if any(ch in name for ch in ("/", "\\", ":", "\x00")):
        return None
    if name.startswith("."):
        return None
    base_abs = os.path.abspath(base)
    p = os.path.abspath(os.path.join(base_abs, name))
    if os.path.dirname(p) != base_abs:
        return None
    return p


def cmd_restore(a):
    if a.from_mirror and not MIRROR_DIR:
        print("mirror is not configured (set AI_KB_MIRROR)")
        return
    src_dir = MIRROR_DIR if a.from_mirror else BACKUP_DIR
    name = a.file

    # 路径穿越防护：只接受备份目录内的纯文件名
    if any(ch in name for ch in ("/", "\\", ":", "\x00")) or name.startswith("."):
        print("invalid backup name (path separators or hidden name are not allowed): %r" % name)
        return

    # 补全扩展名
    candidates = [name]
    if not (name.endswith(".db") or name.endswith(".db.gz")):
        candidates = [name + ".db.gz", name + ".db"]
    src = None
    for c in candidates:
        p = _safe_backup_path(c, src_dir)
        if p and os.path.exists(p):
            src, name = p, c
            break
    if not src:
        print("not found in %s: %s" % (src_dir, name))
        return

    # 必须在 manifest 里登记过（安全默认：拒绝来路不明的文件）
    expect = _manifest_lookup(name)
    if not expect:
        print("refusing: %s has no manifest entry (untrusted file)" % name)
        return
    got = _sha256(src)
    if got != expect:
        print("SHA256 MISMATCH — refusing to restore\n  expect %s\n  got    %s" % (expect, got))
        return
    print("sha256 verified")

    # 解压到临时文件（损坏的 gz 会在这里被捕获，不会碰当前库）
    tmp = None
    if src.endswith(".gz"):
        tmp = os.path.join(BACKUP_DIR, "_restore_tmp.db")
        try:
            with gzip.open(src, "rb") as fi, open(tmp, "wb") as fo:
                shutil.copyfileobj(fi, fo, 8 << 20)
            # 解压后要确认是有效 sqlite
            chk = sqlite3.connect(tmp, timeout=10)
            ok = chk.execute("PRAGMA integrity_check").fetchone()[0]
            chk.close()
            if ok != "ok":
                print("restored payload failed integrity_check (%s) — aborted" % ok)
                os.remove(tmp)
                return
        except Exception as e:
            print("cannot decompress %s: %r — aborted (current db untouched)" % (name, e))
            if tmp and os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass
            return
        payload = tmp
    else:
        try:
            chk = sqlite3.connect(src, timeout=10)
            ok = chk.execute("PRAGMA integrity_check").fetchone()[0]
            chk.close()
            if ok != "ok":
                print("source failed integrity_check (%s) — aborted" % ok)
                return
        except Exception as e:
            print("cannot open %s: %r — aborted" % (name, e))
            return
        payload = src

    # 先给当前库留快照（压缩，只留最新一份）
    if os.path.exists(DB_PATH):
        os.makedirs(BACKUP_DIR, exist_ok=True)
        for old in os.listdir(BACKUP_DIR):
            if old.startswith("kb-pre-restore-"):
                try:
                    os.remove(os.path.join(BACKUP_DIR, old))
                except OSError:
                    pass
        pre_tmp = os.path.join(BACKUP_DIR, "_pre.tmp")
        pre = os.path.join(BACKUP_DIR, "kb-pre-restore-%s.db.gz" % time.strftime("%Y%m%d-%H%M%S"))
        shutil.copy2(DB_PATH, pre_tmp)
        with open(pre_tmp, "rb") as fi, gzip.open(pre, "wb", compresslevel=1) as fo:
            shutil.copyfileobj(fi, fo, 8 << 20)
        os.remove(pre_tmp)
        print("current db saved as %s (%.1f MB)" % (os.path.basename(pre),
                                                    os.path.getsize(pre) / 1048576))

    # 覆盖（连带清掉 wal/shm，避免旧 WAL 套新库）
    for suffix in ("-wal", "-shm"):
        p = DB_PATH + suffix
        if os.path.exists(p):
            os.remove(p)
    shutil.copy2(payload, DB_PATH)
    if tmp and os.path.exists(tmp):
        os.remove(tmp)
    n = sqlite3.connect(DB_PATH).execute("SELECT COUNT(*) FROM docs").fetchone()[0]
    print("restored %s -> %s (%d chunks)" % (name, DB_PATH, n))


def cmd_doctor(a):
    """环境与版本自检：Python / SQLite / 库 / 备份 / 锁 / plugin 配置。"""
    ok = True

    def line(label, value, good=None):
        nonlocal ok
        mark = ""
        if good is True:
            mark = "  [ok]"
        elif good is False:
            mark = "  [WARN]"
            ok = False
        print("  %-22s %s%s" % (label, value, mark))

    print("=" * 66)
    print("ai-kb doctor — 环境与版本自检")
    print("=" * 66)
    line("python", "%s (%s)" % (sys.version.split()[0], sys.executable))
    line("python >= 3.8", "yes" if sys.version_info >= (3, 8) else "no", sys.version_info >= (3, 8))

    ver = sqlite3.sqlite_version
    parts = tuple(int(x) for x in ver.split(".")[:3])
    line("sqlite3", ver, parts >= (3, 24, 0))
    c = sqlite3.connect(":memory:")
    opts = [r[0] for r in c.execute("PRAGMA compile_options")]
    has_fts5 = "ENABLE_FTS5" in opts
    line("FTS5 available", "yes" if has_fts5 else "no (optional; LIKE search still works)", None)
    c.close()

    if os.path.exists(DB_PATH):
        size = os.path.getsize(DB_PATH) / 1048576
        try:
            d = db()
            n_docs = d.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
            n_files = d.execute("SELECT COUNT(DISTINCT path) FROM docs").fetchone()[0]
            integrity = d.execute("PRAGMA integrity_check").fetchone()[0]
            jm = d.execute("PRAGMA journal_mode").fetchone()[0]
            if _DB_READONLY and jm == "delete":
                # immutable 只读连接把 journal_mode 报告成 delete；以库文件头为准
                # （头 18/19 字节 = 2 表示 WAL 模式是持久化的）
                with open(DB_PATH, "rb") as fh:
                    head = fh.read(20)
                if len(head) >= 20 and head[18] == 2 and head[19] == 2:
                    jm = "wal"
            d.close()
            line("kb.db", "%.1f MB" % size)
            line("docs / files", "%d / %d" % (n_docs, n_files), n_docs > 0)
            line("integrity", integrity, integrity == "ok")
            line("journal_mode", jm)
            if _DB_READONLY:
                line("access mode", "read-only fallback (no write access; e.g. sandbox)", None)
        except Exception as e:
            line("kb.db readable", repr(e)[:60], False)
    else:
        line("kb.db", "MISSING — run: kb.py restore <backup>", False)

    files = _backup_files()
    real = [f for f in files if not f.startswith("kb-pre-restore-")]
    if files:
        newest = files[0]
        age_h = (time.time() - os.path.getmtime(os.path.join(BACKUP_DIR, newest))) / 3600
        line("backups", "%d 正式 + %d 快照，最新 %.1fh 前" % (len(real), len(files) - len(real), age_h),
             len(real) <= KEEP)
        if MIRROR_DIR:
            mirror = os.path.isdir(MIRROR_DIR) and any(f in os.listdir(MIRROR_DIR) for f in files)
            line("mirror", "ok" if mirror else "missing", mirror)
        else:
            line("mirror", "disabled", True)
    else:
        line("backups", "NONE — run: kb.py backup", False)

    lock = os.path.join(BACKUP_DIR, ".backup.lock")
    if os.path.exists(lock):
        age = time.time() - os.path.getmtime(lock)
        line("backup lock", "present, %.0fs old" % age, age > 180)
    else:
        line("backup lock", "none", True)

    plugin_cfg = os.environ.get("AI_KB_PLUGIN_CFG", "")
    if plugin_cfg and os.path.exists(plugin_cfg):
        txt = open(plugin_cfg, encoding="utf-8").read()
        uses_launcher = "launch.cmd" in txt
        line("plugin uses launcher", "yes" if uses_launcher else "no (hard-coded path!)", uses_launcher)
    else:
        line("plugin config", "not configured (set AI_KB_PLUGIN_CFG to check)", None)
    if os.name == "nt":
        lp = os.path.join(AI_KB_HOME, "launch.cmd")
        has_lp = os.path.exists(lp)
        line("launcher exists", "yes" if has_lp else "no (optional; run kb_mcp.py directly)", None)
    else:
        line("launcher", "not needed on this platform", None)

    if getattr(a, "deep", False) and os.path.exists(DB_PATH):
        print("-" * 66)
        print("deep checks")
        try:
            d = db()
            tabs = {r[0] for r in d.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            n_docs = d.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
            if "docs_fts" in tabs:
                try:
                    n_fts = d.execute("SELECT COUNT(*) FROM docs_fts").fetchone()[0]
                    line("fts rows", "%d (docs %d)" % (n_fts, n_docs), n_fts == n_docs)
                except sqlite3.Error as e:
                    line("fts rows", "unreadable: %s" % repr(e)[:50], False)

            has_meta = False
            if "embed_meta" in tabs:
                row = d.execute("SELECT name, sha256, dim, count, chunk_size, overlap "
                                "FROM embed_meta WHERE id=1").fetchone()
                has_meta = row is not None
                if row:
                    meta_name, meta_sha, meta_dim, meta_count, meta_chunk, meta_overlap = row
                    line("embed meta", "%s dim=%s count=%s" % (meta_name, meta_dim, meta_count))
            if "vecs" in tabs:
                n_vec = d.execute("SELECT COUNT(*) FROM vecs").fetchone()[0]
                n_missing = d.execute(
                    "SELECT COUNT(*) FROM docs d LEFT JOIN vecs v ON v.id=d.id WHERE v.id IS NULL"
                ).fetchone()[0]
                n_orphan = d.execute(
                    "SELECT COUNT(*) FROM vecs v LEFT JOIN docs d ON d.id=v.id WHERE d.id IS NULL"
                ).fetchone()[0]
                line("vectors", "%d rows, %d missing, %d orphan" % (n_vec, n_missing, n_orphan),
                     (n_missing == 0 and n_orphan == 0) if has_meta else None)
                if has_meta and meta_count != n_vec:
                    line("embed count", "meta %s != vecs %s" % (meta_count, n_vec), False)
            else:
                line("vectors", "no vecs table (semantic index not built)", None)

            if has_meta and (meta_chunk != CHUNK or meta_overlap != OVERLAP):
                line("embed chunking", "index %s/%s != current %s/%s"
                     % (meta_chunk, meta_overlap, CHUNK, OVERLAP), False)
            fp = _model_fingerprint()
            if has_meta and fp and meta_sha and meta_sha != fp["sha256"]:
                line("embed model", "index sha != current model", False)

            n_dup = d.execute(
                "SELECT COUNT(*) FROM (SELECT path, chunk_no FROM docs "
                "GROUP BY path, chunk_no HAVING COUNT(*) > 1)"
            ).fetchone()[0]
            line("duplicate chunks", n_dup, n_dup == 0)

            paths = [r[0] for r in d.execute("SELECT DISTINCT path FROM docs")]
            missing_paths = [p for p in paths if not os.path.exists(p)]
            sample = "; ".join(os.path.basename(p) for p in missing_paths[:3])
            line("missing source files", "%d / %d%s" % (
                len(missing_paths), len(paths), (" (" + sample + ")") if missing_paths else ""), None)
            d.close()
        except Exception as e:
            line("deep checks", repr(e)[:80], False)

        files = _backup_files()
        if files:
            bp = os.path.join(BACKUP_DIR, files[0])
            try:
                with gzip.open(bp, "rb") as f:
                    head = f.read(16)
                line("newest backup", "readable (%s)" % files[0], head.startswith(b"SQLite format 3"))
            except Exception as e:
                line("newest backup", "unreadable: %s" % repr(e)[:50], False)
        wal = DB_PATH + "-wal"
        if os.path.exists(wal) and os.path.getsize(wal) > 64 * 1024 * 1024:
            line("wal size", "%.0f MB (large; run PRAGMA wal_checkpoint)" % (os.path.getsize(wal) / 1048576.0),
                 False)

    print("-" * 66)
    print("RESULT:", "HEALTHY" if ok else "ISSUES FOUND")
    return 0 if ok else 1


def _inbox_unindexed(c):
    """Count markdown notes under inbox/<project> that are not in docs yet."""
    if not os.path.isdir(INBOX_DIR):
        return 0
    indexed = set()
    try:
        for (p,) in c.execute("SELECT DISTINCT path FROM docs WHERE path LIKE 'inbox%'"):
            indexed.add(os.path.normcase(os.path.abspath(p)))
    except sqlite3.Error:
        pass
    n = 0
    for root, dirs, files in os.walk(INBOX_DIR):
        dirs[:] = [x for x in dirs if not x.startswith(("_", "."))]
        for fn in files:
            if not fn.lower().endswith(".md"):
                continue
            fp = os.path.normcase(os.path.abspath(os.path.join(root, fn)))
            if fp not in indexed:
                n += 1
    return n


def cmd_status(a):
    """One-screen health summary; --json for CI and tooling."""
    info = {"home": AI_KB_HOME, "db": DB_PATH}
    c = None
    try:
        if os.path.exists(DB_PATH):
            c = db()
            info["docs"] = c.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
            info["files"] = c.execute("SELECT COUNT(DISTINCT path) FROM docs").fetchone()[0]
            info["projects"] = {
                p: n for p, n in c.execute(
                    "SELECT project, COUNT(*) FROM docs GROUP BY project ORDER BY COUNT(*) DESC")
            }
            tabs = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "vecs" in tabs:
                info["vectors"] = c.execute("SELECT COUNT(*) FROM vecs").fetchone()[0]
            else:
                info["vectors"] = 0
            if "embed_meta" in tabs:
                row = c.execute("SELECT name, created_at, dim, count FROM embed_meta WHERE id=1").fetchone()
                if row:
                    info["embed_meta"] = {"name": row[0], "created_at": row[1], "dim": row[2], "count": row[3]}
            info["inbox_unindexed"] = _inbox_unindexed(c)
        else:
            info["docs"] = info["files"] = 0
            info["projects"] = {}
            info["vectors"] = 0
            info["inbox_unindexed"] = 0
    except Exception as e:
        info["error"] = repr(e)[:160]
    finally:
        if c is not None:
            c.close()

    info["db_bytes"] = os.path.getsize(DB_PATH) if os.path.exists(DB_PATH) else 0
    wal = DB_PATH + "-wal"
    info["wal_bytes"] = os.path.getsize(wal) if os.path.exists(wal) else 0
    ok_model, why_model = _semantic_available()
    info["model"] = {"ok": bool(ok_model), "reason": why_model}
    files = _backup_files()
    newest_age = None
    if files:
        newest_age = (time.time() - os.path.getmtime(os.path.join(BACKUP_DIR, files[0]))) / 3600
    info["backup"] = {"files": len(files), "newest_age_h": None if newest_age is None else round(newest_age, 1)}
    info["backup_lock"] = os.path.exists(os.path.join(BACKUP_DIR, ".backup.lock"))

    if getattr(a, "json", False):
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return 0

    def mb(n):
        return "%.1f MB" % (n / 1048576.0)

    docs = info.get("docs", 0)
    vecs = info.get("vectors", 0)
    pct = (100.0 * vecs / docs) if docs else 0.0
    print("ai-kb status")
    print("  home          : %s" % AI_KB_HOME)
    print("  db            : %s  wal %s" % (mb(info["db_bytes"]), mb(info["wal_bytes"])))
    print("  documents     : %d chunks / %d files" % (docs, info.get("files", 0)))
    if info.get("projects"):
        top = ", ".join("%s %d" % (k, v) for k, v in list(info["projects"].items())[:6])
        print("  projects      : %s" % top)
    print("  vectors       : %d / %d (%.1f%%)" % (vecs, docs, pct))
    m = info["model"]
    print("  model         : %s" % ("ready" if m["ok"] else "missing — " + m["reason"]))
    b = info["backup"]
    print("  backups       : %d files%s" % (
        b["files"], "" if b["newest_age_h"] is None else ", newest %.1fh ago" % b["newest_age_h"]))
    print("  inbox         : %d unindexed note(s)" % info["inbox_unindexed"])
    print("  backup lock   : %s" % ("present" if info["backup_lock"] else "none"))
    if info.get("error"):
        print("  error         : %s" % info["error"])
    return 0


def cmd_model(a):
    ok, why = ensure_embed_model()
    print("embedding model: %s (%s)" % (EMBED_DIR, why))
    return 0 if ok else 1


def cmd_init(a):
    """初始化数据目录与空库（首次使用）。"""
    os.makedirs(AI_KB_HOME, exist_ok=True)
    if getattr(a, "model", False):
        ok, why = ensure_embed_model()
        print("model     : %s (%s)" % (EMBED_DIR, why))
    c = db()
    n = c.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
    c.close()
    print("AI_KB_HOME: %s" % AI_KB_HOME)
    print("database  : %s (%d chunks)" % (DB_PATH, n))
    print("backup dir: %s" % BACKUP_DIR)
    print("mirror    : %s" % (MIRROR_DIR or "(disabled; set AI_KB_MIRROR to enable)"))
    print("\nready. add content with:  kb.py add <project> <path...>")



# ---------------- 语义检索（可选依赖） ----------------
# 需要 onnxruntime + tokenizers + numpy，以及一个 BGE 中文 embedding 模型（ONNX）。
# 缺任何一项时自动回退关键词检索，不影响主功能。
EMBED_DIR = os.environ.get("AI_KB_EMBED_MODEL") or os.path.join(AI_KB_HOME, "models", "bge-small-zh-v1.5")
EMBED_DIM = 512
_EMBED_CACHE = {}

MODEL_ZIP_URL = os.environ.get("AI_KB_MODEL_URL") or (
    "https://github.com/YE-LIGHT/local-kb-mcp/releases/download/model-v1/bge-small-zh-v1.5.zip")
MODEL_ZIP_SHA256 = (os.environ.get("AI_KB_MODEL_SHA256") or
                    "f555d70d54135234e91b13e0b6a57fd67b81dd19e1798ef6d463b79b303f470c").lower()


def ensure_embed_model(quiet=False):
    """确保本地 BGE ONNX 模型存在；缺失时从发布页下载并校验 SHA256。"""
    need = [os.path.join(EMBED_DIR, n) for n in ("model.onnx", "tokenizer.json")]
    if all(os.path.exists(p) for p in need):
        return True, "ready"
    try:
        import tempfile
        import urllib.request
        import zipfile

        os.makedirs(os.path.dirname(EMBED_DIR), exist_ok=True)
        tmp = tempfile.NamedTemporaryFile(prefix="ai-kb-model-", suffix=".zip", delete=False)
        tmp.close()
        h = hashlib.sha256()
        if not quiet:
            print("downloading embedding model (~95 MB): %s" % MODEL_ZIP_URL, file=sys.stderr)
        with urllib.request.urlopen(MODEL_ZIP_URL, timeout=60, context=_ssl_context()) as r, open(tmp.name, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            got = 0
            last = -1
            while True:
                chunk = r.read(1024 * 256)
                if not chunk:
                    break
                f.write(chunk)
                h.update(chunk)
                got += len(chunk)
                if not quiet and total:
                    pct = got * 100 // total
                    if pct >= last + 5:
                        print("  %d%%" % pct, file=sys.stderr)
                        last = pct
        actual = h.hexdigest()
        if actual != MODEL_ZIP_SHA256:
            raise RuntimeError("SHA256 mismatch: %s" % actual)
        with zipfile.ZipFile(tmp.name) as z:
            z.extractall(os.path.dirname(EMBED_DIR))
        if not os.path.exists(os.path.join(EMBED_DIR, "model.onnx")):
            src = os.path.join(os.path.dirname(EMBED_DIR), "bge-small-zh-v1.5")
            if os.path.isdir(src) and os.path.abspath(src) != os.path.abspath(EMBED_DIR):
                shutil.copytree(src, EMBED_DIR, dirs_exist_ok=True)
        if not os.path.exists(os.path.join(EMBED_DIR, "model.onnx")):
            raise RuntimeError("model files missing after extraction")
        return True, "downloaded"
    except Exception as e:
        return False, "%s: %s" % (type(e).__name__, e)
    finally:
        try:
            if 'tmp' in locals() and os.path.exists(tmp.name):
                os.unlink(tmp.name)
        except Exception:
            pass


def _semantic_available():
    model = os.path.join(EMBED_DIR, "model.onnx")
    tok = os.path.join(EMBED_DIR, "tokenizer.json")
    if not os.path.exists(model):
        return False, "模型文件不存在：%s" % model
    if not os.path.exists(tok):
        return False, "tokenizer 不存在：%s" % tok
    try:
        import numpy  # noqa: F401
        import onnxruntime  # noqa: F401
        from tokenizers import Tokenizer  # noqa: F401
    except ImportError as e:
        return False, "缺少依赖（pip install onnxruntime tokenizers）：%r" % (e,)
    return True, "ok"


def _embedder():
    if "tok" in _EMBED_CACHE:
        return _EMBED_CACHE["tok"], _EMBED_CACHE["sess"], _EMBED_CACHE["names"]
    import onnxruntime as ort
    from tokenizers import Tokenizer
    tok = Tokenizer.from_file(os.path.join(EMBED_DIR, "tokenizer.json"))
    sess = ort.InferenceSession(os.path.join(EMBED_DIR, "model.onnx"), providers=["CPUExecutionProvider"])
    names = {i.name for i in sess.get_inputs()}
    _EMBED_CACHE.update({"tok": tok, "sess": sess, "names": names})
    return tok, sess, names


def _encode(texts, batch=32):
    """批量编码为 L2 归一化的 float32 向量。"""
    import numpy as np
    tok, sess, names = _embedder()
    out = []
    for i in range(0, len(texts), batch):
        # BGE 位置编码上限 512，中文按字切，留出 [CLS]/[SEP] 的余量
        chunk = [t[:480] for t in texts[i:i + batch]]
        encs = tok.encode_batch(chunk)
        maxlen = max(len(e.ids) for e in encs)
        ids = np.zeros((len(encs), maxlen), dtype=np.int64)
        mask = np.zeros((len(encs), maxlen), dtype=np.int64)
        for j, e in enumerate(encs):
            ids[j, :len(e.ids)] = e.ids
            mask[j, :len(e.ids)] = 1
        feed = {}
        if "input_ids" in names:
            feed["input_ids"] = ids
        if "attention_mask" in names:
            feed["attention_mask"] = mask
        if "token_type_ids" in names:
            feed["token_type_ids"] = np.zeros((len(encs), maxlen), dtype=np.int64)
        last = sess.run(None, feed)[0]
        m = mask[..., None].astype(np.float32)
        emb = (last * m).sum(axis=1) / np.clip(m.sum(axis=1), 1e-9, None)
        emb = emb / np.clip(np.linalg.norm(emb, axis=1, keepdims=True), 1e-9, None)
        out.append(emb.astype(np.float32))
    return np.vstack(out) if out else np.zeros((0, EMBED_DIM), dtype=np.float32)




def _model_fingerprint():
    """当前 embedding 模型的指纹：名称、sha256、大小、mtime、维度。"""
    import hashlib
    mp = os.path.join(EMBED_DIR, "model.onnx")
    if not os.path.exists(mp):
        return None
    st = os.stat(mp)
    h = hashlib.sha256()
    with open(mp, "rb") as f:
        for blk in iter(lambda: f.read(8 << 20), b""):
            h.update(blk)
    return {
        "name": os.path.basename(os.path.normpath(EMBED_DIR)),
        "sha256": h.hexdigest(),
        "size": st.st_size,
        "mtime": int(st.st_mtime),
        "dim": EMBED_DIM,
    }


# ---------------- 向量缓存（进程内，避免每次查询重读 121MB） ----------------
_VEC_CACHE = {"sig": None, "ids": None, "mat": None}


def _vec_signature(c):
    """向量表签名：行数 + 最大 id。任一变化即缓存失效。"""
    try:
        n = c.execute("SELECT COUNT(*) FROM vecs").fetchone()[0]
        mx = c.execute("SELECT MAX(id) FROM vecs").fetchone()[0] or 0
    except sqlite3.Error:
        return None
    return (n, mx)


def _load_vectors(c):
    """把整张 vecs 表读成 (ids, mat) 并缓存。mat 形状 (N, dim) float32。"""
    import numpy as np
    sig = _vec_signature(c)
    if sig is None:
        return None, None
    if _VEC_CACHE["sig"] == sig and _VEC_CACHE["mat"] is not None:
        return _VEC_CACHE["ids"], _VEC_CACHE["mat"]
    rows = c.execute("SELECT id, v FROM vecs").fetchall()
    if not rows:
        return None, None
    ids = np.fromiter((r[0] for r in rows), dtype=np.int64, count=len(rows))
    mat = np.vstack([np.frombuffer(r[1], dtype=np.float32) for r in rows]).astype(np.float32)
    _VEC_CACHE.update({"sig": sig, "ids": ids, "mat": mat})
    return ids, mat


def _embed_meta_readonly(c):
    """只读降级（沙箱）下的 _ensure_embed_meta：不建表/不迁移/不回填/不回写，只校验。"""
    fp = _model_fingerprint()
    if fp is None:
        return False, "embedding 模型不存在：%s" % os.path.join(EMBED_DIR, "model.onnx"), None
    cols = {r[1] for r in c.execute("PRAGMA table_info(embed_meta)")}
    if not cols:
        return False, "索引元数据缺失（先运行 kb.py embed）", fp
    sel = ["name", "sha256", "dim", "count", "size", "mtime"]
    if "chunk_size" in cols:
        sel.append("chunk_size")
    if "overlap" in cols:
        sel.append("overlap")
    row = c.execute("SELECT %s FROM embed_meta WHERE id = 1" % ", ".join(sel)).fetchone()
    if row is None:
        n_existing = c.execute("SELECT COUNT(*) FROM vecs").fetchone()[0]
        if n_existing > 0:
            # 与可写路径同语义：有向量无元数据时假定由当前模型/参数生成（只是不落盘回填）
            return True, ("metadata missing; read-only fallback assumes %d existing vectors match current model"
                          % n_existing), fp
        return False, "索引元数据缺失（先运行 kb.py embed）", fp
    idx_name, idx_sha, idx_dim, idx_count, idx_size, idx_mtime = row[:6]
    idx_chunk = row[6] if "chunk_size" in cols else CHUNK
    idx_overlap = row[7 if "chunk_size" in cols else 6] if "overlap" in cols else OVERLAP
    if idx_dim != fp["dim"]:
        return False, ("维度不匹配：索引 %s 维，当前模型 %s 维。旧向量全部失效，必须重建。"
                       % (idx_dim, fp["dim"])), fp
    if idx_chunk != CHUNK or idx_overlap != OVERLAP:
        return False, ("分块参数已变更：索引按 chunk=%s/overlap=%s 建立，当前 chunk=%s/overlap=%s。"
                       "切块边界变了，旧向量与新块不对应，必须重建。"
                       % (idx_chunk, idx_overlap, CHUNK, OVERLAP)), fp
    if idx_size != fp["size"] or idx_mtime != fp["mtime"]:
        if idx_sha != fp["sha256"]:
            return False, ("模型已变更：索引记录 %s…（%s），当前 %s…（%s）。向量空间不同，旧索引失效，必须重建。"
                           % (str(idx_sha)[:12], idx_name, fp["sha256"][:12], fp["name"])), fp
        # sha 相同、仅 size/mtime 变化：可写路径会回写元数据，只读降级跳过写
    return True, "ok", fp


def _ensure_embed_meta(c, rebuild_if_changed=False):
    """校验/写入索引元数据。返回 (ok, reason, info)。

    三条绑定关系，任一变化都必须重建向量：
    - 嵌入模型（sha256 / 维度）：换了模型等于换了向量空间；
    - 分块参数（chunk / overlap）：切块边界变了，旧向量对应的是旧块；
    - 向量维度：不同维度无法比较。

    rebuild_if_changed=True 时才清空旧向量（仅 kb.py embed 调用）；
    查询路径传 False，只会阻断、不会破坏数据。
    """
    if _DB_READONLY:
        return _embed_meta_readonly(c)
    c.execute("""CREATE TABLE IF NOT EXISTS embed_meta(
        id INTEGER PRIMARY KEY CHECK (id = 1),
        name TEXT, sha256 TEXT, dim INTEGER, count INTEGER,
        size INTEGER, mtime INTEGER, created_at TEXT,
        chunk_size INTEGER, overlap INTEGER)""")
    # 旧表迁移：补列，并用当前参数回填（假定旧索引按当前参数切的）
    cols = {r[1] for r in c.execute("PRAGMA table_info(embed_meta)")}
    if "chunk_size" not in cols:
        c.execute("ALTER TABLE embed_meta ADD COLUMN chunk_size INTEGER")
    if "overlap" not in cols:
        c.execute("ALTER TABLE embed_meta ADD COLUMN overlap INTEGER")
    c.execute("UPDATE embed_meta SET chunk_size=COALESCE(chunk_size, ?), overlap=COALESCE(overlap, ?) "
              "WHERE id = 1", (CHUNK, OVERLAP))
    c.commit()

    row = c.execute("SELECT name, sha256, dim, count, size, mtime, chunk_size, overlap "
                    "FROM embed_meta WHERE id = 1").fetchone()
    fp = _model_fingerprint()
    if fp is None:
        return False, "embedding 模型不存在：%s" % os.path.join(EMBED_DIR, "model.onnx"), None

    def _insert(count):
        c.execute("INSERT OR REPLACE INTO embed_meta"
                  "(id,name,sha256,dim,count,size,mtime,created_at,chunk_size,overlap) "
                  "VALUES(1,?,?,?,?,?,?,?,?,?)",
                  (fp["name"], fp["sha256"], fp["dim"], count, fp["size"], fp["mtime"],
                   time.strftime("%Y-%m-%d %H:%M:%S"), CHUNK, OVERLAP))

    if row is None:
        n_existing = c.execute("SELECT COUNT(*) FROM vecs").fetchone()[0]
        if n_existing > 0:
            # 有向量但没元数据：补写元数据、假定由当前模型/当前参数生成，绝不清空
            _insert(n_existing)
            c.commit()
            return True, "metadata backfilled for %d existing vectors" % n_existing, fp
        if rebuild_if_changed:
            _insert(0)
            c.commit()
            return True, "metadata initialised (empty index)", fp
        return False, "索引元数据缺失（先运行 kb.py embed）", fp

    idx_name, idx_sha, idx_dim, idx_count, idx_size, idx_mtime, idx_chunk, idx_overlap = row

    # A) 维度不一致：直接阻断
    if idx_dim != fp["dim"]:
        return False, ("维度不匹配：索引 %s 维，当前模型 %s 维。旧向量全部失效，必须重建。"
                       % (idx_dim, fp["dim"])), fp

    # B) 分块参数变更：切块边界变了，旧向量对应旧块
    if idx_chunk != CHUNK or idx_overlap != OVERLAP:
        if rebuild_if_changed:
            c.execute("DELETE FROM vecs")
            _insert(0)
            c.commit()
            return True, ("分块参数变更（chunk %s→%s / overlap %s→%s），旧向量已清空，需要重新 embed"
                          % (idx_chunk, CHUNK, idx_overlap, OVERLAP)), fp
        return False, ("分块参数已变更：索引按 chunk=%s/overlap=%s 建立，当前 chunk=%s/overlap=%s。"
                       "切块边界变了，旧向量与新块不对应，必须重建。"
                       % (idx_chunk, idx_overlap, CHUNK, OVERLAP)), fp

    # C) 模型指纹变化（size/mtime 变了才算 sha256，避免每次读 90MB）
    if idx_size != fp["size"] or idx_mtime != fp["mtime"]:
        if idx_sha != fp["sha256"]:
            if rebuild_if_changed:
                c.execute("DELETE FROM vecs")
                _insert(0)
                c.commit()
                return True, "模型已变更，旧向量已清空，需要重新 embed", fp
            return False, ("模型已变更：索引记录 %s…（%s），当前 %s…（%s）。向量空间不同，旧索引失效，必须重建。"
                           % (str(idx_sha)[:12], idx_name, fp["sha256"][:12], fp["name"])), fp
        # sha 相同、只是 mtime 变了：更新元数据即可
        c.execute("UPDATE embed_meta SET size=?, mtime=? WHERE id=1", (fp["size"], fp["mtime"]))
        c.commit()
    return True, "ok", fp




_NOISE_FILES = {
    "tag_categories.json", "character_official_data.json", "nsfw_db.json",
    "prompt_library.json", "sfw_scenes.json", "nsfw_codex.json",
}
_DOC_HINTS = ("handoff", "readme", "skill", "guide", "提示词", "配方", "指南", "清单", "说明", "手册", "教程")


def _path_weight(path):
    """检索降噪：纯数据/画廊文件降权，教程/交接/清单类升权。

    只影响排序权重，不删任何内容；权重范围 0.5–1.2。
    """
    p = (path or "").lower().replace("\\", "/")
    base = p.rsplit("/", 1)[-1]
    if base in _NOISE_FILES:
        return 0.55
    if base.endswith(".html") and "gallery" in base:
        return 0.5
    if any(k in p for k in _DOC_HINTS):
        return 1.2
    if base.endswith(".html"):
        return 0.8
    return 1.0


_HISTORY_WORDS = ("之前", "上次", "以前", "做过", "历史", "当时", "原来")


def _note_freshness(path):
    """Gently prefer recently written inbox notes over older checklists.

    Only paths under inbox/ are affected; handoffs and source docs keep their
    existing weights. Missing files fall back to 1.0.
    """
    p = (path or "").replace("\\", "/")
    if not ("/inbox/" in p or p.startswith("inbox/")):
        return 1.0
    try:
        age_days = (time.time() - os.path.getmtime(path)) / 86400.0
    except OSError:
        return 1.0
    if age_days <= 7:
        return 1.15
    if age_days <= 30:
        return 1.08
    if age_days <= 90:
        return 1.03
    return 1.0


def _intent_weight(query, path):
    """历史意图：问“之前/上次/做过”时，优先 handoff/记录类文件。"""
    q = query or ""
    p = (path or "").lower()
    if any(w in q for w in _HISTORY_WORDS) and any(
            k in p for k in ("handoff", "记录", "历史", "history", "日志")):
        return 1.25
    return 1.0


def _entity_bonus(words, path, title):
    """ASCII 实体（插件名/模型名/LoRA 名）出现在文件名或标题里时加分。"""
    hay = (os.path.basename(path or "") + " " + (title or "")).lower()
    bonus = 0.0
    for w in words:
        wl = w.lower()
        if len(wl) >= 4 and all(ord(c) < 128 for c in wl) and wl in hay:
            bonus += 1.5
    return bonus


def _keyword_rows_for_hybrid(query, project, limit=60, with_meta=False, allow_fallback=True):
    """关键词检索的候选（内部用，与 cmd_search 同逻辑但不打印）。

    先按空格分词做字面匹配（原有行为，避免动 Golden Set）；整句没有任何
    命中时，才把中文段拆成二元组再兜底，解决“不带空格的自然问法”。
    with_meta=True 时返回 (rows, used_fallback)，供调用方调整 RRF 权重。
    """
    c = db()
    proj_where, proj_params = "", []
    if project:
        parts = [p for p in project.split(",") if p]
        proj_where = " AND d.project IN (%s)" % ",".join("?" * len(parts))
        proj_params = parts

    def fetch(words, cap):
        conds, params = [], []
        for w in words:
            conds.append("(d.body LIKE ? ESCAPE '\\' OR d.title LIKE ? ESCAPE '\\')")
            params += ["%" + _esc_like(w) + "%", "%" + _esc_like(w) + "%"]
        sql = ("SELECT d.id, d.project, d.path, d.title, d.body FROM docs d WHERE (" +
               " OR ".join(conds) + ")" + proj_where + " LIMIT " + str(cap))
        return c.execute(sql, params + proj_params).fetchall()

    words = [w for w in re.split(r"\s+", (query or "").strip()) if w][:20]
    rows = fetch(words, int(limit)) if words else []
    used_fallback = False
    if not rows and allow_fallback:
        words = _query_terms(query, 24)
        rows = fetch(words, 800) if words else []
        used_fallback = True
    c.close()
    if not rows:
        return ([], used_fallback) if with_meta else []

    q_low = (query or "").lower().strip()

    def score(r):
        body, title = r[4], r[3] or ""
        hit = sum(1 for w in words if w in body or w in title)
        exact = 1.0 if q_low and (q_low in body.lower() or q_low in title.lower()) else 0.0
        bonus = _path_weight(r[2]) - 1.0 + _note_freshness(r[2]) - 1.0
        return (-(hit + 3.0 * exact + 2.0 * bonus + _entity_bonus(words, r[2], title)), len(body))

    result = sorted(rows, key=score)
    return (result, used_fallback) if with_meta else result


def _semantic_ranked(query, project, limit=60):
    """语义候选（给 hybrid 用），返回 [(id, project, path, title, body, cos)]。

    与 _semantic_rows 共用进程内向���缓存，避免每次查询重读 121MB。
    """
    import numpy as np
    ok, why = _semantic_available()
    if not ok:
        return []
    c = db()
    ok_meta, why_meta, _fp = _ensure_embed_meta(c, rebuild_if_changed=False)
    if not ok_meta:
        c.close()
        print("语义检索已阻断：%s" % why_meta)
        return []
    ids, mat = _load_vectors(c)
    if ids is None or mat is None:
        c.close()
        return []
    qv = _encode([query])[0].astype(np.float32)
    if mat.shape[1] != qv.shape[0]:
        c.close()
        return []
    sims = mat @ qv
    take = max(int(limit) * 2, 60)
    top_idx = np.argsort(-sims)[:take]
    top_ids = [int(ids[i]) for i in top_idx]
    if not top_ids:
        c.close()
        return []
    ph = ",".join("?" * len(top_ids))
    proj_where, proj_params = "", []
    if project:
        parts = [p for p in project.split(",") if p]
        proj_where = " AND project IN (%s)" % ",".join("?" * len(parts))
        proj_params = parts
    rows = c.execute(
        "SELECT id, project, path, title, body FROM docs WHERE id IN (%s)%s" % (ph, proj_where),
        top_ids + proj_params).fetchall()
    c.close()
    id2row = {r[0]: r for r in rows}
    out = []
    for idx in top_idx:
        rid = int(ids[idx])
        r = id2row.get(rid)
        if r is not None:
            out.append((r[0], r[1], r[2], r[3], r[4], float(sims[idx])))
    return out[:limit]


_df_cache = {}


def _doc_freq(words):
    """块级文档频率：一次全表扫描算出多个词各出现在多少块里。

    供查询级权重路由用。词只出现在少数块 = 稀有词（标识符/专名），值得
    提高关键词权重；词出现在上千块 = 高频泛词（LoRA/模型），提高权重只会
    把噪声顶上来。
    """
    words = list(dict.fromkeys(w for w in (words or []) if w))
    if not words:
        return {}
    out = {w: _df_cache[w] for w in words if w in _df_cache}
    todo = [w for w in words if w not in _df_cache]
    if todo:
        exprs = ", ".join(
            "SUM(CASE WHEN body LIKE ? ESCAPE '\\' OR title LIKE ? ESCAPE '\\' THEN 1 ELSE 0 END)"
            for _ in todo)
        params = []
        for w in todo:
            like = "%" + _esc_like(w) + "%"
            params += [like, like]
        c = db()
        try:
            row = c.execute("SELECT " + exprs + " FROM docs", params).fetchone()
        finally:
            c.close()
        for w, n in zip(todo, row):
            _df_cache[w] = int(n or 0)
            out[w] = _df_cache[w]
    return out


def _adaptive_w_kw(query):
    """查询级 df 路由：按查询词的文档频率决定关键词权重。

    只用含 ASCII 字母的词判断词频：中文 token 的 df 不反映"标识符稀有度"，
    而且中文虚词（"和/的区别"）词频极高，会把 df_max 拉爆导致路由失真；
    实测纯中文口语查询对权重不敏感（w=0.3 与 1.0 完全同分）。

    df_max < 1000 → 1.0（稀有标识符，关键词与语义等权）
    df_max ≥ 1000 → 0.2（高频泛词，压低关键词）

    为什么用二值而不是线性插值：排序是离散的，权重在 0.84→1.0 之间会让
    fp8_scaled 这类查询整档换名次（nDCG 0.095→0.624），插值没有平滑效果，
    反而丢收益。二值路由在评估集上 0.6554 vs 插值 0.6329。
    依据见 tmp-router-compare.py / tmp-adaptive-eval.py。
    """
    toks = [w for w in re.split(r"\s+", (query or "").strip()) if w]
    toks = [w for w in toks if any(ord(ch) < 128 and ch.isalpha() for ch in w)]
    if not toks:
        return 0.3
    try:
        df_max = max(_doc_freq(toks).values())
    except sqlite3.Error:
        return 0.3
    return 1.0 if df_max < 1000 else 0.2


def _rrf_merge(kw_rows, sem_rows, k=60, k_rrf=60, w_kw=None, w_sem=1.0,
               kw_cap=20, query=None, w_exact=20.0, boost_unique=False):
    """加权 Reciprocal Rank Fusion（带精确命中保护）。

    两个实测约束：
    - 等权时高频弱词会把强语义命中挤出 top-k → 语义权重高于关键词；
    - 反过来，精确标识符（函数名/节点名/参数名，如 EmptySD3LatentImage）在
      嵌入空间里并不突出，权重压低后会被语义候选整体挤掉 → 当某片段**完整
      包含查询串**时，给它的关键词分乘 w_exact，保证精确匹配不被稀释。

    w_kw 缺省时按查询词的 df 自适应（见 _adaptive_w_kw），不再全局固定 0.3。
    boost_unique：自然中文问法兜底时，只给“在候选里独一无二的 4 字窗口”
    加权，避免“之前做过/知识库”这类泛词把所有片段一起抬高。
    """
    if w_kw is None:
        w_kw = _adaptive_w_kw(query)
    q = (query or "").strip().lower()
    unique_phrases = set()
    if boost_unique:
        qq = query or ""
        wins = []
        for i in range(len(qq) - 3):
            p = qq[i:i + 4]
            if all(_is_cjk(c) for c in p):
                wins.append(p)
        for p in set(wins):
            n = sum(1 for r in kw_rows[:kw_cap] if p in (r[4] or ""))
            if n == 1:
                unique_phrases.add(p)
    scores = {}
    info = {}
    for rank, r in enumerate(kw_rows[:kw_cap], 1):
        key = r[0]
        bonus = w_exact if (q and q in (r[4] or "").lower()) else 1.0
        if unique_phrases and any(p in (r[4] or "") for p in unique_phrases):
            bonus *= 4.0
        scores[key] = scores.get(key, 0.0) + bonus * w_kw / (k_rrf + rank)
        info.setdefault(key, (r[1], r[2], r[3], r[4]))
    for rank, r in enumerate(sem_rows, 1):
        key = r[0]
        scores[key] = scores.get(key, 0.0) + w_sem / (k_rrf + rank)
        if key not in info:
            info[key] = (r[1], r[2], r[3], r[4])
    if q:
        rare_words = [w for w in q.split() if any(c.isascii() and c.isalpha() for c in w)]
        if rare_words:
            df = _doc_freq(rare_words)
            for key, (proj, path, title, body) in info.items():
                if _path_weight(path) < 1.15:
                    continue
                text = ((title or "") + " " + (body or "")).lower()
                n = sum(1 for w in rare_words if w.lower() in text and df.get(w, 10 ** 9) < 60)
                if n:
                    scores[key] *= 1.6 if n == 1 else 2.2
    merged = sorted(((key, val * _path_weight(info[key][1]) * _intent_weight(q, info[key][1])
                          * _note_freshness(info[key][1]))
                     for key, val in scores.items()),
                    key=lambda x: x[1], reverse=True)
    return [(key, val, info[key]) for key, val in merged[:k]]


def cmd_embed(a):
    """为库里所有还没有向量的块生成 embedding。"""
    ok, why = _semantic_available()
    if not ok:
        print("语义检索不可用：%s" % why)
        return 1
    c = db()
    c.execute("CREATE TABLE IF NOT EXISTS vecs(id INTEGER PRIMARY KEY, v BLOB NOT NULL)")
    c.commit()
    ok_meta, why_meta, fp = _ensure_embed_meta(c, rebuild_if_changed=True)
    if not ok_meta:
        print("无法开始编码：%s" % why_meta)
        c.close()
        return 1
    if fp:
        print("模型：%s  dim=%s  sha256=%s…" % (fp["name"], fp["dim"], fp["sha256"][:16]))
    need = c.execute(
        "SELECT d.id, d.body FROM docs d LEFT JOIN vecs v ON v.id = d.id WHERE v.id IS NULL ORDER BY d.id"
    ).fetchall()
    total_all = c.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
    orphan = c.execute("DELETE FROM vecs WHERE id NOT IN (SELECT id FROM docs)").rowcount
    if orphan:
        c.commit()
        print("清理孤儿向量 %d 条" % orphan)
    print("库中 %d 块，待编码 %d 块" % (total_all, len(need)))
    if not need:
        n_vec = c.execute("SELECT COUNT(*) FROM vecs").fetchone()[0]
        c.execute("UPDATE embed_meta SET count=? WHERE id=1", (n_vec,))
        c.commit()
        print("向量已是最新（%d 条）" % n_vec)
        c.close()
        return 0
    t0 = time.time()
    done = 0
    B = 32
    for i in range(0, len(need), B):
        batch = need[i:i + B]
        vecs = _encode([b[1] or "" for b in batch], batch=len(batch))
        c.executemany("INSERT OR REPLACE INTO vecs(id, v) VALUES(?, ?)",
                      [(b[0], vecs[j].tobytes()) for j, b in enumerate(batch)])
        c.commit()
        done += len(batch)
        if done % 640 == 0 or done == len(need):
            el = time.time() - t0
            eta = el / done * (len(need) - done) if done else 0
            print("  %6d/%d  %.0fs elapsed, ~%.0fs left" % (done, len(need), el, eta))
    n_total = c.execute("SELECT COUNT(*) FROM vecs").fetchone()[0]
    c.execute("UPDATE embed_meta SET count=? WHERE id=1", (n_total,))
    c.commit()
    c.close()
    print("完成：%d 块，用时 %.1fs，索引中共 %d 条向量" % (len(need), time.time() - t0, n_total))
    return 0


def _semantic_rows(query, a):
    """向量检索：只读向量做矩阵乘，再按 id 回查 top-k 的正文。

    旧实现每条查询都 JOIN 读出全部 59114 行的 body + BLOB（121MB），
    这是 p95 600ms 的主因；现在向量走进程内缓存、正文只取命中项。
    """
    import numpy as np
    ok, why = _semantic_available()
    if not ok:
        print("语义检索不可用：%s" % why)
        return None
    c = db()
    try:
        c.execute("CREATE TABLE IF NOT EXISTS vecs(id INTEGER PRIMARY KEY, v BLOB NOT NULL)")
    except sqlite3.Error:
        pass
    ok_meta, why_meta, _fp = _ensure_embed_meta(c, rebuild_if_changed=False)
    if not ok_meta:
        print("语义检索已阻断：%s" % why_meta)
        c.close()
        return None

    ids, mat = _load_vectors(c)
    if ids is None or mat is None:
        total = c.execute("SELECT COUNT(*) FROM vecs").fetchone()[0]
        c.close()
        if total == 0:
            print("还没有向量索引，先运行：kb.py embed")
        else:
            print("没有命中（该分区不存在或尚未编码）。")
        return None

    qv = _encode([query])[0].astype(np.float32)
    if mat.shape[1] != qv.shape[0]:
        c.close()
        print("向量维度不匹配（%d vs %d）" % (mat.shape[1], qv.shape[0]))
        return None

    sims = mat @ qv
    take = max(int(getattr(a, "k", 5)) * 4, 50)
    top_idx = np.argsort(-sims)[:take]
    top_ids = [int(ids[i]) for i in top_idx]
    if not top_ids:
        c.close()
        return []

    ph = ",".join("?" * len(top_ids))
    proj_where, proj_params = "", []
    if getattr(a, "project", None):
        parts = [p for p in a.project.split(",") if p]
        proj_where = " AND project IN (%s)" % ",".join("?" * len(parts))
        proj_params = parts
    rows = c.execute(
        "SELECT id, project, path, title, body FROM docs WHERE id IN (%s)%s" % (ph, proj_where),
        top_ids + proj_params).fetchall()
    c.close()
    if not rows:
        print("没有命中（该分区不存在或尚未编码）。")
        return None
    id2row = {r[0]: r for r in rows}
    scored = []
    for idx in top_idx:
        rid = int(ids[idx])
        r = id2row.get(rid)
        if r is None:
            continue
        scored.append((float(sims[idx]), r[0], r[1], r[2], r[3], r[4]))
    return scored


def main():
    # Windows 控制台默认代码页不是 UTF-8，中文输出会 UnicodeEncodeError；强制切到 UTF-8
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="local AI knowledge base (SQLite)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init")
    p.add_argument("--model", action="store_true", help="download the embedding model if missing")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("model")
    p.set_defaults(func=cmd_model)

    p = sub.add_parser("add")
    p.add_argument("project")
    p.add_argument("paths", nargs="+")
    p.set_defaults(func=cmd_add)

    p = sub.add_parser("import")
    p.add_argument("project")
    p.add_argument("source", help="http(s) URL, or a local .docx/.pdf/.md path")
    p.add_argument("--title", default="", help="override the extracted page title")
    p.set_defaults(func=cmd_import)

    p = sub.add_parser("search")
    p.add_argument("query")
    p.add_argument("--semantic", action="store_true", help="use embedding similarity instead of keyword matching")
    p.add_argument("--keyword", action="store_true", help="force pure keyword (literal) search")
    p.add_argument("--hybrid", action="store_true", help="fuse keyword + semantic (this is the default)")
    p.add_argument("--min-score", type=float, default=0.0,
                   help="semantic only: drop hits below this cosine score (try 0.45)")
    p.add_argument("--project", default=None)
    p.add_argument("-k", type=int, default=8)
    p.add_argument("--chars", type=int, default=900)
    p.add_argument("--full", action="store_true")
    p.set_defaults(func=cmd_search)

    p = sub.add_parser("embed")
    p.set_defaults(func=cmd_embed)

    p = sub.add_parser("stats")
    p.set_defaults(func=cmd_stats)

    p = sub.add_parser("list")
    p.add_argument("--project", default=None)
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("overview")
    p.add_argument("--project", default=None)
    p.add_argument("--max-groups", type=int, default=10)
    p.set_defaults(func=cmd_overview)

    p = sub.add_parser("drop")
    p.add_argument("project")
    p.set_defaults(func=cmd_drop)

    p = sub.add_parser("sync")
    p.set_defaults(func=cmd_sync)

    p = sub.add_parser("rm")
    p.add_argument("path", help="要移除索引的文件绝对路径")
    p.set_defaults(func=cmd_rm)

    p = sub.add_parser("rebuild")
    p.set_defaults(func=cmd_rebuild)

    p = sub.add_parser("backup")
    p.add_argument("--force", action="store_true", help="back up even if the db is unchanged")
    p.set_defaults(func=cmd_backup)

    p = sub.add_parser("backups")
    p.set_defaults(func=cmd_backups)

    p = sub.add_parser("doctor")
    p.add_argument("--deep", action="store_true", help="check FTS/vectors/duplicates/missing sources/backup")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("status")
    p.add_argument("--json", action="store_true", help="machine-readable summary")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("restore")
    p.add_argument("file")
    p.add_argument("--from-mirror", action="store_true")
    p.set_defaults(func=cmd_restore)

    a = ap.parse_args()
    try:
        rc = a.func(a) or 0
    except sqlite3.OperationalError as e:
        if not (_DB_READONLY or _no_write_access(e)):
            raise
        sys.stderr.write(
            "kb.py: 当前进程对 %s 无写权限（如 workspace-write 沙箱），该命令需要写入，已中止：%s\n"
            "  读命令（stats/list/overview/search/status/doctor）可正常用；"
            "写入请改用 aikb_* Host 工具，或在完全权限下运行。\n" % (AI_KB_HOME, e))
        sys.exit(3)
    except PermissionError as e:
        sys.stderr.write(
            "kb.py: 当前进程对 %s 无写权限（如 workspace-write 沙箱），该命令需要写入，已中止：%s\n"
            "  读命令（stats/list/overview/search/status/doctor）可正常用；"
            "写入请改用 aikb_* Host 工具，或在完全权限下运行。\n" % (AI_KB_HOME, e))
        sys.exit(3)
    sys.exit(rc)


if __name__ == "__main__":
    main()
























