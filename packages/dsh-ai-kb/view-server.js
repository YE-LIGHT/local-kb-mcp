// Read-only knowledge-base viewer API for the dsh-local-kb-host bundle.
// It exposes a small fixed RPC surface on DSH's existing web server. It never
// accepts SQL, commands or file paths from the client, and opens kb.db strictly
// read-only (immutable, after verifying that no WAL frames are pending).
import fs from 'node:fs';
import path from 'node:path';
import { spawn } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { DatabaseSync } from 'node:sqlite';

const PACKAGE_DIR = path.dirname(fileURLToPath(import.meta.url));
const SEARCH_SCRIPT = path.join(PACKAGE_DIR, 'backend', 'kb_search.py');
const ROUTE_PREFIX = '/dsh-local-kb-host/api';
// Resolved by the main Host plugin in apply(): it owns dataDir/pythonPath.
let KB_HOME = '';
let DB_PATH = '';
let PYTHON_COMMANDS = [];
const DEFAULT_K = 5;
const DEFAULT_CHARS = 700;
const SEARCH_MODES = new Set(['hybrid', 'keyword', 'semantic']);
const TOPIC_HINTS = ['配置', '端口', '命令', '参数', '脚本', '文档', '说明', '手册', '笔记', '清单',
  '接口', '流程', '测试', '数据', '日志', '部署', '训练', '评测', '示例', '模板'];
const MAX_BODY_BYTES = 32 * 1024;
const MAX_SNAPSHOTS = 4;

class KbError extends Error {
  constructor(code, message, status = 500) {
    super(message);
    this.code = code;
    this.status = status;
  }
}

const snapshots = new Map(); // snapshotId -> { createdAt, files: Map<fileId, file>, chunkFile: Map<chunkId, fileId> }

function winNorm(p) {
  return path.win32.normalize(String(p || '').replace(/\//g, '\\'));
}

function isTrashPath(p) {
  return /(?:^|[\\/])_trash(?:[\\/]|$)/i.test(String(p || ''));
}

function fileNameOf(p) {
  const norm = winNorm(p);
  const base = path.win32.basename(norm);
  return base || norm || '(未命名文件)';
}

function openReadOnly() {
  let walSize = 0;
  try {
    walSize = fs.statSync(DB_PATH + '-wal').size;
  } catch (err) {
    if (err && err.code !== 'ENOENT') throw new KbError('db_unreadable', '无法检查知识库 WAL 状态：' + String(err.message || err), 500);
  }
  if (walSize > 0) {
    throw new KbError('db_wal_pending', '知识库有尚未合并的 WAL 日志，当前无法只读打开。请先由外部工具完成写入与 WAL 合并，再点击重试。', 503);
  }
  try {
    const st = fs.statSync(DB_PATH);
    if (!st.isFile()) throw new Error('not a file');
  } catch (err) {
    throw new KbError('db_missing', '未找到知识库数据库 kb.db，请确认文件存在且路径可访问后重试。', 404);
  }
  let db;
  try {
    const uri = pathToFileURL(path.resolve(DB_PATH)).href + '?mode=ro&immutable=1';
    db = new DatabaseSync(uri, { readOnly: true });
  } catch (err) {
    throw new KbError('db_unreadable', '无法以只读方式打开知识库数据库：' + String(err.message || err), 500);
  }
  return db;
}

function commonParentDir(paths) {
  const dirs = paths.map(p => winNorm(path.win32.dirname(winNorm(p))));
  if (dirs.length === 0) return '';
  let common = dirs[0].split('\\');
  for (let i = 1; i < dirs.length; i += 1) {
    const parts = dirs[i].split('\\');
    let n = 0;
    const limit = Math.min(common.length, parts.length);
    while (n < limit && common[n].toLowerCase() === parts[n].toLowerCase()) n += 1;
    common = common.slice(0, n);
  }
  let root = common.join('\\');
  if (!root) root = '\\';
  if (/^[A-Za-z]:$/.test(root)) root += '\\';
  return root;
}

function buildPathGroups(files) {
  const byProject = new Map();
  for (const f of files) {
    if (!byProject.has(f.project)) byProject.set(f.project, []);
    byProject.get(f.project).push(f);
  }
  const groups = [];
  for (const [project, list] of byProject) {
    const root = commonParentDir(list.map(f => f.path));
    const map = new Map();
    for (const f of list) {
      let rel = '';
      try { rel = path.win32.relative(root, winNorm(f.path)); } catch { rel = winNorm(f.path); }
      const parts = rel ? rel.split('\\').filter(Boolean) : [];
      const rootOnly = parts.length <= 1 || rel.startsWith('..');
      const key = rootOnly ? '(根目录)' : parts[0];
      const prefix = rootOnly ? root : path.win32.join(root, key);
      const id = key;
      if (!map.has(id)) map.set(id, { project, key, prefix, rootOnly, files: 0, chunks: 0, samples: [] });
      const g = map.get(id);
      g.files += 1;
      g.chunks += f.chunks;
      if (g.samples.length < 4) {
        const sample = rootOnly ? path.win32.basename(winNorm(f.path), path.win32.extname(winNorm(f.path))) : '';
        if (sample) g.samples.push(sample);
      }
    }
    const top = [...map.values()].sort((a, b) => (b.files - a.files) || a.key.localeCompare(b.key, 'zh-CN'));
    groups.push(...top.slice(0, 10));
  }
  groups.sort((a, b) => (b.files - a.files) || (b.chunks - a.chunks) || a.project.localeCompare(b.project, 'zh-CN') || a.key.localeCompare(b.key, 'zh-CN'));
  return groups;
}

function buildTopics(files) {
  const topicFiles = new Map();
  for (const f of files) {
    const title = String(f.title || '').replace(/\s+/g, ' ').trim();
    const hay = (f.path + ' ' + title).toLowerCase();
    for (const term of TOPIC_HINTS) {
      if (hay.includes(term)) {
        if (!topicFiles.has(term)) topicFiles.set(term, new Set());
        topicFiles.get(term).add(f.id);
      }
    }
  }
  return [...topicFiles.entries()]
    .map(([term, set]) => ({ term, files: set.size }))
    .sort((a, b) => (b.files - a.files) || TOPIC_HINTS.indexOf(a.term) - TOPIC_HINTS.indexOf(b.term));
}

function buildSnapshot() {
  const db = openReadOnly();
  try {
    let rows;
    try {
      rows = db.prepare('SELECT id, project, path, chunk_no, title, mtime FROM docs ORDER BY project, path, chunk_no, id').all();
    } catch (err) {
      throw new KbError('db_unreadable', '读取知识库数据失败：' + String(err.message || err), 500);
    }
    const files = [];
    const chunkFile = new Map();
    let current = null;
    let currentKey = null;
    for (const raw of rows) {
      const id = Number(raw.id);
      const project = String(raw.project ?? '');
      const filePath = String(raw.path ?? '');
      if (!Number.isFinite(id) || isTrashPath(filePath)) continue;
      const key = project + '\u0000' + filePath;
      if (key !== currentKey) {
        currentKey = key;
        const title = String(raw.title ?? '').replace(/\s+/g, ' ').trim();
        current = {
          id, project, path: filePath, title,
          name: fileNameOf(filePath),
          chunks: 0, updated: null,
          chunkIds: [], _minId: id,
        };
        files.push(current);
      }
      current.chunks += 1;
      current.chunkIds.push(id);
      if (id < current._minId) current._minId = id;
      const mt = raw.mtime === null || raw.mtime === undefined ? null : Number(raw.mtime);
      if (Number.isFinite(mt)) {
        if (current.updated === null || mt > current.updated) current.updated = mt;
      }
      chunkFile.set(id, currentKey);
    }
    // Re-key by the stable public file id (minimum chunk id) and normalize mtime to ms.
    const fileById = new Map();
    const chunkToFile = new Map();
    const filesOut = [];
    for (const f of files) {
      f.id = f._minId;
      delete f._minId;
      f.updatedAt = f.updated === null ? null : new Date(f.updated * 1000).toISOString();
      delete f.updated;
      fileById.set(f.id, f);
      for (const cid of f.chunkIds) chunkToFile.set(cid, f.id);
      filesOut.push(f);
    }
    const projects = new Map();
    let totalChunks = 0;
    for (const f of filesOut) {
      totalChunks += f.chunks;
      if (!projects.has(f.project)) projects.set(f.project, { name: f.project, files: 0, chunks: 0 });
      const p = projects.get(f.project);
      p.files += 1;
      p.chunks += f.chunks;
    }
    const colorNames = [...projects.keys()].sort((a, b) => a.localeCompare(b, 'zh-CN'));
    const colorMap = new Map(colorNames.map((n, i) => [n, i % 10]));
    const partitions = [...projects.values()].map(p => ({ ...p, colorIndex: colorMap.get(p.name) ?? 0 }))
      .sort((a, b) => (b.chunks - a.chunks) || a.name.localeCompare(b.name, 'zh-CN'));
    const snapshotId = randomUUID();
    const record = { createdAt: Date.now(), fileById, chunkToFile, fileByKey: new Map(filesOut.map(f => [f.project + '\u0000' + f.path, f.id])) };
    snapshots.set(snapshotId, record);
    while (snapshots.size > MAX_SNAPSHOTS) {
      const oldest = snapshots.keys().next().value;
      snapshots.delete(oldest);
    }
    const payload = {
      snapshotId,
      loadedAt: new Date(record.createdAt).toISOString(),
      totals: { files: filesOut.length, chunks: totalChunks, partitions: partitions.length },
      partitions,
      topics: buildTopics(filesOut),
      pathGroups: buildPathGroups(filesOut),
      files: filesOut.map(f => ({
        id: f.id, project: f.project, path: f.path, name: f.name, title: f.title,
        chunks: f.chunks, updatedAt: f.updatedAt,
      })),
    };
    return { record, payload };
  } finally {
    try { db.close(); } catch { /* ignore */ }
  }
}

function requireSnapshot(body) {
  const id = typeof body.snapshotId === 'string' ? body.snapshotId : '';
  const snap = id ? snapshots.get(id) : undefined;
  if (!snap) throw new KbError('snapshot_stale', '数据快照已失效，请点击“刷新”重新读取知识库。', 409);
  return snap;
}

function readFileDetail(body) {
  const snap = requireSnapshot(body);
  const fileId = Number(body.fileId);
  if (!Number.isInteger(fileId) || !snap.fileById.has(fileId)) {
    throw new KbError('file_not_found', '该文件不在当前快照中，请刷新后重试。', 404);
  }
  const f = snap.fileById.get(fileId);
  const db = openReadOnly();
  try {
    const rowsById = new Map();
    // The ids come from our own snapshot, never from the request body.
    const ids = f.chunkIds;
    try {
      for (let i = 0; i < ids.length; i += 800) {
        const slice = ids.slice(i, i + 800);
        const ph = slice.map(() => '?').join(',');
        const rows = db.prepare(`SELECT id, chunk_no, title, body FROM docs WHERE id IN (${ph})`).all(...slice);
        for (const r of rows) rowsById.set(Number(r.id), r);
      }
    } catch (err) {
      throw new KbError('db_unreadable', '读取分块内容失败：' + String(err.message || err), 500);
    }
    const chunks = f.chunkIds.map((id) => {
      const r = rowsById.get(id);
      if (!r) return { id, chunkNo: null, title: '', body: '', missing: true };
      return {
        id,
        chunkNo: r.chunk_no === null || r.chunk_no === undefined ? null : Number(r.chunk_no),
        title: r.title === null || r.title === undefined ? '' : String(r.title),
        body: r.body === null || r.body === undefined ? '' : String(r.body),
        missing: false,
      };
    });
    return {
      snapshotId: body.snapshotId,
      file: { id: f.id, project: f.project, path: f.path, name: f.name, title: f.title, chunks: f.chunks, updatedAt: f.updatedAt },
      chunks,
    };
  } finally {
    try { db.close(); } catch { /* ignore */ }
  }
}

function pythonCandidates() {
  return PYTHON_COMMANDS;
}

function runPythonSearch(payload, timeoutMs = 120000) {
  const input = JSON.stringify({
    query: payload.query, mode: payload.mode, k: DEFAULT_K, chars: DEFAULT_CHARS,
    kbHome: KB_HOME,
  });
  const candidates = pythonCandidates();
  return new Promise((resolve, reject) => {
    let idx = 0;
    let settled = false;
    const finish = (err, value) => {
      if (settled) return;
      settled = true;
      if (err) reject(err); else resolve(value);
    };
    const tryNext = () => {
      if (settled) return;
      if (idx >= candidates.length) {
        finish(new KbError('search_unavailable', '无法启动只读检索进程，请确认本机 Python 环境可用后重试。', 503));
        return;
      }
      const candidate = candidates[idx++];
      const exe = candidate[0];
      const prefix = candidate[1] || [];
      let child;
      try {
        child = spawn(exe, [...prefix, '-I', '-B', '-u', SEARCH_SCRIPT], {
          cwd: PACKAGE_DIR,
          env: { ...process.env, PYTHONIOENCODING: 'utf-8', PYTHONUTF8: '1',
            PYTHONDONTWRITEBYTECODE: '1', HF_HUB_OFFLINE: '1', TRANSFORMERS_OFFLINE: '1',
            DSH_KB_HOME_OVERRIDE: KB_HOME },
          windowsHide: true,
          stdio: ['pipe', 'pipe', 'pipe'],
        });
      } catch (err) {
        tryNext();
        return;
      }
      let stdout = '';
      let stderr = '';
      let launched = false;
      let timer = null;
      let spawnError = null;
      child.stdout.setEncoding('utf8');
      child.stderr.setEncoding('utf8');
      child.stdout.on('data', (d) => { stdout += d; if (stdout.length > 4 * 1024 * 1024) stdout = stdout.slice(-1024 * 1024); });
      child.stderr.on('data', (d) => { stderr += d; if (stderr.length > 8192) stderr = stderr.slice(-8192); });
      child.on('spawn', () => {
        launched = true;
        timer = setTimeout(() => {
          try { child.kill(); } catch { /* ignore */ }
          finish(new KbError('search_timeout', '检索超时，请稍后重试或改用关键词模式。', 504));
        }, timeoutMs);
      });
      child.on('error', (err) => {
        spawnError = err;
        if (timer) clearTimeout(timer);
        if (!launched) { tryNext(); return; }
        finish(new KbError('search_failed', '只读检索进程运行失败，请稍后重试。', 500));
      });
      child.on('close', (code) => {
        if (settled) return;
        if (timer) clearTimeout(timer);
        if (!launched || spawnError) { tryNext(); return; }
        const lines = stdout.split(/\r?\n/).map(s => s.trim()).filter(Boolean);
        let parsed = null;
        for (let i = lines.length - 1; i >= 0; i -= 1) {
          if (lines[i].startsWith('{')) {
            try { parsed = JSON.parse(lines[i]); break; } catch { /* not json */ }
          }
        }
        if (code === 0 && parsed && parsed.ok === true) {
          finish(null, parsed);
          return;
        }
        if (parsed && parsed.ok === false && parsed.error) {
          finish(new KbError('search_failed', String(parsed.error).slice(0, 400), 500));
          return;
        }
        finish(new KbError('search_failed', '检索进程异常退出（退出码 ' + String(code) + '），请稍后重试。', 500));
      });
      try {
        child.stdin.end(input, 'utf8');
      } catch (err) {
        try { child.kill(); } catch { /* ignore */ }
        finish(new KbError('search_failed', '无法向只读检索进程提交查询，请稍后重试。', 500));
      }
    };
    tryNext();
  });
}

async function search(body) {
  const snap = requireSnapshot(body);
  const rawQuery = typeof body.query === 'string' ? body.query.trim() : '';
  if (!rawQuery) throw new KbError('invalid_query', '请输入搜索内容。', 400);
  if (rawQuery.length > 500) throw new KbError('invalid_query', '搜索内容过长，请控制在 500 字以内。', 400);
  const mode = typeof body.mode === 'string' ? body.mode : 'hybrid';
  if (!SEARCH_MODES.has(mode)) throw new KbError('invalid_mode', '不支持的检索模式。', 400);
  const result = await runPythonSearch({ query: rawQuery, mode });
  const hits = [];
  let stale = false;
  for (const h of Array.isArray(result.hits) ? result.hits : []) {
    const chunkId = Number(h && h.chunkId);
    if (!Number.isFinite(chunkId)) continue;
    const fileId = snap.chunkToFile.get(chunkId);
    if (!snap.fileById.has(fileId)) { stale = true; continue; }
    const file = snap.fileById.get(fileId);
    hits.push({
      chunkId, fileId,
      project: file.project, path: file.path, fileName: file.name,
      title: file.title,
      score: typeof h.score === 'number' ? h.score : null,
      excerpt: String(h.excerpt ?? ''),
    });
  }
  if (stale) {
    throw new KbError('snapshot_stale', '知识库内容已发生变化，请点击“刷新”重读数据后重试。', 409);
  }
  return {
    query: rawQuery,
    mode,
    hits,
    note: typeof result.note === 'string' ? result.note : '',
    terms: Array.isArray(result.terms) ? result.terms.map(t => String(t)).filter(Boolean).slice(0, 32) : [],
  };
}

function sendJson(res, status, obj) {
  try {
    const body = JSON.stringify(obj);
    res.writeHead(status, {
      'content-type': 'application/json; charset=utf-8',
      'cache-control': 'no-store',
      'x-content-type-options': 'nosniff',
    });
    res.end(body);
  } catch {
    try { res.end(); } catch { /* ignore */ }
  }
}

async function readJsonBody(req) {
  return new Promise((resolve, reject) => {
    let size = 0;
    const chunks = [];
    req.on('data', (c) => {
      size += c.length;
      if (size > MAX_BODY_BYTES) {
        reject(new KbError('body_too_large', '请求内容过大。', 413));
        try { req.destroy(); } catch { /* ignore */ }
        return;
      }
      chunks.push(c);
    });
    req.on('error', () => reject(new KbError('bad_request', '请求读取失败。', 400)));
    req.on('end', () => {
      try {
        const text = Buffer.concat(chunks).toString('utf8');
        const parsed = text ? JSON.parse(text) : {};
        if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) throw new Error('not object');
        resolve(parsed);
      } catch {
        reject(new KbError('bad_request', '请求格式不正确。', 400));
      }
    });
  });
}

function hostAllowed(req) {
  const host = String(req.headers.host || '').trim().toLowerCase();
  if (!host) return false;
  let hostname = host;
  if (hostname.startsWith('[')) {
    const end = hostname.indexOf(']');
    hostname = end >= 0 ? hostname.slice(0, end + 1) : hostname;
  } else {
    hostname = hostname.split(':')[0];
  }
  return hostname === 'localhost' || hostname === '127.0.0.1' || hostname === '[::1]';
}

async function handler(req, res) {
  try {
    if (!hostAllowed(req)) {
      sendJson(res, 403, { ok: false, error: { code: 'forbidden_host', message: '仅允许本机访问该只读接口。' } });
      return;
    }
    let pathname = '/';
    try { pathname = new URL(req.url || '/', 'http://localhost').pathname; } catch { /* ignore */ }
    const action = pathname.replace(/\/+$/, '').split('/').pop();
    if (!['snapshot', 'file', 'search'].includes(action)) {
      sendJson(res, 404, { ok: false, error: { code: 'not_found', message: '未知的只读接口。' } });
      return;
    }
    if (req.method !== 'POST') {
      sendJson(res, 405, { ok: false, error: { code: 'method_not_allowed', message: '该接口仅接受 POST 请求。' } });
      return;
    }
    const body = await readJsonBody(req);
    if (action === 'snapshot') {
      let built;
      try {
        built = buildSnapshot();
      } catch (err) {
        if (err instanceof KbError) throw err;
        throw new KbError('db_unreadable', '读取知识库失败：' + String(err && err.message || err), 500);
      }
      sendJson(res, 200, { ok: true, data: built.payload });
    } else if (action === 'file') {
      sendJson(res, 200, { ok: true, data: readFileDetail(body) });
    } else {
      sendJson(res, 200, { ok: true, data: await search(body) });
    }
  } catch (err) {
    if (res.headersSent) { try { res.end(); } catch { /* ignore */ } return; }
    if (err instanceof KbError) {
      sendJson(res, err.status, { ok: false, error: { code: err.code, message: err.message } });
    } else {
      sendJson(res, 500, { ok: false, error: { code: 'internal_error', message: '知识库只读接口内部错误：' + String(err && err.message || err).slice(0, 300) } });
    }
  }
}

export function apply(ctx, options = {}) {
  const home = String(options.dataDir || '').trim();
  if (!home) throw new Error('knowledge-base view requires a data directory');
  KB_HOME = home;
  DB_PATH = String(options.dbPath || path.join(KB_HOME, 'kb.db')).trim();
  PYTHON_COMMANDS = Array.isArray(options.pythonCommands) && options.pythonCommands.length
    ? options.pythonCommands
    : [['python', []], ['python3', []]];
  ctx.effect(() => {
    const dispose = ctx.webServer.register({ kind: 'prefix', path: ROUTE_PREFIX, handler });
    return () => {
      snapshots.clear();
      if (typeof dispose === 'function') dispose();
    };
  }, 'knowledge-base read-only api');
}
