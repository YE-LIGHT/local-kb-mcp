# dsh-ai-kb

自包含的本地知识库 DSH 插件。插件包内自带后端（`backend/kb.py`）和一个 JSON CLI（`backend/kb_cli.py`），
`index.js` 用 `import.meta.dirname` 定位它们，再用 `ctx.tools.register` 注册工具、
用 `ctx.get('systemPrompt').section()` 注入使用说明。

## 安装

1. 把整个目录作为本地插件安装（DSH：插件 → 添加插件 → 本地目录，或 `plugin_manager install_bundle`）。
2. 首次启动会创建数据目录（默认 `%LOCALAPPDATA%\ai-kb`，Linux/macOS 为 `~/.ai-kb`）。
3. 需要系统里有 Python 3.10+（`python` 或 `py -3`）。找不到解释器时工具会返回明确错误。
4. 语义检索是可选增强：把 `bge-small-zh-v1.5` 的 `model.onnx` 与 `tokenizer.json` 放到
   `<dataDir>\models\bge-small-zh-v1.5\`，或把 `AI_KB_EMBED_MODEL` 指到模型目录。
   缺模型时 `aikb_search` 自动回退纯关键词，`deposit` 返回 `vecs: 0`，不影响入库。

## 配置

在插件行的 config 里可覆盖：

| 字段 | 说明 |
| --- | --- |
| `dataDir` | 知识库数据目录；空 = `%LOCALAPPDATA%\ai-kb` |
| `pythonPath` | Python 可执行文件；空 = 自动找 `python` / `py -3` |

数据目录里是 `kb.db`（SQLite + FTS5）与 `inbox/`（沉淀收件箱）。
换机器时只复制这个目录即可。

## 工具

- `aikb_search`：关键词/混合/语义检索，返回片段与源文件路径。
- `aikb_overview`：分区、路径组、主题词地图。
- `aikb_stats`：文件/块数统计。
- `aikb_deposit`：把可复用的操作步骤/命令/坑写成笔记并立即入库（最多 2 篇/次，120 行/6KB）。
- `aikb_sync`：扫描 `inbox/<项目>/` 下手写笔记并索引。
- `aikb_rm`：删除 inbox 笔记并移到 `inbox/_trash/`。

## 状态

六个工具已迁移并验证：安装后新会话可直接调用，`aikb_stats` 返回真实库数据，`systemPrompt` 段已注入。
本插件与旧的 MCP 壳不要同时启用，否则 instructions 会重复。
