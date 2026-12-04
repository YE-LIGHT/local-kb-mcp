# 本地资料库（Host 插件版）

## 它是什么

把本地文档切块存入 SQLite（FTS5 + 可选向量），让 AI 只读取命中的片段，
而不是把整份资料塞进上下文。插件自带后端，安装后不需要另配 MCP server。

## 数据与端口

- 数据目录：`dataDir`，默认 `%LOCALAPPDATA%\ai-kb`。
- 数据库：`<dataDir>\kb.db`（WAL 模式）。
- 收件箱：`<dataDir>\inbox\<项目>\*.md`。
- 不监听端口；所有调用都是本进程 `spawn` 一个 Python CLI。

## 工具

| 工具 | 用途 |
| --- | --- |
| `aikb_search` | 检索片段；支持 project 过滤、hybrid/keyword/semantic。 |
| `aikb_overview` | 看分区与主题地图，决定去哪个分区搜。 |
| `aikb_stats` | 文件/块数统计。 |

## 依赖与限制

- 需要系统 Python 3.10+；语义检索需要 numpy + 模型文件，缺失时自动降级为关键词。
- 首次安装是空库；导入资料请用同一套 `backend/kb.py`（`add`/`sync`）或后续的收益工具。
- 当前原型未包含 `deposit`、`sync`、`rm`、备份与 doctor。
