/* 译文管理页
 *
 * 和编辑器共用 style.css 的 CSS 变量，所以主题切换、深色模式自动一致。
 * 列表可能上千条，全部用 DOM 直接构建（不用框架），但每次搜索都整表重建，
 * 所以不在行内挂闭包之外的状态，避免重建后引用旧数据。
 */

const API = '/caption-editor/api';

const state = {
  items: [],
  root: '',
  query: '',
  onlyOrphans: false,
  selected: new Set(),
  // 服务端统计的总数与孤立数：筛选/重绘会走 renderRows，不能只靠当次响应传参
  meta: { total: 0, orphans: 0 },
};

/* ------------------------------------------------------------------ */
/* 基础工具                                                            */
/* ------------------------------------------------------------------ */

async function api(path, options = {}) {
  const res = await fetch(API + path, {
    headers: { 'Content-Type': 'application/json' },
    ...options,
  });
  const text = await res.text();
  let data;
  try {
    data = JSON.parse(text);
  } catch {
    throw new Error(`服务端返回了非 JSON（HTTP ${res.status}）: ${text.slice(0, 160)}`);
  }
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
}

function toast(message, kind = 'info') {
  const box = document.getElementById('toastBox');
  const el = document.createElement('div');
  el.className = `toast align-items-center text-bg-${kind} border-0`;
  const inner = document.createElement('div');
  inner.className = 'd-flex';
  const body = document.createElement('div');
  body.className = 'toast-body';
  body.textContent = message;
  const close = document.createElement('button');
  close.className = 'btn-close btn-close-white me-2 m-auto';
  close.dataset.bsDismiss = 'toast';
  inner.append(body, close);
  el.append(inner);
  box.append(el);
  bootstrap.Toast.getOrCreateInstance(el, { delay: 3000 }).show();
  el.addEventListener('hidden.bs.toast', () => el.remove());
}

/* ------------------------------------------------------------------ */
/* 主题                                                                */
/* ------------------------------------------------------------------ */

const THEME_KEY = 'captionEditor.theme';

function currentTheme() {
  return document.documentElement.getAttribute('data-bs-theme') === 'dark' ? 'dark' : 'light';
}

function applyTheme(theme) {
  document.documentElement.setAttribute('data-bs-theme', theme);
  const btn = document.getElementById('btnTheme');
  if (btn) {
    btn.textContent = theme === 'dark' ? '☀️' : '🌙';
    btn.title = theme === 'dark' ? '切换到浅色' : '切换到深色';
  }
  try {
    localStorage.setItem(THEME_KEY, theme);
  } catch {
    // 隐私模式忽略
  }
}

function toggleTheme() {
  applyTheme(currentTheme() === 'dark' ? 'light' : 'dark');
}

/* ------------------------------------------------------------------ */
/* 返回编辑器                                                          */
/* ------------------------------------------------------------------ */

function backToEditor() {
  // 从编辑器点「译文管理」过来时带 from=editor，直接回退最省事；
  // 否则按普通链接跳回编辑器页面。
  if (document.referrer && document.referrer.includes('/caption-editor')) {
    history.back();
    return;
  }
  window.location.href = '/caption-editor';
}

/* ------------------------------------------------------------------ */
/* 列表加载与渲染                                                      */
/* ------------------------------------------------------------------ */

async function loadTranslations() {
  const rowsEl = document.getElementById('rows');
  rowsEl.innerHTML = '<tr><td colspan="6" class="text-muted small p-3">加载中…</td></tr>';

  // 先读配置拿数据集根目录：反查「用在」列需要它
  if (!state.root) {
    try {
      const cfg = await api('/config');
      state.root = cfg.root || '';
    } catch {
      // 没有 root 也能看列表，只是「用在」列空着
    }
  }

  const params = new URLSearchParams();
  if (state.query) params.set('q', state.query);
  if (state.root) params.set('root', state.root);

  try {
    const data = await api('/translations?' + params.toString());
    state.items = data.items || [];
    state.meta = { total: data.total || 0, orphans: data.orphans || 0 };
    document.getElementById('statBadge').textContent = `${state.meta.total} 条译文`;
    renderRows();
  } catch (e) {
    rowsEl.innerHTML = '';
    const tr = document.createElement('tr');
    const td = document.createElement('td');
    td.colSpan = 6;
    td.className = 'text-danger small p-3';
    td.textContent = '加载失败：' + e.message;
    tr.append(td);
    rowsEl.append(tr);
  }
}

/**
 * 重绘表格。
 *
 * keepSelection=true 时保留已选集合（全选/筛选切换用），否则清空——
 * 换搜索词后旧选择指向的行已经不在列表里了，留着会让「删除选中」删到看不见的条目。
 */
function renderRows(keepSelection = false) {
  const rowsEl = document.getElementById('rows');
  const emptyEl = document.getElementById('emptyHint');
  rowsEl.textContent = '';
  if (!keepSelection) state.selected.clear();
  updateDeleteButton();

  let items = state.items;
  if (state.onlyOrphans) items = items.filter((r) => !r.used_by.length);

  // 保留选择时，剔除已经不在当前可见列表里的 key
  if (keepSelection) {
    const visible = new Set(items.map((r) => r.k));
    [...state.selected].forEach((k) => {
      if (!visible.has(k)) state.selected.delete(k);
    });
    updateDeleteButton();
  }

  document.getElementById('countLabel').textContent =
    `显示 ${items.length} / 共 ${state.meta.total}` +
    (state.root ? ` · 孤立 ${state.meta.orphans}` : '');

  if (!items.length) {
    emptyEl.classList.remove('d-none');
    emptyEl.textContent = state.query
      ? '没有匹配的译文'
      : (state.onlyOrphans ? '没有孤立译文，缓存很干净' : '还没有任何译文，先去编辑器里翻译');
    syncSelectAllCheckbox(items);
    return;
  }
  emptyEl.classList.add('d-none');

  items.forEach((row) => rowsEl.append(buildRow(row)));
  syncSelectAllCheckbox(items);
}

function buildRow(row) {
  const tr = document.createElement('tr');
  tr.dataset.key = row.k;

  // 选中
  const tdCheck = document.createElement('td');
  const cb = document.createElement('input');
  cb.type = 'checkbox';
  cb.className = 'form-check-input';
  cb.checked = state.selected.has(row.k);
  cb.addEventListener('change', () => {
    if (cb.checked) state.selected.add(row.k);
    else state.selected.delete(row.k);
    updateDeleteButton();
    syncSelectAllCheckbox(currentVisibleItems());
  });
  tdCheck.append(cb);

  // 英文
  // 截断交给内层 div：td 上设 max-width:0 会让 table-cell 宽度塌缩成 0，
  // 结果是每个字母占一行（实测就是这样）。
  const tdEn = document.createElement('td');
  const enInner = document.createElement('div');
  enInner.className = 'cell-en';
  enInner.textContent = row.s || '(无原文)';
  enInner.title = row.s || '';
  tdEn.append(enInner);

  // 中文（可编辑）：显示为文本，双击进入编辑
  const tdZh = document.createElement('td');
  tdZh.className = 'cell-zh';
  const zhText = document.createElement('span');
  zhText.className = 'zh-view';
  zhText.textContent = row.v;
  zhText.title = '双击编辑';
  tdZh.append(zhText);

  const beginEdit = () => {
    if (tdZh.querySelector('textarea')) return;
    zhText.classList.add('d-none');

    const ta = document.createElement('textarea');
    ta.className = 'form-control form-control-sm zh-edit';
    ta.rows = 2;
    ta.value = row.v;

    const actions = document.createElement('div');
    actions.className = 'mt-1 d-flex gap-1';
    const ok = document.createElement('button');
    ok.className = 'btn btn-sm btn-primary';
    ok.textContent = '保存';
    const cancel = document.createElement('button');
    cancel.className = 'btn btn-sm btn-secondary';
    cancel.textContent = '取消';

    const finish = () => {
      ta.remove();
      actions.remove();
      zhText.classList.remove('d-none');
    };

    cancel.onclick = finish;
    ok.onclick = async () => {
      const value = ta.value.trim();
      if (!value) {
        toast('译文不能为空，想删掉请用删除', 'warning');
        return;
      }
      ok.disabled = true;
      try {
        await api('/translations/update', {
          method: 'POST',
          body: JSON.stringify({ key: row.k, text: value }),
        });
        row.v = value;
        zhText.textContent = value;
        finish();
        toast('已保存', 'success');
      } catch (e) {
        ok.disabled = false;
        toast('保存失败：' + e.message, 'danger');
      }
    };

    // Ctrl+Enter 保存，Esc 取消
    ta.addEventListener('keydown', (ev) => {
      if (ev.key === 'Enter' && (ev.ctrlKey || ev.metaKey)) {
        ev.preventDefault();
        ok.click();
      } else if (ev.key === 'Escape') {
        ev.preventDefault();
        ev.stopPropagation();
        finish();
      }
    });

    actions.append(ok, cancel);
    tdZh.append(ta, actions);
    ta.focus();
    ta.setSelectionRange(ta.value.length, ta.value.length);
    autoGrow(ta);
    ta.addEventListener('input', () => autoGrow(ta));
  };

  zhText.addEventListener('dblclick', beginEdit);

  // 用在：哪几个字幕文件里出现这句
  const tdUse = document.createElement('td');
  tdUse.className = 'cell-use';
  if (row.used_by.length) {
    const shown = row.used_by.slice(0, 6);
    shown.forEach((stem) => {
      const chip = document.createElement('button');
      chip.className = 'use-chip';
      chip.textContent = stem;
      chip.title = `在编辑器中打开 ${stem}`;
      chip.onclick = () => {
        if (!state.root) {
          toast('还没设置数据集目录', 'warning');
          return;
        }
        window.location.href =
          `/caption-editor?root=${encodeURIComponent(state.root)}&stem=${encodeURIComponent(stem)}`;
      };
      tdUse.append(chip);
    });
    if (row.used_by.length > shown.length) {
      const more = document.createElement('span');
      more.className = 'use-more';
      more.textContent = `+${row.used_by.length - shown.length}`;
      more.title = row.used_by.join(', ');
      tdUse.append(more);
    }
  } else {
    const none = document.createElement('span');
    none.className = 'tag-orphan';
    none.textContent = '孤立';
    none.title = '当前数据集里已经没有句子用到这条译文';
    tdUse.append(none);
  }

  // 时间
  const tdTime = document.createElement('td');
  tdTime.className = 'cell-time';
  tdTime.textContent = row.t ? formatTime(row.t) : '';
  if (row.t) tdTime.title = new Date(row.t * 1000).toLocaleString();

  // 操作
  const tdOps = document.createElement('td');
  const del = document.createElement('button');
  del.className = 'btn btn-sm btn-outline-danger';
  del.textContent = '删除';
  del.onclick = () => deleteKeys([row.k], 1);
  tdOps.append(del);

  tr.append(tdCheck, tdEn, tdZh, tdUse, tdTime, tdOps);
  return tr;
}

function autoGrow(ta) {
  ta.style.height = 'auto';
  ta.style.height = Math.min(ta.scrollHeight + 2, 220) + 'px';
}

function formatTime(ts) {
  const d = new Date(ts * 1000);
  const pad = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} `
       + `${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

/* ------------------------------------------------------------------ */
/* 批量操作                                                            */
/* ------------------------------------------------------------------ */

function currentVisibleItems() {
  return state.onlyOrphans
    ? state.items.filter((r) => !r.used_by.length)
    : state.items;
}

function syncSelectAllCheckbox(items) {
  const box = document.getElementById('chkSelectAll');
  const all = items.length > 0 && items.every((r) => state.selected.has(r.k));
  box.checked = all;
  // 无法用 disabled 表示半选，用 indeterminate
  box.indeterminate = !all && items.some((r) => state.selected.has(r.k));
}

function updateDeleteButton() {
  const btn = document.getElementById('btnDeleteSelected');
  btn.disabled = state.selected.size === 0;
  btn.textContent = state.selected.size
    ? `删除选中 (${state.selected.size})`
    : '删除选中';
}

async function deleteKeys(keys, count) {
  const msg = count === 1
    ? '删除这条译文？删除后该句会回到「未翻译」，可以重新翻译。'
    : `删除这 ${count} 条译文？删除后这些句子会回到「未翻译」。`;
  if (!confirm(msg)) return;

  try {
    const out = await api('/translations/delete', {
      method: 'POST',
      body: JSON.stringify({ keys }),
    });
    keys.forEach((k) => state.selected.delete(k));
    toast(`已删除 ${out.removed} 条`, 'success');
    await loadTranslations();
  } catch (e) {
    toast('删除失败：' + e.message, 'danger');
  }
}

function exportFile(fmt) {
  const params = new URLSearchParams({ format: fmt });
  if (state.root) params.set('root', state.root);
  // 直接让浏览器下载，避免 fetch 大字符串再转 blob
  const a = document.createElement('a');
  a.href = `${API}/translations/export?${params.toString()}`;
  a.download = '';
  document.body.append(a);
  a.click();
  a.remove();
  toast('已开始下载', 'info');
}

async function compactCache() {
  if (!confirm('把重复记录合并成一条。数据不会丢，文件会变小。继续？')) return;
  try {
    const out = await api('/translations/compact', { method: 'POST' });
    toast(`压缩完成：${out.before} 行 → ${out.after} 条`, 'success');
    await loadTranslations();
  } catch (e) {
    toast('压缩失败：' + e.message, 'danger');
  }
}

/* ------------------------------------------------------------------ */
/* 事件绑定                                                            */
/* ------------------------------------------------------------------ */

function bindEvents() {
  document.getElementById('btnBack').onclick = backToEditor;
  document.getElementById('btnTheme').onclick = toggleTheme;

  const search = document.getElementById('searchInput');
  const doSearch = () => {
    state.query = search.value.trim();
    loadTranslations();
  };
  search.addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter') {
      ev.preventDefault();
      doSearch();
    }
  });
  // 输入框清空时自动恢复全量，省一次回车
  search.addEventListener('search', () => {
    if (!search.value.trim()) doSearch();
  });
  document.getElementById('btnClearSearch').onclick = () => {
    search.value = '';
    state.query = '';
    loadTranslations();
  };

  document.getElementById('chkOnlyOrphans').addEventListener('change', (ev) => {
    state.onlyOrphans = ev.target.checked;
    // 筛选变了，之前的选中可能指向看不见的行，清掉
    renderRows(false);
  });

  document.getElementById('chkSelectAll').addEventListener('change', (ev) => {
    const items = currentVisibleItems();
    state.selected.clear();
    if (ev.target.checked) items.forEach((r) => state.selected.add(r.k));
    // 关键：保留刚设好的选中集合，否则 renderRows 会把它清空
    renderRows(true);
  });

  document.getElementById('btnExportTsv').onclick = () => exportFile('tsv');
  document.getElementById('btnExportCsv').onclick = () => exportFile('csv');
  document.getElementById('btnCompact').onclick = compactCache;
  document.getElementById('btnDeleteSelected').onclick =
    () => deleteKeys([...state.selected], state.selected.size);

  // 编辑器里改过的译文，切回来时应刷新（iframe 场景下页面不会自动重载）
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) loadTranslations();
  });
}

document.addEventListener('DOMContentLoaded', async () => {
  bindEvents();
  applyTheme(currentTheme());
  await loadTranslations();
});
