/* Client half of the read-only knowledge-base viewer.
 * Plain browser JS: no imports, no external assets, no CDN, no network beyond
 * DSH's own local read-only RPC route. All content is rendered as React text.
 */
window.__ModuleLoader__.load({
  id: 'dsh-local-kb-host',
  factory: function (require) {
    'use strict';
    const React = require('react');
    const h = React.createElement;
    const API_BASE = '/dsh-local-kb-host/api';
    const PACKAGE_ID = 'dsh-local-kb-host';
    const MODE_LABELS = { hybrid: '混合', keyword: '关键词', semantic: '语义' };
    const SORT_LABELS = { chunks: '块数降序（默认）', name: '文件名', updated: '更新时间' };
    let composerSuppressorFactory = null;

    function asArray(v) { return Array.isArray(v) ? v : []; }
    function toNum(v, fallback) { const n = Number(v); return Number.isFinite(n) ? n : (fallback || 0); }
    function fmtNum(v) { return toNum(v).toLocaleString('zh-CN'); }
    function pad2(n) { return n < 10 ? '0' + n : '' + n; }
    function fmtTime(iso) {
      const d = iso ? new Date(iso) : null;
      if (!d || isNaN(d.getTime())) return '';
      const now = new Date();
      const sameDay = d.getFullYear() === now.getFullYear() && d.getMonth() === now.getMonth() && d.getDate() === now.getDate();
      const t = pad2(d.getHours()) + ':' + pad2(d.getMinutes()) + ':' + pad2(d.getSeconds());
      return sameDay ? t : pad2(d.getMonth() + 1) + '-' + pad2(d.getDate()) + ' ' + t;
    }
    function toneClass(snapshot, projectName) {
      const parts = snapshot && Array.isArray(snapshot.partitions) ? snapshot.partitions : [];
      const found = parts.find(function (p) { return p.name === projectName; });
      const idx = found && Number.isInteger(found.colorIndex) ? found.colorIndex : 0;
      return 'kb-c' + (((idx % 10) + 10) % 10);
    }
    function partitionBadge(snapshot, projectName, extra) {
      return h('span', { className: 'kb-tone ' + toneClass(snapshot, projectName) + (extra ? ' ' + extra : '') },
        h('span', { className: 'kb-tone-dot', 'aria-hidden': 'true' }),
        String(projectName || '(未分区)'));
    }

    function winPathNorm(p) { return String(p || '').replace(/\//g, '\\'); }
    function stripWinTrailing(p) {
      let s = winPathNorm(p);
      if (/^[A-Za-z]:\\$/.test(s)) return s;
      s = s.replace(/\\+$/, '');
      return s;
    }
    function winDir(p) {
      let s = winPathNorm(p);
      s = s.replace(/\\+$/, '');
      if (/^[A-Za-z]:$/.test(s)) return s + '\\';
      const idx = s.lastIndexOf('\\');
      if (idx < 0) return '';
      if (idx <= 1 && /^[A-Za-z]:\\/.test(s)) return s.slice(0, 3);
      return s.slice(0, idx) || '\\';
    }
    function fileMatches(f, partitionFilter, fileQuery, pathFilter) {
      if (partitionFilter && f.project !== partitionFilter) return false;
      if (pathFilter) {
        if (f.project !== pathFilter.project) return false;
        const pNorm = winPathNorm(f.path).toLowerCase();
        const prefix = stripWinTrailing(pathFilter.prefix).toLowerCase();
        if (pathFilter.rootOnly) {
          if (stripWinTrailing(winDir(f.path)).toLowerCase() !== prefix) return false;
        } else {
          const pNoTrail = stripWinTrailing(f.path).toLowerCase();
          if (!(pNoTrail === prefix || pNoTrail.indexOf(prefix + '\\') === 0)) return false;
        }
      }
      const q = String(fileQuery || '').trim().toLowerCase();
      if (q) {
        const hay = String(f.name || '').toLowerCase() + '\n' + String(f.path || '').toLowerCase();
        if (hay.indexOf(q) < 0) return false;
      }
      return true;
    }
    function cmpName(a, b) {
      return String(a.name || '').localeCompare(String(b.name || ''), 'zh-CN', { numeric: true, sensitivity: 'base' })
        || String(a.path || '').localeCompare(String(b.path || ''), 'zh-CN', { numeric: true, sensitivity: 'base' });
    }
    function filterAndSortFiles(snapshot, partitionFilter, fileQuery, fileSort, pathFilter) {
      if (!snapshot || !Array.isArray(snapshot.files)) return [];
      const list = snapshot.files.filter(function (f) { return fileMatches(f, partitionFilter, fileQuery, pathFilter); });
      if (fileSort === 'name') {
        list.sort(cmpName);
      } else if (fileSort === 'updated') {
        list.sort(function (a, b) {
          const ta = a.updatedAt ? Date.parse(a.updatedAt) : NaN;
          const tb = b.updatedAt ? Date.parse(b.updatedAt) : NaN;
          const va = Number.isFinite(ta) ? ta : -Infinity;
          const vb = Number.isFinite(tb) ? tb : -Infinity;
          if (vb !== va) return vb - va;
          if (b.chunks !== a.chunks) return b.chunks - a.chunks;
          return cmpName(a, b);
        });
      } else {
        list.sort(function (a, b) {
          if (b.chunks !== a.chunks) return b.chunks - a.chunks;
          return cmpName(a, b);
        });
      }
      return list;
    }

    function escapeRegExp(s) { return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'); }
    function highlightText(text, terms) {
      const source = String(text === null || text === undefined ? '' : text);
      let list = [];
      if (Array.isArray(terms)) {
        const seen = {};
        for (const raw of terms) {
          const t = String(raw === null || raw === undefined ? '' : raw).trim();
          const k = t.toLowerCase();
          if (t && t.length <= 80 && !seen[k]) { seen[k] = true; list.push(t); }
        }
      }
      list = list.sort(function (a, b) { return b.length - a.length; }).slice(0, 24);
      if (!list.length || !source) return source;
      let re;
      try { re = new RegExp('(' + list.map(escapeRegExp).join('|') + ')', 'gi'); } catch (e) { return source; }
      const parts = source.split(re);
      if (parts.length === 1) return source;
      return parts.map(function (part, i) {
        if (i % 2 === 1 && part) return h('mark', { key: 'mk-' + i }, part);
        return part;
      });
    }

    function rpc(action, body, signal) {
      return fetch(API_BASE + '/' + action, {
        method: 'POST',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify(body || {}),
        cache: 'no-store',
        credentials: 'same-origin',
        signal: signal,
      }).then(function (res) {
        return res.json().catch(function () {
          const err = new Error('接口返回了无法解析的数据（HTTP ' + res.status + '）。');
          err.status = res.status;
          throw err;
        }).then(function (json) {
          if (!res.ok || !json || json.ok !== true) {
            const info = json && json.error ? json.error : {};
            const err = new Error(info.message ? String(info.message) : ('请求失败（HTTP ' + res.status + '）。'));
            err.code = info.code || 'request_failed';
            err.status = res.status;
            throw err;
          }
          return json.data;
        });
      }, function (err) {
        if (err && err.name === 'AbortError') throw err;
        throw new Error('无法连接本机只读接口，请确认 DSH 正在运行后重试。');
      });
    }

    function createInitialState() {
      return {
        activeTab: 'overview',
        snapshot: null,
        snapshotStatus: 'loading',
        snapshotError: null,
        refreshing: false,
        refreshError: null,
        updatedAt: null,
        partitionFilter: '',
        fileQuery: '',
        fileSort: 'chunks',
        pathFilter: null,
        selectedFileId: null,
        mobilePreview: false,
        detail: null,
        jump: null,
        searchInput: '',
        searchMode: 'hybrid',
        executed: null,
        searchStatus: 'idle',
        searchResults: [],
        searchTerms: [],
        searchNote: '',
        searchError: null,
      };
    }

    function createController() {
      let state = createInitialState();
      const listeners = new Set();
      let disposed = false;
      let refreshPromise = null;
      let detailSeq = 0;
      let detailAbort = null;
      let searchSeq = 0;
      let searchAbort = null;

      function emit() {
        for (const fn of Array.from(listeners)) { try { fn(); } catch (e) { /* isolated listener */ } }
      }
      function set(patch) {
        if (disposed) return;
        const next = typeof patch === 'function' ? patch(state) : patch;
        if (!next) return;
        state = Object.assign({}, state, next);
        emit();
      }
      function subscribe(fn) {
        listeners.add(fn);
        return function () { listeners.delete(fn); };
      }
      function getState() { return state; }

      function cancelDetail() {
        detailSeq += 1;
        if (detailAbort) { try { detailAbort.abort(); } catch (e) { /* ignore */ } detailAbort = null; }
      }
      function cancelSearch() {
        searchSeq += 1;
        if (searchAbort) { try { searchAbort.abort(); } catch (e) { /* ignore */ } searchAbort = null; }
      }

      function loadDetail(fileId) {
        if (disposed || fileId === null || fileId === undefined || !state.snapshot) return;
        cancelDetail();
        const seq = detailSeq;
        const snapshotId = state.snapshot.snapshotId;
        const ac = typeof AbortController !== 'undefined' ? new AbortController() : null;
        detailAbort = ac;
        set({ detail: { fileId: fileId, status: 'loading', chunks: [], error: null } });
        rpc('file', { snapshotId: snapshotId, fileId: fileId }, ac ? ac.signal : undefined).then(function (data) {
          if (disposed || seq !== detailSeq) return;
          const file = data && data.file ? data.file : null;
          const chunks = data && Array.isArray(data.chunks) ? data.chunks.map(function (c) {
            return {
              id: c.id,
              chunkNo: (c.chunkNo === null || c.chunkNo === undefined) ? null : Number(c.chunkNo),
              title: c.title === null || c.title === undefined ? '' : String(c.title),
              body: c.body === null || c.body === undefined ? '' : String(c.body),
              missing: c.missing === true,
            };
          }) : [];
          if (!file || Number(file.id) !== Number(fileId)) {
            set({ detail: { fileId: fileId, status: 'error', chunks: [], error: '接口返回的文件信息不匹配，请重试。' } });
            return;
          }
          set({ detail: { fileId: fileId, status: 'ready', chunks: chunks, error: null } });
        }, function (err) {
          if (err && err.name === 'AbortError') return;
          if (disposed || seq !== detailSeq) return;
          set({ detail: { fileId: fileId, status: 'error', chunks: [], error: err && err.message ? err.message : '分块读取失败，请重试。' } });
        });
      }

      function ensureDetail(fileId) {
        if (disposed || fileId === null || fileId === undefined) return;
        const d = state.detail;
        if (d && d.fileId === fileId && (d.status === 'ready' || d.status === 'loading')) return;
        loadDetail(fileId);
      }

      function refresh() {
        if (disposed) return Promise.resolve();
        if (refreshPromise) return refreshPromise;
        set(function (prev) {
          return {
            refreshing: true,
            refreshError: null,
            snapshotStatus: prev.snapshot ? prev.snapshotStatus : 'loading',
            snapshotError: prev.snapshot ? prev.snapshotError : null,
          };
        });
        refreshPromise = rpc('snapshot', {}, undefined).then(function (data) {
          refreshPromise = null;
          if (disposed) return;
          const snap = data && typeof data === 'object' ? data : null;
          if (!snap || typeof snap.snapshotId !== 'string' || !snap.totals || !Array.isArray(snap.files)) {
            throw new Error('知识库接口返回的数据格式不正确，请重试。');
          }
          const normalized = Object.assign({}, snap, {
            files: asArray(snap.files).filter(function (f) { return f && f.id !== undefined && f.id !== null; }).map(function (f) {
              return {
                id: Number(f.id),
                project: String(f.project || ''),
                path: String(f.path || ''),
                name: String(f.name || f.path || '(未命名文件)'),
                title: String(f.title || ''),
                chunks: toNum(f.chunks),
                updatedAt: f.updatedAt || null,
              };
            }),
            partitions: asArray(snap.partitions).map(function (p, i) {
              return { name: String(p.name || ''), files: toNum(p.files), chunks: toNum(p.chunks), colorIndex: toNum(p.colorIndex, i % 10) };
            }),
            topics: asArray(snap.topics).filter(function (t) { return t && t.term; }).map(function (t) { return { term: String(t.term), files: toNum(t.files) }; }),
            pathGroups: asArray(snap.pathGroups).filter(function (g) { return g && g.project && g.prefix; }).map(function (g) {
              return { project: String(g.project), key: String(g.key || '(根目录)'), prefix: String(g.prefix), rootOnly: g.rootOnly === true, files: toNum(g.files), chunks: toNum(g.chunks), samples: asArray(g.samples).map(String) };
            }),
          });
          set(function (prev) {
            let next = Object.assign({}, prev, {
              snapshot: normalized,
              snapshotStatus: 'ready',
              snapshotError: null,
              refreshing: false,
              refreshError: null,
              updatedAt: normalized.loadedAt || new Date().toISOString(),
              jump: null,
              detail: null,
            });
            if (next.partitionFilter && !normalized.partitions.some(function (p) { return p.name === next.partitionFilter; })) {
              next.partitionFilter = '';
            }
            if (next.pathFilter && next.partitionFilter && next.pathFilter.project !== next.partitionFilter) {
              next.pathFilter = null;
            }
            const visible = filterAndSortFiles(normalized, next.partitionFilter, next.fileQuery, next.fileSort, next.pathFilter);
            const stillThere = next.selectedFileId !== null && visible.some(function (f) { return f.id === next.selectedFileId; });
            if (!stillThere) next.selectedFileId = visible.length ? visible[0].id : null;
            return next;
          });
          cancelDetail();
          if (state.activeTab === 'files' && state.selectedFileId !== null) {
            loadDetail(state.selectedFileId);
          }
          if (state.executed) {
            runSearch(state.executed.query, state.executed.mode);
          }
        }).catch(function (err) {
          refreshPromise = null;
          if (disposed) return;
          const msg = err && err.message ? err.message : '读取知识库失败，请重试。';
          set(function (prev) {
            if (prev.snapshot) {
              return { refreshing: false, refreshError: msg };
            }
            return { refreshing: false, snapshotStatus: 'error', snapshotError: msg };
          });
        });
        return refreshPromise;
      }

      function enter() {
        if (disposed) return;
        refresh();
      }

      function applyFilePatch(patch, options) {
        if (!state.snapshot) return;
        const opts = options || {};
        const prevSelected = state.selectedFileId;
        let nextSelected = prevSelected;
        let nextDetail = state.detail;
        set(function (prev) {
          const merged = Object.assign({}, prev, patch);
          const visible = filterAndSortFiles(prev.snapshot, merged.partitionFilter, merged.fileQuery, merged.fileSort, merged.pathFilter);
          const keep = prevSelected !== null && visible.some(function (f) { return f.id === prevSelected; });
          nextSelected = keep ? prevSelected : (visible.length ? visible[0].id : null);
          if (nextSelected !== prevSelected) nextDetail = null;
          return Object.assign(merged, {
            selectedFileId: nextSelected,
            detail: nextDetail,
            jump: opts.keepJump ? prev.jump : null,
          });
        });
        if (nextSelected !== prevSelected) {
          cancelDetail();
          if (nextSelected !== null) loadDetail(nextSelected);
        }
      }

      function setTab(tab) {
        if (!['overview', 'files', 'search'].includes(tab)) return;
        const prev = state.activeTab;
        if (tab === 'files') {
          set(function (s) { return { activeTab: 'files', jump: prev === 'files' ? s.jump : null }; });
          if (prev !== 'files' && state.selectedFileId !== null) ensureDetail(state.selectedFileId);
        } else {
          set({ activeTab: tab, jump: null, mobilePreview: false });
        }
      }

      function setPartition(value) {
        applyFilePatch(function (prev) {
          const nextPath = prev.pathFilter && value && prev.pathFilter.project !== value ? null : prev.pathFilter;
          return { partitionFilter: value || '', pathFilter: nextPath, mobilePreview: false };
        });
      }
      function setFileQuery(value) {
        applyFilePatch({ fileQuery: String(value || ''), mobilePreview: false });
      }
      function setFileSort(value) {
        const sort = ['chunks', 'name', 'updated'].includes(value) ? value : 'chunks';
        applyFilePatch({ fileSort: sort }, { keepJump: false });
      }
      function clearPathFilter() {
        applyFilePatch({ pathFilter: null, mobilePreview: false });
      }
      function clearPartitionFilter() {
        applyFilePatch({ partitionFilter: '', pathFilter: null, mobilePreview: false });
      }
      function clearFileFilters() {
        applyFilePatch({ fileQuery: '', partitionFilter: '', pathFilter: null, mobilePreview: false });
      }
      function selectFile(id) {
        if (!state.snapshot) return;
        const exists = state.snapshot.files.some(function (f) { return f.id === id; });
        if (!exists) return;
        const changed = state.selectedFileId !== id;
        set({ selectedFileId: id, mobilePreview: true, jump: null });
        if (changed || !state.detail || state.detail.fileId !== id) {
          if (changed) cancelDetail();
          ensureDetail(id);
        }
      }
      function backToList() {
        set({ mobilePreview: false });
      }
      function retryDetail() {
        if (state.selectedFileId !== null) loadDetail(state.selectedFileId);
      }

      function applyPartition(name) {
        if (!state.snapshot) return;
        let nextSelected = null;
        let nextDetail = state.detail;
        set(function (prev) {
          const next = Object.assign({}, prev, {
            activeTab: 'files', partitionFilter: name || '', pathFilter: null,
            fileQuery: '', mobilePreview: false, jump: null,
          });
          const visible = filterAndSortFiles(prev.snapshot, next.partitionFilter, next.fileQuery, next.fileSort, next.pathFilter);
          nextSelected = visible.length ? visible[0].id : null;
          if (nextSelected !== prev.selectedFileId) nextDetail = null;
          next.selectedFileId = nextSelected;
          next.detail = nextDetail;
          return next;
        });
        cancelDetail();
        if (nextSelected !== null) loadDetail(nextSelected);
      }
      function applyGroup(group) {
        if (!state.snapshot) return;
        let nextSelected = null;
        let nextDetail = state.detail;
        const pf = { project: group.project, key: group.key, prefix: group.prefix, rootOnly: group.rootOnly === true };
        set(function (prev) {
          const next = Object.assign({}, prev, {
            activeTab: 'files', partitionFilter: group.project, pathFilter: pf,
            fileQuery: '', mobilePreview: false, jump: null,
          });
          const visible = filterAndSortFiles(prev.snapshot, next.partitionFilter, next.fileQuery, next.fileSort, next.pathFilter);
          nextSelected = visible.length ? visible[0].id : null;
          if (nextSelected !== prev.selectedFileId) nextDetail = null;
          next.selectedFileId = nextSelected;
          next.detail = nextDetail;
          return next;
        });
        cancelDetail();
        if (nextSelected !== null) loadDetail(nextSelected);
      }

      function setSearchInput(value) { set({ searchInput: String(value || '') }); }
      function setSearchMode(value) { if (['hybrid', 'keyword', 'semantic'].includes(value)) set({ searchMode: value }); }

      function runSearch(query, mode) {
        if (disposed) return;
        const q = String(query === null || query === undefined ? '' : query).trim();
        const m = ['hybrid', 'keyword', 'semantic'].includes(mode) ? mode : 'hybrid';
        if (!q || !state.snapshot) return;
        cancelSearch();
        const seq = searchSeq;
        const snapshotId = state.snapshot.snapshotId;
        const ac = typeof AbortController !== 'undefined' ? new AbortController() : null;
        searchAbort = ac;
        set({
          executed: { query: q, mode: m },
          searchStatus: 'loading', searchResults: [], searchTerms: [], searchNote: '', searchError: null,
        });
        rpc('search', { snapshotId: snapshotId, query: q, mode: m }, ac ? ac.signal : undefined).then(function (data) {
          if (disposed || seq !== searchSeq) return;
          const hits = data && Array.isArray(data.hits) ? data.hits.filter(function (x) { return x && x.fileId !== undefined && x.chunkId !== undefined; }).map(function (x) {
            return {
              chunkId: Number(x.chunkId), fileId: Number(x.fileId),
              project: String(x.project || ''), path: String(x.path || ''), fileName: String(x.fileName || x.path || ''),
              excerpt: x.excerpt === null || x.excerpt === undefined ? '' : String(x.excerpt),
            };
          }) : [];
          set({
            searchStatus: 'success',
            searchResults: hits,
            searchTerms: data && Array.isArray(data.terms) ? data.terms.map(String).filter(Boolean).slice(0, 24) : [],
            searchNote: data && typeof data.note === 'string' ? data.note : '',
            searchError: null,
          });
        }, function (err) {
          if (err && err.name === 'AbortError') return;
          if (disposed || seq !== searchSeq) return;
          set({
            searchStatus: 'error', searchResults: [], searchTerms: [], searchNote: '',
            searchError: err && err.message ? err.message : '检索失败，请重试。',
          });
        });
      }

      function submitSearch() {
        const q = String(state.searchInput || '').trim();
        if (!q || !state.snapshot) return;
        runSearch(q, state.searchMode);
      }
      function retrySearch() {
        const q = state.executed && state.executed.query ? state.executed.query : state.searchInput;
        const m = state.executed && state.executed.mode ? state.executed.mode : state.searchMode;
        runSearch(q, m);
      }
      function searchTopic(term) {
        const q = String(term || '').trim();
        if (!q || !state.snapshot) return;
        set({ searchInput: q, activeTab: 'search', jump: null, mobilePreview: false });
        runSearch(q, state.searchMode);
      }
      function retryWithKeyword() {
        const q = state.executed && state.executed.query ? state.executed.query : state.searchInput;
        if (!String(q || '').trim()) return;
        set({ searchMode: 'keyword' });
        runSearch(q, 'keyword');
      }
      function retryCurrentSearch() {
        if (state.executed) runSearch(state.executed.query, state.executed.mode);
        else submitSearch();
      }
      function jumpToHit(hit) {
        if (!state.snapshot || !hit) return;
        const targetId = Number(hit.fileId);
        const exists = state.snapshot.files.some(function (f) { return f.id === targetId; });
        if (!exists) {
          set({ searchStatus: 'error', searchError: '该结果对应的文件不在当前快照中，请点击“刷新”后重试。' });
          return;
        }
        const sameReady = state.detail && state.detail.fileId === targetId && (state.detail.status === 'ready' || state.detail.status === 'loading');
        set({
          activeTab: 'files',
          partitionFilter: '', pathFilter: null, fileQuery: '',
          selectedFileId: targetId,
          mobilePreview: true,
          detail: sameReady ? state.detail : null,
          jump: { fileId: targetId, chunkId: Number(hit.chunkId), terms: asArray(state.searchTerms).slice() },
        });
        if (!sameReady) loadDetail(targetId);
      }
      function backToSearch() {
        set({ activeTab: 'search', jump: null, mobilePreview: false });
      }

      function dispose() {
        if (disposed) return;
        disposed = true;
        cancelDetail();
        cancelSearch();
        listeners.clear();
        refreshPromise = null;
      }

      return {
        subscribe: subscribe, getState: getState, enter: enter, dispose: dispose, refresh: refresh,
        setTab: setTab, setPartition: setPartition, setFileQuery: setFileQuery, setFileSort: setFileSort,
        clearPathFilter: clearPathFilter, clearPartitionFilter: clearPartitionFilter, clearFileFilters: clearFileFilters,
        selectFile: selectFile, backToList: backToList, retryDetail: retryDetail,
        applyPartition: applyPartition, applyGroup: applyGroup,
        setSearchInput: setSearchInput, setSearchMode: setSearchMode, submitSearch: submitSearch,
        retrySearch: retrySearch, retryCurrentSearch: retryCurrentSearch, searchTopic: searchTopic,
        retryWithKeyword: retryWithKeyword, jumpToHit: jumpToHit, backToSearch: backToSearch,
      };
    }

    function Spinner() { return h('span', { className: 'kb-spinner', 'aria-hidden': 'true' }); }
    function ErrorBox(props) {
      return h('div', { className: 'kb-error-box', role: 'alert' },
        h('div', { className: 'kb-error-title' }, props.title || '出错了'),
        props.message ? h('div', { className: 'kb-error-msg' }, props.message) : null,
        props.onRetry ? h('button', { type: 'button', className: 'kb-btn', onClick: props.onRetry }, props.retryLabel || '重试') : null);
    }

    function OverviewPage(props) {
      const c = props.controller;
      const s = props.state;
      const snap = s.snapshot;
      const totals = snap.totals || {};
      const totalFiles = toNum(totals.files, snap.files.length);
      const totalChunks = toNum(totals.chunks);
      const totalParts = toNum(totals.partitions, snap.partitions.length);
      const partitions = asArray(snap.partitions);
      const topics = asArray(snap.topics);
      const groups = asArray(snap.pathGroups);
      const safeTotalChunks = totalChunks > 0 ? totalChunks : 0;
      return h('div', { className: 'kb-overview' },
        h('div', { className: 'kb-kpi-grid' },
          h('div', { className: 'kb-kpi-card' }, h('div', { className: 'kb-kpi-label' }, '总文件数'), h('div', { className: 'kb-kpi-value' }, fmtNum(totalFiles))),
          h('div', { className: 'kb-kpi-card' }, h('div', { className: 'kb-kpi-label' }, '总块数'), h('div', { className: 'kb-kpi-value' }, fmtNum(totalChunks))),
          h('div', { className: 'kb-kpi-card' }, h('div', { className: 'kb-kpi-label' }, '分区数'), h('div', { className: 'kb-kpi-value' }, fmtNum(totalParts)))
        ),
        h('section', { className: 'kb-section', 'aria-labelledby': 'kb-sec-partitions' },
          h('div', { className: 'kb-section-title', id: 'kb-sec-partitions' }, '分区分布'),
          h('div', { className: 'kb-panel' },
            partitions.length === 0 ? h('div', { className: 'kb-empty-inline' }, '暂无分区数据。') :
              h('div', { className: 'kb-part-list' }, partitions.map(function (p) {
                const share = safeTotalChunks > 0 ? (p.chunks / safeTotalChunks) * 100 : 0;
                const width = Math.max(0, Math.min(100, share));
                return h('button', {
                  type: 'button', key: p.name, className: 'kb-part-row ' + 'kb-c' + (((p.colorIndex || 0) % 10 + 10) % 10),
                  onClick: function () { c.applyPartition(p.name); },
                  'aria-label': '查看分区 ' + p.name + ' 的文件，共 ' + fmtNum(p.chunks) + ' 块，占 ' + share.toFixed(1) + '%',
                },
                  h('div', { className: 'kb-part-top' },
                    h('span', { className: 'kb-part-name' }, h('span', { className: 'kb-tone-dot', 'aria-hidden': 'true' }), p.name),
                    h('span', { className: 'kb-part-nums' }, fmtNum(p.files) + ' 个文件 · ' + fmtNum(p.chunks) + ' 块'),
                    h('span', { className: 'kb-part-share' }, share.toFixed(1) + '%')
                  ),
                  h('div', { className: 'kb-bar-track', 'aria-hidden': 'true' }, h('div', { className: 'kb-bar-fill', style: { width: width + '%' } }))
                );
              }))
          )
        ),
        h('section', { className: 'kb-section', 'aria-labelledby': 'kb-sec-topics' },
          h('div', { className: 'kb-section-title', id: 'kb-sec-topics' }, '主题词'),
          h('div', { className: 'kb-panel' },
            topics.length === 0 ? h('div', { className: 'kb-empty-inline' }, '暂无主题词。') :
              h('div', { className: 'kb-chips' }, topics.map(function (t) {
                return h('button', { type: 'button', key: t.term, className: 'kb-chip-btn', title: '命中 ' + fmtNum(t.files) + ' 个文件，点击检索', onClick: function () { c.searchTopic(t.term); } }, t.term);
              }))
          )
        ),
        h('section', { className: 'kb-section', 'aria-labelledby': 'kb-sec-groups' },
          h('div', { className: 'kb-section-title', id: 'kb-sec-groups' }, '路径分组'),
          h('div', { className: 'kb-panel' },
            groups.length === 0 ? h('div', { className: 'kb-empty-inline' }, '暂无路径分组。') :
              h('div', { className: 'kb-group-list' }, groups.map(function (g) {
                return h('button', {
                  type: 'button', key: g.project + '\u0000' + g.key, className: 'kb-group-row',
                  onClick: function () { c.applyGroup(g); }, title: '分区 ' + g.project + ' · 路径 ' + g.prefix,
                },
                  partitionBadge(snap, g.project, 'kb-group-badge'),
                  h('span', { className: 'kb-group-name' }, g.key),
                  h('span', { className: 'kb-group-prefix' }, g.prefix),
                  h('span', { className: 'kb-group-count' }, fmtNum(g.files) + ' 个文件 · ' + fmtNum(g.chunks) + ' 块')
                );
              }))
          )
        )
      );
    }

    function ChunkCard(props) {
      const chunk = props.chunk;
      const index = props.index;
      const target = props.target;
      const terms = props.terms;
      const numberLabel = chunk.chunkNo !== null && chunk.chunkNo !== undefined ? chunk.chunkNo : (index + 1);
      let content;
      if (chunk.missing) content = h('span', { className: 'kb-placeholder' }, '（该分块在当前快照中不可用）');
      else if (!chunk.body) content = h('span', { className: 'kb-placeholder' }, '（空正文）');
      else content = target ? highlightText(chunk.body, terms) : chunk.body;
      return h('article', {
        className: 'kb-chunk-card' + (target ? ' is-target' : ''),
        'data-kb-chunk-id': chunk.id,
        'aria-label': '块 ' + numberLabel,
      },
        h('div', { className: 'kb-chunk-head' },
          h('span', null, '块 ' + numberLabel),
          target ? h('span', { className: 'kb-target-flag' }, '检索命中') : null
        ),
        h('div', { className: 'kb-chunk-body' }, content)
      );
    }

    const CHUNK_PAGE_SIZE = 80;

    function ChunkPager(props) {
      const total = props.total;
      const start = props.start;
      const end = Math.min(start + CHUNK_PAGE_SIZE, total);
      if (total <= CHUNK_PAGE_SIZE) return null;
      const lastStart = Math.max(0, (Math.ceil(total / CHUNK_PAGE_SIZE) - 1) * CHUNK_PAGE_SIZE);
      const goTo = props.onChange;
      return h('div', { className: 'kb-chunk-pager', role: 'navigation', 'aria-label': '分块翻页' },
        h('button', { type: 'button', className: 'kb-btn', disabled: start <= 0, onClick: function () { goTo(0); } }, '首页'),
        h('button', { type: 'button', className: 'kb-btn', disabled: start <= 0, onClick: function () { goTo(Math.max(0, start - CHUNK_PAGE_SIZE)); } }, '上一页'),
        h('span', { className: 'kb-chunk-pager-label', 'aria-live': 'polite' }, '第 ' + fmtNum(start + 1) + '–' + fmtNum(end) + ' 块 / 共 ' + fmtNum(total) + ' 块'),
        h('button', { type: 'button', className: 'kb-btn', disabled: end >= total, onClick: function () { goTo(start + CHUNK_PAGE_SIZE); } }, '下一页'),
        h('button', { type: 'button', className: 'kb-btn', disabled: end >= total, onClick: function () { goTo(lastStart); } }, '末页')
      );
    }

    function ChunkList(props) {
      const chunks = props.chunks;
      const total = chunks.length;
      const targetIndex = props.jump ? chunks.findIndex(function (c) { return c.id === props.jump.chunkId; }) : -1;
      const initialStart = targetIndex >= 0 ? Math.floor(targetIndex / CHUNK_PAGE_SIZE) * CHUNK_PAGE_SIZE : 0;
      const [start, setStart] = React.useState(initialStart);
      const listRef = React.useRef(null);
      const lastStart = Math.max(0, (Math.ceil(total / CHUNK_PAGE_SIZE) - 1) * CHUNK_PAGE_SIZE);
      const safeStart = Math.min(Math.max(0, start), lastStart);
      const end = Math.min(safeStart + CHUNK_PAGE_SIZE, total);
      const visible = chunks.slice(safeStart, end);
      function changePage(next) {
        const bounded = Math.min(Math.max(0, next), lastStart);
        setStart(bounded);
        const list = listRef.current;
        if (list && typeof list.closest === 'function') {
          const pane = list.closest('.kb-preview-pane');
          if (pane && typeof list.getBoundingClientRect === 'function') {
            pane.scrollTop += list.getBoundingClientRect().top - pane.getBoundingClientRect().top;
          }
        }
      }
      return h('div', { className: 'kb-chunk-list', id: 'kb-chunk-list-top', ref: listRef },
        h(ChunkPager, { total: total, start: safeStart, onChange: changePage }),
        visible.map(function (chunk, i) {
          return h(ChunkCard, {
            key: chunk.id !== undefined ? chunk.id : 'c-' + (safeStart + i),
            chunk: chunk, index: safeStart + i,
            target: !!(props.jump && props.jump.chunkId === chunk.id && props.selectedId === props.jump.fileId),
            terms: props.jump ? props.jump.terms : [],
          });
        }),
        h(ChunkPager, { total: total, start: safeStart, onChange: changePage })
      );
    }

    function PreviewPane(props) {
      const c = props.controller;
      const s = props.state;
      const snap = s.snapshot;
      const selected = s.selectedFileId === null ? null : snap.files.find(function (f) { return f.id === s.selectedFileId; });
      const detail = s.detail && selected && s.detail.fileId === selected.id ? s.detail : null;
      const jump = s.jump && selected && s.jump.fileId === selected.id ? s.jump : null;
      return h('section', { className: 'kb-preview-pane', 'aria-label': '文件预览', ref: props.previewRef },
        h('button', { type: 'button', className: 'kb-btn kb-mobile-back', onClick: function () { c.backToList(); } }, '← 返回文件列表'),
        jump ? h('div', { className: 'kb-preview-actions' },
          h('button', { type: 'button', className: 'kb-btn kb-back-results', onClick: function () { c.backToSearch(); } }, '← 返回检索结果')
        ) : null,
        !selected ? h('div', { className: 'kb-empty' },
          h('div', { className: 'kb-empty-title' }, snap.files.length === 0 ? '知识库为空' : '请选择左侧文件'),
          h('div', { className: 'kb-empty-text' }, snap.files.length === 0 ? '知识库中还没有可浏览的文件分块。' : '选择文件后，这里会按分块顺序显示内容。')
        ) : h(React.Fragment, null,
          h('header', { className: 'kb-file-header' },
            h('h2', { className: 'kb-file-title' }, selected.name),
            h('div', { className: 'kb-file-header-meta' },
              partitionBadge(snap, selected.project),
              h('span', { className: 'kb-file-chunk-count' }, fmtNum(selected.chunks) + ' 块')
            ),
            h('div', { className: 'kb-file-fullpath' }, selected.path)
          ),
          !detail || detail.status === 'loading' ? h('div', { className: 'kb-loading', role: 'status' }, h(Spinner), '正在加载分块…')
            : detail.status === 'error' ? h(ErrorBox, { title: '分块读取失败', message: detail.error, onRetry: function () { c.retryDetail(); } })
              : detail.chunks.length === 0 ? h('div', { className: 'kb-empty-inline' }, '该文件暂无分块。')
                : h(ChunkList, {
                  key: selected.id + ':' + (jump ? String(jump.chunkId) : 'none'),
                  chunks: detail.chunks, jump: jump, selectedId: selected.id,
                })
        )
      );
    }

    function FilesPage(props) {
      const c = props.controller;
      const s = props.state;
      const snap = s.snapshot;
      const files = filterAndSortFiles(snap, s.partitionFilter, s.fileQuery, s.fileSort, s.pathFilter);
      const totalFiles = snap.files.length;
      const partitions = asArray(snap.partitions);
      const hasFilters = !!(s.partitionFilter || s.pathFilter || String(s.fileQuery || '').trim());
      const selectedId = s.selectedFileId;
      const listId = 'kb-file-list';
      function onListKeyDown(e) {
        if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp' && e.key !== 'Home' && e.key !== 'End') return;
        if (!files.length) return;
        e.preventDefault();
        let idx = files.findIndex(function (f) { return f.id === selectedId; });
        if (e.key === 'ArrowDown') idx = idx < 0 ? 0 : Math.min(files.length - 1, idx + 1);
        else if (e.key === 'ArrowUp') idx = idx < 0 ? files.length - 1 : Math.max(0, idx - 1);
        else if (e.key === 'Home') idx = 0;
        else if (e.key === 'End') idx = files.length - 1;
        const next = files[idx];
        if (!next) return;
        c.selectFile(next.id);
        const el = typeof document !== 'undefined' ? document.getElementById('kb-file-' + next.id) : null;
        if (el && typeof el.scrollIntoView === 'function') el.scrollIntoView({ block: 'nearest' });
      }
      return h('div', { className: 'kb-files' + (s.mobilePreview ? ' kb-mobile-preview-open' : '') },
        h('div', { className: 'kb-list-pane' },
          h('div', { className: 'kb-list-controls' },
            h('div', { className: 'kb-control-row' },
              h('label', { className: 'kb-control-label', htmlFor: 'kb-partition-select' }, '分区'),
              h('select', {
                id: 'kb-partition-select', className: 'kb-select kb-partition-select', 'aria-label': '分区',
                value: s.partitionFilter, onChange: function (e) { c.setPartition(e.target.value); },
              },
                h('option', { value: '' }, '全部分区'),
                partitions.map(function (p) { return h('option', { key: p.name, value: p.name }, p.name + '（' + fmtNum(p.chunks) + ' 块）'); })
              )
            ),
            h('input', {
              type: 'search', className: 'kb-filter-input', 'aria-label': '筛选文件名或路径',
              placeholder: '筛选文件名或路径…', value: s.fileQuery, spellCheck: false, autoComplete: 'off',
              onChange: function (e) { c.setFileQuery(e.target.value); },
            }),
            h('div', { className: 'kb-control-row' },
              h('label', { className: 'kb-control-label', htmlFor: 'kb-sort-select' }, '排序'),
              h('select', {
                id: 'kb-sort-select', className: 'kb-select kb-sort-select', 'aria-label': '排序',
                value: s.fileSort, onChange: function (e) { c.setFileSort(e.target.value); },
              }, Object.keys(SORT_LABELS).map(function (k) { return h('option', { key: k, value: k }, SORT_LABELS[k]); }))
            ),
            hasFilters ? h('div', { className: 'kb-active-filters', 'aria-label': '已启用的筛选条件' },
              s.partitionFilter ? h('span', { className: 'kb-filter-chip' },
                h('span', { className: 'kb-filter-chip-text', title: '分区：' + s.partitionFilter }, '分区：' + s.partitionFilter),
                h('button', { type: 'button', className: 'kb-chip-remove', 'aria-label': '移除分区筛选', title: '移除分区筛选', onClick: function () { c.clearPartitionFilter(); } }, '×')
              ) : null,
              s.pathFilter ? h('span', { className: 'kb-filter-chip' },
                h('span', { className: 'kb-filter-chip-text', title: '路径：' + s.pathFilter.prefix }, '路径：' + s.pathFilter.prefix),
                h('button', { type: 'button', className: 'kb-chip-remove', 'aria-label': '移除路径前缀筛选', title: '移除路径前缀筛选', onClick: function () { c.clearPathFilter(); } }, '×')
              ) : null
            ) : null,
            h('div', { className: 'kb-count', 'aria-live': 'polite' }, '显示 ' + fmtNum(files.length) + ' / ' + fmtNum(totalFiles) + ' 个文件')
          ),
          h('div', {
            className: 'kb-file-list', id: listId, role: 'listbox', 'aria-label': '文件列表', tabIndex: 0,
            onKeyDown: onListKeyDown,
          },
            files.length === 0 ? h('div', { className: 'kb-empty' },
              h('div', { className: 'kb-empty-title' }, totalFiles === 0 ? '知识库为空' : '没有匹配的文件'),
              h('div', { className: 'kb-empty-text' }, totalFiles === 0 ? '库中还没有文件分块可供浏览。' : '当前筛选条件下没有文件，请调整或清除筛选。'),
              hasFilters ? h('button', { type: 'button', className: 'kb-btn', onClick: function () { c.clearFileFilters(); } }, '清除筛选') : null
            ) : files.map(function (f) {
              const selected = f.id === selectedId;
              return h('div', {
                key: f.id, id: 'kb-file-' + f.id, role: 'option', 'aria-selected': selected,
                className: 'kb-file-item' + (selected ? ' is-selected' : ''),
                onClick: function () { c.selectFile(f.id); }, title: f.path,
              },
                h('div', { className: 'kb-file-item-top' },
                  h('span', { className: 'kb-file-name' }, f.name),
                  partitionBadge(snap, f.project)
                ),
                h('div', { className: 'kb-file-path' }, f.path),
                h('div', { className: 'kb-file-meta' }, h('span', null, fmtNum(f.chunks) + ' 块'))
              );
            })
          )
        ),
        h(PreviewPane, { controller: c, state: s, previewRef: props.previewRef })
      );
    }

    function SearchPage(props) {
      const c = props.controller;
      const s = props.state;
      const snap = s.snapshot;
      const loading = s.searchStatus === 'loading';
      const canSearch = !!String(s.searchInput || '').trim() && !!snap;
      const topics = asArray(snap.topics);
      return h('div', { className: 'kb-search-page' },
        h('form', { className: 'kb-search-form', role: 'search', onSubmit: function (e) { e.preventDefault(); c.submitSearch(); } },
          h('input', {
            type: 'search', className: 'kb-search-input', 'aria-label': '搜索知识库', placeholder: '搜索知识库…（Enter 检索）',
            value: s.searchInput, onChange: function (e) { c.setSearchInput(e.target.value); }, autoComplete: 'off', spellCheck: false,
          }),
          h('select', {
            className: 'kb-select kb-mode-select', 'aria-label': '检索模式', value: s.searchMode,
            onChange: function (e) { c.setSearchMode(e.target.value); },
          }, Object.keys(MODE_LABELS).map(function (k) { return h('option', { key: k, value: k }, MODE_LABELS[k]); })),
          h('button', { type: 'submit', className: 'kb-btn kb-btn-primary kb-search-btn', disabled: !canSearch }, '检索')
        ),
        loading ? h('div', { className: 'kb-loading kb-search-loading', role: 'status', 'aria-live': 'polite' }, h(Spinner), '正在检索…') : null,
        s.searchStatus === 'idle' ? h('div', { className: 'kb-search-idle' },
          h('div', { className: 'kb-idle-title' }, '检索知识库'),
          h('div', { className: 'kb-idle-text' }, '输入关键词或一句话，检索库内文档分块。可按空格分词，支持混合、关键词、语义三种模式。'),
          topics.length > 0 ? h('div', { className: 'kb-idle-topics' },
            h('div', { className: 'kb-idle-topics-label' }, '试试这些主题词：'),
            h('div', { className: 'kb-chips' }, topics.map(function (t) {
              return h('button', { type: 'button', key: t.term, className: 'kb-chip-btn', title: '点击填入并检索', onClick: function () { c.searchTopic(t.term); } }, t.term);
            }))
          ) : null
        ) : null,
        s.searchStatus === 'error' ? h('div', { className: 'kb-search-error' },
          h(ErrorBox, { title: '检索失败', message: s.searchError, onRetry: function () { c.retrySearch(); } })
        ) : null,
        s.searchStatus === 'success' ? (
          s.searchResults.length === 0 ? h('div', { className: 'kb-search-empty', role: 'status' },
            h('div', { className: 'kb-empty-title' }, '没有找到相关结果'),
            h('div', { className: 'kb-empty-text' }, '可以尝试更换关键词、缩短查询，或切换到「关键词」模式后重试。'),
            s.executed && s.executed.mode !== 'keyword' ? h('button', { type: 'button', className: 'kb-btn', onClick: function () { c.retryWithKeyword(); } }, '用关键词模式重试') : null
          ) : h('div', { className: 'kb-results' },
            h('div', { className: 'kb-results-head', role: 'status' },
              h('strong', null, '找到 ' + s.searchResults.length + ' 条结果'),
              s.searchNote ? h('span', { className: 'kb-search-note' }, s.searchNote) : null
            ),
            s.searchResults.map(function (hit, i) {
              return h('button', {
                type: 'button', key: String(hit.chunkId) + '-' + i, className: 'kb-result-item',
                onClick: function () { c.jumpToHit(hit); }, title: '查看该命中所在的文件分块',
              },
                h('div', { className: 'kb-result-top' },
                  h('span', { className: 'kb-result-name' }, hit.fileName),
                  partitionBadge(snap, hit.project)
                ),
                h('div', { className: 'kb-result-path' }, hit.path),
                h('div', { className: 'kb-result-excerpt' }, highlightText(hit.excerpt, s.searchTerms))
              );
            })
          )
        ) : null
      );
    }

    function KbView(props) {
      const controller = props.kbController;
      const kbSessionId = props.kbSessionId;
      const state = React.useSyncExternalStore(controller.subscribe, controller.getState, controller.getState);
      const previewRef = React.useRef(null);
      const rootRef = React.useRef(null);
      React.useEffect(function () { controller.enter(); }, [controller]);
      React.useLayoutEffect(function () {
        if (typeof composerSuppressorFactory !== 'function') return undefined;
        let dispose = null;
        try { dispose = composerSuppressorFactory(kbSessionId); } catch (e) { dispose = null; }
        return function () {
          if (typeof dispose === 'function') { try { dispose(); } catch (e) { /* ignore */ } }
        };
      }, [kbSessionId]);
      React.useLayoutEffect(function () {
        const root = rootRef.current;
        if (!root || typeof root.closest !== 'function') return;
        const outer = root.closest('[data-conversation-scroll]');
        if (outer) outer.scrollTop = 0;
      }, []);
      const jump = state.jump;
      const detail = state.detail;
      React.useEffect(function () {
        if (state.activeTab !== 'files' || !jump) return;
        if (!detail || detail.status !== 'ready' || detail.fileId !== jump.fileId) return;
        const pane = previewRef.current;
        if (!pane || typeof pane.querySelector !== 'function') return;
        const target = pane.querySelector('[data-kb-chunk-id="' + String(jump.chunkId) + '"]');
        if (target && typeof target.getBoundingClientRect === 'function') {
          const targetRect = target.getBoundingClientRect();
          const paneRect = pane.getBoundingClientRect();
          pane.scrollTop += (targetRect.top - paneRect.top) - Math.max(0, (pane.clientHeight - targetRect.height) / 2);
        }
      }, [state.activeTab, jump, detail]);
      const hasSnap = !!state.snapshot;
      const updatedText = state.refreshing ? '刷新中…' : (state.updatedAt ? '更新于 ' + fmtTime(state.updatedAt) : '');
      let body;
      if (!hasSnap) {
        if (state.snapshotStatus === 'error') {
          body = h('div', { className: 'kb-page-center' },
            h(ErrorBox, { title: '读取知识库失败', message: state.snapshotError, onRetry: function () { controller.refresh(); }, retryLabel: '重试' })
          );
        } else {
          body = h('div', { className: 'kb-page-center', role: 'status' }, h('div', { className: 'kb-loading' }, h(Spinner), '正在读取知识库…'));
        }
      } else {
        body = state.activeTab === 'overview' ? h(OverviewPage, { controller: controller, state: state })
          : state.activeTab === 'files' ? h(FilesPage, { controller: controller, state: state, previewRef: previewRef })
            : h(SearchPage, { controller: controller, state: state });
      }
      return h('div', { className: 'kb-root', 'data-kb-view': 'dsh-local-kb-host', 'data-conversation-composer-overlay': '', ref: rootRef },
        h('header', { className: 'kb-header' },
          h('div', { className: 'kb-title-group' },
            h('span', { className: 'kb-title' }, '知识库'),
            h('span', { className: 'kb-readonly-badge' }, '只读')
          ),
          h('div', { className: 'kb-header-right' },
            h('span', { className: 'kb-updated', 'aria-live': 'polite' }, updatedText),
            h('button', { type: 'button', className: 'kb-btn kb-refresh-btn', onClick: function () { controller.refresh(); }, disabled: state.refreshing, 'aria-busy': state.refreshing ? 'true' : 'false', title: '重新读取知识库并重跑当前检索' }, '刷新')
          )
        ),
        h('div', { className: 'kb-subtabs', role: 'tablist', 'aria-label': '知识库页面' },
          [['overview', '总览'], ['files', '文件'], ['search', '检索']].map(function (entry) {
            const key = entry[0];
            const selected = state.activeTab === key;
            return h('button', {
              type: 'button', key: key, id: 'kb-tab-' + key, role: 'tab', 'aria-selected': selected,
              'aria-controls': 'kb-tabpanel', tabIndex: selected ? 0 : -1,
              className: 'kb-subtab' + (selected ? ' is-active' : ''),
              onClick: function () { controller.setTab(key); },
              onKeyDown: function (e) {
                if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
                e.preventDefault();
                const order = ['overview', 'files', 'search'];
                const idx = order.indexOf(key);
                const next = order[(idx + (e.key === 'ArrowRight' ? 1 : order.length - 1)) % order.length];
                controller.setTab(next);
                const el = typeof document !== 'undefined' ? document.getElementById('kb-tab-' + next) : null;
                if (el && typeof el.focus === 'function') el.focus();
              },
            }, entry[1]);
          })
        ),
        state.refreshError && hasSnap ? h('div', { className: 'kb-banner-error', role: 'alert' },
          h('span', { className: 'kb-banner-text' }, '刷新失败：' + state.refreshError + ' 已保留上次数据。'),
          h('button', { type: 'button', className: 'kb-btn', onClick: function () { controller.refresh(); } }, '重试')
        ) : null,
        h('div', { className: 'kb-content', id: 'kb-tabpanel', role: 'tabpanel', 'aria-labelledby': 'kb-tab-' + state.activeTab }, body)
      );
    }

    const CSS = [
      '.kb-root{--kb-bg:var(--dsw-alias-bg-base,#ffffff);--kb-surface:var(--dsw-alias-bg-layer-1,var(--dsw-alias-bg-base,#f7f7f8));--kb-surface-2:var(--dsw-alias-bg-layer-2,var(--dsw-alias-bg-layer-1,#f0f1f3));--kb-border:var(--dsw-alias-border-l1,rgba(127,127,127,.24));--kb-border-strong:var(--dsw-alias-border-l2,rgba(127,127,127,.42));--kb-text:var(--dsw-alias-label-primary,#1f2328);--kb-text-2:var(--dsw-alias-label-secondary,#5c6470);--kb-text-3:var(--dsw-alias-label-tertiary,var(--dsw-alias-label-secondary,#7b8490));--kb-accent:var(--dsw-alias-brand-primary,#2563eb);--kb-accent-text:#ffffff;--kb-danger:var(--dsw-alias-state-error-primary,#dc2626);color:var(--kb-text);background:var(--kb-bg);font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","Microsoft YaHei UI","Microsoft YaHei","PingFang SC","Noto Sans CJK SC",sans-serif;font-size:13px;line-height:1.55;box-sizing:border-box;height:100%;width:100%;min-height:0;min-width:0;display:flex;flex-direction:column;overflow:hidden;text-align:left;}',
      '.kb-root *{box-sizing:border-box;}',
      '.kb-root button,.kb-root input,.kb-root select{font:inherit;color:inherit;}',
      '.kb-root :focus-visible{outline:2px solid var(--kb-accent);outline-offset:2px;}',
      '.kb-root mark{background:rgba(250,204,21,.38);background:color-mix(in srgb,#fbbf24 38%,transparent);color:inherit;padding:0 2px;border-radius:3px;box-shadow:inset 0 -1px 0 rgba(217,119,6,.6);font-weight:600;}',
      '.kb-header{flex:0 0 auto;display:flex;align-items:center;justify-content:space-between;gap:16px;padding:14px 22px 9px;background:var(--kb-surface);}',
      '.kb-title-group{display:flex;align-items:center;gap:9px;min-width:0;}',
      '.kb-title{font-size:17px;font-weight:700;letter-spacing:.01em;line-height:1.3;color:var(--kb-text);}',
      '.kb-readonly-badge{display:inline-flex;align-items:center;padding:1px 8px;border-radius:999px;font-size:11px;font-weight:600;line-height:18px;color:var(--kb-text-2);background:var(--kb-surface-2);border:1px solid var(--kb-border);white-space:nowrap;}',
      '.kb-header-right{display:flex;align-items:center;gap:10px;min-width:0;}',
      '.kb-updated{font-size:11px;color:var(--kb-text-2);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:46vw;}',
      '.kb-btn{display:inline-flex;align-items:center;justify-content:center;gap:6px;height:30px;padding:0 12px;border-radius:7px;border:1px solid var(--kb-border);background:var(--kb-surface);color:var(--kb-text);cursor:pointer;font-weight:500;font-size:12px;line-height:1;white-space:nowrap;transition:background-color .12s ease,border-color .12s ease;}',
      '.kb-btn:hover:not(:disabled){background:var(--kb-surface-2);border-color:var(--kb-border-strong);}',
      '.kb-btn:disabled{opacity:.5;cursor:not-allowed;}',
      '.kb-root .kb-btn-primary{background:var(--kb-accent);border-color:var(--kb-accent);color:var(--kb-accent-text);}',
      '.kb-root .kb-btn-primary:hover:not(:disabled){background:var(--kb-accent);border-color:var(--kb-accent);opacity:.9;}',
      '.kb-subtabs{flex:0 0 auto;display:flex;align-items:flex-end;gap:2px;padding:0 22px;background:var(--kb-surface);border-bottom:1px solid var(--kb-border);}',
      '.kb-subtab{appearance:none;border:none;border-bottom:2px solid transparent;background:transparent;padding:8px 14px 9px;margin-bottom:-1px;cursor:pointer;color:var(--kb-text-2);font-weight:500;font-size:13px;border-radius:6px 6px 0 0;line-height:1.4;}',
      '.kb-subtab:hover{background:var(--kb-surface-2);color:var(--kb-text);}',
      '.kb-subtab.is-active{color:var(--kb-text);border-bottom-color:var(--kb-accent);font-weight:650;}',
      '.kb-content{flex:1 1 auto;min-height:0;min-width:0;display:flex;flex-direction:column;overflow:hidden;}',
      '.kb-banner-error{flex:0 0 auto;display:flex;align-items:center;justify-content:space-between;gap:10px;padding:8px 22px;font-size:12px;color:var(--kb-danger);background:rgba(220,38,38,.08);background:color-mix(in srgb,var(--kb-danger) 9%,transparent);border-bottom:1px solid rgba(220,38,38,.25);border-bottom-color:color-mix(in srgb,var(--kb-danger) 28%,transparent);}',
      '.kb-banner-text{min-width:0;overflow-wrap:anywhere;}',
      '.kb-page-center{flex:1 1 auto;min-height:0;display:flex;align-items:center;justify-content:center;padding:24px;}',
      '.kb-loading{display:flex;align-items:center;gap:8px;color:var(--kb-text-2);font-size:12px;}',
      '.kb-page-center .kb-loading{padding:22px 26px;border:1px dashed var(--kb-border-strong);border-radius:var(--kb-radius);background:var(--kb-surface);}',
      '.kb-spinner{width:15px;height:15px;border:2px solid var(--kb-border-strong);border-top-color:var(--kb-accent);border-radius:50%;display:inline-block;flex:0 0 auto;animation:kb-spin .8s linear infinite;}',
      '@keyframes kb-spin{to{transform:rotate(360deg);}}',
      '@media (prefers-reduced-motion:reduce){.kb-spinner{animation:none;}}',
      '.kb-error-box{display:flex;flex-direction:column;align-items:flex-start;gap:8px;max-width:620px;padding:16px 18px;border:1px solid rgba(220,38,38,.35);border-color:color-mix(in srgb,var(--kb-danger) 35%,transparent);border-radius:var(--kb-radius);background:rgba(220,38,38,.06);background:color-mix(in srgb,var(--kb-danger) 7%,transparent);}',
      '.kb-error-title{font-weight:650;color:var(--kb-danger);font-size:13px;}',
      '.kb-error-msg{color:var(--kb-text);font-size:12px;line-height:1.6;overflow-wrap:anywhere;white-space:pre-wrap;}',
      '.kb-empty{padding:26px 16px;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:8px;text-align:center;color:var(--kb-text-2);min-height:140px;}',
      '.kb-empty-title{font-weight:650;color:var(--kb-text);font-size:13px;}',
      '.kb-empty-text{font-size:12px;max-width:36em;line-height:1.65;}',
      '.kb-empty-inline{padding:4px 0;color:var(--kb-text-2);font-size:12px;}',
      '.kb-overview{flex:1 1 auto;min-height:0;overflow-y:auto;padding:18px 22px 30px;display:flex;flex-direction:column;gap:20px;}',
      '.kb-kpi-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;}',
      '.kb-kpi-card{background:var(--kb-surface);border:1px solid var(--kb-border);border-radius:var(--kb-radius);padding:14px 16px;min-width:0;}',
      '.kb-kpi-label{font-size:12px;color:var(--kb-text-2);margin-bottom:4px;}',
      '.kb-kpi-value{font-size:26px;font-weight:700;letter-spacing:-.01em;line-height:1.25;color:var(--kb-text);font-variant-numeric:tabular-nums;overflow-wrap:anywhere;}',
      '.kb-section{display:flex;flex-direction:column;gap:9px;min-width:0;}',
      '.kb-section-title{font-size:13px;font-weight:650;color:var(--kb-text);}',
      '.kb-panel{background:var(--kb-surface);border:1px solid var(--kb-border);border-radius:var(--kb-radius);padding:12px 14px;min-width:0;}',
      '.kb-part-list{display:flex;flex-direction:column;gap:4px;}',
      '.kb-part-row{display:flex;flex-direction:column;gap:7px;width:100%;text-align:left;padding:8px 10px;border:1px solid transparent;border-radius:8px;background:transparent;cursor:pointer;}',
      '.kb-part-row:hover{background:var(--kb-surface-2);border-color:var(--kb-border);}',
      '.kb-part-top{display:flex;align-items:center;gap:10px;min-width:0;flex-wrap:wrap;}',
      '.kb-part-name{display:inline-flex;align-items:center;gap:7px;font-weight:650;font-size:13px;min-width:0;overflow-wrap:anywhere;}',
      '.kb-part-nums{font-size:12px;color:var(--kb-text-2);white-space:nowrap;}',
      '.kb-part-share{margin-left:auto;font-size:12px;color:var(--kb-text-2);font-variant-numeric:tabular-nums;white-space:nowrap;}',
      '.kb-bar-track{height:8px;width:100%;border-radius:999px;background:var(--kb-surface-2);overflow:hidden;}',
      '.kb-bar-fill{height:100%;border-radius:999px;background:var(--kb-hue,#64748b);min-width:2px;}',
      '.kb-c0{--kb-hue:#0d9488;}.kb-c1{--kb-hue:#2563eb;}.kb-c2{--kb-hue:#7c3aed;}.kb-c3{--kb-hue:#d97706;}.kb-c4{--kb-hue:#db2777;}.kb-c5{--kb-hue:#16a34a;}.kb-c6{--kb-hue:#0891b2;}.kb-c7{--kb-hue:#ea580c;}.kb-c8{--kb-hue:#4f46e5;}.kb-c9{--kb-hue:#65a30d;}',
      '.kb-tone-dot{display:inline-block;width:7px;height:7px;border-radius:50%;background:var(--kb-hue,#64748b);flex:0 0 auto;}',
      '.kb-tone{display:inline-flex;align-items:center;gap:5px;padding:1px 8px;border-radius:999px;font-size:11px;font-weight:600;line-height:18px;white-space:nowrap;background:rgba(127,127,127,.1);background:color-mix(in srgb,var(--kb-hue,#64748b) 14%,transparent);border:1px solid var(--kb-hue,#64748b);border-color:color-mix(in srgb,var(--kb-hue,#64748b) 38%,transparent);color:var(--kb-text);flex:0 0 auto;max-width:100%;overflow:hidden;text-overflow:ellipsis;}',
      '.kb-chips{display:flex;flex-wrap:wrap;gap:8px;}',
      '.kb-chip-btn{appearance:none;border:1px solid var(--kb-border);background:var(--kb-bg);color:var(--kb-text);border-radius:999px;padding:3px 12px;font-size:12px;line-height:1.6;cursor:pointer;max-width:100%;overflow-wrap:anywhere;text-align:left;}',
      '.kb-chip-btn:hover{border-color:var(--kb-accent);color:var(--kb-accent);background:var(--kb-surface-2);}',
      '.kb-group-list{display:flex;flex-direction:column;gap:6px;}',
      '.kb-group-row{display:flex;align-items:center;gap:10px;width:100%;text-align:left;padding:8px 10px;border:1px solid var(--kb-border);border-radius:8px;background:var(--kb-bg);cursor:pointer;min-width:0;}',
      '.kb-group-row:hover{border-color:var(--kb-accent);background:var(--kb-surface-2);}',
      '.kb-group-badge{flex:0 0 auto;}',
      '.kb-group-name{font-weight:650;font-size:12px;white-space:nowrap;flex:0 0 auto;max-width:40%;overflow:hidden;text-overflow:ellipsis;}',
      '.kb-group-prefix{font-size:11px;color:var(--kb-text-2);flex:1 1 auto;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-family:ui-monospace,SFMono-Regular,Consolas,monospace;}',
      '.kb-group-count{font-size:11px;color:var(--kb-text-2);white-space:nowrap;flex:0 0 auto;margin-left:auto;}',
      '.kb-files{flex:1 1 auto;min-height:0;min-width:0;display:flex;overflow:hidden;}',
      '.kb-list-pane{flex:0 0 35%;width:35%;min-width:268px;max-width:460px;min-height:0;display:flex;flex-direction:column;border-right:1px solid var(--kb-border);background:var(--kb-surface);overflow:hidden;}',
      '.kb-list-controls{flex:0 0 auto;display:flex;flex-direction:column;gap:7px;padding:11px 12px 9px;border-bottom:1px solid var(--kb-border);background:var(--kb-surface);min-width:0;}',
      '.kb-control-row{display:flex;align-items:center;gap:7px;min-width:0;}',
      '.kb-control-label{font-size:11px;color:var(--kb-text-2);white-space:nowrap;flex:0 0 auto;}',
      '.kb-select{height:30px;min-width:0;border:1px solid var(--kb-border);border-radius:7px;background:var(--kb-bg);color:var(--kb-text);padding:0 7px;cursor:pointer;}',
      '.kb-partition-select{flex:1 1 auto;min-width:0;max-width:100%;}',
      '.kb-sort-select{flex:1 1 auto;min-width:0;}',
      '.kb-filter-input{width:100%;min-width:0;height:30px;border:1px solid var(--kb-border);border-radius:7px;background:var(--kb-bg);padding:0 9px;font-size:12px;}',
      '.kb-filter-input::placeholder{color:var(--kb-text-3);}',
      '.kb-active-filters{display:flex;flex-wrap:wrap;gap:6px;min-width:0;}',
      '.kb-filter-chip{display:inline-flex;align-items:center;gap:2px;max-width:100%;min-width:0;background:var(--kb-surface-2);border:1px solid var(--kb-border);border-radius:999px;padding:1px 3px 1px 9px;font-size:11px;color:var(--kb-text-2);line-height:18px;}',
      '.kb-filter-chip-text{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:240px;}',
      '.kb-chip-remove{appearance:none;border:none;background:transparent;cursor:pointer;padding:0 5px;border-radius:999px;line-height:18px;font-size:13px;color:var(--kb-text-2);flex:0 0 auto;}',
      '.kb-chip-remove:hover{background:rgba(127,127,127,.18);color:var(--kb-text);}',
      '.kb-count{font-size:11px;color:var(--kb-text-2);font-variant-numeric:tabular-nums;overflow-wrap:anywhere;}',
      '.kb-file-list{flex:1 1 auto;min-height:0;overflow-y:auto;padding:6px;display:flex;flex-direction:column;gap:2px;}',
      '.kb-file-item{flex:0 0 auto;padding:8px 10px;border-radius:8px;border:1px solid transparent;cursor:pointer;background:transparent;min-width:0;}',
      '.kb-file-item:hover{background:var(--kb-surface-2);}',
      '.kb-file-item.is-selected{background:rgba(37,99,235,.1);background:color-mix(in srgb,var(--kb-accent) 12%,transparent);border-color:var(--kb-border);border-color:color-mix(in srgb,var(--kb-accent) 38%,transparent);}',
      '.kb-file-item-top{display:flex;align-items:center;gap:7px;min-width:0;}',
      '.kb-file-name{font-weight:650;font-size:12px;flex:1 1 auto;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}',
      '.kb-file-path{font-size:11px;color:var(--kb-text-2);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;margin-top:2px;font-family:ui-monospace,SFMono-Regular,Consolas,monospace;}',
      '.kb-file-meta{font-size:11px;color:var(--kb-text-3);margin-top:3px;font-variant-numeric:tabular-nums;}',
      '.kb-preview-pane{flex:1 1 65%;min-width:0;min-height:0;overflow-y:auto;padding:16px 20px 30px;background:var(--kb-bg);}',
      '.kb-mobile-back{display:none;}',
      '.kb-preview-actions{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:10px;}',
      '.kb-file-header{padding-bottom:11px;margin-bottom:14px;border-bottom:1px solid var(--kb-border);min-width:0;}',
      '.kb-file-title{margin:0;font-size:18px;font-weight:700;line-height:1.35;overflow-wrap:anywhere;word-break:break-word;color:var(--kb-text);}',
      '.kb-file-header-meta{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-top:8px;}',
      '.kb-file-chunk-count{font-size:12px;color:var(--kb-text-2);font-variant-numeric:tabular-nums;}',
      '.kb-file-fullpath{margin-top:6px;font-size:11px;line-height:1.6;color:var(--kb-text-2);overflow-wrap:anywhere;word-break:break-word;font-family:ui-monospace,SFMono-Regular,Consolas,monospace;}',
      '.kb-chunk-list{display:flex;flex-direction:column;gap:12px;}',
      '.kb-chunk-pager{display:flex;align-items:center;gap:6px;flex-wrap:wrap;padding:2px 0;}',
      '.kb-chunk-pager .kb-btn{padding:4px 10px;font-size:12px;}',
      '.kb-chunk-pager .kb-btn:disabled{opacity:.45;cursor:default;}',
      '.kb-chunk-pager-label{font-size:12px;color:var(--kb-text-2);font-variant-numeric:tabular-nums;}',
      '.kb-chunk-card{background:var(--kb-surface);border:1px solid var(--kb-border);border-radius:var(--kb-radius);overflow:hidden;scroll-margin-top:12px;}',
      '.kb-chunk-card.is-target{border-color:var(--kb-accent);box-shadow:0 0 0 1px var(--kb-accent),0 6px 18px rgba(37,99,235,.14);}',
      '.kb-chunk-head{display:flex;align-items:center;justify-content:space-between;gap:10px;padding:5px 12px;background:var(--kb-surface-2);border-bottom:1px solid var(--kb-border);font-size:11px;font-weight:600;color:var(--kb-text-2);}',
      '.kb-target-flag{color:var(--kb-accent);font-weight:650;}',
      '.kb-chunk-body{padding:12px 14px;white-space:pre-wrap;overflow-wrap:anywhere;word-break:break-word;font-family:inherit;font-size:13px;line-height:1.72;color:var(--kb-text);min-height:20px;}',
      '.kb-placeholder{color:var(--kb-text-3);font-style:italic;}',
      '.kb-search-page{flex:1 1 auto;min-height:0;overflow-y:auto;padding:18px 22px 30px;display:flex;flex-direction:column;gap:14px;min-width:0;}',
      '.kb-search-form{display:flex;align-items:center;gap:8px;flex-wrap:nowrap;min-width:0;}',
      '.kb-search-input{flex:1 1 auto;min-width:0;height:36px;border:1px solid var(--kb-border-strong);border-radius:8px;background:var(--kb-bg);padding:0 12px;font-size:13px;}',
      '.kb-search-input::placeholder{color:var(--kb-text-3);}',
      '.kb-mode-select{height:36px;flex:0 0 auto;}',
      '.kb-search-btn{height:36px;padding:0 18px;font-size:13px;flex:0 0 auto;}',
      '.kb-search-loading{padding:18px 16px;border:1px dashed var(--kb-border-strong);border-radius:var(--kb-radius);background:var(--kb-surface);justify-content:center;}',
      '.kb-search-idle{display:flex;flex-direction:column;align-items:flex-start;gap:10px;padding:22px 20px;border:1px dashed var(--kb-border-strong);border-radius:var(--kb-radius);background:var(--kb-surface);}',
      '.kb-idle-title{font-weight:650;font-size:13px;color:var(--kb-text);}',
      '.kb-idle-text{font-size:12px;line-height:1.7;color:var(--kb-text-2);max-width:56em;}',
      '.kb-idle-topics{display:flex;flex-direction:column;gap:6px;align-items:flex-start;margin-top:2px;}',
      '.kb-idle-topics-label{font-size:11px;color:var(--kb-text-2);}',
      '.kb-search-error{display:flex;}',
      '.kb-search-empty{display:flex;flex-direction:column;align-items:center;gap:8px;padding:26px 18px;border:1px solid var(--kb-border);border-radius:var(--kb-radius);background:var(--kb-surface);text-align:center;}',
      '.kb-results{display:flex;flex-direction:column;gap:10px;min-width:0;}',
      '.kb-results-head{display:flex;align-items:center;gap:8px;flex-wrap:wrap;color:var(--kb-text-2);font-size:12px;padding:0 2px;}',
      '.kb-results-head strong{color:var(--kb-text);font-size:13px;font-weight:650;}',
      '.kb-search-note{font-size:11px;color:var(--kb-text-2);overflow-wrap:anywhere;}',
      '.kb-result-item{appearance:none;display:flex;flex-direction:column;gap:6px;width:100%;text-align:left;padding:12px 14px;border:1px solid var(--kb-border);border-radius:var(--kb-radius);background:var(--kb-surface);cursor:pointer;min-width:0;}',
      '.kb-result-item:hover{border-color:var(--kb-accent);background:var(--kb-surface-2);}',
      '.kb-result-top{display:flex;align-items:center;gap:8px;flex-wrap:wrap;min-width:0;width:100%;}',
      '.kb-result-name{font-weight:650;font-size:13px;overflow-wrap:anywhere;min-width:0;}',
      '.kb-result-path{font-size:11px;line-height:1.55;color:var(--kb-text-2);overflow-wrap:anywhere;word-break:break-word;width:100%;font-family:ui-monospace,SFMono-Regular,Consolas,monospace;}',
      '.kb-result-excerpt{font-size:13px;line-height:1.7;white-space:pre-wrap;overflow-wrap:anywhere;word-break:break-word;color:var(--kb-text);width:100%;}',
      '@media (max-width:959.98px){',
      '.kb-header{padding:12px 14px 8px;gap:10px;}',
      '.kb-subtabs{padding:0 10px;}',
      '.kb-overview,.kb-search-page{padding:14px 14px 24px;}',
      '.kb-kpi-grid{gap:8px;}',
      '.kb-kpi-card{padding:11px 12px;}',
      '.kb-kpi-value{font-size:22px;}',
      '.kb-files{display:block;position:relative;overflow:hidden;}',
      '.kb-list-pane{width:100%;max-width:none;min-width:0;height:100%;border-right:none;}',
      '.kb-preview-pane{display:none;width:100%;height:100%;padding:12px 14px 26px;}',
      '.kb-files.kb-mobile-preview-open .kb-list-pane{display:none;}',
      '.kb-files.kb-mobile-preview-open .kb-preview-pane{display:block;}',
      '.kb-mobile-back{display:inline-flex;margin-bottom:10px;}',
      '.kb-search-form{flex-wrap:wrap;}',
      '.kb-search-input{flex:1 1 100%;}',
      '.kb-mode-select{flex:1 1 auto;}',
      '.kb-search-btn{flex:1 1 auto;}',
      '.kb-group-row{flex-wrap:wrap;}',
      '.kb-group-prefix{flex:1 1 100%;order:3;white-space:normal;overflow-wrap:anywhere;}',
      '.kb-group-count{order:2;}',
      '.kb-preview-actions .kb-btn{width:auto;}',
      '.kb-banner-error{padding:8px 14px;}',
      '}',
    ].join('\n');

    return {
      name: 'dsh-local-kb-host-client',
      inject: ['slots'],
      apply: function (ctx) {
        const controllers = new Map();
        function getController(sessionId) {
          const key = String(sessionId || 'default');
          if (!controllers.has(key)) {
            const c = createController();
            controllers.set(key, c);
          }
          return controllers.get(key);
        }
        composerSuppressorFactory = function (sessionId) {
          if (sessionId === undefined || sessionId === null) return null;
          return ctx.slots.register({
            name: 'conversation.composer',
            select: function (owner) {
              return owner && String(owner.sessionId) === String(sessionId) ? true : null;
            },
          }, function KbViewComposerSuppressor() {
            return h('span', { hidden: true, 'aria-hidden': 'true', 'data-kb-composer-suppressed': '1', style: { display: 'none' } });
          });
        };
        ctx.effect(function () {
          const style = document.createElement('style');
          style.setAttribute('data-dsh-view', 'dsh-local-kb-host');
          style.textContent = CSS;
          document.head.appendChild(style);
          const offSlot = ctx.slots.inject('conversation.view', function () {
            return ctx.slots.register({
              name: 'conversation.view',
              id: 'dsh-local-kb-host:knowledge-base',
              order: 20,
              label: function () { return '知识库'; },
              inject: function (sessionId) { return { kbController: getController(sessionId), kbSessionId: sessionId }; },
            }, KbView);
          });
          return function () {
            if (typeof offSlot === 'function') { try { offSlot(); } catch (e) { /* ignore */ } }
            composerSuppressorFactory = null;
            for (const c of controllers.values()) { try { c.dispose(); } catch (e) { /* ignore */ } }
            controllers.clear();
            if (style.parentNode) style.parentNode.removeChild(style);
          };
        });
      },
    };
  },
});
