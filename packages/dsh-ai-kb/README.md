# dsh-ai-kb

[English](#english) · [简体中文](#简体中文)

## English

A self-contained local knowledge-base Host plugin for DeepSeek Harness. The package bundles its Python backend (`backend/kb.py`) and JSON CLI (`backend/kb_cli.py`), so no separate MCP server is required.

### Install

1. Install from npm: `dsh plugin add dsh-local-kb-host`. For development, add this directory as a local DSH plugin instead.
2. Start a new DSH session. The plugin creates its data directory on first use: `%LOCALAPPDATA%\ai-kb` on Windows or `~/.ai-kb` on Linux/macOS.
3. Install Python 3.10+ if it is not already available. The plugin auto-detects `python` / `py -3`, or you can set `pythonPath`.
4. Semantic search works out of the box: on first activation the plugin downloads the BGE-small-zh ONNX model (~95 MB) into `<dataDir>/models/bge-small-zh-v1.5/`, verifies SHA256, and enables embeddings. Override the source with `AI_KB_MODEL_URL`/`AI_KB_EMBED_MODEL`; if the download fails, keyword search keeps working.

### Configuration

| Field | Description |
|---|---|
| `dataDir` | Knowledge-base data directory; empty uses the platform default |
| `pythonPath` | Python executable; empty uses auto-detection |

The data directory contains `kb.db` (SQLite + FTS5) and `inbox/`. Copy this directory to migrate your data to another machine.

### Tools

- `aikb_search`: keyword, hybrid, or semantic search with source paths and chunks.
- `aikb_overview`: partition, path-group, and topic-term map.
- `aikb_stats`: indexed file and chunk counts.
- `aikb_import`: fetch a URL or local file and index it; Civitai model pages use the public API, HTML prefers JSON-LD/`__NEXT_DATA__`, `.docx`/`.pdf` are supported. `project` defaults to `notes`.
- `aikb_deposit`: write a reusable note and index it immediately; up to 2 notes per call, with a soft limit of 120 lines / 6 KB per note.
- `aikb_sync`: index handwritten notes under `inbox/<project>/`.
- `aikb_rm`: remove an inbox note and move it to `inbox/_trash/`.

Do not enable this Host plugin and the legacy MCP wrapper at the same time, or their instructions will be duplicated.

## 简体中文

自包含的 DeepSeek Harness 本地知识库 Host 插件。插件包自带 Python 后端（`backend/kb.py`）和 JSON CLI（`backend/kb_cli.py`），不需要另外配置 MCP Server。

### 安装

1. 从 npm 安装：`dsh plugin add dsh-local-kb-host`。开发时也可以把本目录作为本地 DSH 插件安装。
2. 新建 DSH 会话。首次使用会创建数据目录：Windows 为 `%LOCALAPPDATA%\ai-kb`，Linux/macOS 为 `~/.ai-kb`。
3. 确保系统有 Python 3.10+。插件会自动查找 `python` / `py -3`，也可以手动设置 `pythonPath`。
4. 语义检索开箱可用：首次激活时自动下载 BGE-small-zh ONNX 模型（约 95 MB）到 `<dataDir>/models/bge-small-zh-v1.5/`，校验 SHA256 后启用向量检索。可用 `AI_KB_MODEL_URL`/`AI_KB_EMBED_MODEL` 覆盖来源；下载失败时自动回退关键词检索。

### 配置

| 字段 | 说明 |
| --- | --- |
| `dataDir` | 知识库数据目录；留空使用系统默认位置 |
| `pythonPath` | Python 可执行文件；留空自动探测 |

数据目录包含 `kb.db`（SQLite + FTS5）和 `inbox/`。换机器时复制这个目录即可迁移数据。

### 工具

- `aikb_search`：关键词、混合或语义检索，返回来源路径与片段。
- `aikb_overview`：查看分区、路径分组和主题词地图。
- `aikb_stats`：统计已索引文件数与块数。
- `aikb_import`：抓取 URL 或本地文件并立即入库；Civitai 模型页走公开 API，HTML 优先 JSON-LD/`__NEXT_DATA__`，支持 `.docx`/`.pdf`；`project` 省略时落 `notes`。
- `aikb_deposit`：写入可复用笔记并立即入库；每次最多 2 篇，每篇软上限 120 行 / 6 KB。
- `aikb_sync`：索引 `inbox/<项目>/` 下的手写笔记。
- `aikb_rm`：删除 inbox 笔记并移到 `inbox/_trash/`。

不要同时启用本 Host 插件和旧 MCP 壳，否则会重复注入使用说明。


