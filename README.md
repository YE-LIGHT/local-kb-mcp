<div align="center">
  <h1>🗂️ local-kb-mcp</h1>
  <p>
    <strong>本地文档知识库 · Python CLI · MCP Server</strong><br>
    基于 SQLite 的本地优先检索工具：零外部依赖、增量导入、可验证备份
  </p>
  <p>
    <a href="https://github.com/YE-LIGHT/local-kb-mcp/actions/workflows/ci.yml"><img src="https://github.com/YE-LIGHT/local-kb-mcp/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
    <img src="https://img.shields.io/badge/Python-3.8%2B-3776AB?logo=python&amp;logoColor=white" alt="Python 3.8+">
    <img src="https://img.shields.io/badge/SQLite-3.24%2B-003B57?logo=sqlite&amp;logoColor=white" alt="SQLite 3.24+">
    <img src="https://img.shields.io/badge/MCP-stdio-6E56CF" alt="MCP stdio">
    <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-green" alt="License: MIT"></a>
  </p>
</div>

---

把 Markdown、文本、JSON 等资料切块入库，之后用关键词或语义检索，只把命中的片段读进上下文——适合资料太多、模型上下文装不下的场景。

> **工具开源，数据自备。** 本仓库不包含任何知识库数据；数据库由你自己导入和保管。

## ✨ 核心特性

- **多分区**：一条记录归属一个 `project`，查询时可按分区过滤
- **自动切块**：按 Markdown 标题/段落切，超长段落硬切，块大小有上界
- **增量导入**：按文件内容 SHA1 去重，内容没变的文件自动跳过
- **编码鲁棒**：UTF-8 → GBK → GB18030 → Latin-1 回退；NUL 比例高的文件按二进制跳过
- **四种检索模式**：混合（默认，关键词 + 语义加权融合）、纯关键词、纯语义、语义 + 阈值；精确标识符自动走字面
- **版本化备份**：gzip 压缩、轮转保留（默认 4 份）、可选异盘镜像、SHA256 校验、防路径穿越
- **分区概览**：`overview` 按分区给出文件/块数、主要子目录和主题词，先看地图再检索
- **沉淀收件箱**：`inbox/<项目>/*.md` 写操作笔记，`sync` 增量入库、`rm` 连同 FTS 与向量一起撤回；MCP 侧 `deposit` 可直接写一篇并立即入库（docs + FTS + 向量，不依赖会话的文件权限）
- **自检**：`doctor` 一条命令检查解释器、SQLite、库完整性、备份、锁、配置

## 🚀 快速开始

```bash
# 1) 初始化（数据目录默认就是脚本所在目录）
python kb.py init

# 2) 导入资料
python kb.py add notes ./my-notes/
python kb.py add papers ./pdfs-text/

# 3) 查询（默认混合检索，见下）
python kb.py search "关键词 另一个词" -k 5
python kb.py search "关键词" --project notes
python kb.py search "关键词" --full        # 查看命中块的完整内容

# 4) 语义检索（可选，见下）
python kb.py embed                         # 首次：为全部块生成向量
python kb.py search "换个说法的意思" --semantic

# 5) 备份 / 恢复
python kb.py backup
python kb.py backups
python kb.py restore kb-20260101-120000.db.gz

# 6) 概览与沉淀
python kb.py overview                    # 各分区文件/块数、主要子目录、主题词
python kb.py overview --project notes
python kb.py sync                        # 把 inbox/<项目>/*.md 增量入库
python kb.py rm "inbox\ai-kb\2026-12-04-xxx.md"   # 撤回（含 FTS/向量）
```

## 🧭 检索的四种模式

| 模式 | 命令 | 适用 |
|---|---|---|
| **混合（默认）** | `search "查询"` | 日常首选 |
| 纯关键词 | `--keyword` | 要精确字面，或不想加载模型 |
| 纯语义 | `--semantic` | 只想要"意思相近"的结果 |
| 语义 + 阈值 | `--semantic --min-score 0.45` | 库里可能没有相关内容时，避免硬凑 |

**混合检索的融合规则**：

- 关键词候选与语义候选各按 `1/(60+rank)` 计分，语义权重固定 **1.0**，关键词权重按查询词自适应：
  - 查询含**稀有 ASCII 词**（df < 1000，如 `UltimateSDUpscale`、`fp8_scaled`、`MOSS`）→ 关键词权重 **1.0**（等权；这类 token 嵌入空间不敏感，必须靠字面命中）
  - 查询含**高频 ASCII 词**（df ≥ 1000，如 `LoRA`、`K2`）→ 关键词权重 **0.2**（压低；只提"LoRA"的块会把真正的答案挤出前 10）
  - 纯中文查询 → **0.3**（实测这些查询对权重不敏感）
  - `df` = 该词在库中出现的块数；含 ASCII 词的多词查询首次统计约 120ms，之后进程内缓存
  - 全局等权实测：字面查询大涨但 LoRA 类查询掉 20%，且高频弱词压力测试 1/8 失败
- 片段**完整包含查询串**时，关键词分 ×20（保护精确匹配）
- **单个 ASCII 标识符**（`EmptySD3LatentImage`、`fp8_scaled` 这类函数名/节点名）**自动跳过混合、直接走关键词**
  - 嵌入模型对这类 token 没有优势；实测 10 个标识符：修复前 7 个被挤出 top-20，修复后 10/10 与纯关键词完全一致

**单 token 标识符判断**：无空格、≤48 字符、去掉 `_-.` 后全是 ASCII，就按标识符处理。

### 📊 实测指标

50 条查询的评估集（自然语言 + 术语各半）：

| 模式 | Recall@5 | MRR | nDCG@10 |
|---|---|---|---|
| keyword | 0.304 | 0.361 | 0.307 |
| semantic | 0.560 | 0.723 | 0.558 |
| **hybrid（自适应权重）** | **0.656** | **0.876** | **0.655** |

延迟（9 万块索引、MCP 常驻进程）：keyword ≈117ms、semantic ≈320ms、hybrid ≈421ms（纯中文查询）；含 ASCII 词的多词查询首次多一次 df 统计 ≈120ms，随后命中缓存。

> 评估口径：相关性用"块正文含指定主题词"做弱标注，**对纯字面匹配更有利**；在这个偏袒关键词的标注下 hybrid 仍然全赢。

## 🧠 语义检索（可选）

关键词匹配对"同义改写"无能为力（"图太小想要大一点的画质"搜不到"分辨率"）。开启后 `--semantic` 会把查询和块都编码成向量，按余弦相似度排序。

**需要三样东西**（缺任一样会自动回退关键词检索，不影响主功能）：

```bash
pip install onnxruntime tokenizers
```

再把一个 BGE 中文 embedding 模型（ONNX 格式）放到 `<AI_KB_HOME>/models/bge-small-zh-v1.5/`，目录里需要：

| 文件 | 说明 |
|---|---|
| `model.onnx` | ONNX 模型（`bge-small-zh-v1.5` 约 90MB） |
| `tokenizer.json` | HuggingFace tokenizers 格式 |

也可以用 `AI_KB_EMBED_MODEL=<目录>` 指向别处的模型。

首次需要建索引（9 万块约 18 分钟，之后新增块只补增量）：

```bash
python kb.py embed
```

写进 `vecs` 表，每块一个 512 维 float32 向量（9 万块约 +180MB，首次加载进内存后常驻）。

### ⚠️ 换模型或改分块后必须重建

向量和下面三样东西**绑定**，任何一样变了，旧向量都失效：

| 变更 | 后果 | 工具行为 |
|---|---|---|
| 换 embedding 模型（sha256 变） | 整个向量空间变了 | 查询**阻断**，`embed` 重建 |
| 向量维度不同 | 直接算错 | 查询**阻断** |
| 改 `CHUNK` / `OVERLAP` | 旧向量对应旧块，边界错位 | 查询**阻断**，`embed` 重建 |

元数据（模型 sha256、维度、分块参数、块数）记在 `embed_meta` 表，每次查询前校验。**查询路径只阻断、不破坏数据**；只有 `kb.py embed` 才会清空旧向量重建。

**分块大小必须 ≤ 编码截断长度**（BGE 位置编码上限 512 token，代码里截断到 480 字）。默认 `CHUNK=480` 就是为此——早期用 700 时，72% 的块尾部内容根本没进向量。

### 假阳性提示

不加阈值时，库里**没有**相关内容也会返回 top-k（余弦相似度永远有"最高的那个"）。实测 100 条结果假阳性 53%，加 `--min-score 0.45` 后降到约 38%。语义检索适合**找线索**，看到结果后建议读原文确认。

## 🔌 作为 MCP 服务接入

可在任何支持 MCP 的宿主里注册，例如把它做成 **DeepSeek Harness** 的插件（`search` / `add` / `stats` / `list` / `overview` / `deposit` 六个工具就会出现在会话里）。

`kb_mcp.py` 是一个零依赖的 stdio MCP server（手写 JSON-RPC），提供六个工具：

| 工具 | 作用 |
|---|---|
| `search` | 检索，返回来源路径 + 片段。`mode` 可选 `hybrid`（默认）/ `keyword` / `semantic` |
| `overview` | 分区地图：文件/块数、主要子目录、主题词；不确定从哪查时先调它 |
| `add` | 导入文件或目录 |
| `stats` | 各分区统计 |
| `list` | 已入库文件清单 |
| `deposit` | 写一篇操作笔记到 `inbox/<项目>/` 并立即入库（docs+FTS+向量）；超 120 行/6KB 返回拆篇警告 |

`initialize` 会返回一段 `instructions`，告诉模型什么时候该查库、库与活文件冲突时以谁为准。工具描述本身也按“用户问项目事实时”写，避免模型只在“读大文档”时才想起它。启动时若 `inbox` 有未入库笔记或状态文件里有已结束未沉淀的单元，`instructions` 末尾会附一句沉淀提醒。

在支持 MCP 的宿主里注册时，推荐不写死解释器路径，用 `launch.cmd`（Windows）：

```yaml
command: 'cmd'
args: ['/c', '<AI_KB_HOME>\launch.cmd']
```

`launch.cmd` 会按「`AI_KB_PYTHON` → 常见安装目录 → `where python` → `where py`」查找解释器，并验证 `import sqlite3`。Linux/macOS 直接用 `python3 <AI_KB_HOME>/kb_mcp.py` 即可。

## ⚙️ 配置

全部通过环境变量，默认值开箱即用：

| 变量 | 默认 | 说明 |
|---|---|---|
| `AI_KB_HOME` | 脚本所在目录 | 数据库与备份的根目录 |
| `AI_KB_MIRROR` | 空（关闭） | 备份的异盘镜像目录 |
| `AI_KB_KEEP` | `4` | 备份保留份数 |
| `AI_KB_CHUNK` | `480` | 分块大小（必须 ≤ 编码截断长度） |
| `AI_KB_OVERLAP` | `80` | 相邻块重叠字数 |
| `AI_KB_EMBED_MODEL` | `<AI_KB_HOME>/models/bge-small-zh-v1.5` | embedding 模型目录 |
| `AI_KB_PYTHON` | 自动探测 | 指定解释器（launcher 用） |
| `AI_KB_PLUGIN_CFG` | 空 | 可选：供 `doctor` 检查宿主插件配置 |

Windows 下可把这些写进 `launch.cmd` 同目录的 `env.cmd`（该文件应加入 `.gitignore`）。

## 📄 支持的文件类型

`.md` `.txt` `.markdown` `.json` `.py` `.yaml` `.yml` `.csv` `.log` `.html` `.htm`（单文件上限 8 MB）。

PDF、图片、Office 文档需要先转成文本再导入。

## ⚠️ 已知限制

- 纯关键词模式是**子串匹配**，换个说法搜不到；需要语义召回请启用 embedding
- 纯关键词/混合的关键词部分按空格分词：中文整句不加空格会当成一个串匹配，建议写成 `沉淀 笔记 入库`
- 语义检索是**通用中文模型**（bge-small-zh），领域术语的语义对齐有限；小笔记在 9 万块里可能被长文档压过，术语查询请用关键词或默认混合
- 库到百万块量级时 `LIKE` 会变慢，届时需要换 FTS5 + 分词方案
- `search` 返回的是**本机绝对路径**——把输出贴到公开场合前请自行脱敏
- 单进程内用 WAL + `busy_timeout`，多进程并发写是安全的，但极高并发下仍会排队

## 📜 许可

MIT，见 [LICENSE](LICENSE)。

