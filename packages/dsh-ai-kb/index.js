import { spawn } from 'node:child_process';
import os from 'node:os';
import path from 'node:path';
import { apply as applyKnowledgeBaseView } from './view-server.js';

export const name = 'ai-kb-host';
export const inject = ['tools', 'systemPrompt', 'webServer'];

const INSTRUCTIONS = `本机有一个可检索的本地资料库 ai-kb，按项目分区存放文档、交接记录、笔记与清单。工具：aikb_search / aikb_overview / aikb_stats / aikb_import / aikb_deposit / aikb_sync / aikb_rm。
- 用户问本机项目的具体信息（配置、端口、命令、参数、文档内容、过去决定、清单）时，先 aikb_search；不确定库里有什么分区或主题时，先 aikb_overview 或 aikb_stats。
- 用户给出 URL、网页或本地文件要求存进知识库/留档时，调用 aikb_import；Civitai 模型页自动走公开 API，HTML 优先提取 JSON-LD/__NEXT_DATA__ 正文；project 省略时落到 notes。
- 用户给出明确文件路径，或问当前工作区/代码/服务的实时状态时，直接读文件或查状态，不要先检索；资料库是文档快照，与活文件冲突时以当前文件为准并说明差异。
- query 写自然短语即可（中文自动切二元组）；空格分隔更精确（OR 语义）；默认 hybrid；需要精确字面匹配用 mode=keyword；换说法搜不到用 mode=semantic（嵌入模型缺失时会自动回退关键词）。
- 命中片段够回答就用；不够再读命中的源文件，不要通读大文件。没有命中就明确说“资料库里没有找到”，不要凭记忆编造。
- 产出了可复用的操作步骤/命令/坑（不是结论、日志或验收记录）时，收尾用 aikb_deposit 存入对应分区，一次最多 2 篇，控制在 120 行/6KB；deposit 已自动入库，aikb_sync 只用于手写 inbox 文件；aikb_rm 只删 inbox 笔记并移到 _trash。
- 空库首次 deposit 可以创建第一个分区；之后分区名必须是已有的，避免拼写错误。`;

const here = import.meta.dirname;
const CLI = path.join(here, 'backend', 'kb_cli.py');

function defaultDataDir() {
  if (process.env.AI_KB_HOME) return process.env.AI_KB_HOME;
  if (process.platform === 'win32' && process.env.LOCALAPPDATA) {
    return path.join(process.env.LOCALAPPDATA, 'ai-kb');
  }
  return path.join(os.homedir(), '.ai-kb');
}

function pythonCandidates(config) {
  const custom = config.pythonPath || process.env.AI_KB_PYTHON || process.env.DSH_KB_PYTHON;
  if (custom) return [[custom, []]];
  if (process.platform === 'win32') {
    return [['python', []], ['py', ['-3']]];
  }
  return [['python3', []], ['python', []]];
}

function execOnce(exe, prefix, payload, dataDir, command) {
  return new Promise((resolve, reject) => {
    const child = spawn(exe, [...prefix, CLI, command, '--json-args', '-'], {
      env: {
        ...process.env,
        AI_KB_HOME: dataDir,
        PYTHONUTF8: '1',
        PYTHONIOENCODING: 'utf-8',
      },
      windowsHide: true,
    });
    let stdout = '';
    let stderr = '';
    const timer = setTimeout(() => {
      child.kill();
      reject(new Error('kb cli timed out after 30s'));
    }, 30000);
    child.stdout.on('data', (d) => { stdout += d; });
    child.stderr.on('data', (d) => { stderr += d; });
    child.on('error', (err) => { clearTimeout(timer); reject(err); });
    child.on('close', (code) => {
      clearTimeout(timer);
      resolve({ code, stdout: stdout.trim(), stderr: stderr.trim() });
    });
    child.stdin.end(JSON.stringify(payload));
  });
}

async function runCli(command, payload, config) {
  const dataDir = config.dataDir || defaultDataDir();
  let lastError;
  let sawMissingPython = false;
  for (const [exe, prefix] of pythonCandidates(config)) {
    let result;
    try {
      result = await execOnce(exe, prefix, payload, dataDir, command);
    } catch (err) {
      if (err && err.code === 'ENOENT') sawMissingPython = true;
      lastError = err;
      continue;
    }
    if (result.stdout) {
      try {
        const parsed = JSON.parse(result.stdout);
        if (parsed && typeof parsed === 'object') return parsed;
      } catch {
        // fall through to retry / error
      }
    }
    lastError = new Error(
      `${exe} ${prefix.join(' ')} 调用失败（code=${result.code}）：${result.stderr || result.stdout || '无输出'}`
    );
  }
  if (sawMissingPython) {
    throw new Error('找不到 Python（需要 3.10+）。请安装 Python，或在插件配置里设置 pythonPath。');
  }
  throw lastError || new Error('找不到可用的 Python 解释器');
}

function renderHits(value) {
  if (!value.ok) return [{ type: 'text', text: `ai-kb 错误：${value.error || '未知错误'}` }];
  const lines = [];
  if (!value.hits || value.hits.length === 0) {
    lines.push(value.note || '资料库里没有找到');
    return [{ type: 'text', text: lines.join('\n') }];
  }
  lines.push(`${value.hits.length} hits${value.note ? `（${value.note}）` : ''}：`);
  value.hits.forEach((h, i) => {
    const score = h.score === null || h.score === undefined ? '' : ` rrf=${h.score}`;
    lines.push(`[${i + 1}] ${h.project} | ${h.title || path.basename(h.path)}${score}`);
    lines.push(`  ${h.path}`);
    lines.push(h.excerpt || '');
  });
  return [{ type: 'text', text: lines.join('\n') }];
}

const TEXT_OUTPUT = {
  schema: {
    type: 'object',
    additionalProperties: false,
    required: ['ok'],
    properties: {
      ok: { type: 'boolean' },
      text: { type: 'string' },
      error: { type: 'string' },
      hits: {
        type: 'array',
        items: {
          type: 'object',
          additionalProperties: true,
          properties: {
            project: { type: 'string' },
            path: { type: 'string' },
            title: { type: 'string' },
            score: { type: 'number' },
            excerpt: { type: 'string' },
          },
        },
      },
      note: { type: 'string' },
      query: { type: 'string' },
      expanded: { type: 'string' },
      total_files: { type: 'number' },
      total_chunks: { type: 'number' },
      projects: { type: 'array', items: { type: 'object', additionalProperties: true } },
      data_dir: { type: 'string' },
      path: { type: 'string' },
      chunks: { type: 'number' },
      vecs: { type: 'number' },
      warn: { type: 'string' },
      removed: { type: 'number' },
      moved_to: { type: 'string' },
      source: { type: 'string' },
      saved: { type: 'string' },
      output: { type: 'string' },
      project: { type: 'string' },
    },
  },
};

export function apply(ctx, config = {}) {
  const disposers = [];

  applyKnowledgeBaseView(ctx, {
    dataDir: config.dataDir || process.env.DSH_KB_HOME || defaultDataDir(),
    dbPath: process.env.DSH_KB_DB || undefined,
    pythonCommands: pythonCandidates(config),
  });

  let guideDispose;
  let guideTimer;
  let guideAttempts = 0;
  const registerGuide = () => {
    const svc = ctx.get?.('systemPrompt');
    if (svc && typeof svc.section === 'function') {
      try {
        guideDispose = svc.section({ name: 'ai-kb:guide', order: 140, text: INSTRUCTIONS });
      } catch {
        guideDispose = undefined;
      }
      return;
    }
    if (guideAttempts++ < 20) guideTimer = setTimeout(registerGuide, 1000);
  };
  registerGuide();
  if (typeof guideDispose === 'function') disposers.push(guideDispose);
  disposers.push(() => clearTimeout(guideTimer));

  const searchTool = {
    name: 'aikb_search',
    description:
      'Search the local ai-kb document library (project docs, handoff notes, checklists). Use for questions about local project specifics: config values, ports, commands, parameters, what a document says, past decisions, or file inventories. Query with a few space-separated keywords. Returns excerpts plus source paths; read the source file when the excerpt is not enough. Skip for general knowledge or pure reasoning.',
    parameters: {
      type: 'object',
      additionalProperties: false,
      required: ['query'],
      properties: {
        query: { type: 'string', description: 'A natural short phrase; Chinese is segmented automatically. Spaces separate terms and mean OR; use them for precise multi-term queries.' },
        project: { type: 'string', description: 'Optional partition name, e.g. one shown by aikb_stats.' },
        k: { type: 'integer', minimum: 1, maximum: 50, default: 5, description: 'Max excerpts.' },
        chars: { type: 'integer', minimum: 80, maximum: 4000, default: 700, description: 'Max excerpt characters per hit.' },
        mode: {
          type: 'string',
          enum: ['hybrid', 'keyword', 'semantic'],
          default: 'hybrid',
          description: 'hybrid fuses keyword and semantic ranks; keyword is literal substring; semantic needs embeddings.',
        },
      },
    },
    output: { ...TEXT_OUTPUT, render: (_args, value) => renderHits(value) },
    async execute(args) {
      const payload = {
        query: args.query,
        project: args.project,
        k: args.k,
        chars: args.chars,
        mode: args.mode,
      };
      const value = await runCli('search', payload, config);
      return value;
    },
  };

  const overviewTool = {
    name: 'aikb_overview',
    description:
      'Show the local ai-kb map: partitions, file/chunk counts, top path groups and topic words. Use when you are unsure which partition or topic contains the answer, then search.',
    parameters: {
      type: 'object',
      additionalProperties: false,
      properties: {
        project: { type: 'string', description: 'Optional partition to inspect.' },
        max_groups: { type: 'integer', minimum: 1, maximum: 30, default: 10, description: 'Path groups per partition.' },
      },
    },
    output: {
      ...TEXT_OUTPUT,
      render: (_args, value) => [{ type: 'text', text: value.ok ? value.text : `ai-kb 错误：${value.error || '未知错误'}` }],
    },
    async execute(args) {
      return runCli('overview', { project: args.project, max_groups: args.max_groups }, config);
    },
  };

  const statsTool = {
    name: 'aikb_stats',
    description: 'Show local ai-kb size: total files/chunks and per-partition counts. Use to learn what the library covers or to choose a project filter.',
    parameters: { type: 'object', additionalProperties: false, properties: {} },
    output: {
      ...TEXT_OUTPUT,
      render: (_args, value) => {
        if (!value.ok) return [{ type: 'text', text: `ai-kb 错误：${value.error || '未知错误'}` }];
        const lines = [`${value.total_chunks} chunks / ${value.total_files} files`];
        for (const p of value.projects || []) lines.push(`  ${p.project}: ${p.chunks} chunks / ${p.files} files`);
        return [{ type: 'text', text: lines.join('\n') }];
      },
    },
    async execute() {
      return runCli('stats', {}, config);
    },
  };

  const importTool = {
    name: 'aikb_import',
    description:
      'Import a web page or local file into the local ai-kb and index it immediately. Use when the user provides a URL or file and wants it saved/searchable. Civitai model pages are read through the public API (trigger words, base model, files); HTML pages prefer JSON-LD or Next.js __NEXT_DATA__ text; local .docx and .pdf are supported. project defaults to notes.',
    parameters: {
      type: 'object',
      additionalProperties: false,
      required: ['source'],
      properties: {
        source: { type: 'string', description: 'URL (http/https) or local file path.' },
        project: { type: 'string', description: 'Target partition; defaults to notes.' },
        title: { type: 'string', description: 'Optional title override.' },
      },
    },
    output: {
      ...TEXT_OUTPUT,
      render: (_args, value) => {
        if (!value.ok) return [{ type: 'text', text: `ai-kb 错误：${value.error || '未知错误'}` }];
        const lines = [`imported into ${value.project}: ${value.saved || value.source}`];
        if (value.output) lines.push(value.output.split('\n').slice(-1)[0]);
        return [{ type: 'text', text: lines.join('\n') }];
      },
    },
    async execute(args) {
      return runCli('import', { project: args.project, source: args.source, title: args.title }, config);
    },
  };

  const depositTool = {
    name: 'aikb_deposit',
    description:
      'Save one reusable how-to note into the local ai-kb inbox and index it immediately. Use when a session produced steps/commands/gotchas that a fresh session could follow, not for conclusions, logs, or acceptance notes. Write the note as markdown with concrete paths and commands; max 2 per session. Keep it under 120 lines / 6KB.',
    parameters: {
      type: 'object',
      additionalProperties: false,
      required: ['project', 'title', 'content'],
      properties: {
        project: { type: 'string', description: 'Existing partition name (see aikb_stats).' },
        title: { type: 'string', description: 'Short note title.' },
        content: { type: 'string', description: 'Full markdown body.' },
      },
    },
    output: {
      ...TEXT_OUTPUT,
      render: (_args, value) => {
        if (!value.ok) return [{ type: 'text', text: `ai-kb 错误：${value.error || '未知错误'}` }];
        const lines = [`deposited: ${value.path} (${value.chunks} chunks, ${value.vecs || 0} vectors)`];
        if (value.warn) lines.push(`warning: ${value.warn}`);
        return [{ type: 'text', text: lines.join('\n') }];
      },
    },
    async execute(args) {
      return runCli('deposit', { project: args.project, title: args.title, content: args.content }, config);
    },
  };

  const syncTool = {
    name: 'aikb_sync',
    description:
      'Index new markdown notes under the ai-kb inbox (inbox/<project>). Run after writing note files by hand or when aikb_stats shows unindexed files. Skips unchanged files; _trash and _-prefixed dirs are ignored.',
    parameters: { type: 'object', additionalProperties: false, properties: {} },
    output: {
      ...TEXT_OUTPUT,
      render: (_args, value) => {
        if (!value.ok) return [{ type: 'text', text: `ai-kb 错误：${value.error || '未知错误'}` }];
        if (!value.projects || value.projects.length === 0) {
          return [{ type: 'text', text: value.note || 'inbox 里没有可入库的项目目录' }];
        }
        const lines = [`synced ${value.projects.length} project(s):`];
        for (const p of value.projects) lines.push(`[${p.project}] ${(p.output || '').split('\n').slice(-1)[0]}`);
        return [{ type: 'text', text: lines.join('\n') }];
      },
    },
    async execute() {
      return runCli('sync', {}, config);
    },
  };

  const rmTool = {
    name: 'aikb_rm',
    description:
      'Remove one indexed note from the ai-kb inbox: deletes its chunks, FTS and vectors, and moves the file to inbox/_trash. Only paths under the inbox are allowed. Use for corrections or withdrawals.',
    parameters: {
      type: 'object',
      additionalProperties: false,
      required: ['path'],
      properties: {
        path: { type: 'string', description: 'Absolute path of the note to remove.' },
      },
    },
    output: {
      ...TEXT_OUTPUT,
      render: (_args, value) => {
        if (!value.ok) return [{ type: 'text', text: `ai-kb 错误：${value.error || '未知错误'}` }];
        const lines = [`removed ${value.removed} chunks`];
        if (value.moved_to) lines.push(`moved to ${value.moved_to}`);
        return [{ type: 'text', text: lines.join('\n') }];
      },
    },
    async execute(args) {
      return runCli('rm', { path: args.path }, config);
    },
  };

  for (const tool of [searchTool, overviewTool, statsTool, importTool, depositTool, syncTool, rmTool]) {
    const dispose = ctx.tools.register(tool);
    if (typeof dispose === 'function') disposers.push(dispose);
  }

  // First activation: create the data dir/db and fetch the embedding model in
  // the background. Tools keep working with keyword fallback until it lands.
  runCli('init', {}, config).catch((err) => {
    console.error('[ai-kb] background init failed:', err && err.message ? err.message : err);
  });

  return () => {
    for (const dispose of disposers) {
      try {
        dispose();
      } catch {
        // ignore
      }
    }
  };
}
