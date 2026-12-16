<div align="center">
  <h1>🗂️ local-kb-mcp</h1>
  <p><strong>面向 AI Agent 的本地优先文档知识库</strong></p>
  <p>Python CLI · MCP Server · DeepSeek Harness Host 插件</p>
  <p>
    <a href="https://github.com/YE-LIGHT/local-kb-mcp/actions/workflows/ci.yml"><img src="https://github.com/YE-LIGHT/local-kb-mcp/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
    <img src="https://img.shields.io/badge/Python-3.8%2B-3776AB?logo=python&amp;logoColor=white" alt="Python 3.8+">
    <img src="https://img.shields.io/badge/SQLite-3.24%2B-003B57?logo=sqlite&amp;logoColor=white" alt="SQLite 3.24+">
    <img src="https://img.shields.io/badge/MCP-stdio-6E56CF" alt="MCP stdio">
    <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-green" alt="License: MIT"></a>
  </p>
  <p><a href="README.md">English</a> · <strong>简体中文</strong></p>
</div>

---

把 Markdown、文本、JSON、源码和日志索引进 SQLite，再通过关键词、语义或混合检索，只把命中的片段交给 AI。适合项目文档、操作笔记和资料太多、无法全部放进模型上下文的场景。

核心 CLI 与 MCP Server 只使用 Python 标准库，文档和数据库都保存在本机。

> **工具开源，数据自备。** 本仓库不包含任何知识库数据；导入哪些资料、数据库放在哪里，都由你决定。

## 为什么选择 local-kb-mcp？

- **本地优先**：不需要云端数据库、API Key 或外部检索服务。
- **面向 Agent**：既可独立使用 CLI，也可接入任意 MCP 宿主，或安装自包含的 DeepSeek Harness 插件。
- **适合技术资料检索**：自适应混合排序、精确标识符保护、项目分区过滤，以及可选的本地 BGE 向量模型。
- **数据可维护**：支持增量导入、分区概览、笔记入库与撤回、可验证备份和内置健康检查。

## 核心特性

- **多分区**：每条记录归属一个 `project`，检索时可按分区过滤。
- **结构化切块**：按 Markdown 标题和段落切分，支持块大小上限与重叠配置。
- **增量导入**：按内容 SHA1 跳过未变化文件，中断后重跑不会重复导入。
- **四种检索模式**：混合（默认）、纯关键词、纯语义、语义加阈值。
- **精确标识符保护**：函数名、节点名等单个 ASCII 标识符自动使用字面关键词检索。
- **可选本地向量**：使用 BGE 中文 ONNX 模型；模型或依赖缺失时自动回退关键词。
- **分区概览**：先看文件/块数、常见子目录和主题词，再决定检索范围。
- **知识收件箱**：在 `inbox/<项目>/` 写可复用笔记，通过 `sync` 入库，或用 `deposit` 直接写入并索引。
- **可验证备份**：gzip 压缩、轮转保留、可选异盘镜像、SHA256 校验和恢复路径穿越防护。
- **健康自检**：`doctor` 检查解释器、SQLite、库完整性、备份、锁和宿主配置。

## 环境要求

| 组件 | 要求 |
|---|---|
| 核心 CLI / MCP Server | Python 3.8+、SQLite 3.24+；核心功能无第三方 Python 依赖 |
| DSH Host 插件 | Python 3.10+；可找到 `python` 或 `py -3`，或配置 `pythonPath` |
| 语义检索（可选） | `onnxruntime`、`tokenizers`、`numpy` 和 BGE 中文 ONNX 模型 |

## 快速开始

```bash
# 1) 初始化数据库（默认放在 kb.py 所在目录）
python kb.py init

# 2) 按项目分区导入资料
python kb.py add notes ./my-notes/
python kb.py add papers ./pdfs-text/
python kb.py import notes https://example.com/article
python kb.py import notes ./report.docx

# 3) 检索
python kb.py search "关键词 另一个词" -k 5
python kb.py search "关键词" --project notes
python kb.py search "关键词" --full

# 4) 可选：构建本地向量索引
python kb.py embed
python kb.py search "换一种说法的查询" --semantic

# 5) 概览、自检、备份与恢复
python kb.py overview
python kb.py status
python kb.py doctor
python kb.py doctor --deep
python kb.py backup
python kb.py backups
python kb.py restore kb-20260101-120000.db.gz

# 6) 入库或撤回可复用笔记
python kb.py sync
python kb.py rm "inbox/notes/example.md"
```

`import` 会自动识别 Civitai 模型页（`civitai.com/models/<id>`）并调用公开 API，抓取触发词、底模、文件与描述，而不是只拿到 JS 壳；内嵌 JSON-LD 或 Next.js `__NEXT_DATA__` 的页面会优先读取结构化数据。PDF 导入需要可选的 `pypdf`。

## 检索模式

| 模式 | 命令 | 适用场景 |
|---|---|---|
| **混合（默认）** | `search "查询"` | 同时包含自然语言与技术术语的日常检索 |
| 纯关键词 | `--keyword` | 精确词语、标识符，或不加载向量模型 |
| 纯语义 | `--semantic` | 同义改写和概念相近的内容 |
| 语义 + 阈值 | `--semantic --min-score 0.45` | 库里可能没有答案时减少弱匹配 |

混合检索用倒数排名融合关键词与语义候选。语义权重固定为 1.0，关键词权重随查询自适应：

- 稀有 ASCII 词（文档频率 df < 1000）：**1.0**
- 高频 ASCII 词（df ≥ 1000）：**0.2**
- 纯中文查询：**0.3**
- 完整包含查询串的片段会获得关键词分数加成。
- 单个 ASCII 标识符自动跳过混合排序，直接使用字面关键词检索。

### 实测指标

50 条查询的评估集，自然语言与术语查询各半：

| 模式 | Recall@5 | MRR | nDCG@10 |
|---|---:|---:|---:|
| keyword | 0.304 | 0.361 | 0.307 |
| semantic | 0.560 | 0.723 | 0.558 |
| **hybrid（自适应权重）** | **0.656** | **0.876** | **0.655** |

> 相关性采用“块正文是否包含指定主题词”的弱标注，对字面关键词匹配更有利。这些数字只描述当前评估集，不代表所有语料上的性能保证。

## 可选语义检索

安装可选依赖：

```bash
pip install onnxruntime tokenizers numpy
```

把 BGE 中文 embedding 模型放到 `<AI_KB_HOME>/models/bge-small-zh-v1.5/`：

```text
model.onnx
tokenizer.json
```

也可以通过 `AI_KB_EMBED_MODEL` 指向其他模型目录，然后运行：

```bash
python kb.py embed
```

向量与模型 SHA256、向量维度和分块参数绑定。任意一项变化都会阻断语义查询，直到重建索引；原始文档不会被修改。默认 480 字的分块大小处于模型截断长度以内。

不加阈值时，即使库里没有合适答案，语义检索也会返回距离最近的片段。重要结论应回到来源核实。

## 作为 MCP Server 使用

`kb_mcp.py` 是零依赖的 stdio MCP Server，提供六个工具：

| 工具 | 作用 |
|---|---|
| `search` | 返回来源路径和命中片段；支持 `hybrid`、`keyword`、`semantic` |
| `overview` | 查看分区地图、文件/块数、路径分组和主题词 |
| `add` | 导入文件或目录 |
| `stats` | 查看各分区统计 |
| `list` | 列出已入库文件 |
| `deposit` | 把可复用笔记写入 `inbox/<项目>/` 并立即索引 |

Windows 下建议注册启动器，避免写死 Python 路径：

```yaml
command: 'cmd'
args: ['/c', '<AI_KB_HOME>\launch.cmd']
```

Linux/macOS 可直接运行 `python3 <AI_KB_HOME>/kb_mcp.py`。启动器会依次检查 `AI_KB_PYTHON`、常见 Python 安装目录和系统 PATH。

## 安装 DeepSeek Harness Host 插件

自包含 Host 插件位于 [`packages/dsh-ai-kb`](packages/dsh-ai-kb/)，自带 Python 后端，不需要另外配置 MCP Server。同一个包还会在 DSH Web UI 增加只读「知识库」标签页：总览统计、支持大文件分页的文件/分块浏览，以及可跳转到命中块的检索。

1. 从 npm 安装：`dsh plugin add dsh-local-kb-host`，包名为 [`dsh-local-kb-host`](https://www.npmjs.com/package/dsh-local-kb-host)。开发时也可以把 `packages/dsh-ai-kb` 作为本地插件目录安装。
2. 新建 DSH 会话。插件会注册 `aikb_search`、`aikb_overview`、`aikb_stats`、`aikb_import`、`aikb_deposit`、`aikb_sync`、`aikb_rm`，并在 Web UI 中提供「知识库」标签页。
3. 可选：配置 `dataDir` 和 `pythonPath`；工具与只读视图共用这两项配置。默认数据目录在 Windows 为 `%LOCALAPPDATA%\ai-kb`，Linux/macOS 为 `~/.ai-kb`。

不要同时启用 Host 插件和旧 MCP 壳，否则会重复注入使用说明。详见[插件指南](packages/dsh-ai-kb/README.md)。

## 配置

| 变量 | 默认值 | 作用 |
|---|---|---|
| `AI_KB_HOME` | `kb.py` 所在目录 | 数据库、收件箱、模型和备份根目录 |
| `AI_KB_MIRROR` | 空（关闭） | 可选异盘镜像目录 |
| `AI_KB_KEEP` | `4` | 备份轮转保留份数 |
| `AI_KB_CHUNK` | `480` | 分块大小，不得超过向量截断长度 |
| `AI_KB_OVERLAP` | `80` | 相邻块重叠字数 |
| `AI_KB_EMBED_MODEL` | `<AI_KB_HOME>/models/bge-small-zh-v1.5` | embedding 模型目录 |
| `AI_KB_PYTHON` | 自动探测 | 启动器使用的 Python 可执行文件 |
| `AI_KB_PLUGIN_CFG` | 空 | 可选：供 `doctor` 检查宿主插件配置 |
| `AI_KB_CA_FILE` | 包内 `cacert.pem` | HTTPS 导入与模型下载使用的自定义 CA |
| `AI_KB_INSECURE_TLS` | 空 | 仅显式设为 `1` 时跳过 TLS 校验 |

HTTPS 优先使用包内 `cacert.pem`，其次 `certifi`，再其次系统信任库；都没有时直接报错并给出处理方式，不会静默关闭校验。企业代理可把 `AI_KB_CA_FILE` 指向公司根证书。

Windows 下可把本地覆盖配置写入 `launch.cmd` 同目录的 `env.cmd`，并确保该文件不进入版本控制。

## 支持格式与限制

支持 `.md`、`.txt`、`.markdown`、`.json`、`.py`、`.yaml`、`.yml`、`.csv`、`.log`、`.html`、`.htm`、`.docx`、`.pdf`（PDF 需可选依赖 `pypdf`），单文件上限 8 MB。

- 关键词匹配是字面匹配并按空格分词；中文查询建议拆成有意义的词。
- 语义检索使用通用中文 BGE 模型，专业术语的语义对齐可能有限。
- 检索结果包含本机绝对路径，公开分享前需要脱敏。
- WAL 和 `busy_timeout` 支持并发读写排队，但极高并发写入不是本项目的目标场景。

## 文档

- [English README](README.md)
- [更新日志](CHANGELOG.md)
- [兼容性与升级指南](COMPATIBILITY.md)
- [知识沉淀规范](docs/distill-spec.md)
- [DeepSeek Harness 插件指南](packages/dsh-ai-kb/README.md)

## 许可

MIT，见 [LICENSE](LICENSE)。
