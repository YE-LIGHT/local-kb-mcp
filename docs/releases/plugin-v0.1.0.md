## 中文

首个自包含的 **DeepSeek Harness Host 插件**：把本地知识库后端直接打进插件包，安装后无需再配置独立 MCP Server。

### 亮点

- 自带 Python 后端与 JSON CLI，通过 Host API 注册六个工具。
- `aikb_search`：关键词、混合、语义检索，支持项目分区过滤。
- `aikb_overview` / `aikb_stats`：查看分区地图、主题词和索引统计。
- `aikb_deposit` / `aikb_sync` / `aikb_rm`：沉淀笔记、同步收件箱、撤回笔记。
- 数据目录可配置；默认首次使用自动创建空库，不附带任何私人数据。
- 语义检索为可选增强；缺少模型或依赖时自动回退关键词检索。

### 安装与要求

1. 下载并安装 `dsh-ai-kb-0.1.0.tgz`，或将 `packages/dsh-ai-kb` 作为本地插件目录安装。
2. 确保系统有 Python 3.10+；可自动探测，也可配置 `pythonPath`。
3. 新建 DSH 会话后使用 `aikb_*` 工具。
4. 可选：配置 `dataDir`。Windows 默认 `%LOCALAPPDATA%\ai-kb`，Linux/macOS 默认 `~/.ai-kb`。

语义检索需要 `onnxruntime`、`tokenizers`、`numpy`，以及位于 `<dataDir>/models/bge-small-zh-v1.5/` 的 `model.onnx` 和 `tokenizer.json`；也可用 `AI_KB_EMBED_MODEL` 指定模型目录。

> 不要同时启用本 Host 插件和旧 MCP 壳，以免重复注入使用说明。

### 校验

- `dsh-ai-kb-0.1.0.tgz` — SHA256 `036D15A5F29770A52244DB121C1A84B0439AFD147D25920B19E95C8CCA8350ED`

---

## English

The first self-contained **DeepSeek Harness Host plugin**, bundling the local knowledge-base backend so no separately configured MCP server is required.

### Highlights

- Bundled Python backend and JSON CLI, with six tools registered through the Host API.
- `aikb_search`: keyword, hybrid, and semantic retrieval with project filtering.
- `aikb_overview` / `aikb_stats`: partition maps, topic terms, and index statistics.
- `aikb_deposit` / `aikb_sync` / `aikb_rm`: create reusable notes, sync the inbox, and remove notes.
- Configurable data directory; an empty database is created on first use, with no private data bundled.
- Optional semantic search with automatic keyword fallback when models or dependencies are unavailable.

### Install and requirements

1. Install `dsh-ai-kb-0.1.0.tgz`, or install `packages/dsh-ai-kb` as a local plugin directory.
2. Make sure Python 3.10+ is available; use auto-detection or configure `pythonPath`.
3. Start a new DSH session to use the `aikb_*` tools.
4. Optional: configure `dataDir`. Defaults to `%LOCALAPPDATA%\ai-kb` on Windows and `~/.ai-kb` on Linux/macOS.

Semantic search requires `onnxruntime`, `tokenizers`, `numpy`, and `model.onnx` plus `tokenizer.json` under `<dataDir>/models/bge-small-zh-v1.5/`; alternatively, set `AI_KB_EMBED_MODEL`.

> Do not enable this Host plugin and the legacy MCP wrapper at the same time, or their instructions will be duplicated.

### Checksum

- `dsh-ai-kb-0.1.0.tgz` — SHA256 `036D15A5F29770A52244DB121C1A84B0439AFD147D25920B19E95C8CCA8350ED`
