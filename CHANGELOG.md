# Changelog

All notable changes to this project are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- DSH Host plugin: built-in read-only 「知识库」 viewer tab in the same `dsh-local-kb-host` package. It serves an overview, filterable file/chunk browsing with 80-chunk pagination for large files, and keyword/hybrid/semantic search with hit jumping through `/dsh-local-kb-host/api`; the viewer reuses the Host plugin's `dataDir`, `pythonPath`, bundled backend, and search model.
- `import` command: fetch an `http(s)` page and save readable markdown under `imports/<project>/`, or import a local `.docx` / `.pdf`. `.docx` uses only the standard library; `.pdf` needs optional `pypdf`. Civitai model URLs are read through the public API; JSON-LD and Next.js `__NEXT_DATA__` payloads are extracted before falling back to plain HTML text.
- `status` command (and `--json`) for a one-screen summary of data directory, database/WAL size, documents, projects, vector coverage, embedding model, backups, and unindexed inbox notes.
- `doctor --deep`: checks FTS row parity, missing/orphan vectors, embedding metadata drift, duplicate chunks, missing source files, WAL size, and newest-backup readability. `doctor` now exits non-zero when issues are found, so it can gate CI.
- Natural Chinese queries without spaces: hybrid search falls back to CJK bigram terms when the literal phrase misses, and boosts the result carrying the query's only matching 4-character phrase (gated to how-to questions such as 怎么/如何).
- Zero-setup semantic search: `kb.py model` downloads the BGE-small-zh ONNX bundle from a GitHub Release and verifies SHA256; the DSH plugin runs this on first activation, so embeddings work without manual files.
- HTTPS imports and first-run model download now use a bundled `cacert.pem` (with `AI_KB_CA_FILE` and OS trust-store fallbacks). Missing CA material fails with an actionable error instead of silently disabling verification; `AI_KB_INSECURE_TLS=1` is the explicit opt-out.

### Changed

- Inbox notes get a small freshness boost in ranking (≤7 days ×1.15, ≤30 days ×1.08, ≤90 days ×1.03; other paths unchanged), so newly deposited notes are not buried by old checklists.
- README notes that natural phrases work and space-separated terms remain more precise.

### Fixed

- `kb.py` falls back to read-only queries when the current process cannot write to the data directory (for example, a `workspace-write` sandbox): read commands keep working, write commands exit with an actionable message, and `doctor` reports the access mode.

## [1.2.1] - 2026-12-04

### Added

- `overview` command and MCP tool: partition map with file/chunk counts, path groups, and topic terms.
- Knowledge-inbox workflow: `deposit`, `sync`, and `rm` commands plus MCP tools; notes live under `inbox/<project>/` and removed notes move to `inbox/_trash/`.
- `deposit` writes embeddings for new chunks when the local BGE model is available; otherwise returns `vecs: 0` and falls back to keyword search.
- MCP server instructions and a unified no-hits message, so hosts know when to search and when to say “not found”.
- Ranking: path-aware weights for noisy data/HTML files, history-intent boost, rare ASCII term boost, exact-identifier bonus, entity bonus, a small synonym table, and automatic project-filter fallback when a filtered search returns nothing.
- `sync`/`rm` support in the CLI and MCP server; `rm` only accepts paths under `inbox/`.
- Optional length guard on deposited notes: warns above 120 lines / 6 KB instead of rejecting.

### Fixed

- `backups`/`doctor` now order backups by modification time instead of filename, so a `kb-pre-restore-*` snapshot no longer hides the newest backup.
- `doctor` reads the host-plugin configuration from the actual launcher path.
- CLI `add` runs the auto-backup synchronously, so a background thread can no longer leave a stale lock that skips the next explicit backup.
- Semantic search reports a clear note when the embedding model is missing instead of failing silently.
- Empty-database first deposit can create a new partition after validating the project name; typos are still rejected.

### Changed

- `SERVER_VERSION` is now `1.2.1`.
- README and compatibility notes document npm installation, overview, inbox commands, and the Chinese-tokenization limitation.

## [1.2.0] - 2026-11-27

### Added

- Query-level adaptive keyword weight: rare ASCII terms (`df < 1000`) use weight 1.0, common ASCII terms (`df >= 1000`) use 0.2, and pure-Chinese queries use 0.3.
- Document-frequency counts use ASCII terms only and are cached in-process.

### Changed

- Binary routing replaces linear interpolation for the keyword weight; measured nDCG 0.6554 versus 0.6329.

## [1.1.0] - 2026-11-27

### Added

- Hybrid search as the default mode: weighted fusion of keyword and semantic results.
- Exact-identifier protection: a single ASCII token (function name, node name) automatically uses literal keyword search.
- Local semantic search with a BGE-zh ONNX model, `kb.py embed`, `--semantic`, and `--min-score`.
- Index binding checks in `embed_meta` (model SHA256, dimension, chunk settings) that block stale semantic queries until re-indexing.
- In-process vector cache; semantic p95 latency dropped from 664 ms to 287 ms.

## [1.0.1] - 2026-11-27

### Fixed

- `doctor` no longer fails when optional components are missing (FTS5, `launch.cmd`).
- The `launch.cmd` check runs only on Windows.
- UTF-8 standard output on Windows avoids Chinese `UnicodeEncodeError`.
- CI asserts core invariants directly: docs > 0, integrity = ok, and valid SQLite backup files.

## [1.0.0] - 2026-11-27

### Added

- Multi-partition SQLite knowledge base with SHA1 deduplication and incremental imports.
- Keyword search with OR-combined terms, hit-count ranking, and Chinese bigrams.
- Versioned backups: gzip compression, rotation, SHA256 checks, and path-traversal protection.
- Zero-dependency stdio MCP server with `search`, `add`, `stats`, and `list`.
- `doctor` command with twelve health checks.

## DSH Host plugin (npm `dsh-local-kb-host`)

### 0.3.0 - 2026-12-16

- Added the read-only 「知识库」 visualization view to the same package: overview, file/chunk browser (80 chunks per page), and search with hit jumping; no separate npm package, process, or port.
- The viewer API is served at `/dsh-local-kb-host/api` on DSH's existing local web server and reuses `dataDir`, `pythonPath`, the bundled Python backend, and the search model.
- Fixed `kb.py` read-only fallback for sandboxed/read-only data directories (already on `main`): read commands work without write access and write commands exit with an actionable message.
- Package metadata, README, and plugin detail now describe the seven tools and the built-in viewer together.

### 0.1.2 - 2026-12-05

- Renamed the npm package to `dsh-local-kb-host`; install with `dsh plugin add dsh-local-kb-host`.
- Root-level `dsh.bundle` manifest so the npm tarball is self-contained.
- Documented npm installation in all READMEs.

### 0.1.0 - 2026-12-04

- First Host-plugin release (`plugin-v0.1.0`): bundled Python backend and JSON CLI.
- Six tools: `aikb_search`, `aikb_overview`, `aikb_stats`, `aikb_deposit`, `aikb_sync`, and `aikb_rm`.


