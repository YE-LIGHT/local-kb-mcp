## 中文

`dsh-local-kb-host` 0.3.0：把只读可视化知识库并入原有的单个 Host 插件包，安装一次即可同时获得 Agent 工具和 Web UI 的「知识库」标签页。

### 亮点

- **一个包**：不再单独发布可视化插件；`packages/dsh-ai-kb` 同时包含工具后端、舞台接口与 Web 客户端。
- **只读「知识库」页**：总览统计与分区占比、文件筛选/排序、分块正文浏览，以及关键词/混合/语义检索。
- **大文件分页**：单个文件默认每页渲染 80 块，支持首页、上一页、下一页、末页；检索命中会跳到目标页并把命中块滚动到可视区中央。
- **统一配置**：视图与 `aikb_*` 工具共用 `dataDir`、`pythonPath`、自带 Python 后端和检索模型；接口挂在 DSH 现有本地 Web 服务器的 `/dsh-local-kb-host/api` 下，不新增进程或端口。
- **只读安全**：数据库以不可变只读连接打开；存在未合并 WAL 时拒绝打开并提示重试；视图不接受浏览器传入的 SQL、文件路径或命令。
- **沙箱友好**：`kb.py` 在无写权限的沙箱里自动降级为只读查询，读命令可用、写命令给出明确中止提示。

### 安装与要求

1. 安装插件：`dsh plugin add dsh-local-kb-host`（开发时可把 `packages/dsh-ai-kb` 作为本地插件目录安装）。
2. 确保系统有 Python 3.10+；自动探测失败时配置 `pythonPath`。
3. 可选：配置 `dataDir`；Windows 默认 `%LOCALAPPDATA%\ai-kb`，Linux/macOS 默认 `~/.ai-kb`。
4. 新建 DSH 会话后使用 `aikb_*` 工具；Web UI 会话顶部会出现「知识库」标签页。

### 升级提示

- 如果你曾单独安装本地可视化的开发版插件，请停用旧插件，只保留本包的一份启用状态，避免出现重复的「知识库」标签页。
- 视图复用插件的 `dataDir`/`pythonPath`；不再依赖单独的 `DSH_KB_HOME` 环境变量。

---

## English

`dsh-local-kb-host` 0.3.0 brings the read-only knowledge-base visualization into the existing single Host plugin package: one install provides both the agent tools and the 「知识库」 tab in the DSH Web UI.

### Highlights

- **One package**: the viewer is no longer a separate plugin release; `packages/dsh-ai-kb` contains the tool backend, viewer API, and web client together.
- **Read-only viewer tab**: overview statistics and partition shares, filterable/sortable file list, chunk browsing, and keyword/hybrid/semantic search.
- **Large-file pagination**: 80 chunks per page with first/previous/next/last controls; selecting a search hit opens the target page and centers the highlighted chunk.
- **Shared configuration**: the viewer reuses `dataDir`, `pythonPath`, the bundled Python backend, and the search model. Its API is served under `/dsh-local-kb-host/api` on DSH's existing local web server, with no extra process or port.
- **Read-only safety**: the database is opened immutably; pending WAL frames cause a clear retry message; the viewer accepts no SQL, paths, or commands from the browser.
- **Sandbox friendly**: `kb.py` falls back to read-only queries when the data directory is not writable; write commands exit with an actionable message.

### Install and requirements

1. Install with `dsh plugin add dsh-local-kb-host` (or add `packages/dsh-ai-kb` as a local plugin directory during development).
2. Make sure Python 3.10+ is available; configure `pythonPath` if auto-detection fails.
3. Optional: configure `dataDir`. Defaults to `%LOCALAPPDATA%\ai-kb` on Windows and `~/.ai-kb` on Linux/macOS.
4. Start a new DSH session for the `aikb_*` tools and the 「知识库」 view tab.

### Upgrade notes

- If you previously installed the standalone local viewer development plugin, disable that plugin and keep only this package enabled to avoid duplicate 「知识库」 tabs.
- The viewer uses the package's `dataDir`/`pythonPath` and no longer depends on the standalone `DSH_KB_HOME` environment variable.
