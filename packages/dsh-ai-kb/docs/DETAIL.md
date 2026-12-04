# Local Knowledge Base / 本地资料库（Host 插件版）

## English

Index local documents in SQLite with FTS5 and optional vectors, then let the agent read only the relevant chunks instead of loading entire files into context. The plugin bundles its backend and requires no separate MCP server.

### Data and execution

- Data directory: configurable through `dataDir`; defaults to `%LOCALAPPDATA%\ai-kb` on Windows and `~/.ai-kb` on Linux/macOS.
- Database: `<dataDir>/kb.db` in WAL mode.
- Inbox: `<dataDir>/inbox/<project>/*.md`.
- No listening port: each invocation spawns the bundled Python CLI locally.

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

## 简体中文

把本地文档索引进 SQLite（FTS5 + 可选向量），让 AI 只读取命中的片段，而不是把整份资料塞进上下文。插件自带后端，不需要另配 MCP Server。

### 数据与执行方式

- 数据目录：通过 `dataDir` 配置；Windows 默认 `%LOCALAPPDATA%\ai-kb`，Linux/macOS 默认 `~/.ai-kb`。
- 数据库：`<dataDir>/kb.db`，使用 WAL 模式。
- 收件箱：`<dataDir>/inbox/<项目>/*.md`。
- 不监听端口；每次调用都在本机启动插件自带的 Python CLI。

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
