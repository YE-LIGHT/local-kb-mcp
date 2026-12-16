# Local Knowledge Base / 本地资料库（Host 插件版）

## English

Index local documents in SQLite with FTS5 and optional vectors, then let the agent read only the relevant chunks instead of loading entire files into context. The plugin bundles its backend and requires no separate MCP server.

### Data and execution

- Data directory: configurable through `dataDir`; defaults to `%LOCALAPPDATA%\ai-kb` on Windows and `~/.ai-kb` on Linux/macOS.
- Database: `<dataDir>/kb.db` in WAL mode.
- Inbox: `<dataDir>/inbox/<project>/*.md`.
- No separate listening port: each agent tool call spawns the bundled Python CLI locally. When the DSH Web UI is available, the same package also registers a fixed read-only viewer API under DSH's existing local web server (`/dsh-local-kb-host/api`).

### Tools

| Tool | Purpose |
| --- | --- |
| `aikb_search` | Search chunks with project filtering and hybrid/keyword/semantic modes |
| `aikb_overview` | Inspect partitions and topic maps before searching |
| `aikb_stats` | Show indexed file and chunk counts |
| `aikb_deposit` | Write and immediately index reusable notes |
| `aikb_sync` | Index handwritten inbox notes |
| `aikb_rm` | Remove inbox notes and move them to `_trash` |

### Dependencies and limits

- Python 3.10+ is required.
- Semantic search additionally requires `onnxruntime`, `tokenizers`, `numpy`, and model files; missing components trigger keyword fallback.
- A new installation starts with an empty database. Import documents with the bundled `backend/kb.py add`, add inbox notes with `aikb_sync`, or write notes directly with `aikb_deposit`.

### Read-only viewer

The DSH Web UI gets a 「知识库」 tab from the same npm package. It shows overview statistics, filterable file/chunk browsing (80 chunks per page for large files), and keyword/hybrid/semantic search with hit jumping. It reads `dataDir/kb.db` through an immutable read-only connection and reuses the plugin's `dataDir`, `pythonPath`, bundled backend, and search model; there is no separate npm package, process, or port.

## 简体中文

把本地文档索引进 SQLite（FTS5 + 可选向量），让 AI 只读取命中的片段，而不是把整份资料塞进上下文。插件自带后端，不需要另配 MCP Server。

### 数据与执行方式

- 数据目录：通过 `dataDir` 配置；Windows 默认 `%LOCALAPPDATA%\ai-kb`，Linux/macOS 默认 `~/.ai-kb`。
- 数据库：`<dataDir>/kb.db`，使用 WAL 模式。
- 收件箱：`<dataDir>/inbox/<项目>/*.md`。
- 不新增监听端口；每次 Agent 工具调用都在本机启动插件自带的 Python CLI。DSH Web UI 可用时，同一个包还会在 DSH 现有本地 Web 服务下注册固定的只读视图接口（`/dsh-local-kb-host/api`）。

### 工具

| 工具 | 用途 |
| --- | --- |
| `aikb_search` | 检索片段，支持项目过滤和 hybrid/keyword/semantic 模式 |
| `aikb_overview` | 查看分区与主题地图，决定检索范围 |
| `aikb_stats` | 查看文件数与块数 |
| `aikb_deposit` | 写入可复用笔记并立即入库 |
| `aikb_sync` | 索引手写 inbox 笔记 |
| `aikb_rm` | 删除 inbox 笔记并移到 `_trash` |

### 依赖与限制

- 需要 Python 3.10+。
- 语义检索另需 `onnxruntime`、`tokenizers`、`numpy` 和模型文件；缺失时自动回退关键词检索。
- 首次安装是空库。可用自带 `backend/kb.py add` 导入资料，用 `aikb_sync` 入库手写笔记，或用 `aikb_deposit` 直接写入笔记。

### 只读可视化视图

DSH Web UI 会从同一个 npm 包获得「知识库」标签页，包含总览统计、可筛选的文件/分块浏览（大文件每页 80 块）以及支持命中跳转的关键词/混合/语义检索。视图通过不可变只读连接读取 `dataDir/kb.db`，复用插件的 `dataDir`、`pythonPath`、自带后端和检索模型，不需要单独的 npm 包、进程或端口。
