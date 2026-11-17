/* 散文字幕编辑器
 *
 * 数据模型：一篇字幕 = 句子数组。英文和中文按索引一一对应，翻译结果只存在内存里，
 * 保存时只写回英文正文（中文是校对用的，不进 txt）。
 *
 * 文本一律用 textContent 写入 DOM：字幕内容可能包含 < > & 之类的字符，
 * 走 innerHTML 会破坏渲染甚至注入脚本。
 */

const API = '/caption-editor/api';

const state = {
  root: '',
  items: [],
  currentStem: null,
  sentences: [],
  // 每句后面原本跟的分隔符（" " / "\n" / "\n\n"），和 sentences 等长。
  // 保存和「有没有改动」的比对都要用它拼回原文：写死 " ".join 会把段落空行压平。
  seps: [],
  translations: [],
  dirty: false,
  rawMode: false,
  config: {},
  undoStack: [],
  redoStack: [],
  // 本次会话里改过但还没保存的编号。
  // 「未保存」是纯内存状态，磁盘上看不出来（.bak 只说明历史上保存过），
  // 所以必须在这里单独记一份，灯才能跟着保存动作变色。
  unsaved: new Set(),
  // 当前文件在磁盘上的原文。用来判断改动是否已被撤销回原状——
  // 撤销到和磁盘一致时灯应该变回绿，而不是一直橙着。
  savedText: '',
  // 文件列表的搜索词与视图模式（缩略图 / 纯列表）
  fileQuery: '',
  thumbMode: true,
  // 以文搜图的结果。null = 还没查（此时退回本地按编号过滤），
  // Map 的键是 stem，值是含命中片段的那条记录。
  searchHits: null,
  searchByStem: null,
  searchMeta: null,
  searchSeq: 0,
  // 放大镜：开关状态 + 倍率（相对原图的像素倍数）。两者都跨图保持
  magOn: true,
  magZoom: 2,
};

/* ------------------------------------------------------------------ */
/* 基础工具                                                            */
/* ------------------------------------------------------------------ */

async function api(path, options = {}) {
  const url = path.startsWith('http') ? path : API + path;
  const res = await fetch(url, {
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
  if (!res.ok) {
    throw new Error(data.error || data.text || `HTTP ${res.status}`);
  }
  return data;
}

function toast(message, kind = 'info') {
  const box = document.getElementById('toastBox');
  const el = document.createElement('div');
  el.className = `toast align-items-center text-bg-${kind} border-0`;
  el.setAttribute('role', 'alert');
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
  const t = new bootstrap.Toast(el, { delay: 3200 });
  t.show();
  el.addEventListener('hidden.bs.toast', () => el.remove());
}

function setSaveState(text, isDirty) {
  const el = document.getElementById('saveState');
  el.textContent = text;
  el.className = isDirty ? 'unsaved-flag' : 'text-muted';
}

/**
 * 标记当前文件有改动。
 *
 * 不能无条件置橙：撤销回原状后英文和磁盘一致，此时灯应该变回绿。
 * 所以这里比对当前英文与磁盘原文，一致就当作没有未保存改动。
 */
function markDirty() {
  const stem = state.currentStem;
  const now = joinSentences().trim();
  const sameAsDisk = now === state.savedText;

  state.dirty = !sameAsDisk;
  if (!stem) {
    setSaveState(sameAsDisk ? '已加载' : '未保存', !sameAsDisk);
    return;
  }

  if (sameAsDisk) {
    state.unsaved.delete(stem);
    setSaveState('已加载', false);
  } else {
    state.unsaved.add(stem);
    setSaveState('未保存', true);
  }
  refreshDot(stem);
}

/** 只更新单个条目的灯，不重建整个列表（重建会丢滚动位置）。 */
function refreshDot(stem) {
  if (!stem) return;
  const el = document.querySelector(`#fileList .list-group-item[data-stem="${CSS.escape(stem)}"]`);
  if (!el) return;
  const item = state.items.find((i) => i.stem === stem);
  if (!item) return;
  const dot = el.querySelector('.dot');
  if (!dot) return;
  const { cls, title } = dotStyle(item, stem);
  dot.className = 'dot ' + cls;
  dot.title = title;
}

/**
 * 一个条目的灯：颜色 + 提示文案。
 *
 * 橙色 = 有未保存的改动（只在本会话有效，保存后立刻变绿）
 * 绿色 = 已保存且有字幕
 * 灰色 = 还没有字幕
 *
 * 之前橙色是「磁盘上存在 .bak」，于是点保存反而从绿变橙，方向正好相反。
 */
function dotStyle(item, stem) {
  if (state.unsaved.has(stem)) {
    return { cls: 'unsaved', title: '有未保存的改动' };
  }
  if (item.has_caption) {
    return { cls: 'done', title: item.backed_up ? '已保存（人工改写过）' : '已保存' };
  }
  return { cls: 'pending', title: '待标注' };
}

/* ------------------------------------------------------------------ */
/* 句子数组 ↔ 原文                                                     */
/*                                                                     */
/* 英文在界面上是逐句的，但磁盘上是一整段文本。拼回去必须沿用每句原本的    */
/* 分隔符：数据集里多段落 caption 用空行分段，一律用空格拼会把段落结构压平， */
/* 而这种损坏在逐句视图里看不出来。                                     */
/* ------------------------------------------------------------------ */

/** 按原始分隔符拼回整段英文。最后一句后面不再追加分隔符（结尾空白最终会 trim 掉）。 */
function joinSentences(sentences = state.sentences, seps = state.seps) {
  const last = sentences.length - 1;
  let out = '';
  for (let i = 0; i <= last; i += 1) {
    out += sentences[i];
    if (i === last) break;
    // 中间那句的分隔符缺失或为空时退回一个空格。宁可多一个空格，
    // 也不能把相邻两句粘成一个词——那种损坏比丢一个空行更难发现。
    out += seps[i] || ' ';
  }
  return out.trim();
}

/** 从整段文本推出句子和分隔符。用于「整段重写」后重新切句。 */
function splitSentencesClientWithSeps(text) {
  const trimmed = text.trim();
  if (!trimmed) return { sentences: [], seps: [] };
  // 和 translate.py 的 _SEP_SPLIT 同构：切在标点之后，并把空白一起捕获
  const parts = trimmed.split(/(?<=[.!?])(\s+)/);
  const sentences = [];
  const seps = [];
  for (let k = 0; k < parts.length; k += 2) {
    const piece = (parts[k] || '').trim();
    const sep = parts[k + 1] || '';
    if (!piece) continue;
    sentences.push(piece);
    seps.push(sep);
  }
  return { sentences, seps };
}

/** 当前句子数变化后，让 seps 长度跟上（插入/删除句子时用）。 */
function syncSeps() {
  while (state.seps.length < state.sentences.length) {
    const i = state.seps.length;
    state.seps.push(i === state.sentences.length - 1 ? '' : ' ');
  }
  state.seps.length = state.sentences.length;
}

/* ------------------------------------------------------------------ */
/* 撤销 / 重做                                                         */
/*                                                                     */
/* 每次改动前把「句子数组 + 翻译数组」整份快照压栈。字幕体量很小（几KB）， */
/* 全量快照比逐操作写逆操作可靠得多，也不怕后续加新编辑动作忘记实现逆操作。 */
/* ------------------------------------------------------------------ */

const HISTORY_LIMIT = 100;

function snapshot() {
  return {
    sentences: state.sentences.slice(),
    // 分隔符必须一起快照：删掉一句后撤销，若 seps 没回到原位，
    // 段落空行会串到别的句子上（或整段少一个换行）。
    seps: state.seps.slice(),
    translations: state.translations.map((t) => (t ? { ...t } : null)),
  };
}

function pushHistory(label) {
  state.undoStack.push({ ...snapshot(), label });
  if (state.undoStack.length > HISTORY_LIMIT) state.undoStack.shift();
  // 产生新改动就作废重做链
  state.redoStack.length = 0;
  updateHistoryButtons();
}

function updateHistoryButtons() {
  const u = document.getElementById('btnUndo');
  const r = document.getElementById('btnRedo');
  if (!u || !r) return;
  u.disabled = state.undoStack.length === 0;
  r.disabled = state.redoStack.length === 0;
  u.title = state.undoStack.length
    ? `撤销：${state.undoStack[state.undoStack.length - 1].label}（Ctrl+Z）`
    : '没有可撤销的操作';
  r.title = state.redoStack.length
    ? `重做：${state.redoStack[state.redoStack.length - 1].label}（Ctrl+Shift+Z）`
    : '没有可重做的操作';
}

function restoreSnapshot(snap) {
  state.sentences = snap.sentences.slice();
  state.seps = (snap.seps || []).slice();
  syncSeps();
  state.translations = snap.translations.map((t) => (t ? { ...t } : null));
  markDirty();
  renderEditor();
}

function undo() {
  const snap = state.undoStack.pop();
  if (!snap) return;
  state.redoStack.push({ ...snapshot(), label: snap.label });
  restoreSnapshot(snap);
  updateHistoryButtons();
  toast(`已撤销：${snap.label}`, 'info');
}

function redo() {
  const snap = state.redoStack.pop();
  if (!snap) return;
  state.undoStack.push({ ...snapshot(), label: snap.label });
  restoreSnapshot(snap);
  updateHistoryButtons();
  toast(`已重做：${snap.label}`, 'info');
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
    // 图标表示「点一下会切到什么」，而不是当前状态
    btn.textContent = theme === 'dark' ? '☀️' : '🌙';
    btn.title = theme === 'dark' ? '切换到浅色（Ctrl+Alt+D）' : '切换到深色（Ctrl+Alt+D）';
  }
  try {
    localStorage.setItem(THEME_KEY, theme);
  } catch {
    // 隐私模式写不进去，仅影响记忆
  }
}

function toggleTheme() {
  applyTheme(currentTheme() === 'dark' ? 'light' : 'dark');
}

// 放大镜开关按钮的状态同步（高亮 = 开启）
function applyMagButton(btn) {
  if (!btn) return;
  btn.classList.toggle('active', state.magOn);
  btn.title = state.magOn
    ? '放大镜已开启：悬浮图片显示细节，Alt+滚轮 调倍率（点击关闭）'
    : '放大镜已关闭（点击开启）';
}

/**
 * 倍率控件是否可用。
 *
 * 没选图时 magApi 是 null，点 +/- 不会有任何反应——表现为"按钮点了没反应"。
 * 与其静默无效，不如直接禁用，让「需要先选一张图」这件事看得出来。
 */
function syncMagControls() {
  const out = document.getElementById('btnMagOut');
  const inc = document.getElementById('btnMagIn');
  if (!out || !inc) return;
  if (!magApi) {
    out.disabled = true;
    inc.disabled = true;
    return;
  }
  magApi.syncZoomButtons();
}

/* ------------------------------------------------------------------ */
/* 返回画布                                                            */
/* ------------------------------------------------------------------ */

/**
 * 回到 ComfyUI 画布。
 *
 * 三种打开方式要分别处理：
 *  - 新标签页（扩展用 window.open 打开的）：关掉自己即可
 *  - 同一标签页跳转过来的：history.back() 能回去，且画布状态还在
 *  - 直接贴网址打开的：没有上一页，只能导航到 /
 *
 * 不能只看 history.length 判断——同一标签页里也可能有多条记录。
 * 所以用「打开时带进来的标记」来决定，落不到标记再按后退/导航依次尝试。
 */
/* ------------------------------------------------------------------ */
/* 离开页面保护                                                        */
/*                                                                     */
/* 用显式的 allowLeave 标志代替「改 dirty」——直接翻 dirty 会让状态栏   */
/* 显示与实际不符，而 allowLeave 只在真的要离开时才置位。               */
/* ------------------------------------------------------------------ */

let allowLeave = false;

function onBeforeUnload(ev) {
  if (allowLeave || !state.dirty) return;
  ev.preventDefault();
  ev.returnValue = '';
}

/**
 * 回到 ComfyUI 画布。
 *
 * 三种存在形态要分别处理：
 *  - 嵌在 ComfyUI 的浮层 iframe 里（主要形态）：发消息让父页关掉浮层
 *  - 独立标签页（手动贴网址打开的）：关掉自己或导航回 /
 *  - 同标签页跳转过来的：后退或导航回 /
 *
 * 关键点：离开前必须先解除 beforeunload 拦截。
 * 不解除的话浏览器会弹确认框，而某些内嵌环境里该对话框无法应答，
 * 导航就永远挂着——用户看到的就是「点了没反应」。
 */
function backToCanvas() {
  if (state.dirty && !confirm('当前文件有未保存的修改，确定离开吗？')) return;

  // 已确认要离开，解除拦截，避免二次确认弹窗卡住
  allowLeave = true;
  window.removeEventListener('beforeunload', onBeforeUnload);

  // 嵌在 ComfyUI 浮层里：通知父页关闭，不自己做导航
  if (window.parent && window.parent !== window) {
    try {
      window.parent.postMessage({ type: 'caption-editor:close' }, window.location.origin);
      return;
    } catch {
      // 跨域等异常，继续走下面的兜底
    }
  }

  const openedAsTab = new URLSearchParams(location.search).get('from') === 'tab';

  if (openedAsTab) {
    window.close();
    if (!window.closed) {
      setTimeout(() => { window.location.href = '/'; }, 100);
    }
    return;
  }

  if (history.length > 1) {
    history.back();
    setTimeout(() => {
      if (location.pathname.indexOf('caption-editor') !== -1) {
        window.location.href = '/';
      }
    }, 350);
    return;
  }

  window.location.href = '/';
}

/* ------------------------------------------------------------------ */
/* 配置                                                                */
/* ------------------------------------------------------------------ */

async function loadConfig() {
  const cfg = await api('/config');
  state.config = cfg;

  document.getElementById('rootInput').value = cfg.root || '';
  document.getElementById('appIdInput').value = cfg.baidu_app_id || '';

  const recentBox = document.getElementById('recentRoots');
  recentBox.textContent = '';

  // 历史里排除当前目录：它已经在上面输入框里了，再列一遍只会让人以为
  // 是"多出来的一个框"（实际截图里第一条就是当前 root，看着像重复输入）。
  const current = (cfg.root || '').replace(/[\\/]+$/, '');
  const others = (cfg.recent_roots || [])
    .filter((r) => r.replace(/[\\/]+$/, '') !== current);

  if (others.length) {
    const label = document.createElement('div');
    label.className = 'recent-label';
    label.textContent = '最近使用：';
    recentBox.append(label);

    others.forEach((r) => {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'btn btn-sm btn-outline-secondary recent-chip';
      b.textContent = shortPath(r);
      b.title = r + '\n点击切换到这个目录';
      b.onclick = () => {
        document.getElementById('rootInput').value = r;
        // 走完整的保存流程，不只是本地换一下：
        // 只调 applyRoot 的话配置里 root 没变，下次打开弹窗输入框和实际
        // 生效的目录会对不上（实测踩到过），刷新页面还会退回旧目录。
        saveSettings();
      };
      recentBox.append(b);
    });
  }

  const badge = document.getElementById('statBadge');
  // 只有两种状态：配好了 / 没配。
  // 曾经加过第三种「凭据格式异常」，判据是长度——那是错的：一个真正可用的
  // 凭据是 17+20 位，被误报成异常。长度不是可靠判据，凭据是否有效只有
  // 真正调用接口才知道（失败会直接报 52003 在翻译面板上）。
  if (cfg.baidu_configured) {
    badge.textContent = '翻译已就绪';
    badge.className = 'badge text-bg-success';
    badge.title = '百度翻译凭据已配置';
  } else {
    badge.textContent = '翻译未配置';
    badge.className = 'badge text-bg-warning';
    badge.title = '百度翻译凭据未配置，请到设置里填写';
  }

  // 保存的凭据位数为 0 或明显过短时，在设置弹窗里提一句（仅此而已，不影响就绪判断）
  const hint = document.getElementById('credHint');
  if (hint) {
    const len = cfg.baidu_app_id_len || 0;
    if (cfg.baidu_has_creds && len < BAIDU_MIN_LEN) {
      hint.textContent = `已保存的 APP ID 只有 ${len} 位，看起来像是没贴全。`
        + '请重新粘贴完整的 APP ID 和密钥。';
      hint.hidden = false;
    } else {
      hint.hidden = true;
    }
  }

  if (cfg.root) {
    // 必须 await：调用方紧接着要用 state.items（深链接按 stem 找图），
    // 不等列表加载完就会找不到。
    await applyRoot(cfg.root);
  } else {
    document.getElementById('fileList').innerHTML =
      '<div class="p-3 text-muted small">请先在「设置」里选择数据集目录</div>';
  }
}

async function applyRoot(root) {
  state.root = root;
  await loadList();
}

/**
 * 百度凭据「明显异常」检查。
 *
 * 用途只有一个：抓住粘贴时明显漏掉一大段的情况（比如只贴了 7 位）。
 *
 * 重要教训：不要假设固定长度。我一开始按"16 位 / 32 位"写校验，
 * 结果用户一个完全可用的凭据是 17 + 20 位，界面反而误报「格式异常」，
 * 而那时翻译其实是通的。百度并不承诺固定长度，长度的权威判据只有真正
 * 调一次接口（失败时报 52003）。所以这里只做下限判断，且只是警告。
 */
const BAIDU_MIN_LEN = 8;

function checkBaiduCredentials(appId, secret) {
  const problems = [];
  // 密钥框留空表示"不修改"，不参与校验（界面上写了「留空 = 不改」）
  if (appId && appId.length < BAIDU_MIN_LEN) {
    problems.push(`APP ID 只有 ${appId.length} 位，看起来像是没贴全`);
  }
  if (secret && secret.length < BAIDU_MIN_LEN) {
    problems.push(`密钥只有 ${secret.length} 位，看起来像是没贴全`);
  }
  return problems;
}

/**
 * 把长路径压成能区分开的样子。
 *
 * 原来固定取末 40 个字符，结果这两个目录都显示成 `…\kambo_v2`：
 *   E:\Kiel\Desktop\Comfy\LoRA\train\kambo_v2
 *   E:\Kiel\Desktop\Comfy\kambo\kambo_v2
 * 末段相同、只有中间不同，所以保留"末段 + 倒数第二段的父级"，让区别露出来。
 */
function shortPath(p) {
  const MAX = 40;
  if (p.length <= MAX) return p;
  const parts = p.split(/[\\/]/).filter(Boolean);
  if (parts.length >= 2) {
    // 末两段：kambo\kambo_v2、train\kambo_v2 —— 足以区分同名的兄弟目录
    const tail = '…\\' + parts.slice(-2).join('\\');
    if (tail.length <= MAX) return tail;
    return '…\\' + parts[parts.length - 1];
  }
  return '…' + p.slice(-(MAX - 1));
}

async function saveSettings() {
  const body = {
    root: document.getElementById('rootInput').value.trim(),
    app_id: document.getElementById('appIdInput').value.trim(),
    secret_key: document.getElementById('secretInput').value.trim(),
  };
  const stateEl = document.getElementById('settingsState');

  // 格式可疑就先问一句：贴错了直接保存，之后只会得到一句看不懂的 52003
  const problems = checkBaiduCredentials(body.app_id, body.secret_key);
  if (problems.length) {
    const msg = '凭据看起来不完整：\n\n' + problems.join('\n')
      + '\n\n可能是粘贴时漏了。仍要保存吗？';
    if (!confirm(msg)) {
      stateEl.textContent = '已取消保存';
      stateEl.className = 'small text-warning me-auto';
      return;
    }
  }

  try {
    const out = await api('/config', { method: 'POST', body: JSON.stringify(body) });
    stateEl.textContent = '已保存';
    document.getElementById('secretInput').value = '';
    toast('设置已保存', 'success');
    if (out.config && out.config.root) {
      await applyRoot(out.config.root);
      document.getElementById('settingsModal').querySelector('.btn-close').click();
    }
  } catch (e) {
    stateEl.textContent = '';
    toast('保存失败：' + e.message, 'danger');
  }
}

/* ------------------------------------------------------------------ */
/* 文件列表                                                            */
/* ------------------------------------------------------------------ */

async function loadList() {
  if (!state.root) return;
  const listEl = document.getElementById('fileList');
  listEl.innerHTML = '<div class="p-3 text-muted small">加载中…</div>';
  // 换目录后搜索结果是上一个目录的，必须作废，否则新目录会显示旧目录的命中集
  state.searchHits = null;
  state.searchByStem = null;
  state.searchMeta = null;
  state.searchSeq += 1;
  try {
    const data = await api(`/list?root=${encodeURIComponent(state.root)}`);
    state.items = data.items;

    // 顶栏徽章只表示翻译凭据状态（loadConfig 里设置）。这里原来把
    // `${captioned}/${total}` 写进同一个元素，把凭据状态冲掉了——
    // 数据集进度归文件列表表头，两者语义不同，不能共用一个位置。
    document.getElementById('fileCount').textContent =
      `${data.stats.captioned}/${data.stats.total} 已标注`;

    renderFileList();
    // 有搜索词的话，列表换完要重新搜一遍（新目录、新正文）
    if (state.fileQuery.trim()) scheduleSearch();
  } catch (e) {
    listEl.innerHTML = '';
    const err = document.createElement('div');
    err.className = 'p-3 text-danger small';
    err.textContent = '加载失败：' + e.message;
    listEl.append(err);
  }
}

/** 按当前搜索词过滤后的条目。
 *
 * 有服务端结果（searchHits）就以它为准：编号命中或正文命中都算，顺序沿用
 * state.items 的原有排序，避免搜一次就把列表顺序打乱。
 * 还没查回来（null）时先按编号本地过滤，保持输入时的即时反馈。
 */
function visibleItems() {
  const q = state.fileQuery.trim().toLowerCase();
  if (!q) return state.items;
  if (state.searchHits) {
    return state.items.filter((i) => state.searchHits.has(i.stem));
  }
  return state.items.filter((i) => i.stem.toLowerCase().includes(q));
}

function renderFileList() {
  const listEl = document.getElementById('fileList');
  const items = visibleItems();

  listEl.textContent = '';
  listEl.classList.toggle('thumb-mode', state.thumbMode);

  // 过滤提示：只在有搜索词时出现，避免常态占位
  const hintEl = document.getElementById('fileFilterHint');
  if (state.fileQuery.trim()) {
    hintEl.textContent = filterHintText(items.length);
    hintEl.classList.add('active');
  } else {
    hintEl.textContent = '';
    hintEl.classList.remove('active');
  }

  if (!items.length) {
    // 搜索词是用户输入，必须走 textContent：这里的提示文案带插值，
    // 用 innerHTML 就等于把搜索框当注入通道。
    const empty = document.createElement('div');
    empty.className = 'p-3 text-muted small';
    empty.textContent = state.items.length
      ? `没有匹配「${state.fileQuery}」的文件`
      : '目录里没有图片';
    listEl.append(empty);
    return;
  }

  items.forEach((item) => listEl.append(buildFileRow(item)));
}

/** 过滤提示的文案。中文查询要把「覆盖不全」这件事讲明白，
 * 否则用户搜「舌头」只出 2 张，会以为数据集里就只有 2 张。 */
function filterHintText(matched) {
  const total = state.items.length;
  const meta = state.searchMeta;
  if (!meta || meta.q !== state.fileQuery.trim()) {
    return `匹配 ${matched} / ${total}`;
  }
  if (meta.mode !== 'zh') return `匹配 ${matched} / ${total}`;
  if (meta.en_source === 'no_credentials') {
    return `中文仅覆盖已翻译的句子 · 匹配 ${matched} / ${total}`;
  }
  if (meta.en_query) {
    return `中文 + 英文「${meta.en_query}」· 匹配 ${matched} / ${total}`;
  }
  return `中文仅覆盖已翻译的句子 · 匹配 ${matched} / ${total}`;
}

/** 搜服务端。输入防抖 260ms，中文查询会走一次翻译，别按键就发请求。 */
let searchTimer = null;
function scheduleSearch() {
  clearTimeout(searchTimer);
  const q = state.fileQuery.trim();
  if (!q) {
    state.searchHits = null;
    state.searchByStem = null;
    state.searchMeta = null;
    state.searchSeq += 1;   // 作废在途请求
    renderFileList();
    // 清空搜索要把右侧的橙色一起撤掉，否则高亮会挂在一个已经不作数的查询上
    if (state.sentences.length && !state.rawMode) renderEditor();
    return;
  }
  searchTimer = setTimeout(runSearch, 260);
}

async function runSearch() {
  const q = state.fileQuery.trim();
  if (!q || !state.root) return;
  const seq = ++state.searchSeq;
  try {
    const data = await api(
      `/search?root=${encodeURIComponent(state.root)}&q=${encodeURIComponent(q)}`);
    // 输入已经变了，这次结果过期——直接丢掉，否则会把旧结果画上去
    if (seq !== state.searchSeq) return;
    state.searchHits = new Set(data.stems || []);
    state.searchByStem = new Map((data.items || []).map((i) => [i.stem, i]));
    state.searchMeta = data;
  } catch (e) {
    if (seq !== state.searchSeq) return;
    // 搜索失败退回本地按编号过滤，不至于整个列表空掉
    state.searchHits = null;
    state.searchByStem = null;
    state.searchMeta = null;
    toast('搜索失败：' + e.message, 'warning');
  }
  renderFileList();
  // 右侧逐句对照要跟着刷新：搜索命中的词得当场变橙，
  // 不然用户搜完还得手动切一次文件才看得到高亮。
  // 只在句子已经加载出来时重绘，避免打断「加载字幕…」的中间态。
  if (state.sentences.length && !state.rawMode) {
    renderEditor();
    scrollToFirstHit();
  }
}

/** 把第一个命中句滚进视野。搜完盯着列表找是哪句太费劲，直接带过去。 */
function scrollToFirstHit() {
  const first = document.querySelector('#editorPane .word.hit');
  if (!first) return;
  const pair = first.closest('.sent-pair');
  if (pair) pair.scrollIntoView({ block: 'center', behavior: 'smooth' });
}

function buildFileRow(item) {
  const el = document.createElement('div');
  el.className = 'list-group-item';
  if (item.stem === state.currentStem) el.classList.add('active');
  el.dataset.stem = item.stem;

  // 命中片段只从服务端结果里取。本地按编号过滤时没有正文，自然也没有片段。
  const hit = state.searchByStem ? state.searchByStem.get(item.stem) : null;

  if (state.thumbMode) {
    // 缩略图视图：图占满宽，编号和灯压在图上
    const wrap = document.createElement('div');
    wrap.className = 'thumb-wrap';

    const img = document.createElement('img');
    img.className = 'thumb-img';
    img.loading = 'lazy';        // 60 张一起加载会挤占带宽，交给浏览器排队
    img.decoding = 'async';
    img.alt = item.stem;
    img.src = `${API}/thumb?root=${encodeURIComponent(state.root)}`
            + `&stem=${encodeURIComponent(item.stem)}&w=160`;
    img.onerror = () => { img.style.visibility = 'hidden'; };
    wrap.append(img);

    if (hit && (hit.snippet || hit.zh)) el.classList.add('has-hit');

    const bar = document.createElement('div');
    bar.className = 'thumb-bar';

    const dot = document.createElement('span');
    const style = dotStyle(item, item.stem);
    dot.className = 'dot ' + style.cls;
    dot.title = style.title;

    const label = document.createElement('span');
    label.className = 'thumb-label';
    label.textContent = item.stem;

    bar.append(dot, label);
    wrap.append(bar);

    // 缩略图格子只有 140px 高，塞不下第二行文字，命中片段挂 tooltip；
    // 列表视图有位置，见下面的 .file-hit。
    if (hit && hit.snippet) el.title = hit.snippet;

    el.append(wrap);
  } else {
    const dot = document.createElement('span');
    const style = dotStyle(item, item.stem);
    dot.className = 'dot ' + style.cls;
    dot.title = style.title;

    const label = document.createElement('span');
    label.className = 'file-name';
    label.textContent = item.stem;

    el.append(dot, label);

    if (hit && hit.snippet) {
      // 过滤后只剩编号会让人不明白为什么命中，把命中的那句带出来。
      // 用 textContent：片段是磁盘上的字幕原文，同样是不可信数据。
      const snip = document.createElement('span');
      snip.className = 'file-hit';
      snip.textContent = hit.snippet;
      el.append(snip);
    }
  }

  el.onclick = () => selectFile(item.stem);
  return el;
}

function highlightCurrentFile() {
  document.querySelectorAll('#fileList .list-group-item').forEach((el) => {
    el.classList.toggle('active', el.dataset.stem === state.currentStem);
  });
  // 缩略图视图下，切图后把选中项滚进视野（60 张一列，不滚就找不到自己在哪）
  const active = document.querySelector('#fileList .list-group-item.active');
  if (active) {
    active.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  }
}

/* ------------------------------------------------------------------ */
/* 选择文件                                                            */
/* ------------------------------------------------------------------ */

async function selectFile(stem) {
  if (state.dirty && !confirm('当前文件有未保存的修改，确定切换吗？')) {
    return;
  }
  state.currentStem = stem;
  highlightCurrentFile();
  state.dirty = false;
  state.rawMode = false;
  // 清掉上一份的比对基准：加载失败时不能拿旧文件的内容去比
  state.savedText = '';
  // 撤销栈属于当前文件，换文件必须清空，否则会把上一份的内容撤到这一份上
  state.undoStack.length = 0;
  state.redoStack.length = 0;
  updateHistoryButtons();
  setSaveState('已加载', false);

  const item = state.items.find((i) => i.stem === stem);
  renderImage(item);
  // 历史按钮：有 .bak 就一定有东西可看（至少能和初始版本对比）。
  // 保存过但没 .bak 的情况在加载完字幕后再由 refreshHistoryAvailability 补判。
  syncHistoryButton(!!(item && item.backed_up));
  // renderImage 里若因触屏等原因没建 magApi，这里会把 +/- 置灰，
  // 避免用户对着按钮猛点却毫无反应
  syncMagControls();

  document.getElementById('editorPane').innerHTML =
    '<div class="text-muted small p-3">加载字幕…</div>';

  try {
    const data = await api(
      `/caption?root=${encodeURIComponent(state.root)}&stem=${encodeURIComponent(stem)}`);
    state.sentences = data.sentences || [];
    // 分隔符和句子等长；老数据/异常情况用 syncSeps 补齐
    state.seps = Array.isArray(data.seps) ? data.seps.slice() : [];
    syncSeps();
    // 记下磁盘上的版本，用来判断「到底有没有和磁盘不一致」。
    // 没有它的话，撤销回到原状后灯仍然是橙色，用户会以为还有东西没保存。
    state.savedText = (data.text || '').trim();
    // 服务端会连带返回缓存里的译文；长度必须和句子数对齐，
    // 否则渲染时按索引取会错位。
    const cached = Array.isArray(data.translations) ? data.translations : [];
    state.translations = state.sentences.map((_, i) =>
      (cached[i] && typeof cached[i].text === 'string' ? { text: cached[i].text } : null));
    renderEditor();
  } catch (e) {
    document.getElementById('editorPane').innerHTML = '';
    const err = document.createElement('div');
    err.className = 'p-3 text-danger small';
    err.textContent = '加载字幕失败：' + e.message;
    document.getElementById('editorPane').append(err);
  }
}

function renderImage(item) {
  const pane = document.getElementById('imagePane');
  pane.textContent = '';
  document.getElementById('imageTitle').textContent = item ? item.image : '图片';
  document.getElementById('imageDim').textContent = '';
  // 没选中图时「在资源管理器里定位」无从下手，置灰而不是点了没反应
  document.getElementById('btnRevealImage').disabled = !item;
  if (!item) return;

  const img = document.createElement('img');
  img.src = `${API}/image?root=${encodeURIComponent(state.root)}&name=${encodeURIComponent(item.image)}`;
  img.alt = item.image;
  img.onload = () => {
    document.getElementById('imageDim').textContent = `${img.naturalWidth}×${img.naturalHeight}`;
  };
  img.onerror = () => {
    pane.innerHTML = '<div class="text-danger small p-3">图片加载失败</div>';
  };
  // 取景框要以 img 为定位基准，外面包一层 stage；放大面板挂 body 上做 fixed
  const stage = document.createElement('div');
  stage.className = 'mag-stage';
  stage.append(img);
  pane.append(stage);
  setupMagnifier(pane, stage, img);
}

/* ------------------------------------------------------------------ */
/* 悬浮放大镜：鼠标悬浮图片时，光标处画取景框，下缘面板显示放大的细节    */
/* ------------------------------------------------------------------ */

const MAG_ZOOMS = [1, 2, 3, 4];

// 放大镜的监听器属于当前这张图：换图时旧的 window 级监听器和旧面板必须撤掉，
// 否则每选一次文件就攒一层监听
let magCleanup = null;
// 当前这张图的放大镜控制入口，供头部的开关按钮调用
let magApi = null;

function setupMagnifier(pane, stage, img) {
  if (magCleanup) magCleanup();
  magCleanup = null;
  magApi = null;
  // 悬浮是鼠标特有的交互：触屏设备整个功能不启用，保持原样
  if (!window.matchMedia('(hover: hover) and (pointer: fine)').matches) return;

  const ac = new AbortController();
  const signal = ac.signal;

  const view = document.createElement('div');
  view.className = 'mag-view';

  // 面板里只放放大画面和一行说明；倍率控件在头部表头（固定不动的），
  // 因为面板会随光标翻边，放在这里鼠标追不上。
  const zoomTag = document.createElement('span');
  zoomTag.className = 'mag-zoom-label';

  const hint = document.createElement('span');
  hint.className = 'mag-hint';
  hint.textContent = 'Alt+滚轮 调倍率';

  const bar = document.createElement('div');
  bar.className = 'mag-bar';
  bar.append(zoomTag, hint);

  const panel = document.createElement('div');
  panel.className = 'mag-panel';
  panel.hidden = true;
  panel.append(view, bar);
  document.body.append(panel);

  // 取景框画在图上，标出面板正在显示的那一小块
  const region = document.createElement('div');
  region.className = 'mag-region';
  region.hidden = true;
  stage.append(region);

  let lastEvent = null;   // 滚动、改倍率后用最后一次的鼠标位置重算
  let lastCursorY = null; // 面板该贴上缘还是下缘，由光标在 pane 里的位置决定
  let enabled = state.magOn;
  let zoomIdx = MAG_ZOOMS.indexOf(state.magZoom);
  if (zoomIdx < 0) zoomIdx = 1;

  const clamp = (v, lo, hi) => Math.min(Math.max(v, lo), hi);

  function placePanel() {
    // pane 是 overflow:auto 的滚动容器，absolute 元素会跟着内容滚走；
    // fixed + 每次按 pane 可视矩形重算，面板才能一直钉在 pane 可视区里
    const r = pane.getBoundingClientRect();
    if (r.width < 60 || r.bottom < 0 || r.top > window.innerHeight) { hide(); return; }
    const ph = panel.offsetHeight;
    const topEdge = Math.round(r.top + 10);
    const bottomEdge = Math.round(r.bottom - ph - 10);

    // 面板要落在光标的另一半区，别压住正在看的地方。
    // 光标在下半区就贴上缘，在上半区就贴下缘——看长图下部时这正是被挡的场景。
    const cursorLow = lastCursorY != null && lastCursorY > r.top + r.height / 2;
    let top = cursorLow ? topEdge : bottomEdge;

    // 极端情况（pane 比面板高不了多少）两侧都会压着光标，退到更空的一侧
    if (lastCursorY != null && lastCursorY >= top && lastCursorY <= top + ph) {
      const spaceAbove = lastCursorY - r.top;
      const spaceBelow = r.bottom - lastCursorY;
      top = spaceAbove > spaceBelow ? topEdge : bottomEdge;
    }

    panel.style.left = Math.round(r.left + r.width / 2 - panel.offsetWidth / 2) + 'px';
    panel.style.top = top + 'px';
  }

  function update(e) {
    if (!enabled || !img.naturalWidth) return;
    lastCursorY = e.clientY;
    const r = img.getBoundingClientRect();
    const cx = e.clientX - r.left;
    const cy = e.clientY - r.top;
    // 光标落在图外（留白/滚动出去）就收起
    if (cx < 0 || cy < 0 || cx > r.width || cy > r.height) { hide(); return; }

    // 光标越过 pane 中线时要换边。这里只管位置，不重算背景——
    // placePanel 内部会按 lastCursorY 决定贴上缘还是下缘
    placePanel();

    const z = MAG_ZOOMS[zoomIdx];
    const nw = img.naturalWidth, nh = img.naturalHeight;
    const vw = view.clientWidth, vh = view.clientHeight;
    // 面板半宽换算成原始像素；图比面板能装下的还小就直接居中，否则 clamp 区间会倒挂
    const halfW = vw / (2 * z), halfH = vh / (2 * z);
    const sx = (cx / r.width) * nw;
    const sy = (cy / r.height) * nh;
    const px = (nw * z <= vw) ? nw / 2 : clamp(sx, halfW, nw - halfW);
    const py = (nh * z <= vh) ? nh / 2 : clamp(sy, halfH, nh - halfH);

    view.style.backgroundImage = `url("${img.currentSrc || img.src}")`;
    view.style.backgroundSize = `${nw * z}px ${nh * z}px`;
    view.style.backgroundPosition =
      `${(vw / 2 - px * z).toFixed(1)}px ${(vh / 2 - py * z).toFixed(1)}px`;

    // 取景框大小 = 面板视口覆盖的原始区域折算回显示尺寸
    const rw = (halfW * 2) * (r.width / nw);
    const rh = (halfH * 2) * (r.height / nh);
    region.hidden = false;
    region.style.width = rw.toFixed(1) + 'px';
    region.style.height = rh.toFixed(1) + 'px';
    region.style.left = (cx - rw / 2).toFixed(1) + 'px';
    region.style.top = (cy - rh / 2).toFixed(1) + 'px';
  }

  function show(e) {
    if (!enabled) return;
    // 先定光标位置再定位：placePanel 靠 lastCursorY 决定贴哪一边
    lastCursorY = e.clientY;
    panel.hidden = false;
    placePanel();
    update(e);
  }

  function hide() {
    panel.hidden = true;
    region.hidden = true;
    lastEvent = null;
    lastCursorY = null;
  }

  // 面板整体 pointer-events:none，光标穿过它仍算在图上，
  // 所以只有真正离开 stage 才算离开
  function maybeHide(e) {
    const to = e.relatedTarget;
    if (to && stage.contains(to)) return;
    hide();
  }

  // 头部 +/- 的禁用态由当前倍率决定。
  // 必须让 setZoom 自己调，不要指望各个调用方记得同步：
  // 滚轮、按钮、切图三条路径都要正确，漏一处就会出现"4× 了 + 还能点"。
  function syncZoomButtons() {
    const out = document.getElementById('btnMagOut');
    const inc = document.getElementById('btnMagIn');
    if (out) out.disabled = zoomIdx === 0;
    if (inc) inc.disabled = zoomIdx === MAG_ZOOMS.length - 1;
  }

  function setZoom(idx) {
    zoomIdx = clamp(idx, 0, MAG_ZOOMS.length - 1);
    state.magZoom = MAG_ZOOMS[zoomIdx];
    const text = MAG_ZOOMS[zoomIdx] + '×';
    zoomTag.textContent = text;
    // 头部的倍率显示和 +/- 按钮跟着同步；面板可能是隐藏的，两边都要更新
    const headLabel = document.getElementById('magZoomLabel');
    if (headLabel) headLabel.textContent = text;
    syncZoomButtons();
    if (lastEvent) update(lastEvent);
  }

  // 供头部按钮调用：关掉时收回面板；开着且光标还在图上，立刻显示出来
  function setOn(on) {
    enabled = !!on;
    // 重开开关时把 +/- 的禁用态重新对一遍（倍率可能已变过）
    syncZoomButtons();
    if (!enabled) { hide(); return; }
    if (lastEvent) { panel.hidden = false; placePanel(); update(lastEvent); }
  }

  // 头部 +/- 按钮
  function zoomBy(delta) {
    setZoom(zoomIdx + delta);
  }

  stage.addEventListener('mouseenter', (e) => { lastEvent = e; show(e); }, { signal });
  stage.addEventListener('mousemove', (e) => { lastEvent = e; update(e); }, { signal });
  stage.addEventListener('mouseleave', maybeHide, { signal });
  // 滚动不冒泡，但 capture 能一并接到 pane 内滚动和页面滚动：
  // 光标没动、图动了，mouseleave 不会触发，必须按最后位置重算
  window.addEventListener('scroll', () => {
    if (panel.hidden) return;
    placePanel();
    if (lastEvent) update(lastEvent); else hide();
  }, { capture: true, passive: true, signal });
  window.addEventListener('resize', () => {
    if (panel.hidden) return;
    placePanel();
    if (lastEvent) update(lastEvent);
  }, { signal });

  // 滚轮调倍率：必须按 Alt。
  //
  // 之前是"能调就吃、到边界才放行"，那是个错误设计：倍率在中间几档时
  // 滚轮完全滚不动长图，想往下看必须先滚到 1×，而界面上没有任何提示。
  // 触控板更糟——两指滑动就是滚轮事件，想滚图会一路改倍率。
  //
  // 现在滚轮的语义唯一：不加修饰键 = 滚动容器，Alt+滚轮 = 调倍率。
  // 不用 Ctrl 是因为那是浏览器的页面缩放，不该抢。
  function wheelZoom(e) {
    if (!enabled || !e.altKey) return;
    // 到上下限也拦下来：用户按着 Alt 显然是在调倍率，
    // 这时让页面跟着滚一下反而突兀
    e.preventDefault();
    const next = clamp(zoomIdx + (e.deltaY < 0 ? 1 : -1), 0, MAG_ZOOMS.length - 1);
    if (next === zoomIdx) return;
    lastEvent = e;
    setZoom(next);
  }
  stage.addEventListener('wheel', wheelZoom, { passive: false, signal });
  // 面板整体 pointer-events:none，光标"穿过"它时仍算在图上，
  // 所以滚轮事件自然会落到 stage，这里不必再挂面板

  setZoom(zoomIdx);

  magApi = { setOn, zoom: zoomBy, syncZoomButtons };
  syncZoomButtons();
  magCleanup = () => { ac.abort(); panel.remove(); region.remove(); };
}

/* ------------------------------------------------------------------ */
/* 编辑器渲染                                                          */
/* ------------------------------------------------------------------ */

function renderEditor() {
  const pane = document.getElementById('editorPane');
  pane.textContent = '';

  if (!state.sentences.length) {
    pane.innerHTML = '<div class="text-muted small p-3">这个文件还没有字幕内容</div>';
    updateWordCount();
    return;
  }

  if (state.rawMode) {
    renderRawMode(pane);
    return;
  }

  state.sentences.forEach((en, i) => {
    pane.append(buildPair(en, i));
  });
  updateWordCount();
}

function buildPair(en, i, hits = currentHits()) {
  const wrap = document.createElement('div');
  wrap.className = 'sent-pair';
  wrap.dataset.index = String(i);

  // --- 英文 ---
  const enBox = document.createElement('div');
  enBox.className = 'sent-en';

  const idx = document.createElement('span');
  idx.className = 'idx';
  idx.textContent = String(i + 1);

  const enText = document.createElement('span');
  enText.className = 'en-text';
  enText.append(buildWordSpans(en, hits));

  enBox.append(idx, enText);

  // 悬浮高亮 + 点击选词（替换原来的拖拽划词）。
  // 事件挂在容器上做委托，不逐个 span 绑 —— 一句话几十个词，重建时省掉一堆监听器。
  bindWordPicking(enText, i);

  // --- 中文 ---
  const zhBox = document.createElement('div');
  zhBox.className = 'sent-zh';

  const zh = state.translations[i];
  if (!zh) {
    const ph = document.createElement('span');
    ph.className = 'zh-placeholder';
    ph.textContent = '（未翻译）点右上角「翻译本图」';
    zhBox.append(ph);
  } else if (zh.error) {
    const er = document.createElement('span');
    er.className = 'zh-error';
    er.textContent = '翻译失败：' + zh.error;
    zhBox.append(er);
    wrap.classList.add('has-error');
  } else {
    const ta = document.createElement('textarea');
    ta.rows = 1;
    ta.value = zh.text;
    ta.spellcheck = false;

    // 中文命中：textarea 内部没法只给某几个字上色，
    // 所以退一步——整句加 .zh-hit 让边框和底色变橙，并把命中的词标在行首，
    // 用户顺着橙色句子就能看到中文里确实有那个词。
    if (hits && hits.zh && zh.text.includes(hits.zh)) {
      ta.classList.add('zh-hit');
      ta.title = `这句中文含「${hits.zh}」`;
    }

    // 连续打字算一次编辑：聚焦时记下原文，失焦且有变化才压栈，
    // 否则每敲一个字都会产生一条撤销记录。
    let before = null;
    ta.addEventListener('focus', () => {
      before = state.translations[i] ? state.translations[i].text : '';
    });
    ta.addEventListener('blur', () => {
      if (before === null) return;
      const now = state.translations[i] ? state.translations[i].text : '';
      if (now !== before) {
        // 注意：此时改动已经写进 state，所以快照要手动还原 before 再压栈
        const cur = state.translations[i] ? state.translations[i].text : '';
        state.translations[i] = { text: before };
        pushHistory(`修改第 ${i + 1} 句中文`);
        state.translations[i] = { text: cur };
      }
      before = null;
    });

    ta.addEventListener('input', () => {
      state.translations[i].text = ta.value;
      autoGrow(ta);
      markDirty();
    });
    zhBox.append(ta);
    requestAnimationFrame(() => autoGrow(ta));
  }

  // --- 操作条 ---
  const actions = document.createElement('div');
  actions.className = 'pair-actions';

  const btnRetrans = document.createElement('button');
  btnRetrans.className = 'btn btn-outline-secondary';
  btnRetrans.textContent = '重翻这句';
  btnRetrans.onclick = () => translateRange([i], true);

  const btnCopy = document.createElement('button');
  btnCopy.className = 'btn btn-outline-secondary';
  btnCopy.textContent = '复制中文';
  btnCopy.onclick = () => {
    const t = state.translations[i];
    navigator.clipboard.writeText(t ? t.text : '');
    toast('已复制', 'success');
  };

  // 只清中文：英文原句保留，下次可以重翻。
  // 单独拆出来是因为原来的「删这句」一键把英文和中文一起删了，
  // 而校对时更常见的是「这句中文翻得不对，我要重来」，英文本身是好的。
  const btnClearZh = document.createElement('button');
  btnClearZh.className = 'btn btn-outline-warning';
  btnClearZh.textContent = '清中文';
  btnClearZh.title = '只清除这句的中文译文，英文保留';
  btnClearZh.onclick = () => {
    if (!state.translations[i]) {
      toast('这句还没有中文', 'info');
      return;
    }
    pushHistory(`清除第 ${i + 1} 句中文`);
    const english = state.sentences[i];
    state.translations[i] = null;
    // 不标 dirty：中文从不写进 txt，清掉它不影响要保存的内容。
    // 标了会触发 beforeunload，用户想刷新或重新进入就被拦，
    // 而这里其实没有任何东西需要保存。
    renderEditor();
    toast('已清除中文，可重新翻译', 'info');

    // 同时让服务端缓存失效，否则切换文件再回来中文会从缓存复活
    api('/translations/forget', {
      method: 'POST',
      body: JSON.stringify({ sentences: [english] }),
    }).catch(() => {
      // 缓存清理失败不影响界面，下次重翻会覆盖它
    });
  };

  // 删整句：明确要连英文一起删，才走这里
  const btnDel = document.createElement('button');
  btnDel.className = 'btn btn-outline-danger';
  btnDel.textContent = '删整句';
  btnDel.title = '把英文和中文一起删掉';
  btnDel.onclick = () => {
    const preview = en.length > 40 ? en.slice(0, 40) + '…' : en;
    if (!confirm(`删除整句（英文 + 中文）？\n\n${preview}\n\n可以撤销。`)) return;
    pushHistory(`删除第 ${i + 1} 句`);
    state.sentences.splice(i, 1);
    state.translations.splice(i, 1);
    // 被删那句的分隔符要一起走。若只删句子不删分隔符，
    // 删掉段落末尾的句子后，前一句会凭空多吞一个空行。
    state.seps.splice(i, 1);
    markDirty();
    renderEditor();
    toast('已删除整句（可撤销）', 'info');
  };

  actions.append(btnRetrans, btnCopy, btnClearZh, btnDel);

  wrap.append(enBox, zhBox, actions);
  return wrap;
}

function autoGrow(ta) {
  ta.style.height = 'auto';
  ta.style.height = Math.min(ta.scrollHeight + 2, 420) + 'px';
}

function updateWordCount() {
  const words = state.sentences.join(' ').split(/\s+/).filter(Boolean).length;
  document.getElementById('wordCount').textContent =
    `${state.sentences.length} 句 · ${words} 词`;
}

/* ------------------------------------------------------------------ */
/* 选中替换                                                            */
/* ------------------------------------------------------------------ */

let selectionBar = null;

function removeSelectionBar() {
  if (selectionBar) {
    selectionBar.remove();
    selectionBar = null;
  }
}

/* ------------------------------------------------------------------ */
/* 选词                                                                */
/*                                                                     */
/* 原来靠鼠标拖拽划词（window.getSelection），两个问题：                 */
/*  1. 一句话很长时，想精确框选一个词要拖得很小心                       */
/*  2. 触屏上根本没法划词                                               */
/* 改成「悬浮变色 + 点击选中」：每个词是独立的 span，悬浮时背景变橙，    */
/* 点一下选中，Shift+点击扩展成短语。双击仍然可以走浏览器原生选词，      */
/* 复制原文的能力没丢。                                                 */
/* ------------------------------------------------------------------ */

// 用一串捕获组切分，保证 join('') 能还原原文（空格、标点都不能丢）
const WORD_SPLIT = /([A-Za-z0-9''\-]+)/;

/** 当前搜索在逐句对照里应该高亮什么。null = 不高亮。
 *
 * 英文按词首匹配，和路由那边同一套语义；中文查询算的两件事分开给：
 * 英文用服务端翻出来的 en_query，中文原文用 q 自己去比对译文。
 * 结果可能是上一次查询留下的（用户还在打字），q 对不上就整份不作数。
 */
function currentHits() {
  const q = (state.fileQuery || '').trim();
  const meta = state.searchMeta;
  if (!q || !meta || meta.q !== q) return null;
  const cjk = /[\u4e00-\u9fff]/.test(q);
  const tokens = cjk
    ? ((meta.en_query || '').match(/[A-Za-z0-9'’\-]+/g) || []).map((t) => t.toLowerCase())
    : (q.match(/[A-Za-z0-9'’\-]+/g) || []).map((t) => t.toLowerCase());
  return { tokens, zh: cjk ? q : '' };
}

function wordHasHit(lowerWord, hits) {
  return !!hits && hits.tokens.some((t) => lowerWord.startsWith(t));
}

function buildWordSpans(en, hits) {
  const frag = document.createDocumentFragment();
  // split 是 String 的方法，正则只是分隔符参数：en.split(WORD_SPLIT)。
  // 写成 WORD_SPLIT.split(en) 会得到 split is not a function。
  en.split(WORD_SPLIT).forEach((piece, k) => {
    if (!piece) return;
    if (k % 2 === 1) {
      // 奇数下标 = 被捕获的单词
      const w = document.createElement('span');
      w.className = 'word';
      w.textContent = piece;
      w.dataset.word = piece;
      if (wordHasHit(piece.toLowerCase(), hits)) w.classList.add('hit');
      frag.append(w);
    } else {
      // 偶数下标 = 词之间的原始分隔（空格、逗号、括号…），原样保留保证可逆
      frag.append(document.createTextNode(piece));
    }
  });
  return frag;
}

// 记录每个句子当前选中的词区间，Shift+点击时用于扩展
const wordPick = { index: -1, anchor: -1 };

function bindWordPicking(enText, index) {
  enText.addEventListener('click', (ev) => {
    const target = ev.target.closest('.word');
    if (!target) {
      // 点到空白处：清掉选词
      clearWordSelection(enText);
      return;
    }
    const words = [...enText.querySelectorAll('.word')];
    const pos = words.indexOf(target);

    let range;
    if (ev.shiftKey && wordPick.index === index && wordPick.anchor >= 0) {
      // Shift+点击：从锚点扩到当前词
      const [a, b] = [wordPick.anchor, pos].sort((x, y) => x - y);
      range = [a, b];
    } else {
      wordPick.index = index;
      wordPick.anchor = pos;
      range = [pos, pos];
    }

    applyWordRange(enText, words, range, index);
  });
}

function clearWordSelection(enText) {
  enText.querySelectorAll('.word.picked').forEach((el) => el.classList.remove('picked'));
  removeSelectionBar();
}

function applyWordRange(enText, words, range, index) {
  words.forEach((el) => el.classList.remove('picked'));
  const picked = words.slice(range[0], range[1] + 1);
  picked.forEach((el) => el.classList.add('picked'));

  // 拼回选中的原文：不是简单 join(' ')，因为原文里词之间的空白可能是换行/多空格。
  // 直接按 DOM 文本拼接，能保住原始间隔。
  const text = picked.map((el) => el.textContent).join(' ');
  if (!text) return;

  const rect = picked[0].getBoundingClientRect();
  const lastRect = picked[picked.length - 1].getBoundingClientRect();
  showSelectionBar(index, text, rect, lastRect);
}

function showSelectionBar(index, picked, firstRect, lastRect) {
  removeSelectionBar();

  const bar = document.createElement('div');
  bar.className = 'position-fixed d-flex gap-1 p-1 bg-dark rounded shadow';
  bar.style.zIndex = '1080';

  // 工具条宽度随内容变化，先挂到 body 上量出实际宽度再定位，
  // 否则靠近右边缘时会被裁掉。
  bar.style.top = '0px';
  bar.style.left = '-9999px';
  document.body.append(bar);
  selectionBar = bar;

  // 点工具条会让词失去焦点，但这里没有原生选区，只需阻止冒泡防止触发清空
  bar.addEventListener('mousedown', (ev) => ev.preventDefault());
  bar.addEventListener('click', (ev) => ev.stopPropagation());

  const mk = (label, cls, handler) => {
    const b = document.createElement('button');
    b.className = `btn btn-sm ${cls}`;
    b.textContent = label;
    b.onclick = handler;
    return b;
  };

  // 替换为…
  // 注意：不能用 window.prompt —— ComfyUI Desktop 基于 Electron，原生 prompt 被禁用，
  // 调用后直接返回 null 或静默失败，表现为「点了没反应」。改用 Bootstrap 弹窗。
  bar.append(mk('替换为…', 'btn-light', () => {
    openReplaceDialog(index, picked);
  }));

  // 删除选中的词
  bar.append(mk('删除词', 'btn-outline-light', () => {
    if (!confirm(`从英文里删除这段？\n\n${picked}\n\n可以撤销。`)) return;
    applyEnglishEdit(index, picked, '', `删除「${picked.slice(0, 16)}」`);
  }));

  // 查一下这句的中文，把选中的英文单独翻出来供参考
  bar.append(mk('翻译选中', 'btn-outline-light', async () => {
    try {
      const out = await api('/translate', {
        method: 'POST',
        body: JSON.stringify({ sentences: [picked] }),
      });
      const r = out.results && out.results[0];
      const text = r && r.translated ? r.translated
        : (r && r.error ? `失败：${r.error}` : '(无结果)');
      showResultDialog('选中片段译文', picked, text);
    } catch (e) {
      toast('翻译失败：' + e.message, 'danger');
    }
  }));

  bar.append(mk('×', 'btn-outline-secondary', () => {
    const box = document.querySelector(`.sent-pair[data-index="${index}"] .en-text`);
    if (box) clearWordSelection(box);
    else removeSelectionBar();
  }));

  // 现在才量宽度：工具条已在 DOM 里，offsetWidth 有效
  const bw = bar.offsetWidth || 240;
  let left = firstRect.left;
  // 不超出右边界
  left = Math.min(Math.max(8, left), Math.max(8, window.innerWidth - bw - 8));
  // 默认放选中词上方；上方空间不够就翻到下方
  let top = firstRect.top - 42;
  if (top < 8) top = Math.min(lastRect.bottom + 8, window.innerHeight - 48);
  bar.style.top = `${top}px`;
  bar.style.left = `${left}px`;
}

/* ------------------------------------------------------------------ */
/* 弹窗（替代被 Electron 禁用的 window.prompt）                         */
/* ------------------------------------------------------------------ */

let pendingReplace = null;
// 打开弹窗时的异步任务：译文/候选词回来时如果弹窗已经关了或换了词，就丢弃结果
let replaceToken = 0;

function openReplaceDialog(index, picked) {
  pendingReplace = { index, picked };
  document.getElementById('replaceOriginal').textContent = picked;
  document.getElementById('replaceOriginalZh').textContent = '';
  // tooltip 也要清：上一轮的「Danbooru 热度」留着会挂到新词上
  document.getElementById('replaceOriginalZh').title = '';
  // 清掉上一轮的输入辅助（候选、语言标记、回译）
  document.getElementById('replaceInputMode').textContent = '';
  document.getElementById('inputSuggest').textContent = '';
  document.getElementById('inputSuggestEmpty').hidden = true;
  document.getElementById('inputSuggestWrap').hidden = true;
  // 上一轮的别名提示也要清，否则会挂在新的词下面
  const aliasEl = document.getElementById('replaceAliases');
  if (aliasEl) { aliasEl.textContent = ''; aliasEl.hidden = true; }
  const input = document.getElementById('replaceInput');
  input.value = '';
  renderSuggest([]);
  document.getElementById('replaceSuggestWrap').hidden = true;
  removeSelectionBar();

  const modalEl = document.getElementById('replaceModal');
  const modal = bootstrap.Modal.getOrCreateInstance(modalEl);
  modal.show();

  // 弹窗打开后自动聚焦输入框
  modalEl.addEventListener('shown.bs.modal', () => {
    input.focus();
    input.select();
  }, { once: true });

  loadReplaceHelp(picked);
}

/**
 * 词形归一化：把一个英文词压到可比较的骨架。
 *
 * 反查「乳房」得到的是 breast，而原文可能是 breasts / breast's / Breasts ——
 * 只比小写会把这类"其实和原文同一个词"的候选留着，用户点下去发现没变。
 * 这里只做粗粒度归并（复数、所有格、常见 -ing/-ed），不做词干提取。
 */
function wordStem(w) {
  let s = w.toLowerCase().replace(/[^a-z'-]/g, '');
  s = s.replace(/['''`]s?$/, '');       // breast's / breasts' → breast
  if (s.length > 4 && s.endsWith('ies')) s = s.slice(0, -3) + 'y';      // bodies → body
  // -es 只在词干以 s/x/z/ch/sh 结尾时才是复数（dresses → dress、boxes → box），
  // 否则 eye→es 会变成 ey / toe→es 变成 to，是错的
  if (s.length > 4 && /(s|x|z|ch|sh)es$/.test(s)) s = s.slice(0, -2);
  // 剩下的单一 -s：eyes → eye、tails → tail。排除 ss 结尾（glass/class 不是复数）
  if (s.length > 3 && s.endsWith('s') && !s.endsWith('ss')) s = s.slice(0, -1);
  return s;
}

/**
 * 词库访问。后端有 14 万条 Danbooru tag + 1 万条中文对照，离线可用。
 *
 * 之前这里是一张手写的 34 词同义词表 —— 覆盖太窄，用户碰到表外的词什么也拿不到。
 * 换成真实词库后，"这个词还能怎么说" 变成了 "这个前缀有哪些常见 tag"，
 * 按 Danbooru 热度排序，用户点选即可。
 */

// 搜索接口结果缓存。选中同一个词反复打开弹窗时不必每次都打后端。
const tagSearchCache = new Map();

async function searchTags(q, limit = 12) {
  const key = `${q}\u0000${limit}`;
  if (tagSearchCache.has(key)) return tagSearchCache.get(key);
  try {
    const out = await api(`/tags/search?q=${encodeURIComponent(q)}&limit=${limit}`);
    const items = Array.isArray(out.items) ? out.items : [];
    // 缓存上限兜底：弹窗里可能来回试很多词，别让它无限涨
    if (tagSearchCache.size > 200) tagSearchCache.clear();
    tagSearchCache.set(key, items);
    return items;
  } catch {
    return [];
  }
}

async function lookupTag(name) {
  try {
    const out = await api(`/tags/lookup?name=${encodeURIComponent(name)}`);
    return out.found ? out.item : null;
  } catch {
    return null;
  }
}

/**
 * 选中词的辅助信息。
 *
 * 1. 先用词库查这个词本身：命中就显示它的中文解释和热度，
 *    顺便列出同前缀的常见 tag（breasts 会带出 breasts_out / breast_press 等）。
 * 2. 词库里没有（散文里的普通词、拼写变体），退回机器翻译给个中文意思。
 */
async function loadReplaceHelp(picked) {
  const token = ++replaceToken;
  const word = picked.trim();
  if (!word) return;

  // 词库能直接命中就省一次翻译调用
  const hit = await lookupTag(word);
  if (token !== replaceToken) return;

  if (hit) {
    const zh = document.getElementById('replaceOriginalZh');
    zh.textContent = hit.zh ? `≈ ${hit.zh}` : '';
    zh.title = `Danbooru tag · 热度 ${hit.count.toLocaleString()}`
      + (hit.category ? ` · ${hit.category}` : '');
    await loadTagSuggestions(word, token, hit);
    return;
  }

  // 词库没有 → 用机器翻译给个意思，再用中文反查英文候选。
  // tooltip 必须清掉：上面那次命中的热度会留在 title 上，
  // 让人以为这个词也是 Danbooru tag（实测 countershaded 挂着 breasts 的热度）。
  const zhEl = document.getElementById('replaceOriginalZh');
  zhEl.title = '机器翻译，仅供参考';
  const zhText = await translateOne(word, 'en', 'zh');
  if (token !== replaceToken) return;
  if (zhText) {
    zhEl.textContent = '≈ ' + zhText;
    await loadFallbackSuggestions(zhText, word, token);
  }
  document.getElementById('replaceSuggestWrap').hidden = false;
  document.getElementById('replaceSuggestEmpty').hidden =
    document.querySelectorAll('#replaceSuggest .suggest-chip').length > 0;
}

/**
 * 词库命中的候选列表。
 *
 * 除了「同前缀的兄弟 tag」，还加一条「该词的所有别名」——
 * boobs / tits 这类写法在数据里也很常见，知道别名有助于读懂别人的字幕。
 */
async function loadTagSuggestions(word, token, hit) {
  const wrap = document.getElementById('replaceSuggestWrap');
  const items = await searchTags(word, 10);
  if (token !== replaceToken) return;

  const original = wordStem(word);
  const siblings = items
    .map((i) => i.name)
    .filter((n) => n && wordStem(n) !== original)
    .slice(0, 6);

  renderSuggest(siblings, items);
  wrap.hidden = false;
  document.getElementById('replaceSuggestEmpty').hidden = siblings.length > 0;

  // 别名提示：这些写法等价于当前词
  if (hit.aliases && hit.aliases.length) {
    const al = document.getElementById('replaceAliases');
    if (al) {
      al.textContent = '同义写法：' + hit.aliases.slice(0, 8).join('、');
      al.hidden = false;
    }
  }
}

/** 词库没收的词：用机器译文反查，再过滤掉整句解释 */
async function loadFallbackSuggestions(zhText, word, token) {
  const wrap = document.getElementById('replaceSuggestWrap');
  const out = await translateMany([zhText], 'zh', 'en');
  if (token !== replaceToken) return;

  const original = wordStem(word);
  const cands = out
    .map((s) => (s || '').trim())
    .filter((s) => s && wordStem(s) !== original)
    // 只要单词或词组：反查生僻词常回来一整句解释
    // （实测 countershaded → "Buried in the sun to block the sun"）
    .filter((s) => s.split(/\s+/).length <= 4 && s.length <= 40)
    .slice(0, 3);

  renderSuggest(cands, null);
  wrap.hidden = false;
  document.getElementById('replaceSuggestEmpty').hidden = cands.length > 0;
}

/** 选中词的候选。点一下填入输入框 —— 统一走 fillReplaceInput。 */
function renderSuggest(words, metaItems) {
  const box = document.getElementById('replaceSuggest');
  box.textContent = '';
  const byName = new Map();
  (metaItems || []).forEach((m) => byName.set(m.name, m));

  words.forEach((w) => {
    const m = byName.get(w);
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'suggest-chip';
    b.textContent = w;
    // 有热度/中文就带上，帮用户判断哪个更常见
    if (m) {
      b.title = [m.zh || '', m.count ? `热度 ${m.count.toLocaleString()}` : '']
        .filter(Boolean).join(' · ') || '填入替换框';
      if (m.zh) {
        const z = document.createElement('span');
        z.className = 'chip-zh';
        z.textContent = m.zh;
        b.append(z);
      }
    } else {
      b.title = '填入替换框';
    }
    b.onclick = () => fillReplaceInput(w);
    box.append(b);
  });
}

/** 把候选词填进输入框，并重新跑一遍输入辅助（英文会显示中文回译） */
function fillReplaceInput(w) {
  const input = document.getElementById('replaceInput');
  input.value = w;
  input.focus();
  loadInputHelp();
}

async function translateOne(text, from, to) {
  const out = await translateMany([text], from, to);
  return out[0] || '';
}

async function translateMany(sentences, from, to) {
  try {
    const out = await api('/translate', {
      method: 'POST',
      body: JSON.stringify({ sentences, from, to }),
    });
    return (out.results || []).map((r) => (r && r.translated) || '');
  } catch {
    // 辅助信息拿不到就算了，不打断主流程
    return sentences.map(() => '');
  }
}

/**
 * 输入框辅助：按输入语言决定给什么帮助。
 *
 * 用户主要的用法是「打中文 → 拿英文候选 → 点一个替换」，
 * 所以中文输入是主路径：直接把人译成英文，再挑一个填进去。
 * 打英文时反向给一句中文意思，用来确认没写错。
 */
let inputHelpTimer = null;

// 有没有中日韩字符，就判断是不是中文输入
function looksChinese(s) {
  return /[\u4e00-\u9fff]/.test(s);
}

function loadInputHelp() {
  const ta = document.getElementById('replaceInput');
  const modeEl = document.getElementById('replaceInputMode');
  const wrap = document.getElementById('inputSuggestWrap');
  const chipsBox = document.getElementById('inputSuggest');
  const emptyEl = document.getElementById('inputSuggestEmpty');
  const text = ta.value.trim();

  clearTimeout(inputHelpTimer);
  // 每次输入先清掉上一轮结果：旧候选留在屏幕上会被当成新输入的翻译
  chipsBox.textContent = '';
  emptyEl.hidden = true;

  if (!text) {
    modeEl.textContent = '';
    wrap.hidden = true;
    return;
  }

  if (looksChinese(text)) {
    // 中文 → 英文候选（主路径）
    modeEl.textContent = '（中文，下面给英文候选）';
    wrap.hidden = false;
    inputHelpTimer = setTimeout(async () => {
      const token = replaceToken;
      // 先用词库按中文找：这是最直接的一条路（乳房 → breasts 及同前缀的 tag）
      const dictHits = await searchTags(text, 12);
      if (token !== replaceToken) return;
      if (document.getElementById('replaceInput').value.trim() !== text) return;

      if (dictHits.length) {
        showInputChips(dictHits.map((i) => i.name), dictHits);
      } else {
        // 词库没收录这个中文说法，退回机器翻译
        const en = await translateOne(text, 'zh', 'en');
        if (token !== replaceToken) return;
        if (document.getElementById('replaceInput').value.trim() !== text) return;
        const names = dedupe(expandEnglish(en));
        showInputChips(names, names.map((n) => ({ name: n })));
      }
    }, 600);
  } else {
    // 英文 → 回一句中文，帮用户确认没写错
    modeEl.textContent = '';
    wrap.hidden = true;
    inputHelpTimer = setTimeout(async () => {
      const token = replaceToken;
      const zh = await translateOne(text, 'en', 'zh');
      if (token !== replaceToken) return;
      if (document.getElementById('replaceInput').value.trim() !== text) return;
      modeEl.textContent = zh ? '≈ ' + zh : '';
    }, 600);
  }
}

/** 输入框候选统一渲染：带中文和热度，点一下填入 */
function showInputChips(names, metaItems) {
  const box = document.getElementById('inputSuggest');
  const emptyEl = document.getElementById('inputSuggestEmpty');
  const byName = new Map();
  (metaItems || []).forEach((m) => byName.set(m.name, m));

  box.textContent = '';
  names.forEach((w) => {
    const m = byName.get(w) || {};
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'suggest-chip';
    b.textContent = w;
    b.title = [m.zh || '', m.count ? `热度 ${m.count.toLocaleString()}` : '']
      .filter(Boolean).join(' · ') || '填入替换框';
    if (m.zh) {
      const z = document.createElement('span');
      z.className = 'chip-zh';
      z.textContent = m.zh;
      b.append(z);
    }
    b.onclick = () => fillReplaceInput(w);
    box.append(b);
  });
  emptyEl.hidden = names.length > 0;
}

/**
 * 把机器译出的英文再展开成候选。
 *
 * 百度中译英只给一个答案（屁股 → butt），而用户想要的往往是"还能怎么说"。
 * 所以拿这个英文去查同义词表：butt → rear / rump / hindquarters。
 * 表里没有就只返回原译，不硬凑。
 */
/**
 * 机器译出的英文只做保守扩展。
 *
 * 原来靠手写同义词表展开，现在表已删（词库接管了这条路），
 * 所以这里只把原词返回；真正"还能怎么说"由 searchTags 从 14 万条词库里给。
 */
function expandEnglish(en) {
  return en ? [en] : [];
}

function dedupe(list) {
  const seen = new Set();
  const out = [];
  for (const w of list) {
    const k = w.trim().toLowerCase();
    if (!k || seen.has(k)) continue;
    seen.add(k);
    out.push(w.trim());
  }
  return out;
}

/** 通用候选渲染：点一下填入输入框 */
function renderChips(box, words, onClick) {
  box.textContent = '';
  words.forEach((w) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'suggest-chip';
    b.textContent = w;
    b.title = '填入替换框';
    b.onclick = () => onClick(w);
    box.append(b);
  });
}

function applyReplaceDialog() {
  if (!pendingReplace) return;
  const { index, picked } = pendingReplace;
  const replacement = document.getElementById('replaceInput').value;

  bootstrap.Modal.getInstance(document.getElementById('replaceModal'))?.hide();
  pendingReplace = null;

  applyEnglishEdit(index, picked, replacement,
    replacement ? `替换「${picked.slice(0, 20)}」` : `删除「${picked.slice(0, 20)}」`);
}

function showResultDialog(title, source, translated) {
  document.getElementById('resultTitle').textContent = title;
  document.getElementById('resultSource').textContent = source;
  const ta = document.getElementById('resultText');
  ta.value = translated;
  bootstrap.Modal.getOrCreateInstance(document.getElementById('resultModal')).show();
}

function applyEnglishEdit(index, picked, replacement, label) {
  const original = state.sentences[index];
  const at = original.indexOf(picked);
  if (at < 0) {
    toast('没找到选中的片段，可能已被修改', 'warning');
    removeSelectionBar();
    return;
  }
  let updated = original.slice(0, at) + replacement + original.slice(at + picked.length);
  updated = updated.replace(/\s{2,}/g, ' ').trim();

  // 先压栈再改，保证撤销能回到改动前
  pushHistory(label || '编辑英文');

  state.sentences[index] = updated;

  // 英文变了，旧译文就不可信了 —— 标成待重翻而不是留着一个错的中文
  state.translations[index] = null;

  markDirty();
  removeSelectionBar();
  window.getSelection()?.removeAllRanges();
  renderEditor();
  toast('已替换，建议重翻这句（可撤销）', 'success');
}

// 点到别处就收起选词条。用 click 而不是 mousedown：click 顺序在词的 click 之后，
// 否则刚点中的词会立刻被这里清掉。
document.addEventListener('click', (ev) => {
  if (!selectionBar) return;
  if (selectionBar.contains(ev.target)) return;
  if (ev.target.closest && ev.target.closest('.word')) return;
  if (ev.target.closest && ev.target.closest('.en-text')) return;
  document.querySelectorAll('.word.picked').forEach((el) => el.classList.remove('picked'));
  removeSelectionBar();
  wordPick.index = -1;
  wordPick.anchor = -1;
});

/* ------------------------------------------------------------------ */
/* 原文模式                                                            */
/* ------------------------------------------------------------------ */

function renderRawMode(pane) {
  const ta = document.createElement('textarea');
  ta.className = 'raw-editor';
  ta.value = joinSentences();
  ta.spellcheck = false;

  const hint = document.createElement('div');
  hint.className = 'small text-muted mb-2';
  hint.textContent = '整段编辑。按句号/问号/感叹号自动重新切句，切句后中文需要重翻。';

  const apply = document.createElement('button');
  apply.className = 'btn btn-sm btn-outline-primary mt-2';
  apply.textContent = '应用并重新切句';
  apply.onclick = () => {
    const raw = ta.value.trim();
    pushHistory('整段重写并重新切句');
    // 一次切出句子和分隔符：用户在整段模式里敲的空行，保存时要原样留住
    const cut = splitSentencesClientWithSeps(raw);
    state.sentences = cut.sentences;
    state.seps = cut.seps;
    state.translations = new Array(state.sentences.length).fill(null);
    state.rawMode = false;
    markDirty();
    renderEditor();
  };

  pane.append(hint, ta, apply);
}

function splitSentencesClient(text) {
  return splitSentencesClientWithSeps(text).sentences;
}

/* ------------------------------------------------------------------ */
/* 翻译                                                                */
/* ------------------------------------------------------------------ */

async function translate() {
  await translateRange(state.sentences.map((_, i) => i), false);
}

async function translateRange(indices, force) {
  if (!indices.length) return;
  const todo = force ? indices : indices.filter((i) => !state.translations[i]);
  if (!todo.length) {
    toast('这些句子已经翻译过了', 'info');
    return;
  }

  const btn = document.getElementById('btnTranslate');
  const old = btn.textContent;
  btn.disabled = true;
  btn.textContent = `翻译中 ${todo.length} 句…`;

  try {
    const sentences = todo.map((i) => state.sentences[i]);
    const out = await api('/translate', {
      method: 'POST',
      body: JSON.stringify({ sentences, force: !!force }),
    });

    todo.forEach((srcIndex, k) => {
      const r = out.results[k];
      if (!r) return;
      if (r.error) {
        state.translations[srcIndex] = { error: r.error };
      } else {
        state.translations[srcIndex] = { text: r.translated };
      }
    });

    renderEditor();

    const cached = out.cached || 0;
    if (out.errors) {
      toast(`完成，${out.errors} 句失败（缓存命中 ${cached}）`, 'warning');
    } else {
      toast(`翻译完成，缓存命中 ${cached} 句`, 'success');
    }
  } catch (e) {
    toast('翻译失败：' + e.message, 'danger');
  } finally {
    btn.disabled = false;
    btn.textContent = old;
  }
}

/* ------------------------------------------------------------------ */
/* 保存                                                                */
/* ------------------------------------------------------------------ */

async function save() {
  if (!state.currentStem) return;
  // 用原始分隔符拼回，保留段落空行。原来写死 " ".join，
  // 多段落 caption 一保存就变成一行，且逐句视图上看不出任何异常。
  const text = joinSentences().trim();
  try {
    await api('/caption', {
      method: 'POST',
      body: JSON.stringify({
        root: state.root,
        stem: state.currentStem,
        text,
      }),
    });
    state.dirty = false;
    // 保存成功后这个文件就不再是「未保存」，灯由橙变绿
    state.unsaved.delete(state.currentStem);
    // 磁盘上的内容变了，比对基准也要跟着更新，
    // 否则下一次编辑会拿旧基准比，误判成「和磁盘一致」
    state.savedText = text;
    setSaveState('已保存 ' + new Date().toLocaleTimeString(), false);
    toast('已保存', 'success');

    const item = state.items.find((i) => i.stem === state.currentStem);
    if (item) {
      item.has_caption = text.length > 2;
      // 服务端保存时会生成 .bak（若还没有），本地同步这个事实，
      // 免得重新拉列表前提示文案不一致
      item.backed_up = true;
    }
    await loadList();
    highlightCurrentFile();
    // 刚记了一条历史，这个入口必须出现（哪怕之前没有 .bak）
    syncHistoryButton(true);
  } catch (e) {
    toast('保存失败：' + e.message, 'danger');
  }
}

/* ------------------------------------------------------------------ */
/* 打开资源管理器                                                       */
/* ------------------------------------------------------------------ */

/** 在系统资源管理器里打开数据集目录（可选：顺便选中某个文件的图）。
 *
 * 后端只接受配置里的 root / recent_roots，所以这里传别的路径会被 403 ——
 * 这是有意的：接口会在服务端机器上起进程，不能变成「打开任意目录」。
 */
async function revealPath(path, stem) {
  if (!path) {
    toast('还没有选择数据集目录', 'info');
    return;
  }
  const body = { path };
  if (stem) {
    // 选中文件时要传完整文件名（带扩展名），后端才能 /select 到它
    const item = state.items.find((i) => i.stem === stem);
    body.stem = item ? item.image : stem;
  }
  try {
    await api('/reveal', { method: 'POST', body: JSON.stringify(body) });
  } catch (e) {
    toast('打开失败：' + e.message, 'danger');
  }
}

/* ------------------------------------------------------------------ */
/* 版本历史                                                            */
/*                                                                     */
/* 时间线在左边（最新在上），右边是选中版本与当前磁盘内容的双栏差异。    */
/* 差异由服务端 difftext.py 算，前端只负责渲染 —— 浏览器里再写一份 diff  */
/* 就会多出一处没有测试覆盖的实现。                                     */
/* ------------------------------------------------------------------ */

const historyState = {
  stem: null,
  items: [],        // 服务端返回的时间线，最旧在前
  current: '',      // 当前磁盘内容
  selected: null,   // 选中的 sha
};

/** 历史按钮：有保存记录或有 .bak 才出现（否则点进去只有「当前」一条，没有意义）。 */
function syncHistoryButton(hasHistory) {
  const btn = document.getElementById('btnHistory');
  if (!btn) return;
  btn.hidden = !hasHistory;
}

async function openHistory() {
  if (!state.currentStem) return;
  historyState.stem = state.currentStem;
  historyState.selected = null;

  const modal = bootstrap.Modal.getOrCreateInstance(
    document.getElementById('historyModal'));
  document.getElementById('historyStem').textContent = state.currentStem;
  document.getElementById('historyTimeline').textContent = '';
  document.getElementById('historyDiff').innerHTML =
    '<div class="text-muted small p-3">加载中…</div>';
  document.getElementById('historyStatus').textContent = '';
  document.getElementById('btnRollback').disabled = true;
  modal.show();

  try {
    const data = await api(`/history?root=${encodeURIComponent(state.root)}`
                         + `&stem=${encodeURIComponent(historyState.stem)}`);
    // 打开过程中切了文件就当这次没发生
    if (historyState.stem !== state.currentStem) return;
    historyState.items = data.items || [];
    historyState.current = data.current || '';
    renderTimeline(data);
  } catch (e) {
    document.getElementById('historyDiff').textContent = '';
    const err = document.createElement('div');
    err.className = 'p-3 text-danger small';
    err.textContent = '加载历史失败：' + e.message;
    document.getElementById('historyDiff').append(err);
  }
}

function renderTimeline(data) {
  const box = document.getElementById('historyTimeline');
  box.textContent = '';

  const items = historyState.items;
  // 当前磁盘内容也算一个节点，排最上；它代表「现在」，不可回滚
  const head = document.createElement('div');
  head.className = 'history-node current';
  head.innerHTML = '<span class="history-dot"></span>'
    + '<span class="history-body"><span class="history-when">现在</span>'
    + '<span class="history-sum"></span></span>';
  head.querySelector('.history-sum').textContent =
    `${countWords(historyState.current)} 词 · 磁盘上的内容`;
  box.append(head);

  if (!items.length) {
    const empty = document.createElement('div');
    empty.className = 'p-3 text-muted small';
    empty.textContent = '还没有保存记录。下次保存后这里会出现历史版本。';
    box.append(empty);
    return;
  }

  // 最新的历史版本排在上面，和 git log 一致。
  //
  // 选中键用 uid 而不是 sha：回滚会把旧内容原样再记一遍，同一个 sha 会在
  // 时间线上出现两次（原始那条 + 回滚那条）。用 sha 匹配会同时点亮两个节点，
  // 点「上面那个」实际选中的是另一条 —— 实测就这样回滚错了版本。
  [...items].reverse().forEach((row) => {
    const el = document.createElement('div');
    el.className = 'history-node';
    el.dataset.uid = row.uid;
    el.dataset.sha = row.sha;

    const dot = document.createElement('span');
    dot.className = 'history-dot';
    if (row.kind === 'bak') dot.classList.add('orig');

    const body = document.createElement('span');
    body.className = 'history-body';

    const when = document.createElement('span');
    when.className = 'history-when';
    when.textContent = formatWhen(row.t);
    if (row.kind === 'bak') {
      const tag = document.createElement('span');
      tag.className = 'history-tag';
      tag.textContent = '初始版本';
      when.append(' ', tag);
    }

    const sum = document.createElement('span');
    sum.className = 'history-sum';
    // 同内容出现两次时（回滚造成）标一下，免得看成重复渲染
    const dup = items.filter((r) => r.sha === row.sha).length > 1;
    sum.textContent = `${row.n} 词 · ${row.sha}`
      + (dup ? '（与另一条内容相同）' : '');

    body.append(when, sum);
    el.append(dot, body);
    el.onclick = () => selectVersion(row);
    box.append(el);
  });

  // 默认选中最早的一版 —— 通常就是想看「最初 vs 现在」。
  selectVersion(items[0]);
}

function countWords(text) {
  return (text || '').split(/\s+/).filter(Boolean).length;
}

function formatWhen(ts) {
  if (!ts) return '未知时间';
  const d = new Date(ts * 1000);
  const pad = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} `
       + `${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

/** 选中时间线上的一条。
 *
 * 用 `row.uid` 做键，不是 `row.sha`：回滚会把旧内容原样再记一遍，
 * 同一个 sha 在时间线上可以出现两次，只靠 sha 无法区分点的是哪一条，
 * 选中态会同时点亮两条，回滚也会打到错的那一条。
 */
async function selectVersion(row) {
  const sha = row.sha;
  historyState.selected = sha;
  historyState.selectedUid = row.uid;
  historyState.selectedRow = row;

  document.querySelectorAll('#historyTimeline .history-node').forEach((el) => {
    el.classList.toggle('active', el.dataset.uid === row.uid);
  });
  const btn = document.getElementById('btnRollback');
  btn.disabled = !sha;
  document.getElementById('historyDiff').innerHTML =
    '<div class="text-muted small p-3">对比中…</div>';

  try {
    const data = await api(`/history/diff?root=${encodeURIComponent(state.root)}`
                         + `&stem=${encodeURIComponent(historyState.stem)}`
                         + `&sha=${encodeURIComponent(sha)}`);
    if (historyState.selectedUid !== row.uid) return;   // 已经点了别的版本
    renderDiff(data);
  } catch (e) {
    const box = document.getElementById('historyDiff');
    box.textContent = '';
    const err = document.createElement('div');
    err.className = 'p-3 text-danger small';
    err.textContent = '对比失败：' + e.message;
    box.append(err);
  }
}

function renderDiff(data) {
  const box = document.getElementById('historyDiff');
  box.textContent = '';

  const s = data.stats || {};
  const status = document.getElementById('historyStatus');
  if (data.identical) {
    status.textContent = '这一版和当前内容完全相同';
  } else {
    status.textContent = `改动 ${s.changed || 0} 处 · 增加 ${s.added || 0} 行 · `
                       + `删除 ${s.removed || 0} 行`;
  }

  // 表头：左旧右新
  const head = document.createElement('div');
  head.className = 'diff-head';
  const hOld = document.createElement('div');
  hOld.className = 'diff-head-cell';
  hOld.textContent = '选中的历史版本';
  const hNew = document.createElement('div');
  hNew.className = 'diff-head-cell';
  hNew.textContent = '当前内容';
  head.append(hOld, hNew);
  box.append(head);

  const table = document.createElement('div');
  table.className = 'diff-rows';

  (data.rows || []).forEach((row) => {
    const line = document.createElement('div');
    line.className = 'diff-row ' + row.op;

    const left = document.createElement('div');
    left.className = 'diff-cell left';
    const right = document.createElement('div');
    right.className = 'diff-cell right';

    if (row.op === 'equal') {
      left.textContent = row.old;
      right.textContent = row.new;
    } else if (row.op === 'delete') {
      left.textContent = row.old;
      right.classList.add('void');
    } else if (row.op === 'insert') {
      left.classList.add('void');
      right.textContent = row.new;
    } else {
      // replace：有词级标注就按片段渲染，把真正变了的词重点标出来
      left.append(renderParts(row.old_parts, row.old));
      right.append(renderParts(row.new_parts, row.new));
    }

    line.append(left, right);
    table.append(line);
  });

  box.append(table);
}

/** 渲染词级片段。没有 old_parts/new_parts（老响应）时退回整段纯文本。 */
function renderParts(parts, fallback) {
  const frag = document.createDocumentFragment();
  if (!Array.isArray(parts) || !parts.length) {
    frag.append(document.createTextNode(fallback || ''));
    return frag;
  }
  parts.forEach((p) => {
    if (p.same) {
      frag.append(document.createTextNode(p.text));
    } else {
      const mark = document.createElement('span');
      mark.className = 'diff-word';
      // 片段来自磁盘上的字幕文本，属于不可信内容 —— 必须 textContent
      mark.textContent = p.text;
      frag.append(mark);
    }
  });
  return frag;
}

async function rollbackToSelected() {
  const sha = historyState.selected;
  const row = historyState.selectedRow;
  if (!sha || !historyState.stem) return;
  // 用选中的那条记录本身，而不是按 sha 回查：同一个 sha 可能出现两次，
  // 回查会拿到时间不对的那一条（确认框里显示的日期就会张冠李戴）。
  const when = row ? formatWhen(row.t) : '这一版';
  const ok = confirm(
    `把「${historyState.stem}」恢复到 ${when} 的内容？\n\n`
    + '当前内容会被覆盖。这次回滚本身也会记一条历史，'
    + '所以回滚之后仍然可以再撤回到刚才的状态。');
  if (!ok) return;

  try {
    const data = await api('/history/rollback', {
      method: 'POST',
      body: JSON.stringify({
        root: state.root,
        stem: historyState.stem,
        sha,
        // uid 才是「时间线上具体哪一条」。sha 只标识内容，回滚会让同一份内容
        // 出现两次，只传 sha 后端会取到较早那行，时间就和用户点的对不上。
        uid: row ? row.uid : '',
      }),
    });
    if (!data.ok) {
      toast(data.error || '回滚失败', 'warning');
      return;
    }
    // 磁盘内容变了，编辑器状态全部以返回值为准
    if (historyState.stem === state.currentStem) {
      state.sentences = data.sentences || [];
      state.seps = Array.isArray(data.seps) ? data.seps.slice() : [];
      syncSeps();
      const cached = Array.isArray(data.translations) ? data.translations : [];
      state.translations = state.sentences.map((_, i) =>
        (cached[i] && typeof cached[i].text === 'string' ? { text: cached[i].text } : null));
      state.savedText = (data.text || '').trim();
      state.dirty = false;
      state.unsaved.delete(state.currentStem);
      state.undoStack.length = 0;
      state.redoStack.length = 0;
      updateHistoryButtons();
      refreshDot(state.currentStem);
      renderEditor();
      setSaveState('已恢复到 ' + when, false);
    }
    bootstrap.Modal.getInstance(document.getElementById('historyModal')).hide();
    toast('已恢复', 'success');
    // 列表里的 .bak 状态可能变了，重新拉一遍
    await loadList();
    highlightCurrentFile();
  } catch (e) {
    toast('回滚失败：' + e.message, 'danger');
  }
}

/* ------------------------------------------------------------------ */
/* 目录浏览                                                            */
/* ------------------------------------------------------------------ */

let browseTarget = '';

async function browse(path) {
  try {
    const data = await api(`/browse?path=${encodeURIComponent(path || '')}`);
    document.getElementById('browsePath').value = data.path || '(盘符列表)';
    browseTarget = data.path || '';

    const list = document.getElementById('browseList');
    list.textContent = '';

    if (!data.dirs || !data.dirs.length) {
      list.innerHTML = '<div class="p-3 text-muted small">没有子目录</div>';
    } else {
      data.dirs.forEach((d) => {
        const el = document.createElement('div');
        el.className = 'list-group-item';
        el.textContent = '📁 ' + d;
        el.onclick = () => browse(pathJoin(data.path, d));
        list.append(el);
      });
    }
    window.browseParent = data.parent;
  } catch (e) {
    toast('浏览失败：' + e.message, 'danger');
  }
}

function pathJoin(base, name) {
  if (!base) return name;
  const sep = base.includes('\\') ? '\\' : '/';
  return base.endsWith(sep) ? base + name : base + sep + name;
}

/* ------------------------------------------------------------------ */
/* 事件绑定                                                            */
/* ------------------------------------------------------------------ */

function bindEvents() {
  document.getElementById('btnSettings').onclick = () => {
    document.getElementById('settingsState').textContent = '';
  };
  document.getElementById('btnSaveSettings').onclick = saveSettings;

  document.getElementById('btnBrowse').onclick = () => {
    const start = document.getElementById('rootInput').value.trim();
    browse(start);
    new bootstrap.Modal(document.getElementById('browseModal')).show();
  };

  // 打开资源管理器。用当前生效的 root，不是输入框里没保存的值 ——
  // 输入框可能是刚刚改过还没保存的，那目录未必存在。
  document.getElementById('btnReveal').onclick = () => revealPath(state.root);

  document.getElementById('btnRevealImage').onclick = () => {
    if (!state.currentStem) return;
    revealPath(state.root, state.currentStem);
  };

  document.getElementById('btnHistory').onclick = openHistory;
  document.getElementById('btnRollback').onclick = rollbackToSelected;

  document.getElementById('btnUp').onclick = () => {
    if (window.browseParent !== null && window.browseParent !== undefined) {
      browse(window.browseParent);
    }
  };

  document.getElementById('btnPickDir').onclick = () => {
    if (browseTarget) {
      document.getElementById('rootInput').value = browseTarget;
      bootstrap.Modal.getInstance(document.getElementById('browseModal')).hide();
    }
  };

  document.getElementById('btnSave').onclick = save;
  document.getElementById('btnTranslate').onclick = () => translate();

  // 文件列表：搜索（正文 + 编号，服务端查）与视图切换
  const search = document.getElementById('fileSearch');
  search.addEventListener('input', () => {
    state.fileQuery = search.value;
    // 立刻按编号本地过滤一次，然后等服务端把正文命中补进来。
    // 中间这一下是为了让输入有即时反馈，不然打一个字要等 260ms 才有反应。
    state.searchHits = null;
    state.searchByStem = null;
    state.searchMeta = null;
    renderFileList();
    scheduleSearch();
  });
  search.addEventListener('keydown', (ev) => {
    if (ev.key === 'Escape') {
      ev.preventDefault();
      search.value = '';
      state.fileQuery = '';
      state.searchHits = null;
      state.searchByStem = null;
      state.searchMeta = null;
      state.searchSeq += 1;
      renderFileList();
      return;
    }
    // 回车：打开第一条匹配项，省一次点击
    if (ev.key === 'Enter') {
      ev.preventDefault();
      const first = visibleItems()[0];
      if (first) selectFile(first.stem);
    }
  });

  document.getElementById('btnThumbToggle').onclick = (ev) => {
    state.thumbMode = !state.thumbMode;
    ev.currentTarget.classList.toggle('active', state.thumbMode);
    ev.currentTarget.title = state.thumbMode ? '切换到列表视图' : '切换到缩略图视图';
    try {
      localStorage.setItem('captionEditor.thumbMode', state.thumbMode ? '1' : '0');
    } catch {
      // 隐私模式忽略
    }
    renderFileList();
  };
  document.getElementById('btnThumbToggle')
    .classList.toggle('active', state.thumbMode);
  document.getElementById('btnRetranslate').onclick = () => {
    if (!confirm('忽略缓存，重新翻译本图全部句子？会消耗百度额度。')) return;
    translateRange(state.sentences.map((_, i) => i), true);
  };

  // 放大镜开关：关掉后不再悬浮出面板，Alt+滚轮 也不再调倍率
  document.getElementById('btnMag').onclick = (ev) => {
    state.magOn = !state.magOn;
    applyMagButton(ev.currentTarget);
    try {
      localStorage.setItem('captionEditor.magOn', state.magOn ? '1' : '0');
    } catch {
      // 隐私模式忽略
    }
    if (magApi) magApi.setOn(state.magOn);
  };
  applyMagButton(document.getElementById('btnMag'));

  // 倍率：按钮在固定表头里，不受面板翻边影响
  document.getElementById('btnMagOut').onclick = () => { if (magApi) magApi.zoom(-1); };
  document.getElementById('btnMagIn').onclick = () => { if (magApi) magApi.zoom(1); };
  // 还没选图时先禁用，选图后由 syncMagControls 放开
  syncMagControls();

  document.getElementById('btnPrev').onclick = () => step(-1);
  document.getElementById('btnNext').onclick = () => step(1);

  // 返回画布
  document.getElementById('btnBack').onclick = backToCanvas;

  // 主题切换
  document.getElementById('btnTheme').onclick = toggleTheme;

  // 撤销 / 重做
  document.getElementById('btnUndo').onclick = undo;
  document.getElementById('btnRedo').onclick = redo;

  // 替换弹窗：回车提交，Esc 取消（Bootstrap 默认）
  document.getElementById('btnReplaceApply').onclick = applyReplaceDialog;
  document.getElementById('replaceInput').addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter' && !ev.shiftKey) {
      ev.preventDefault();
      applyReplaceDialog();
    }
  });
  // 输入框：打中文给英文候选，打英文回一句中文
  document.getElementById('replaceInput').addEventListener('input', loadInputHelp);
  // 候选词刷新：重新按选中词查一遍词库
  document.getElementById('btnSuggestRefresh').onclick = () => {
    const picked = pendingReplace?.picked;
    if (picked) {
      // 清掉缓存让这次一定打到后端（用户点刷新通常就是因为结果不对）
      tagSearchCache.clear();
      loadReplaceHelp(picked);
    }
  };
  // 关掉弹窗就作废在途的翻译，避免它们回来时往已关闭的弹窗里塞内容
  document.getElementById('replaceModal').addEventListener('hidden.bs.modal', () => {
    replaceToken++;
    clearTimeout(inputHelpTimer);
  });

  // 结果弹窗：复制
  document.getElementById('btnResultCopy').onclick = () => {
    const t = document.getElementById('resultText');
    t.select();
    navigator.clipboard.writeText(t.value).then(
      () => toast('已复制', 'success'),
      () => toast('复制失败，请手动选择', 'warning'),
    );
  };

  // 快捷键
  document.addEventListener('keydown', (ev) => {
    // 嵌在 ComfyUI 浮层里时，焦点在本文档内，父页收不到 Esc，
    // 所以在自己这边处理一次，发消息让父页关掉浮层。
    if (ev.key === 'Escape' && window.parent && window.parent !== window) {
      ev.preventDefault();
      backToCanvas();
      return;
    }

    const mod = ev.ctrlKey || ev.metaKey;
    if (!mod) return;

    if (ev.key === 's') {
      ev.preventDefault();
      save();
      return;
    }
    if (ev.key === 'z' && !ev.shiftKey) {
      ev.preventDefault();
      undo();
      return;
    }
    if ((ev.key === 'z' && ev.shiftKey) || ev.key === 'y') {
      ev.preventDefault();
      redo();
      return;
    }
    if (ev.altKey && (ev.key === 'd' || ev.key === 'D')) {
      ev.preventDefault();
      toggleTheme();
    }
  });

  window.addEventListener('beforeunload', onBeforeUnload);
}

function step(delta) {
  const idx = state.items.findIndex((i) => i.stem === state.currentStem);
  if (idx < 0) return;
  const next = state.items[idx + delta];
  if (!next) {
    toast(delta > 0 ? '已经是最后一个' : '已经是第一个', 'info');
    return;
  }
  selectFile(next.stem);
}

/* ------------------------------------------------------------------ */
/* 启动                                                                */
/* ------------------------------------------------------------------ */

document.addEventListener('DOMContentLoaded', async () => {
  // 视图模式要在 bindEvents 之前恢复：按钮的初始高亮跟着它走
  try {
    const saved = localStorage.getItem('captionEditor.thumbMode');
    if (saved === '0') state.thumbMode = false;
    else if (saved === '1') state.thumbMode = true;
  } catch {
    // 隐私模式忽略，用默认值（缩略图）
  }
  // 放大镜开关同理：bindEvents 里读 state.magOn 定按钮初始态
  try {
    if (localStorage.getItem('captionEditor.magOn') === '0') state.magOn = false;
  } catch {
    // 隐私模式忽略，默认开启
  }

  bindEvents();
  // 内联脚本已在首帧定好主题，这里只把按钮图标与其同步
  applyTheme(currentTheme());
  try {
    await loadConfig();
    await applyDeepLink();
  } catch (e) {
    toast('初始化失败：' + e.message, 'danger');
  }
});

/**
 * 支持 ?root=<目录>&stem=<编号> 直接打开某张图。
 *
 * 译文管理页的「用在」标签点了以后会带这两个参数跳过来，否则用户还得在几十张
 * 图里自己找。stem 不存在时静默忽略，不要因为一个过期链接就打断整个页面。
 */
async function applyDeepLink() {
  const q = new URLSearchParams(location.search);
  const root = (q.get('root') || '').trim();
  const stem = (q.get('stem') || '').trim();
  if (!root && !stem) return;

  if (root && root !== state.root) {
    state.root = root;
    document.getElementById('rootInput').value = root;
    await loadList();
  }
  if (!stem) return;

  const hit = state.items.find((i) => i.stem === stem);
  if (!hit) {
    toast(`找不到 ${stem}，可能文件已被移动或删除`, 'warning');
    return;
  }
  await selectFile(stem);
  highlightCurrentFile();
}
