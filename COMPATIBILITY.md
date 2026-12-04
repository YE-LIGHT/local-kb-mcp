# 兼容性与升级指南

这份文档说明 ai-kb 对运行环境的依赖、升级后要检查什么、坏了怎么修。

## 依赖矩阵

| 组件 | 文件 | 要求 | 敏感度 |
|---|---|---|---|
| 数据库 | `kb.db` | SQLite ≥ 3.24 可读 | 低——SQLite 文件格式跨版本稳定 |
| CLI | `kb.py` | Python ≥ 3.8 | 低——只用标准库 |
| MCP 服务 | `kb_mcp.py` | Python ≥ 3.8 | 低——手写 stdio JSON-RPC，零外部依赖 |
| 启动器 | `launch.cmd` | Windows cmd（可选） | 低——只在 Windows 上需要 |
| 宿主插件 | 你的 MCP 宿主配置 | 能启动 stdio 子进程即可 | 中——依赖宿主的 MCP 客户端实现 |

运行时只需 Python 标准库：`sqlite3` `gzip` `json` `os` `re` `shutil` `hashlib` `argparse` `threading` `time`。

## 已内置的兼容处理

| 风险 | 现状 |
|---|---|
| 解释器路径变化（升级/重装 Python） | `launch.cmd` 依次探测 `AI_KB_PYTHON` → 常见安装目录（3.14/3.13/3.12/3.11/3.10）→ `where python` → `where py`，每个候选都验证 `import sqlite3` |
| MCP 协议版本升级 | `initialize` 回显客户端请求的 `protocolVersion`，不硬编码版本号 |
| SQLite 版本差异 | `doctor` 检查 ≥ 3.24，并报告 FTS5 是否可用 |
| 平台差异 | 核心逻辑纯标准库、路径全部经 `os.path.join`，Windows/Linux/macOS 通用 |

## 升级后检查清单

```bash
python kb.py doctor
```

一条命令输出十余项状态。`[WARN]` 的含义：

| 输出 | 含义 | 处理 |
|---|---|---|
| `kb.db MISSING` | 库文件不存在 | `python kb.py restore <备份>` |
| `integrity: 非 ok` | 库损坏 | 从备份恢复 |
| `python >= 3.8: no` | 解释器太旧 | 装新 Python 或设 `AI_KB_PYTHON` |
| `FTS5 available: no` | 当前 SQLite 未启用 FTS5 | 不影响主检索（走 LIKE）；需要 FTS 时换解释器 |
| `backups: 0` | 没有备份 | `python kb.py backup` |
| `mirror: missing` | 配了镜像但文件缺失 | 重新 `backup`，或清空 `AI_KB_MIRROR` |
| `plugin config: not configured` | 未设置 `AI_KB_PLUGIN_CFG` | 可忽略；想检查宿主插件配置再设 |

## 故障排查

**症状：MCP 工具不可用**

1. 手动跑一次服务，喂一行 JSON：

   ```bat
   echo {"jsonrpc":"2.0","id":1,"method":"initialize","params":{}} | cmd /c <AI_KB_HOME>\launch.cmd
   ```

2. 有 JSON 返回 → 服务正常，问题在宿主侧的 MCP 客户端注册（重启宿主或重新安装插件）
3. 报 `no python interpreter found` → 设 `AI_KB_PYTHON=<python.exe 绝对路径>`

**症状：查询变慢**

`LIKE` 是全表扫描，块数上百万后需要换 FTS5 + 分词方案。

**症状：备份没跑**

`doctor` 看 `backup lock`：有残留锁会在 3 分钟后自动失效（或手动删 `backup/.backup.lock`）。备份触发条件是「距上次 > 24 小时 **且** 库内容有变化」，两者同时满足才跑。

**症状：导入后搜不到**

- 检查文件类型是否在支持列表
- 单文件超过 8 MB 会被跳过
- 内容里含大量 NUL 字节会被判定为二进制跳过

**症状：`sync` 没导入新笔记**

- 确认文件在 `AI_KB_HOME/inbox/<项目>/` 下，且扩展名受支持
- `_` 开头的目录（`_trash`、`_conflicts`）会被跳过
- 文件内容 SHA1 没变时会 `skipped unchanged`；改了内容再 `sync`
- 只删文件不会清库，撤回用 `kb.py rm <路径>`

**症状：`rm` 后还能搜到**

- `rm` 会同时删 `docs`、`docs_fts`、`vecs` 和 `embed_meta`；若仍命中，确认删的是同一路径（绝对路径）

## 迁移到新机器

1. 拷贝整个 `AI_KB_HOME` 目录（含 `kb.db` 和 `backup/`）
2. 新机器装 Python 3.8+
3. `python kb.py doctor` 确认环境
4. 在宿主里重新注册 MCP 服务（指向新的 `launch.cmd`）
