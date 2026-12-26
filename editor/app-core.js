/* app-core.js —— 从 editor/app.js 拆出（1802 行）。

所有 editor/*.js 都是普通 <script>，共享全局作用域，按 tests/script_order.js
的顺序加载。**跨文件调用是隐式的**：函数声明挂在全局对象上，写错名字或漏搬
只有运行时才 undefined。改完跑 tests/run_all.py（含 check_globals.js）。

拆分只按功能块移动，代码一个字符没改。原文件的分块标题保留在下面。
*/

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
  // Tag 堆砌审阅模式。tagMode 是「当前是否按 tag 分块渲染」，
  // tagManual 记「用户手动切过没有」——自动识别只在没手动切过时生效。
  tagMode: false,
  tagManual: false,
  // tag 模式下，词库查不到的 tag 要不要送去机翻。
  // 默认关：一行几十个 tag 全送百度是几十次请求、按字数计费，而且画师名
  // 这类词翻出来没有意义。词库覆盖 84%，剩下的多是这类。
  tagGlossTranslate: false,
  config: {},
  // 当前翻译引擎（'baidu' | 'local'）。只是为了决定要不要轮询本地模型状态，
  // 真正的权威在后端配置里；这里过期最多导致少轮询一次。
  engine: 'baidu',
  localmt: null,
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
  // 人工审阅筛选：all | unreviewed | reviewed。只影响左栏可见条目，
  // 不改变后端返回的数据，也不影响当前打开的文件。
  reviewFilter: 'all',
  // 图像相似度视图：off | similar（锁定参照） | duplicates（全局重复组）。
  // 模式与参照不持久化（每次打开从关闭开始），阈值/排序跨会话记住。
  simMode: 'off',
  simRefStem: null,
  simThreshold: 0.75,
  simSort: 'similarity',
  simScores: null,
  simGroups: null,
  simStatus: null,
  simSeq: 0,
  simRoot: '',
  // 批量操作（删除 / 格式转换）的勾选集合。只在内存里；切换数据集 / 搜索词时
  // 清空，避免对当前列表里根本看不见的条目执行批量操作。
  selected: new Set(),
  // 以文搜图的结果。null = 还没查（此时退回本地按编号过滤），
  // Map 的键是 stem，值是含命中片段的那条记录。
  searchHits: null,
  searchByStem: null,
  searchMeta: null,
  searchSeq: 0,
  // 跨数据集共享的收藏词。favoriteKeys 只做快速判定，展示仍用 favorites 里的原文。
  favorites: [],
  favoriteKeys: new Set(),
  favoritesLoaded: false,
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
 * 复制纯文本到剪贴板。
 *
 * clipboard.writeText 在非安全上下文（http://非 localhost）和部分 Electron
 * 配置下会直接 reject，所以退回到临时 textarea + execCommand。
 */
async function copyText(text) {
  const value = String(text ?? '');
  if (navigator.clipboard && navigator.clipboard.writeText) {
    try {
      await navigator.clipboard.writeText(value);
      return;
    } catch {
      // 落到下面的兜底
    }
  }
  const ta = document.createElement('textarea');
  ta.value = value;
  ta.setAttribute('readonly', '');
  ta.style.position = 'fixed';
  ta.style.left = '-9999px';
  document.body.append(ta);
  ta.select();
  const ok = document.execCommand && document.execCommand('copy');
  ta.remove();
  if (!ok) throw new Error('copy failed');
}

/**
 * 标记当前文件有改动。
 *
 * 不能无条件置橙：撤销回原状后英文和磁盘一致，此时灯应该变回绿。
 * 所以这里比对当前英文与磁盘原文，一致就当作没有未保存改动。
 */
function markDirty() {
  const stem = state.currentStem;
  const now = bodyText();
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
/* 实现搬到了 editor/core.js（纯函数，不读 state）。这里留一个绑当前状态的  */
/* 薄包装，供不传参的调用点用。注意不能重名声明 joinSentences —— 两个文件  */
/* 共享全局作用域，同名函数声明会互相覆盖，出问题极难排查。                 */
/* ------------------------------------------------------------------ */

function bodyText() {
  return joinSentences(state.sentences, state.seps);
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
    // tag 模式也要一起快照：撤销「重新描述」时内容回到 tags 原文，
    // 若视图还停在散文模式，整行 tags 会被挤成一句话，用户得手动切回。
    // 普通编辑不动这两个值，快照它们是无害的（本就是那一时刻的值）。
    tagMode: state.tagMode,
    tagManual: state.tagManual,
  };
}

function pushHistory(label) {
  state.undoStack.push({ ...snapshot(), label });
  if (state.undoStack.length > HISTORY_LIMIT) state.undoStack.shift();
  // 产生新改动就作废重做链
  state.redoStack.length = 0;
  updateHistoryButtons();
}

/** 压入一条「非文本」撤销项（目前只有批量删除）。
 *
 * 文本快照与删除项共用同一个撤销栈，Ctrl+Z 才能按真实操作顺序回退；
 * `kind` 缺省表示文本快照，老代码不受影响。
 */
function pushUndoEntry(entry) {
  state.undoStack.push(entry);
  if (state.undoStack.length > HISTORY_LIMIT) state.undoStack.shift();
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
  // 老快照没有这两个字段（历史遗留的撤销栈在刷新后会丢，不会跨会话），
  // 取不到就保持现状，别用 undefined 覆盖成 false。
  if (typeof snap.tagMode === 'boolean') state.tagMode = snap.tagMode;
  if (typeof snap.tagManual === 'boolean') state.tagManual = snap.tagManual;
  syncTagModeButton();
  markDirty();
  renderEditor();
}

async function undo() {
  const snap = state.undoStack[state.undoStack.length - 1];
  if (!snap) return;

  // 批量删除是磁盘操作，撤销要走服务端把快照搬回来。
  // 它不产生文本快照，也不往重做栈里放（「重做删除」没有安全的实现）。
  if (snap.kind === 'delete') {
    state.undoStack.pop();
    updateHistoryButtons();
    try {
      const data = await api('/images/delete-undo', {
        method: 'POST',
        body: JSON.stringify({ root: snap.root, batch_id: snap.batchId }),
      });
      if (snap.root === state.root) await loadList();
      const restored = (data.restored || []).length;
      if (data.conflicts && data.conflicts.length) {
        // 有冲突说明快照还留着，把撤销项放回去让用户处理后可重试。
        state.undoStack.push(snap);
        toast(`已恢复 ${restored} 张，${data.conflicts.length} 个文件因重名未恢复`,
          'warning');
      } else {
        toast(`已撤销：${snap.label}（恢复 ${restored} 张）`, 'success');
      }
      if (data.review_error) {
        toast('审阅标记恢复失败：' + data.review_error, 'warning');
      }
    } catch (e) {
      state.undoStack.push(snap);
      toast('撤销删除失败：' + e.message, 'danger');
    }
    updateHistoryButtons();
    syncImageActionButtons();
    return;
  }

  state.undoStack.pop();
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
  applyCredentialFields(cfg);
  applyOpenaiFields(cfg);
  applyEngineFields(cfg);
  applyWashFields(cfg);
  applySemanticFields(cfg);
  applySimilarityFields(cfg);
  refreshLocalmtStatus();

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

  applyTranslateBadge(cfg);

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

/**
 * 按 /config 的返回更新凭据相关的界面。
 *
 * 关键约定：**APP ID 输入框永远不填值**。后端不再返回任何片段（连 "1234***"
 * 都不给），因为一旦填进来，用户点「保存设置」就会把这串假值写回
 * baidu_config.json，真实凭据被静默覆盖——这个 bug 真出现过。
 * 和密钥框一致：留空 = 不改，用 placeholder 说明已配置多少位。
 */
/**
 * 翻译就绪徽标。判据按当前引擎走，见 core.js: translateReadiness。
 *
 * 为什么不只用百度凭据判断：加了本地与 API 引擎之后，选了 API 且已配好连接的
 * 用户，还会看到「翻译未配置，请填写百度凭据」——那句提示是错的。
 */
function applyTranslateBadge(cfg) {
  const badge = document.getElementById('statBadge');
  if (!badge) return;
  const r = translateReadiness(cfg);
  badge.textContent = r.label;
  badge.className = 'badge ' + (r.ready ? 'text-bg-success' : 'text-bg-warning');
  badge.title = r.title;
}

/**
 * 按 /config 的返回更新 API 连接与重新描述后端相关的界面。
 *
 * API Key 与百度凭据同一条规矩：**输入框永远不回填**，只用 placeholder 说明
 * 已配置多少位。接口地址与两个模型名不是敏感信息，直接回填。
 */
function applyOpenaiFields(cfg) {
  const base = document.getElementById('openaiBaseUrlInput');
  if (base) base.value = cfg.openai_base_url || '';
  const model = document.getElementById('openaiModelInput');
  if (model) model.value = cfg.openai_model || '';
  const rModel = document.getElementById('recaptionModelInput');
  if (rModel) rModel.value = cfg.recaption_model || '';

  const key = document.getElementById('openaiKeyInput');
  if (key) {
    key.value = '';
    key.placeholder = cfg.openai_has_key
      ? `已配置 ${cfg.openai_key_len || 0} 位（留空 = 不改）`
      : 'API Key';
  }
  const hint = document.getElementById('openaiHint');
  if (hint) {
    const parts = [];
    parts.push(cfg.openai_has_key
      ? `API Key 已配置（${cfg.openai_key_len || 0} 位）。留空 = 不改。`
      : '尚未配置 API Key。');
    parts.push(cfg.openai_model ? '' : '翻译还缺模型名。');
    hint.textContent = parts.filter(Boolean).join(' ');
  }
  applyTranslateBadge(cfg);
  applyRecaptionBackendFields(cfg);
}

/** 用服务端的目录重建一个工作流下拉框。工具栏与设置页的文案/过滤规则不同。 */
function fillWashWorkflowSelect(el, items, currentId, mode) {
  if (!el) return;
  const list = Array.isArray(items) ? items : [];
  // 工具栏只列当前可用的项；设置页把「自定义（未配置路径）」也列出来并禁用，
  // 让用户知道要先填路径。两种模式共用同一份目录，文案只在下面分一次。
  const opts = mode === 'toolbar'
    ? list.filter((it) => it.available || it.id === currentId)
    : list;
  el.textContent = '';
  for (const it of opts) {
    const o = document.createElement('option');
    o.value = it.id;
    if (mode === 'toolbar') {
      o.textContent = it.builtin ? it.label : `自定义 · ${it.file || it.label}`;
    } else {
      o.textContent = it.builtin
        ? `内置 · ${it.label}`
        : (it.available ? `自定义 · ${it.file}` : '自定义模板（未配置路径）');
    }
    if (!it.available) o.disabled = true;
    el.appendChild(o);
  }
  // 目录为空（老测试/接口未升级）时不改当前值，避免把选择清成空串。
  if (opts.some((it) => it.id === currentId)) el.value = currentId;
}

/**
 * 工作流加工面板：回填模板路径、ComfyUI 地址、工作流选择，并说明「当前到底在跑哪个」。
 *
 * 为什么单独给一块「当前使用」而不是只填输入框：选中内置时用户看不到文件名，
 * 选中自定义但文件不存在时后端**报错而不静默回退**。状态点 + 明确文件名是
 * 唯一能自证「这次到底跑的是谁」的地方。
 */
function applyWashFields(cfg) {
  const tpl = document.getElementById('washTemplateInput');
  if (tpl) tpl.value = cfg.comfy_wash_template || '';
  const base = document.getElementById('washBaseUrlInput');
  if (base) base.value = cfg.comfy_base_url || '';

  const dot = document.getElementById('washCurrentDot');
  const label = document.getElementById('washCurrentLabel');
  const hint = document.getElementById('washCurrentHint');
  if (!label) return;

  const items = Array.isArray(cfg.wash_workflows) ? cfg.wash_workflows : [];
  const customPath = String(cfg.comfy_wash_template || '').trim();
  // 老配置：只有模板路径、没有选择字段 → 按「自定义」显示，与后端兼容规则一致。
  const currentId = cfg.comfy_wash_workflow || (customPath ? 'custom' : 'wash');
  fillWashWorkflowSelect(
    document.getElementById('washWorkflowSelect'), items, currentId, 'toolbar');
  fillWashWorkflowSelect(
    document.getElementById('washWorkflowInput'), items, currentId, 'settings');

  const cur = items.find((it) => it.id === currentId);
  const runBtn = document.getElementById('btnWash');

  if (currentId === 'custom') {
    // 只显示 basename：完整路径太长，挤在状态行里看不清；路径本身在输入框里。
    const custom = customPath || (cur && cur.path) || '';
    const name = custom.split(/[\\/]/).pop() || custom;
    if (dot) dot.className = 'wash-current-dot custom';
    label.textContent = `自定义模板：${name || '（未配置路径）'}`;
    if (hint) hint.textContent = custom ? `路径：${custom}` : '请先在下面填写模板路径。';
    if (runBtn) runBtn.title = '调用本机 ComfyUI 加工当前图（当前：自定义模板）';
  } else {
    const name = (cur && (cur.template_name || cur.label)) || 'Qwen 洗图 9 步版';
    const file = (cur && cur.file) || 'qwen_wash_9step.api.json';
    if (dot) dot.className = 'wash-current-dot';
    label.textContent = `内置模板：${name}（${file}）`;
    if (hint) {
      hint.textContent = (cur && cur.desc)
        || '内置模板随包分发，不需要任何配置。9 步版比 8 步多一档低噪精修。';
    }
    if (runBtn) runBtn.title = `调用本机 ComfyUI 加工当前图（当前：${(cur && cur.label) || name}）`;
  }
}

/** 语义检索字段回填（服务器 → 界面）。数值/布尔都要归一，否则快照比对会误判脏。 */
function applySemanticFields(cfg) {
  const on = document.getElementById('embeddingEnabled');
  if (on) on.checked = !!cfg.embedding_enabled;
  const base = document.getElementById('ollamaBaseUrlInput');
  if (base) base.value = cfg.ollama_base_url || '';
  const model = document.getElementById('embeddingModelInput');
  if (model) model.value = cfg.embedding_model || '';
  const gpu = document.getElementById('embeddingNumGpu');
  if (gpu) {
    // 后端只回 0（CPU）或负数（GPU）；下拉只有两项，非 0 一律落到 GPU。
    gpu.value = Number(cfg.embedding_num_gpu) ? '-1' : '0';
  }
}

/** 图像相似度设置回填（服务器 → 界面）。 */
function applySimilarityFields(cfg) {
  const python = document.getElementById('similarityPythonInput');
  if (python) python.value = cfg.similarity_python || '';
  const model = document.getElementById('similarityModelInput');
  if (model) model.value = cfg.similarity_model || '';
  const idle = document.getElementById('similarityIdleTimeoutInput');
  if (idle) idle.value = cfg.similarity_idle_timeout || 120;
}

/* ------------------------------------------------------------------ */
/* 语义索引状态与重建                                                  */
/* ------------------------------------------------------------------ */

/**
 * 把 /api/semantic/status 的返回翻译成状态行文案。
 *
 * 纯函数（无 DOM、无请求），便于在 vm 测试里单独断言。返回
 * `{ text, tone }`，tone 供调用方决定要不要染成警告色。
 *
 * 为什么需要一个专门的映射：后端给的是 `state` + `reason` 两个维度
 * （ready/missing/stale × dictionary_changed/model_changed），
 * 文案若散落在渲染处，加一个 reason 就会漏。
 */
function semanticStatusText(st) {
  if (!st || st.enabled === false) {
    return { text: '未启用（开启后才会建索引）', tone: 'muted' };
  }
  const idx = st.index || {};
  const build = st.build || {};
  const count = Number(idx.count) || 0;
  const countText = count > 0 ? ` · ${count} 条` : '';

  if (build.running) {
    return { text: `构建中…${countText ? `（现有${countText.replace(' · ', ' ')}可用）` : ''}`,
             tone: 'busy' };
  }
  if (build.last_error) {
    return { text: `上次构建失败：${build.last_error}`, tone: 'warn' };
  }
  switch (idx.state) {
    case 'ready':
      return { text: `就绪${countText}`, tone: 'ok' };
    case 'missing':
      return { text: '尚未构建（首次检索时会在后台建）', tone: 'warn' };
    case 'stale':
      if (idx.reason === 'model_changed') {
        return { text: `已过期：嵌入模型已更换${countText}`, tone: 'warn' };
      }
      if (idx.reason === 'dictionary_changed') {
        return { text: `已过期：词库已更新${countText}`, tone: 'warn' };
      }
      return { text: `已过期${countText}`, tone: 'warn' };
    default:
      return { text: '状态未知', tone: 'muted' };
  }
}

// 轮询重建进度的定时器。构建是分钟级的，只在用户点了「重建索引」后才启动，
// 构建结束（running=false）或面板关闭时停掉——不留后台定时器空转。
let semanticPollTimer = null;

function stopSemanticPoll() {
  if (semanticPollTimer) {
    clearInterval(semanticPollTimer);
    semanticPollTimer = null;
  }
}

/** 拉一次状态并渲染。失败时把状态行写成可读的提示，不抛。 */
async function refreshSemanticStatus() {
  const el = document.getElementById('semanticIndexState');
  try {
    const st = await api('/semantic/status');
    if (el) {
      const r = semanticStatusText(st);
      el.textContent = r.text;
      el.dataset.tone = r.tone;
    }
    return st;
  } catch (e) {
    if (el) {
      el.textContent = '读取状态失败：' + e.message;
      el.dataset.tone = 'warn';
    }
    return null;
  }
}

/**
 * 点「重建索引」：POST 触发，然后轮询直到构建结束。
 *
 * 不等待请求返回重建结果——接口本身立即返回 `started`，真正的构建在
 * 服务端后台线程里跑（真实规模约 6 分钟）。轮询间隔 2 秒，够细也不吵。
 * 若 `started=false`（已有构建在跑），照样开始轮询，因为那就是「正在构建」。
 */
async function rebuildSemanticIndex() {
  const btn = document.getElementById('btnSemanticRebuild');
  const el = document.getElementById('semanticIndexState');
  try {
    const out = await api('/semantic/rebuild', { method: 'POST' });
    if (el && out && out.started === false && out.reason === 'already_running') {
      el.textContent = '构建已在进行中…';
      el.dataset.tone = 'busy';
    }
    if (btn) btn.disabled = true;
  } catch (e) {
    if (el) {
      el.textContent = '触发重建失败：' + e.message;
      el.dataset.tone = 'warn';
    }
    if (btn) btn.disabled = false;
    return;
  }
  stopSemanticPoll();
  const tick = async () => {
    const st = await refreshSemanticStatus();
    const running = !!(st && st.build && st.build.running);
    if (!running) {
      stopSemanticPoll();
      if (btn) btn.disabled = false;
    }
  };
  await tick();                 // 先立即刷新一次，别等 2 秒
  semanticPollTimer = setInterval(tick, 2000);
}

function wireSemanticIndexControls() {
  const btn = document.getElementById('btnSemanticRebuild');
  if (btn) btn.onclick = rebuildSemanticIndex;
}
function wireRecaptionBackendSeg() {
  const seg = document.getElementById('recaptionBackendSeg');
  const sel = document.getElementById('recaptionBackendSelect');
  if (!seg || !sel) return;
  seg.querySelectorAll('button').forEach((btn) => {
    btn.onclick = () => {
      const next = normalizeRecaptionBackend(btn.dataset.backend);
      if (sel.value === next) return;
      sel.value = next;
      sel.dispatchEvent(new Event('change', { bubbles: true }));
    };
  });
  // 这一项随「保存设置」走，所以 onchange 只管界面显隐，不落盘。
  sel.onchange = () => applyRecaptionBackendFields({ recaption_backend: sel.value });
}

/** 把重新描述后端反映到分段按钮与「重新描述模型名」行的显隐。 */
function applyRecaptionBackendFields(cfg) {
  const sel = document.getElementById('recaptionBackendSelect');
  const backend = normalizeRecaptionBackend(cfg && cfg.recaption_backend);
  if (sel) sel.value = backend;
  const seg = document.getElementById('recaptionBackendSeg');
  if (seg) {
    seg.querySelectorAll('button').forEach((b) => {
      b.setAttribute('aria-pressed', String(normalizeRecaptionBackend(b.dataset.backend) === backend));
    });
  }
  const row = document.getElementById('recaptionModelRow');
  if (row) row.hidden = backend !== 'api';
  const desc = document.getElementById('recaptionBackendDesc');
  if (desc) {
    desc.textContent = backend === 'api'
      ? '请求发往 OpenAI 兼容接口，在本机不占显存，也不会卸载本地翻译模型。'
      : '本地模型在本机加载 ToriiGate，占用约 4.6 GB 显存，重写前会卸载本地翻译模型。';
  }
}

function applyCredentialFields(cfg) {
  const appIdInput = document.getElementById('appIdInput');
  if (appIdInput) {
    appIdInput.value = '';
    appIdInput.placeholder = cfg.baidu_has_app_id
      ? `已配置 ${cfg.baidu_app_id_len || 0} 位（留空 = 不改）`
      : 'APP ID';
  }

  // 分段说明行也跟着刷新。凭据状态是「有几项」而不是「一行字」，
  // 左右分栏后每项各有一行说明，不共用同一个 placeholder 来源。
  const idHint = document.getElementById('appIdHint');
  if (idHint) {
    idHint.textContent = cfg.baidu_has_app_id
      ? `已配置 ${cfg.baidu_app_id_len || 0} 位。留空 = 不改。`
      : '尚未配置。填入后点「保存设置」。';
  }
  const secHint = document.getElementById('secretHint');
  if (secHint) {
    secHint.textContent = cfg.has_secret
      ? '已配置。留空 = 不改。'
      : '尚未配置。与 APP ID 一起填。';
  }

  // 徽标按当前引擎判断，不再只看百度凭据（见 applyTranslateBadge）。
  // 长度不是可靠判据——一个真正可用的百度凭据是 17+20 位，曾因长度被误报成异常；
  // 凭据是否有效只有真正调用接口才知道（失败会直接报 52003 在翻译面板上）。
  applyTranslateBadge(cfg);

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
}

async function applyRoot(root) {
  state.root = root;
  await loadList();
  syncSettingsSub();
}

/** 设置弹窗表头那行小字：当前数据集名 + 条目数。
 *
 * 分栏改版后表头空着，顺手放一条最常用的上下文——用户在「目录」组改路径时，
 * 抬头就能看到现在实际生效的是哪个数据集，不用回忆。 */
function syncSettingsSub() {
  const el = document.getElementById('settingsSub');
  if (!el) return;
  const name = state.root ? state.root.split(/[\\/]/).filter(Boolean).pop() : '';
  const n = Array.isArray(state.items) ? state.items.length : 0;
  el.textContent = name ? `${name} · ${n} 个文件` : '未选择数据集';
}

/**
 * 重新描述提示词：加载当前生效的三段（默认 + 文件覆盖后的合并结果）。
 *
 * 和凭据不同，提示词不是敏感信息，直接回填输入框没问题；空串 = 未覆盖 = 用默认，
 * placeholder 标「（默认）」。
 */
async function loadRecaptionPrompts() {
  try {
    const data = await api('/recaption/prompts');
    const p = data.prompts || {};
    document.getElementById('recaptionSystemInput').value = p.system || '';
    document.getElementById('recaptionCharacterInput').value = p.character || '';
    document.getElementById('recaptionStyleInput').value = p.style || '';
    const stateEl = document.getElementById('recaptionPromptsState');
    if (stateEl) {
      stateEl.textContent = data.has_custom ? '已自定义' : '全部使用默认';
    }
  } catch (e) {
    toast('加载重新描述提示词失败：' + e.message, 'warning');
  }
}

/**
 * 保存重新描述提示词覆盖。空串 = 删键 = 回退默认，所以「恢复默认」也是走这里。
 */
async function saveRecaptionPrompts() {
  const body = {
    system: document.getElementById('recaptionSystemInput').value,
    character: document.getElementById('recaptionCharacterInput').value,
    style: document.getElementById('recaptionStyleInput').value,
  };
  const stateEl = document.getElementById('recaptionPromptsState');
  try {
    const data = await api('/recaption/prompts', { method: 'POST', body: JSON.stringify(body) });
    // 后端删键后回填空串，输入框与落盘一致
    const p = data.prompts || {};
    document.getElementById('recaptionSystemInput').value = p.system || '';
    document.getElementById('recaptionCharacterInput').value = p.character || '';
    document.getElementById('recaptionStyleInput').value = p.style || '';
    if (stateEl) stateEl.textContent = '已保存';
    toast('提示词已保存', 'success');
  } catch (e) {
    if (stateEl) stateEl.textContent = '';
    toast('保存提示词失败：' + e.message, 'danger');
  }
}

/** 恢复默认 = 三个输入框清空后保存（空串删键 = 回退默认）。 */
function resetRecaptionPrompts() {
  document.getElementById('recaptionSystemInput').value = '';
  document.getElementById('recaptionCharacterInput').value = '';
  document.getElementById('recaptionStyleInput').value = '';
  saveRecaptionPrompts();
}

/**
 * 读缩略图缓存占用，填设置页那一行。
 *
 * 显示两件事：总占用、其中可回收多少。可回收 = 源图已不存在的残留
 * （外部改过图、删过图、换过数据集目录留下的）。为 0 时把清理按钮禁用，
 * 免得用户点了没反应还以为坏了。
 */
async function loadThumbCacheState() {
  const stateEl = document.getElementById('thumbCacheState');
  const btn = document.getElementById('btnThumbClean');
  if (!stateEl) return;
  try {
    const d = await api('/thumb/cache');
    const total = fmtBytes(d.bytes);
    const canFree = Number(d.reclaimable_bytes) || 0;
    stateEl.textContent = canFree > 0
      ? `占用 ${total}（${d.files} 个），其中可回收 ${fmtBytes(canFree)}（${d.reclaimable_files} 个）`
      : `占用 ${total}（${d.files} 个），没有可回收的内容`;
    if (btn) btn.disabled = canFree <= 0;
  } catch (e) {
    stateEl.textContent = '读取缓存占用失败：' + e.message;
    if (btn) btn.disabled = true;
  }
}

/**
 * 清理缩略图缓存里不可达的文件。
 *
 * 只删源图已不存在的，在用的一个不动——判据是后端重算「可达集合」，
 * 不再前端自己算（缓存键算法只有后端一处，见 routes.py:_thumb_key）。
 * 点完立刻重读占用，让用户看到数字真的降下来了。
 */
async function cleanThumbCache() {
  const btn = document.getElementById('btnThumbClean');
  const stateEl = document.getElementById('thumbCacheState');
  if (btn) btn.disabled = true;          // 防连点：清理是 IO 操作
  if (stateEl) stateEl.textContent = '清理中…';
  try {
    const d = await api('/thumb/cache/clean', { method: 'POST' });
    const freed = fmtBytes(d.freed_bytes);
    const failed = Number(d.failed) || 0;
    if (d.deleted > 0) {
      toast(`已清理 ${d.deleted} 个缩略图，释放 ${freed}`, 'success');
    } else {
      toast('没有可清理的缩略图', 'secondary');
    }
    if (failed > 0) {
      // 被占用删不掉是正常情况（杀毒软件、浏览器正在读），不报成错误
      toast(`${failed} 个文件正被占用，稍后可再试`, 'warning');
    }
  } catch (e) {
    toast('清理缩略图缓存失败：' + e.message, 'danger');
  } finally {
    await loadThumbCacheState();          // 无论成败都刷新，按钮状态也跟着更新
  }
}

/**
 * 百度凭据「明显异常」检查 —— 实现在 core.js（checkBaiduCredentials / BAIDU_MIN_LEN）。
 * 这里原本有一份拷贝，抽走是为了让「长度下限」只有一处定义；
 * 上面那段踩坑教训也一起挪到 core.js。
 *
 * 长路径压缩（shortPath）同样在 core.js。
 */


/* ------------------------------------------------------------------ */
/* 设置弹窗的未保存改动                                                  */
/* ------------------------------------------------------------------ */

// 打开弹窗那一刻的字段值。关窗时和它比，有差异就提示。
let settingsSnapshot = null;
// 已确认放弃改动后置 true，让 hide 事件放行一次。
let settingsDiscardOk = false;

/** 读当前弹窗里的字段值，形状要和 settingsDirtyFields(current, saved) 对得上。 */
function readSettingsFields() {
  const val = (id) => {
    const el = document.getElementById(id);
    return el ? el.value : '';
  };
  const valCheck = (id) => {
    const el = document.getElementById(id);
    return el ? !!el.checked : false;
  };
  return {
    root: val('rootInput'),
    appId: val('appIdInput'),
    secret: val('secretInput'),
    system: val('recaptionSystemInput'),
    character: val('recaptionCharacterInput'),
    style: val('recaptionStyleInput'),
    // 引擎也要拍进快照：它改完立刻落盘，但关窗时仍要告诉用户"这次切换算数了"，
    // 否则切完下拉框点 X 毫无反馈，看起来像改动被丢了（实际报上来的问题）。
    translate_engine: val('engineSelect'),
    openaiBaseUrl: val('openaiBaseUrlInput'),
    openaiKey: val('openaiKeyInput'),
    openaiModel: val('openaiModelInput'),
    recaptionBackend: val('recaptionBackendSelect'),
    recaptionModel: val('recaptionModelInput'),
    // 工作流加工：三项都随「保存设置」落盘，关窗会丢，按 pending 处理。
    // （工具栏的下拉框是立即落盘的，不经过这个快照。）
    comfyWashWorkflow: val('washWorkflowInput'),
    comfyWashTemplate: val('washTemplateInput'),
    comfyBaseUrl: val('washBaseUrlInput'),
    // 语义检索：开关读 checked，其余读 value；都随「保存设置」落盘，按 pending 处理。
    embeddingEnabled: valCheck('embeddingEnabled'),
    ollamaBaseUrl: val('ollamaBaseUrlInput'),
    embeddingModel: val('embeddingModelInput'),
    embeddingNumGpu: val('embeddingNumGpu'),
    // 图像相似度：路径与空闲卸载秒数，随「保存设置」落盘。
    similarityPython: val('similarityPythonInput'),
    similarityModel: val('similarityModelInput'),
    similarityIdleTimeout: val('similarityIdleTimeoutInput'),
  };
}

/**
 * 关窗前的拦截。点 X、点窗口外遮罩、按 ESC 走的是同一个 `hide.bs.modal`，
 * 所以挂一处就全覆盖。
 *
 * 为什么要拦：数据集目录、凭据、三个重新描述提示词都只在这个弹窗里改，
 * 改完直接点 X 会静默丢失——没有任何反馈，用户以为已经生效了。
 *
 * 翻译引擎也拦，但性质不同：它在 onchange 时已经落盘了，关窗不会丢。
 * 所以提示文案把两类分开写（见 core.js: settingsDiscardMessage），
 * 不能笼统说"改动会丢失"，那对已生效的引擎是在说谎。
 */
function installSettingsDiscardGuard(modalEl) {
  if (!modalEl) return;
  modalEl.addEventListener('hide.bs.modal', (ev) => {
    if (settingsDiscardOk) return;         // 已经确认放弃，放行
    if (!settingsSnapshot) return;         // 没拍过快照（不是从这个入口打开的)
    const dirty = settingsDirtyFields(readSettingsFields(), settingsSnapshot);
    const msg = settingsDiscardMessage(dirty);
    if (!msg) return;                      // 没改动，正常关闭

    const ok = confirm(msg);
    if (!ok) {
      // Bootstrap 的 Modal.hide() 正是检查 defaultPrevented 决定要不要继续关，
      // 所以只 preventDefault 就够，不需要 stopImmediatePropagation
      // （那个会影响同元素上的其它监听器，属于过度的副作用）。
      ev.preventDefault();
      const stateEl = document.getElementById('settingsState');
      if (stateEl) {
        // 只有"会丢失"才算警告；纯"已生效"不该染成黄色吓人
        const lost = (dirty.pending || []).length > 0;
        stateEl.textContent = lost ? '有未保存的改动' : '引擎切换已生效';
        // 基类必须留着：右侧「取消 / 保存设置」是靠 .settings-foot-actions 的
        // margin-left:auto 顶到边上的，把基类冲掉会让两个按钮贴到中间。
        stateEl.className = 'settings-foot-state ' + (lost ? 'text-warning' : 'text-success');
      }
      return;
    }
    settingsDiscardOk = true;              // 用户明确放弃，下次进来重新拍快照
  });
  // 弹窗真正关掉后复位状态，避免影响下一次打开；并把界面拉回服务端的真实值。
  modalEl.addEventListener('hidden.bs.modal', () => {
    settingsDiscardOk = false;
    syncSettingsAfterClose();
  });
}

/**
 * 弹窗关掉后，把设置里的字段重新同步成服务端上的真实值。
 *
 * 为什么要这一步（2026-11-28 真机验证踩到）：用户改了「重新描述后端」没保存、
 * 关窗时选了放弃——改动确实没落盘，但**界面还停在没保存的那个值上**。
 * 下次打开弹窗，快照是照着这个过期值拍的，于是：
 *   - 界面显示「本地模型」，后端实际是 api；
 *   - 再改回去关窗，也不会提醒了（快照与界面一致，判不出脏）。
 * 放弃改动就应该连界面一起放弃。读失败时保留当前显示，不阻断关窗。
 */
async function syncSettingsAfterClose() {
  try {
    const cfg = await api('/config');
    state.config = cfg;
    document.getElementById('rootInput').value = cfg.root || '';
    applyCredentialFields(cfg);
    applyOpenaiFields(cfg);
    applyEngineFields(cfg);
    applyWashFields(cfg);
    applySemanticFields(cfg);
    applySimilarityFields(cfg);
  } catch {
    // 读失败就保留当前显示；下次打开弹窗会重新拍快照
  }
}

async function saveSettings() {
  const body = {
    root: document.getElementById('rootInput').value.trim(),
    app_id: document.getElementById('appIdInput').value.trim(),
    secret_key: document.getElementById('secretInput').value.trim(),
    translate_engine: document.getElementById('engineSelect').value,
    // API 连接与重新描述后端。Key 留空 = 不改、带 * 的一律当没填，由后端再挡一次。
    openai_base_url: document.getElementById('openaiBaseUrlInput').value.trim(),
    openai_api_key: document.getElementById('openaiKeyInput').value.trim(),
    openai_model: document.getElementById('openaiModelInput').value.trim(),
    recaption_backend: document.getElementById('recaptionBackendSelect').value,
    recaption_model: document.getElementById('recaptionModelInput').value.trim(),
    // 工作流加工。selected = wash | whitebg | custom；custom 需要模板路径。
    // 模板留空 = 清空自定义配置；地址留空 = 回默认 8188。
    comfy_wash_workflow: document.getElementById('washWorkflowInput').value,
    comfy_wash_template: document.getElementById('washTemplateInput').value.trim(),
    comfy_base_url: document.getElementById('washBaseUrlInput').value.trim(),
    // 语义检索。开关按布尔、地址/模型留空 = 回默认、设备按整数（0=CPU, -1=GPU）。
    embedding_enabled: !!document.getElementById('embeddingEnabled').checked,
    ollama_base_url: document.getElementById('ollamaBaseUrlInput').value.trim(),
    embedding_model: document.getElementById('embeddingModelInput').value.trim(),
    embedding_num_gpu: parseInt(document.getElementById('embeddingNumGpu').value, 10) || 0,
    // 图像相似度：留空 = 回默认路径；空闲秒数非数字时按 120 提交。
    similarity_python: document.getElementById('similarityPythonInput').value.trim(),
    similarity_model: document.getElementById('similarityModelInput').value.trim(),
    similarity_idle_timeout: parseFloat(
      document.getElementById('similarityIdleTimeoutInput').value) || 120,
  };
  const stateEl = document.getElementById('settingsState');

  // 格式可疑就先问一句：贴错了直接保存，之后只会得到一句看不懂的 52003
  const problems = checkBaiduCredentials(body.app_id, body.secret_key);
  if (problems.length) {
    const msg = '凭据看起来不完整：\n\n' + problems.join('\n')
      + '\n\n可能是粘贴时漏了。仍要保存吗？';
    if (!confirm(msg)) {
      stateEl.textContent = '已取消保存';
      stateEl.className = 'settings-foot-state text-warning';
      return false;
    }
  }

  try {
    const out = await api('/config', { method: 'POST', body: JSON.stringify(body) });
    stateEl.textContent = '已保存';
    document.getElementById('secretInput').value = '';
    document.getElementById('appIdInput').value = '';
    // 保存后 Key 框同样清空：留空 = 不改，快照比对时不会误报
    document.getElementById('openaiKeyInput').value = '';
    // 保存后凭据长度可能变了，placeholder 和「位数不足」提示都要跟着刷新，
    // 否则刚补全的凭据还挂着上一轮的警告。
    if (out.config) applyCredentialFields(out.config);
    if (out.config) applyOpenaiFields(out.config);
    if (out.config) applyEngineFields(out.config);
    if (out.config) applyWashFields(out.config);
    if (out.config) applySemanticFields(out.config);
    if (out.config) applySimilarityFields(out.config);
    // 配置可能改了语义检索开关 / 模型 / 地址，服务端返回的候选形状随之变化。
    // 不清理的话旧结果会一直命中，表现为「开关切了但搜索没变」。
    invalidateTagSearchCache();
    // 保存成功 = 当前值就是已落盘的值，快照要跟着更新。
    // 否则刚保存完关窗，拦截器还会拿旧快照比对，弹出「有未保存改动」。
    // 注意凭据框已被清空，readSettingsFields 读到的 appId/secret 是 ''
    // —— 而 settingsDirtyFields 把空串当成"没填"，所以不会误报。
    if (settingsSnapshot) settingsSnapshot = readSettingsFields();
    toast('设置已保存', 'success');
    if (out.config && out.config.root) {
      await applyRoot(out.config.root);
      // 走显式 id 而不是 querySelector('.btn-close')：分栏版里关闭按钮
      // 挪到了自定义表头，且将来可能再加别的 .btn-close（比如分组内联的）。
      const closeBtn = document.getElementById('btnSettingsClose');
      if (closeBtn) closeBtn.click();
    }
  } catch (e) {
    stateEl.textContent = '';
    toast('保存失败：' + e.message, 'danger');
    return false;
  }
  return true;
}


/* ------------------------------------------------------------------ */
/* 翻译引擎                                                            */
/* ------------------------------------------------------------------ */

/** 设置弹窗的左栏分组切换。
 *
 * `data-tab` / `data-panel` 配对，切换只改 hidden 与 aria-selected。
 * 不用 Bootstrap 的 tab 组件：它需要 data-bs-toggle 与特定 DOM 结构，
 * 而这里的左右分栏是自己排的，多引一套机制只会多一处要理解的东西。
 */
function selectSettingsTab(name) {
  const nav = document.getElementById('settingsNav');
  if (!nav) return;
  const items = nav.querySelectorAll('.settings-nav-item');
  let matched = false;
  items.forEach((btn) => {
    const on = btn.dataset.tab === name;
    if (on) matched = true;
    btn.setAttribute('aria-selected', String(on));
  });
  // 名字不认识就回退到第一组，别让右栏空着
  if (!matched && items.length) {
    items[0].setAttribute('aria-selected', 'true');
    name = items[0].dataset.tab;
  }
  document.querySelectorAll('.settings-panel').forEach((p) => {
    p.hidden = p.dataset.panel !== name;
  });
  // 进入语义检索页才拉索引状态；离开就停掉轮询（不留后台定时器）。
  if (name === 'semantic') {
    refreshSemanticStatus();
  } else {
    stopSemanticPoll();
  }
}

function wireSettingsNav() {
  const nav = document.getElementById('settingsNav');
  if (!nav) return;
  nav.querySelectorAll('.settings-nav-item').forEach((btn) => {
    btn.onclick = () => selectSettingsTab(btn.dataset.tab);
  });
}

/** 引擎分段按钮代理隐藏的 <select>。
 *
 * 为什么不直接删掉 select：app-core.js 里十几处按 `.value` 读引擎、
 * `.onchange` 处理切换。保留一个 visually-hidden 的 select 作状态载体，
 * 按钮改它的值再派发 change，既有逻辑一行不用改、也不会出现"两处真相"。
 */
function wireEngineSeg() {
  const seg = document.getElementById('engineSeg');
  const sel = document.getElementById('engineSelect');
  if (!seg || !sel) return;
  seg.querySelectorAll('button').forEach((btn) => {
    btn.onclick = () => {
      const next = normalizeEngine(btn.dataset.engine);
      if (sel.value === next) return;
      sel.value = next;
      // 派发 change 而不是直接调 persistEngine：面板显隐、state.engine、
      // 落盘三件事都挂在既有的 onchange 里，走同一条路才不会分叉。
      sel.dispatchEvent(new Event('change', { bubbles: true }));
    };
  });
}

/** 把配置里的引擎选择反映到设置弹窗与一级工具栏。 */
function applyEngineFields(cfg) {
  const sel = document.getElementById('engineSelect');
  const panel = document.getElementById('localmtPanel');
  const bar = document.getElementById('localmtBar');
  const eng = normalizeEngine(cfg && cfg.translate_engine);
  if (sel) sel.value = eng;
  // 分段按钮的按下态跟着 select 走——它是可见的那一份
  const seg = document.getElementById('engineSeg');
  if (seg) {
    seg.querySelectorAll('button').forEach((b) => {
      b.setAttribute('aria-pressed', String(b.dataset.engine === eng));
    });
  }
  // 只有选本地时才显示模型面板与一级工具栏开关——选百度时它们只是噪声
  if (panel) panel.hidden = eng !== 'local';
  if (bar) bar.hidden = eng !== 'local';
  const oaPanel = document.getElementById('openaiPanel');
  if (oaPanel) oaPanel.hidden = eng !== 'api';
  const modelEl = document.getElementById('localmtModel');
  if (modelEl && cfg && cfg.localmt_model) {
    modelEl.textContent = cfg.localmt_model;
    modelEl.title = cfg.localmt_model;
  }
  state.engine = eng;
  // 切到本地时立刻取一次状态，否则一级栏会一直空着等到下一次轮询
  if (eng === 'local') refreshLocalmtStatus();
}

/**
 * 把引擎选择立刻写到后端。
 *
 * 为什么不复用 saveSettings()：那个函数会连带提交数据集目录和凭据，
 * 还会在 root 非空时关闭弹窗、重新加载整个数据集。改一个下拉框不该有这些副作用。
 * 这里只提交 translate_engine 一个字段 —— 后端是"字段是否出现"判断的，
 * 单独发它不会碰别的配置。
 */
async function persistEngine(engine) {
  try {
    await api('/config', { method: 'POST', body: JSON.stringify({ translate_engine: engine }) });
    // 成功后显示「已生效」提示条。这是分栏版特意做的：§5.18 的教训是
    // 「不需要保存」和「不需要任何反馈」是两件事——切完引擎点 X 什么都没发生，
    // 用户会以为改动丢了。
    const note = document.getElementById('engineAppliedNote');
    if (note) note.hidden = false;
    // 左栏「引擎」项上的小圆点也点亮，其他分组不会
    const dot = document.getElementById('navDotEngine');
    if (dot) dot.hidden = false;
  } catch (e) {
    toast('切换引擎失败：' + e.message, 'danger');
    // 落盘失败就让界面回到后端的真实状态，别让下拉框继续骗人
    try {
      const cfg = await api('/config');
      state.config = cfg;
      applyEngineFields(cfg);
      const note = document.getElementById('engineAppliedNote');
      if (note) note.hidden = true;
    } catch {
      // 连读都失败，只能保留当前显示
    }
  }
}

/** 本地模型状态 -> 一行可读文本。单进程显存读不到时用整机已用兜底。 */
function localmtUsageText(st) {
  if (!st || !st.loaded) return '未加载';
  const parts = [];
  if (typeof st.vram_mb === 'number') {
    parts.push(`显存 ${(st.vram_mb / 1024).toFixed(2)} GB`);
  } else if (typeof st.vram_used_gb === 'number') {
    // 这台机器读不到单进程显存（Windows/WDDM 下 nvidia-smi 是 N/A），
    // 改报整机已用。不写 0 —— 那会看起来像「模型不占显存」。
    parts.push(`整机显存已用 ${st.vram_used_gb.toFixed(2)} GB`);
  }
  if (typeof st.ram_mb === 'number') {
    parts.push(`内存 ${(st.ram_mb / 1024).toFixed(2)} GB`);
  }
  if (typeof st.unload_in_seconds === 'number') {
    parts.push(`${Math.max(0, Math.round(st.unload_in_seconds))}s 后自动卸载`);
  }
  return parts.join(' · ');
}

/** 一级工具栏那格的状态短语。空间只有十几字符，所以只给最关键的信息。 */
function localmtBarText(st) {
  if (!st) return '状态未知';
  if (st.model_exists === false) return '模型文件缺失';
  if (!st.loaded) return '本地模型未加载';
  if (typeof st.unload_in_seconds === 'number') {
    return `已加载 ${Math.max(0, Math.round(st.unload_in_seconds))}s 后卸载`;
  }
  return '已加载';
}

function renderLocalmtStatus(st) {
  const badge = document.getElementById('localmtBadge');
  const usage = document.getElementById('localmtUsage');
  const stateEl = document.getElementById('localmtState');
  const loaded = !!(st && st.loaded);
  if (badge) {
    badge.textContent = loaded ? '已加载' : '未加载';
    badge.className = loaded ? 'badge text-bg-success' : 'badge text-bg-secondary';
  }
  if (usage) usage.textContent = localmtUsageText(st);

  // 一级工具栏：同一份状态，短文本 + 绿/黄边提示
  const bar = document.getElementById('localmtBar');
  const barState = document.getElementById('localmtBarState');
  if (barState) {
    barState.textContent = localmtBarText(st);
    // 整条提示放 title，含占用明细——鼠标停一下能看到完整数字
    barState.title = loaded ? localmtUsageText(st) : '点右侧「加载」预热模型';
  }
  if (bar) {
    bar.classList.toggle('loaded', loaded);
    bar.classList.toggle('warn', !!st && st.model_exists === false);
  }

  if (stateEl) {
    if (loaded) {
      stateEl.textContent = '本地模型已加载，翻译走离线推理。';
    } else if (st && st.model_exists === false) {
      stateEl.textContent = '模型文件不存在，无法使用本地引擎。';
      stateEl.className = 'small text-danger';
      return;
    } else {
      stateEl.textContent = '本地模型未加载（首次翻译时自动加载）。';
    }
    stateEl.className = 'small text-muted';
  }
}

/** 拉一次状态。绝不触发加载 —— 加载只发生在翻译或显式点「加载」时。 */
async function refreshLocalmtStatus() {
  try {
    const st = await api('/localmt/status');
    state.localmt = st;
    renderLocalmtStatus(st);
  } catch (e) {
    // 状态查不到不该打断编辑（例如后端还没重启、路由未注册）
    state.localmt = null;
  }
}

let localmtTimer = null;

/**
 * 轮询本地模型状态。
 *
 * 一级工具栏的开关常驻可见，所以轮询不能只在设置弹窗打开时才跑——
 * 否则用户在主界面看不到倒计时，也不知道模型什么时候自动卸载了。
 * 判据是「选了本地引擎」而不是「弹窗开着」。
 *
 * 页面隐藏时暂停：后台标签页每秒打一次接口没有意义，还会让
 * 空闲卸载的倒计时读数看起来在跳。
 */
function startLocalmtPolling() {
  stopLocalmtPolling();
  localmtTimer = setInterval(() => {
    if (state.engine !== 'local') return;
    if (document.hidden) return;
    refreshLocalmtStatus();
  }, 2000);
}

function stopLocalmtPolling() {
  if (localmtTimer) {
    clearInterval(localmtTimer);
    localmtTimer = null;
  }
}

async function loadLocalmt() {
  const btn = document.getElementById('btnLocalmtLoad');
  const barBtn = document.getElementById('btnBarLocalmtLoad');
  for (const b of [btn, barBtn]) {
    if (b) { b.disabled = true; b.textContent = '加载中…'; }
  }
  try {
    const st = await api('/localmt/load', { method: 'POST' });
    renderLocalmtStatus(st);
    toast('本地模型已加载', 'success');
  } catch (e) {
    toast('加载失败：' + e.message, 'danger');
    refreshLocalmtStatus();
  } finally {
    for (const b of [btn, barBtn]) {
      if (b) { b.disabled = false; b.textContent = '加载'; }
    }
  }
}

async function unloadLocalmt() {
  const btn = document.getElementById('btnLocalmtUnload');
  const barBtn = document.getElementById('btnBarLocalmtUnload');
  for (const b of [btn, barBtn]) if (b) b.disabled = true;
  try {
    const st = await api('/localmt/unload', { method: 'POST' });
    renderLocalmtStatus(st);
    toast('本地模型已卸载，显存已归还', 'success');
  } catch (e) {
    toast('卸载失败：' + e.message, 'danger');
  } finally {
    for (const b of [btn, barBtn]) if (b) b.disabled = false;
  }
}


/* ------------------------------------------------------------------ */
/* 文件列表                                                            */
/* ------------------------------------------------------------------ */

async function loadList() {
  if (!state.root) return;
  // 换数据集：上一个目录的相似度模式/参照/数据都不能带过来。
  if (state.simRoot && state.simRoot !== state.root) resetSimilarityState();
  state.simRoot = state.root;
  // 换数据集 / 删除后重建列表：旧勾选已经不对应眼前这批文件了。
  clearFileSelection();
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
    // 相似度视图开着时，列表刷新（增删改名）后重新取状态/数据。
    refreshSimilarityAfterList();
  } catch (e) {
    listEl.innerHTML = '';
    const err = document.createElement('div');
    err.className = 'p-3 text-danger small';
    err.textContent = '加载失败：' + e.message;
    listEl.append(err);
  }
}

/** 落在当前审阅筛选内的条目（尚未套搜索）。 */
function reviewFilteredItems() {
  const mode = normalizeReviewFilter(state.reviewFilter);
  return state.items.filter((i) => reviewMatches(i, mode));
}

/** 审阅进度：总数、已审数、未审数、百分比。全部按磁盘回来的 state.items 算。 */
function reviewStats() {
  const total = state.items.length;
  const reviewed = state.items.filter((i) => i && i.reviewed === true).length;
  return {
    total,
    reviewed,
    unreviewed: total - reviewed,
    pct: total ? Math.round((reviewed / total) * 100) : 0,
  };
}

/** 刷新左栏的「已审 X / Y」与当前筛选范围。 */
function updateReviewProgress() {
  const el = document.getElementById('reviewProgress');
  if (!el) return;
  const s = reviewStats();
  let text = `已审 ${s.reviewed} / ${s.total}`;
  if (s.total) text += `（${s.pct}%）`;
  if (state.reviewFilter === 'unreviewed') text += ` · 未审 ${s.unreviewed}`;
  else if (state.reviewFilter === 'reviewed') text += ` · 已审 ${s.reviewed}`;
  el.textContent = text;
  el.title = `共 ${s.total} 张，已审 ${s.reviewed} 张，未审 ${s.unreviewed} 张`;
}

/** 切换审阅筛选；界面、内存、localStorage 三处一起改。 */
function setReviewFilter(mode) {
  state.reviewFilter = normalizeReviewFilter(mode);
  const select = document.getElementById('reviewFilter');
  if (select) select.value = state.reviewFilter;
  // 审阅筛选一变，可见集合就变了；上一轮的勾选不能留着，
  // 否则用户会以为「看不见的条目也会被批量操作带走」。
  clearFileSelection();
  try {
    localStorage.setItem('captionEditor.reviewFilter', state.reviewFilter);
  } catch {
    // 隐私模式忽略
  }
  // 还没选数据集时保留卡片里的「请先在设置里选择目录」提示，
  // 不要因为动了一下筛选就换成「目录里没有图片」。
  if (state.root) renderFileList();
}

/** 按当前审阅筛选 + 搜索词过滤后的条目。
 *
 * 顺序：先审阅筛选，再套搜索。有服务端结果（searchHits）就以它为准：
 * 编号命中或正文命中都算，顺序沿用 state.items 的原有排序，避免搜一次就
 * 把列表顺序打乱。还没查回来（null）时先按编号本地过滤，保持输入时的即时反馈。
 */
function visibleItems() {
  const items = reviewFilteredItems();
  const q = state.fileQuery.trim().toLowerCase();
  let matched;
  if (!q) {
    matched = items;
  } else if (state.searchHits) {
    matched = items.filter((i) => state.searchHits.has(i.stem));
  } else {
    matched = items.filter((i) => i.stem.toLowerCase().includes(q));
  }
  // 相似度视图最后套：与搜索/审阅是 AND 关系，排序由它接管。
  return applySimilarityView(matched);
}

/** 空列表提示。筛选、搜索、真空目录是三种不同原因，不能混成一句话。 */
function emptyFileListState() {
  const q = state.fileQuery.trim();
  if (!state.items.length) {
    return { text: '目录里没有图片', clearFilter: false, clearSimilarity: false };
  }
  const mode = normalizeReviewFilter(state.reviewFilter);
  const simMode = normalizeSimilarityMode(state.simMode);
  if (q) {
    const scope = mode === 'unreviewed' ? '未审' : mode === 'reviewed' ? '已审' : '';
    return {
      text: scope ? `没有匹配「${q}」的${scope}图片` : `没有匹配「${q}」的文件`,
      clearFilter: false,
      clearSimilarity: false,
    };
  }
  if (simMode === 'similar' && state.simScores) {
    return { text: '没有达到相似度阈值的其他图片', clearFilter: false,
             clearSimilarity: true };
  }
  if (simMode === 'duplicates') {
    return { text: '没有找到近似重复的图片', clearFilter: false,
             clearSimilarity: true };
  }
  if (mode === 'unreviewed') {
    return { text: '没有未审的图片', clearFilter: true, clearSimilarity: false };
  }
  if (mode === 'reviewed') {
    return { text: '没有已审的图片', clearFilter: true, clearSimilarity: false };
  }
  return { text: '目录里没有图片', clearFilter: false, clearSimilarity: false };
}

function renderFileList() {
  const listEl = document.getElementById('fileList');
  const items = visibleItems();

  listEl.textContent = '';
  listEl.classList.toggle('thumb-mode', state.thumbMode);
  updateReviewProgress();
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
    const stateText = emptyFileListState();
    empty.textContent = stateText.text;
    if (stateText.clearFilter || stateText.clearSimilarity) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'btn btn-link btn-sm p-0 file-empty-action';
      btn.textContent = '查看全部';
      btn.onclick = () => {
        if (stateText.clearSimilarity) setSimilarityMode('off');
        if (stateText.clearFilter) setReviewFilter('all');
      };
      empty.append(document.createElement('br'), btn);
    }
    listEl.append(empty);
    syncSelectionUI();
    syncSimilarityControls();
    return;
  }

  const simMode = normalizeSimilarityMode(state.simMode);
  if (simMode === 'duplicates' && Array.isArray(state.simGroups)) {
    const byStem = new Map(items.map((it) => [it.stem, it]));
    state.simGroups.forEach((group) => {
      const stems = (group && group.stems) || [];
      const members = stems.filter((stem) => byStem.has(stem));
      if (!members.length) return;
      const head = document.createElement('div');
      head.className = 'sim-group-head';
      head.textContent =
        `重复组 ${group.size || stems.length} 张 · 代表 ${group.representative}`;
      head.title = `阈值 ${similarityPercent(state.simThreshold)} 下的单链接重复组`;
      listEl.append(head);
      members.forEach((stem) => listEl.append(buildFileRow(byStem.get(stem))));
    });
  } else {
    items.forEach((item) => listEl.append(buildFileRow(item)));
  }
  wireFileListDrag();
  syncSelectionUI();
  syncSimilarityControls();
}

/**
 * 左栏拖拽：只改内存里的顺序，松手后弹「按新顺序换号」预览。
 *
 * 三条边界，都写在这里而不是散在调用点：
 *
 * 1. **有搜索/审阅筛选时不允许拖**。可见集合只是所有条目的一部分，
 *    而换号是对整个数据集做的——拖动一个被过滤后的子集再重排，用户看到的
 *    顺序和实际写入的编号会完全对不上。宁可禁用，也不做「只对可见的换号」。
 * 2. **批量勾选中不允许拖**。选中的那些是「准备批量操作」的对象，
 *    拖动会顺手改变下标，勾选状态与用户意图脱节。
 * 3. **拖动只重排 state.items**，落位后立刻走 rename 预览；
 *    取消时 loadList() 整体刷新，顺序自然回到服务器顺序。
 */
let fileListDragHandle = null;

function wireFileListDrag() {
  const listEl = document.getElementById('fileList');
  if (!listEl) return;
  // 每次重绘都会清空并重建条目，旧内核挂在同一个容器上仍然有效（事件委托），
  // 重复创建只会让一次拖动触发多次提交——必须先销毁上一个。
  if (fileListDragHandle) {
    fileListDragHandle.destroy();
    fileListDragHandle = null;
  }
  if (visibleItems().length < 2) return;
  fileListDragHandle = enableDragReorder({
    container: listEl,
    itemSelector: '.list-group-item',
    // 缩略图视图是两列网格，按阅读顺序算落点；列表视图是一列。
    orientation: () => (state.thumbMode ? 'flow' : 'vertical'),
    canDrag: () => !state.fileQuery.trim()
      && normalizeReviewFilter(state.reviewFilter) === 'all'
      && normalizeSimilarityMode(state.simMode) === 'off'
      && state.selected.size === 0,
    onCommit: ({ from, to }) => {
      const stems = visibleItems().map((i) => i.stem);
      const moved = moveInArray(stems, from, to);
      // canDrag 已保证无搜索/无审阅筛选，所以可见集合 == 全部条目，
      // 槽位就是 0..n-1，直接按新顺序放回即可。
      // （按 stem 查表而不是按下标搬，是因为条目对象带着 reviewed 等元数据，
      //  只能跟着自己走，不能按下标错配。）
      const byStem = new Map(state.items.map((it) => [it.stem, it]));
      state.items = moved.map((s) => byStem.get(s) || s);

      // 先立刻重绘，让用户看到自己的拖动结果；预览弹窗叠在上面。
      renderFileList();
      openReorderPreview(moved);
    },
  });
}

/** 过滤提示的文案。中文查询要把「覆盖不全」这件事讲明白，
 * 否则用户搜「舌头」只出 2 张，会以为数据集里就只有 2 张。 */
function filterHintText(matched) {
  // 分母是审阅筛选后的集合：用户已经选了「未审」时，说「匹配 1 / 177」
  // 会让人以为筛掉了 176 张，实际上搜索只在未审范围内进行。
  const total = reviewFilteredItems().length;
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

/** 改搜索词：先把勾选清干净——搜索一变，可见集合就变了，
 *  留着上一轮的勾选等于给了「批量操作看不见的条目」一条路。
 *  `schedule=false` 供「清空过滤」这类同步流程用，避免额外触发一次
 *  renderEditor（搜索框里敲字才需要它跟着刷高亮）。 */
function setFileQuery(value, { schedule = true } = {}) {
  state.fileQuery = value;
  clearFileSelection();
  state.searchHits = null;
  state.searchByStem = null;
  state.searchMeta = null;
  state.searchSeq += 1;   // 作废在途请求
  renderFileList();
  if (schedule) scheduleSearch();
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

  // 勾选框由 app-images.js 建：点它只改选择，不触发整行的 selectFile。
  const selectBox = makeFileSelectCheckbox(item);

  // 命中片段只从服务端结果里取。本地按编号过滤时没有正文，自然也没有片段。
  const hit = state.searchByStem ? state.searchByStem.get(item.stem) : null;
  const simBadge = similarityRowBadge(item.stem);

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
    wrap.append(img, selectBox);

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
    // 缩略图格子窄（实测 thumb-bar 只有 ~84px），但审阅状态仍要有文字可读：
    // 用「已审」/「未审」两个字的紧凑文字变体，而不是只给已审打勾——
    // 只在已审时出现标记的话，"没有标记"要区分"未审"和"没渲染"两种情况。
    const review = document.createElement('span');
    review.className = 'review-tag thumb ' + (item.reviewed ? 'reviewed' : 'unreviewed');
    review.textContent = item.reviewed ? '已审' : '未审';
    review.title = item.reviewed ? '已审阅' : '未审阅';
    bar.append(review);
    if (simBadge) {
      const tag = document.createElement('span');
      tag.className = 'sim-score thumb' + (simBadge.ref ? ' ref' : '');
      tag.textContent = simBadge.text;
      tag.title = simBadge.title;
      bar.append(tag);
    }
    wrap.append(bar);

    // 缩略图格子窄，角标叠在右上角；勾选框在左上角，两边不打架。
    const caption = captionBadge(item);
    if (caption) {
      const tag = document.createElement('span');
      tag.className = 'caption-tag thumb';
      tag.textContent = caption.text;
      tag.title = caption.title;
      wrap.append(tag);
    }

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

    el.append(selectBox, dot, label);

    // 无字幕提示：和审阅标记并列，但说的是内容状态，不是审阅状态。
    const caption = captionBadge(item);
    if (caption) {
      const tag = document.createElement('span');
      tag.className = 'caption-tag';
      tag.textContent = caption.text;
      tag.title = caption.title;
      el.append(tag);
    }

    // 审阅状态文字紧挨名字右边，方便一眼扫出哪些还没轮上。
    // 这是第四条正交的信息，不取代灯——灯说的是磁盘内容状态。
    const review = document.createElement('span');
    review.className = 'review-tag ' + (item.reviewed ? 'reviewed' : 'unreviewed');
    review.textContent = item.reviewed ? '已审阅' : '未审阅';
    el.append(review);

    if (simBadge) {
      const tag = document.createElement('span');
      tag.className = 'sim-score' + (simBadge.ref ? ' ref' : '');
      tag.textContent = simBadge.text;
      tag.title = simBadge.title;
      el.append(tag);
    }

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
  syncRawModeButton();
  // 清掉上一份的比对基准：加载失败时不能拿旧文件的内容去比
  state.savedText = '';
  // 文本快照属于当前文件，换文件必须清掉，否则会把上一份的内容撤到这一份上。
  // 批量删除的撤销项作用于数据集而不是某个文件，跨文件保留。
  state.undoStack = state.undoStack.filter((s) => s.kind === 'delete');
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
    // Tag 模式：没手动切过就按内容自动判断。手动切过就尊重用户的选择，
    // 否则「我明明切了 tag 模式」会被下一个文件自动改回去。
    if (!state.tagManual) {
      state.tagMode = looksLikeTags(state.savedText);
    }
    // 无论自动还是手动，按钮态都要和实际模式对齐 —— 切文件后
    // 「机翻补全」的显隐也靠这里更新（它只在 tag 模式下可见）。
    syncTagModeButton();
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
  // 下方操作区也显示一次名字与分辨率：眼睛在图片上时不用抬头看表头。
  // item.image 来自磁盘文件名，走 textContent。
  document.getElementById('imageActionsFile').textContent = item ? item.image : '';
  document.getElementById('imageActionsDim').textContent = '';
  // 没选中图时「在资源管理器里定位」无从下手，置灰而不是点了没反应
  document.getElementById('btnRevealImage').disabled = !item;
  // 单张改名/删除同样跟着选中态走
  syncImageActionButtons();
  if (!item) return;

  const img = document.createElement('img');
  // 同扩展名重压后 URL 必须变；优先用后端随条目返回的图片版本签名。
  const version = item.image_mtime_ns
    ? `${item.image_mtime_ns}-${item.image_size || 0}` : String(Date.now());
  img.src = `${API}/image?root=${encodeURIComponent(state.root)}`
    + `&name=${encodeURIComponent(item.image)}&v=${encodeURIComponent(version)}`;
  img.alt = item.image;
  img.onload = () => {
    // 分辨率只显示一处：下方操作区、文件名旁边（表头那处已移除）。
    document.getElementById('imageActionsDim').textContent =
      `${img.naturalWidth}×${img.naturalHeight}`;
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
/* 事件绑定                                                            */
/* ------------------------------------------------------------------ */

function bindEvents() {
  document.getElementById('btnSettings').onclick = async () => {
    document.getElementById('settingsState').textContent = '';
    // 先设个空快照：万一加载提示词失败，也不能让后面把"没加载出来"当成改动
    settingsSnapshot = readSettingsFields();
    loadThumbCacheState();            // 打开设置就显示缓存占用，不额外点
    try {
      await loadRecaptionPrompts();
    } finally {
      // 必须在异步加载**之后**再拍快照：提示词是异步填进去的，
      // 拍早了会把"还没加载完的空白"当成用户改动，一关窗就误报。
      settingsSnapshot = readSettingsFields();
    }
  };
  document.getElementById('btnSaveSettings').onclick = async () => {
    // 主保存失败就不要再存提示词。以前是无条件连调两个，于是配置保存失败时
    // 界面上会同时出现红「保存失败：模板文件不存在」和绿「提示词已保存」，
    // 用户没法判断到底成没成。现在让 saveSettings 返回成败。
    const ok = await saveSettings();
    if (ok) await saveRecaptionPrompts();
  };
  document.getElementById('btnRecaptionPromptsReset').onclick = resetRecaptionPrompts;
  document.getElementById('btnThumbClean').onclick = cleanThumbCache;

  // 填自定义模板路径 = 想用它。自动把「加工工作流」切到自定义，省得用户
  // 填了路径却仍选着内置、保存后以为自定义生效了。
  const washTplInput = document.getElementById('washTemplateInput');
  if (washTplInput) {
    washTplInput.addEventListener('input', () => {
      const wf = document.getElementById('washWorkflowInput');
      if (wf && washTplInput.value.trim()) wf.value = 'custom';
    });
  }

  document.getElementById('btnLocalmtLoad').onclick = loadLocalmt;
  document.getElementById('btnLocalmtUnload').onclick = unloadLocalmt;
  // 一级工具栏的同一对开关（只在选本地时可见）
  document.getElementById('btnBarLocalmtLoad').onclick = loadLocalmt;
  document.getElementById('btnBarLocalmtUnload').onclick = unloadLocalmt;
  // 切到本地时才显示模型面板；切回百度就藏起来，避免看不懂的面板一直在那
  document.getElementById('engineSelect').onchange = async (ev) => {
    // 立刻反映到 state.engine 与各处显隐。**必须走 applyEngineFields**：
    // 分段按钮的按下态只在它里面更新，onchange 自己维护一份显隐的话
    // 会出现"select 是 local、按钮还亮着百度"的两处真相（实测踩过）。
    applyEngineFields({ translate_engine: ev.target.value });
    if (ev.target.value === 'local') refreshLocalmtStatus();

    // 立刻落盘，不等人点「保存设置」。
    //
    // 踩过的坑：原来只改 state.engine，后端配置要等「保存设置」才更新。
    // 用户把下拉框切到百度、直接点「翻译本图」，后端仍在用本地引擎 →
    // 报「显存不足…请改用百度引擎」，而屏幕上那个框明明写着百度。
    // 自相矛盾的提示，排查成本极高。
    // 引擎是个独立开关，不涉及凭据，没有理由要求额外一次保存动作。
    await persistEngine(normalizeEngine(ev.target.value));
  };
  // 弹窗打开时也刷新一次，保证两处显示同步
  const settingsModalEl = document.getElementById('settingsModal');
  if (settingsModalEl) {
    settingsModalEl.addEventListener('shown.bs.modal', () => {
      // 每次打开都回到第一组：上次停在「缓存」而这次想改目录，还得先找回去
      selectSettingsTab('dataset');
      syncSettingsSub();
      refreshLocalmtStatus();
    });
    // 点 X / 点窗口外遮罩 / 按 ESC 都会触发 hide.bs.modal，一处拦全覆盖
    installSettingsDiscardGuard(settingsModalEl);
  }
  wireSettingsNav();
  wireEngineSeg();
  wireRecaptionBackendSeg();
  // 语义索引：状态行 + 「重建索引」按钮（不参与 dirty，只读或触发后台构建）
  wireSemanticIndexControls();
  // 环境检查面板：按钮 + 首次切入时自动跑一次（实现在 app-env.js）。
  // 刻意不参与 settingsDirtyFields —— 它不修改任何可保存字段，纳入会让
  // 「打开设置立刻关窗」误报有改动。
  wireEnvPanel();
  // 模型准备面板（实现在 app-env.js）：多档/自定义模型下载与环境引导
  wireModelSetupPanel();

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
  document.getElementById('btnHistoryOverview').onclick = openHistoryOverview;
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

  // 重新描述：人物 / 画风切换 + 触发重写
  document.getElementById('btnRecaptionCharacter').onclick = () => setRecaptionMode('character');
  document.getElementById('btnRecaptionStyle').onclick = () => setRecaptionMode('style');
  document.getElementById('btnRecaption').onclick = recaptionCurrent;

  // 文件列表：搜索（正文 + 编号，服务端查）与视图切换
  const search = document.getElementById('fileSearch');
  search.addEventListener('input', () => {
    // setFileQuery 会立刻按编号本地过滤一次（输入即时反馈），然后等服务端
    // 把正文命中补进来；顺带清空旧的勾选。
    setFileQuery(search.value);
  });
  search.addEventListener('keydown', (ev) => {
    if (ev.key === 'Escape') {
      ev.preventDefault();
      search.value = '';
      setFileQuery('', { schedule: false });
      return;
    }
    // 回车：打开第一条匹配项，省一次点击
    if (ev.key === 'Enter') {
      ev.preventDefault();
      const first = visibleItems()[0];
      if (first) selectFile(first.stem);
    }
  });

  // 审阅筛选：只影响左栏可见条目，不重载文件、不切换当前图。
  const reviewSelect = document.getElementById('reviewFilter');
  reviewSelect.value = normalizeReviewFilter(state.reviewFilter);
  reviewSelect.onchange = () => setReviewFilter(reviewSelect.value);

  // 相似度控件（左栏工具条 + 图卡片「找相似」+ 每组留首张）
  wireSimilarityControls();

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
    if (state.tagMode) {
      // tag 模式下没有「整行机翻」这回事，重翻 = 清缓存重查中文
      translateTagGlosses(true);
      return;
    }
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
  document.getElementById('replaceInput').addEventListener('input', () => {
    loadInputHelp();
    syncFavoriteInputButton();
  });
  document.getElementById('btnFavoritePicked').onclick = () => {
    if (pendingReplace) toggleFavorite(pendingReplace.picked,
      document.getElementById('btnFavoritePicked'), pendingReplace.zh || '');
  };
  document.getElementById('btnFavoriteInput').onclick = () => {
    const input = document.getElementById('replaceInput');
    // 输入框旁的中文在 replaceInputMode 里（「≈ 长头发」），命中词库时也可能为空，
    // 取不到就交给后端查
    const modeEl = document.getElementById('replaceInputMode');
    const zh = (modeEl ? modeEl.textContent : '').replace(/^≈\s*/, '').trim();
    toggleFavorite(input.value, document.getElementById('btnFavoriteInput'), zh);
  };
  document.getElementById('favoriteSearch').addEventListener('input', renderFavorites);

  // Tag 审阅模式
  document.getElementById('btnTagMode').onclick = toggleTagMode;
  // 整段自由编辑
  document.getElementById('btnRaw').onclick = toggleRawMode;
  document.getElementById('btnTagGloss').onclick = () => {
    state.tagGlossTranslate = !state.tagGlossTranslate;
    syncTagModeButton();
    if (state.tagGlossTranslate) {
      toast('已开启：词库查不到的 tag 会用机器翻译补上', 'info');
    } else {
      toast('已关闭机翻补全，只用词库', 'info');
    }
  };
  document.getElementById('addTagInput').addEventListener('input', loadAddTagHelp);
  document.getElementById('addTagInput').addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter') { ev.preventDefault(); applyAddTag(); }
  });
  document.getElementById('btnAddTagApply').onclick = applyAddTag;
  document.getElementById('addTagModal').addEventListener('hidden.bs.modal', () => {
    pendingAddTag = null;
    clearTimeout(addTagTimer);
  });

  // 工具栏的独立收藏夹入口
  document.getElementById('btnFavorites').onclick = openFavoritesModal;
  document.getElementById('favoritesModalSearch')
    .addEventListener('input', renderFavoritesModalList);
  document.getElementById('favoritesModal').addEventListener('shown.bs.modal', () => {
    document.getElementById('favoritesModalSearch').focus();
  });
  // 候选词刷新：重新按选中词查一遍词库
  document.getElementById('btnSuggestRefresh').onclick = () => {
    const picked = pendingReplace?.picked;
    if (picked) {
      // 清掉缓存让这次一定打到后端（用户点刷新通常就是因为结果不对）
      invalidateTagSearchCache();
      loadReplaceHelp(picked);
    }
  };
  // 关掉弹窗就作废在途的翻译，避免它们回来时往已关闭的弹窗里塞内容
  document.getElementById('replaceModal').addEventListener('hidden.bs.modal', () => {
    replaceToken++;
    clearTimeout(inputHelpTimer);
  });

  // 查找替换：输入即重算匹配，回车 = 下一处
  document.getElementById('btnFind').onclick = openFindDialog;
  document.getElementById('findInput').addEventListener('input', refreshFind);
  document.getElementById('findCaseSensitive').addEventListener('change', refreshFind);
  document.getElementById('findInput').addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter') { ev.preventDefault(); findNext(ev.shiftKey ? -1 : 1); }
  });
  document.getElementById('btnFindPrev').onclick = () => findNext(-1);
  document.getElementById('btnFindNext').onclick = () => findNext(1);
  document.getElementById('btnReplaceOne').onclick = replaceOne;
  document.getElementById('btnReplaceAll').onclick = replaceAll;
  // 关掉弹窗清掉查找高亮，免得橙色块留在句子上
  document.getElementById('findModal').addEventListener('hidden.bs.modal', () => {
    document.querySelectorAll('#editorPane .find-current').forEach((el) => {
      el.classList.remove('find-current');
    });
  });

  // 结果弹窗：复制
  document.getElementById('btnResultCopy').onclick = () => {
    const t = document.getElementById('resultText');
    copyText(t.value).then(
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

    // 上下张导航：方向键与 j/k。**不带 mod**，所以放在 `if (!mod) return` 之前。
    // 焦点在文本输入框里时必须让开——那里方向键用来移动光标。
    // 判据覆盖 input/textarea/select 与 contenteditable（句子编辑可能用后者）。
    if (!mod && !ev.altKey) {
      const t = ev.target;
      const tag = (t && t.tagName) || '';
      const editing = /^(INPUT|TEXTAREA|SELECT)$/.test(tag)
                   || !!(t && t.isContentEditable);
      if (!editing) {
        if (ev.key === 'ArrowRight' || ev.key === 'j' || ev.key === 'J') {
          ev.preventDefault();
          step(1);
          return;
        }
        if (ev.key === 'ArrowLeft' || ev.key === 'k' || ev.key === 'K') {
          ev.preventDefault();
          step(-1);
          return;
        }
      }
    }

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
    if (ev.key === 'h' && !ev.shiftKey) {
      ev.preventDefault();
      openFindDialog();
      return;
    }
    // Ctrl+L：把左栏列表滚到当前图那一条（「定位到列表」的快捷键）。
    // 浏览器里 Ctrl+L 是聚焦地址栏，但这是 Electron 浮层、没有地址栏；
    // 页面内的输入框也不抢这个组合（全局 handler 在 document 上且 preventDefault）。
    if ((ev.key === 'l' || ev.key === 'L') && !ev.shiftKey) {
      ev.preventDefault();
      locateCurrentInList();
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
  // 上下张只应在「看得见」的条目里移动。用 state.items 会在筛选/搜索时
  // 跳到列表里根本没有的行，用户会以为文件被跳过了。
  const items = visibleItems();
  if (!items.length) {
    toast('当前筛选下没有文件', 'info');
    return;
  }
  const idx = items.findIndex((i) => i.stem === state.currentStem);
  if (idx < 0) {
    // 当前图被筛掉时，前进从第一条开始、后退从最后一条开始。
    selectFile((delta > 0 ? items[0] : items[items.length - 1]).stem);
    return;
  }
  const next = items[idx + delta];
  if (!next) {
    toast(delta > 0 ? '已经是筛选结果的最后一个' : '已经是筛选结果的第一个', 'info');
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
  // 审阅筛选和视图模式一样跨会话记住；坏值由 normalizeReviewFilter 回退「全部」。
  try {
    state.reviewFilter = normalizeReviewFilter(
      localStorage.getItem('captionEditor.reviewFilter'));
  } catch {
    state.reviewFilter = 'all';
  }
  // 相似度阈值/排序跨会话记住；模式与锁定参照不恢复（旧参照可能已失效）。
  try {
    state.simThreshold = normalizeSimilarityThreshold(
      localStorage.getItem('captionEditor.simThreshold'));
    state.simSort = normalizeSimilaritySort(
      localStorage.getItem('captionEditor.simSort'));
  } catch {
    state.simThreshold = SIMILARITY_PRESETS.similar;
    state.simSort = 'similarity';
  }
  // 放大镜开关同理：bindEvents 里读 state.magOn 定按钮初始态
  try {
    if (localStorage.getItem('captionEditor.magOn') === '0') state.magOn = false;
  } catch {
    // 隐私模式忽略，默认开启
  }

  bindEvents();
  // 三栏分隔条：宽度只和 DOM 有关，不依赖配置，尽早恢复上次拖拽的比例
  initPaneSplitters();
  // 数据集图片管理（上传/删除/改名）的事件绑定
  wireImageManagement();
  // 内联脚本已在首帧定好主题，这里只把按钮图标与其同步
  applyTheme(currentTheme());
  try {
    await loadConfig();
    await applyDeepLink();
  } catch (e) {
    toast('初始化失败：' + e.message, 'danger');
  }
  // 一级工具栏的本地引擎开关要显示实时倒计时，所以轮询常驻启动
  // （内部会判断：没选本地、或页面隐藏时什么都不做）
  startLocalmtPolling();
  ensureFavorites().catch((e) => {
    toast('收藏夹加载失败：' + e.message, 'warning');
  });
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
