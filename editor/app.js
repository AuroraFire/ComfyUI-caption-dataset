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
  applyCredentialFields(cfg);
  applyEngineFields(cfg);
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

/**
 * 按 /config 的返回更新凭据相关的界面。
 *
 * 关键约定：**APP ID 输入框永远不填值**。后端不再返回任何片段（连 "1234***"
 * 都不给），因为一旦填进来，用户点「保存设置」就会把这串假值写回
 * baidu_config.json，真实凭据被静默覆盖——这个 bug 真出现过。
 * 和密钥框一致：留空 = 不改，用 placeholder 说明已配置多少位。
 */
function applyCredentialFields(cfg) {
  const appIdInput = document.getElementById('appIdInput');
  if (appIdInput) {
    appIdInput.value = '';
    appIdInput.placeholder = cfg.baidu_has_app_id
      ? `已配置 ${cfg.baidu_app_id_len || 0} 位（留空 = 不改）`
      : 'APP ID';
  }

  const badge = document.getElementById('statBadge');
  if (badge) {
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
  }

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
        stateEl.className = lost
          ? 'small text-warning me-auto'
          : 'small text-success me-auto';
      }
      return;
    }
    settingsDiscardOk = true;              // 用户明确放弃，下次进来重新拍快照
  });
  // 弹窗真正关掉后复位状态，避免影响下一次打开
  modalEl.addEventListener('hidden.bs.modal', () => {
    settingsDiscardOk = false;
  });
}

async function saveSettings() {
  const body = {
    root: document.getElementById('rootInput').value.trim(),
    app_id: document.getElementById('appIdInput').value.trim(),
    secret_key: document.getElementById('secretInput').value.trim(),
    translate_engine: document.getElementById('engineSelect').value,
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
    document.getElementById('appIdInput').value = '';
    // 保存后凭据长度可能变了，placeholder 和「位数不足」提示都要跟着刷新，
    // 否则刚补全的凭据还挂着上一轮的警告。
    if (out.config) applyCredentialFields(out.config);
    if (out.config) applyEngineFields(out.config);
    // 保存成功 = 当前值就是已落盘的值，快照要跟着更新。
    // 否则刚保存完关窗，拦截器还会拿旧快照比对，弹出「有未保存改动」。
    // 注意凭据框已被清空，readSettingsFields 读到的 appId/secret 是 ''
    // —— 而 settingsDirtyFields 把空串当成"没填"，所以不会误报。
    if (settingsSnapshot) settingsSnapshot = readSettingsFields();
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
/* 翻译引擎                                                            */
/* ------------------------------------------------------------------ */

/** 把配置里的引擎选择反映到设置弹窗与一级工具栏。 */
function applyEngineFields(cfg) {
  const sel = document.getElementById('engineSelect');
  const panel = document.getElementById('localmtPanel');
  const bar = document.getElementById('localmtBar');
  const eng = cfg && cfg.translate_engine === 'local' ? 'local' : 'baidu';
  if (sel) sel.value = eng;
  // 只有选本地时才显示模型面板与一级工具栏开关——选百度时它们只是噪声
  if (panel) panel.hidden = eng !== 'local';
  if (bar) bar.hidden = eng !== 'local';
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
  } catch (e) {
    toast('切换引擎失败：' + e.message, 'danger');
    // 落盘失败就让界面回到后端的真实状态，别让下拉框继续骗人
    try {
      const cfg = await api('/config');
      state.config = cfg;
      applyEngineFields(cfg);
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
    // 缩略图格子窄（实测 thumb-bar 只有 ~84px），但审阅状态仍要有文字可读：
    // 用「已审」/「未审」两个字的紧凑文字变体，而不是只给已审打勾——
    // 只在已审时出现标记的话，"没有标记"要区分"未审"和"没渲染"两种情况。
    const review = document.createElement('span');
    review.className = 'review-tag thumb ' + (item.reviewed ? 'reviewed' : 'unreviewed');
    review.textContent = item.reviewed ? '已审' : '未审';
    review.title = item.reviewed ? '已审阅' : '未审阅';
    bar.append(review);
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

    // 审阅状态文字紧挨名字右边，方便一眼扫出哪些还没轮上。
    // 这是第四条正交的信息，不取代灯——灯说的是磁盘内容状态。
    const review = document.createElement('span');
    review.className = 'review-tag ' + (item.reviewed ? 'reviewed' : 'unreviewed');
    review.textContent = item.reviewed ? '已审阅' : '未审阅';
    el.append(review);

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
  img.src = `${API}/image?root=${encodeURIComponent(state.root)}&name=${encodeURIComponent(item.image)}`;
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

  // rawMode 优先：用户明确要看原文时不分块。
  if (state.tagMode) {
    renderTagMode(pane);
    updateWordCount();
    return;
  }

  state.sentences.forEach((en, i) => {
    pane.append(buildPair(en, i));
  });
  updateWordCount();
}

/* ------------------------------------------------------------------ */
/* Tag 审阅模式                                                        */
/*                                                                     */
/* 这类数据集是整行逗号分隔的 tag（平均 51 个，最多 110 个），              */
/* 没有句号可切，散文视图会把它们当成一句话、译成一锅粥。                */
/*                                                                     */
/* 这里不引入新状态：state.sentences[i] 始终存整行原文，tag 数组是渲染时   */
/* 的临时视图。所以保存 / 撤销 / 版本历史 / seps 保真全部照旧，           */
/* 磁盘格式一个字符都不变。                                             */
/* ------------------------------------------------------------------ */

// tag → 中文释义。一处查过就记住：65 个 tag 的卡片反复重绘时不重复打后端。
// 值可能是 '' (词库确实没有这个 tag)，所以判断用 has() 不能用真值。
//
// 但**查询失败不能写成 ''**：'' 的含义是"查过了、确实没有"，缓存了就不会再查。
// 机翻失败（显存不足、没凭据）也写成 '' 的话，用户改用引擎后重试永远拿不到结果。
// 失败一律不写缓存，返回 null 让调用方知道"这次不算数"。
const tagGlossCache = new Map();

/** 在后台把这一行缺中文的 tag 都查一遍，查到一个就补进对应的 chip。 */
function hydrateTagGlosses(tags, index) {
  tags.forEach((tag, pos) => {
    const key = tag.toLowerCase();
    if (tagGlossCache.has(key)) {
      applyTagGloss(index, pos, tag, tagGlossCache.get(key));
      return;
    }
    resolveTagGloss(tag).then((zh) => {
      // null = 这次没查成（网络/引擎报错），不写缓存，下次重绘会再试
      if (zh !== null) tagGlossCache.set(key, zh);
      if (zh) applyTagGloss(index, pos, tag, zh);
    });
  });
}

/**
 * tag → 中文。词库优先；词库没有时，只有用户开了「机翻补全」才去查。
 *
 * 为什么不默认机翻：一行几十个 tag，全送百度是几十次请求、按字数计费，
 * 而且画师名和组合词翻出来没有意义。词库覆盖 84%，剩下 16% 基本是这类词。
 *
 * 返回值三态，调用方必须区分：
 *   '中文'  → 查到了
 *   ''      → 词库确实没有，且机翻没开（本次会话的确定结论，可以缓存）
 *   null    → 这次没查成（网络错、引擎报错、机翻返回空）。**不能缓存**，
 *             否则用户改用百度后重试也永远拿不到结果。
 */
async function resolveTagGloss(tag) {
  const keys = tagLookupKeys(tag);
  for (const k of keys) {
    const hit = await lookupTag(k).catch(() => null);
    if (hit && hit.zh) return hit.zh;
  }
  if (!state.tagGlossTranslate) return '';

  // 不走 translateOne：它把「调用失败」和「译文为空」都压成 ''，
  // 这里正需要分清这两件事，所以直接看结果里的 error 字段。
  let r;
  try {
    const out = await api('/translate', {
      method: 'POST',
      body: JSON.stringify({ sentences: [tag], from: 'en', to: 'zh' }),
    });
    r = (out.results || [])[0];
  } catch {
    return null;
  }
  if (!r) return null;
  if (r.error) return null;           // 引擎不可用：这次不算数，下次再试

  const mt = r.translated || '';
  // 机翻把专有名词原样吐回来（如 `word → word`）等于没翻。当成没查到，
  // 否则 chip 上会出现「word word」这种比没有更让人困惑的显示。
  if (isSameAsSource(mt, tag)) return '';
  return mt;
}

/** 机翻结果是否等于原文（忽略大小写、空白和尾部标点）。 */
function isSameAsSource(translated, source) {
  const norm = (s) => String(s || '').toLowerCase().replace(/\s+/g, ' ').replace(/[.\s]+$/, '').trim();
  const a = norm(translated);
  const b = norm(source);
  return !!a && a === b;
}

/**
 * 把中文挂到对应的 chip 上。定位靠 data-pos + 原文双重校验：
 * 后台查询回来时用户可能已经删/移过 tag，位置对不上就不能乱贴。
 */
function applyTagGloss(index, pos, tag, zh) {
  if (!zh) return;
  const pair = document.querySelector(`.tag-pair[data-index="${index}"]`);
  const chip = pair && pair.querySelector(`.tag-chip[data-pos="${pos}"]`);
  if (!chip) return;
  const label = chip.querySelector('.tag-chip-label');
  if (!label || label.textContent !== tag) return;   // 位置已被改动，放弃
  let zhEl = chip.querySelector('.tag-gloss');
  if (!zhEl) {
    zhEl = document.createElement('span');
    zhEl.className = 'tag-gloss';
    chip.insertBefore(zhEl, chip.querySelector('.tag-chip-del'));
  }
  // chip 上只放第一个同义词（每行几十个 chip，全展开会把卡面撑散），
  // tooltip 给完整列表，想细看时悬停即可。
  zhEl.textContent = firstSynonym(zh);
  zhEl.title = zh;
}

function renderTagMode(pane) {
  state.sentences.forEach((text, i) => {
    pane.append(buildTagPair(text, i));
  });
  // 中文在后台补，不挡渲染 —— 一屏 65 个 tag 不该等 65 次查询
  state.sentences.forEach((text, i) => {
    hydrateTagGlosses(splitTags(text), i);
  });
}

/** 工具栏按钮的按下态。自动识别改了模式也要跟着更新，否则按钮和实际不符。 */
function syncTagModeButton() {
  const btn = document.getElementById('btnTagMode');
  if (btn) {
    btn.classList.toggle('active', !!state.tagMode);
    btn.setAttribute('aria-pressed', state.tagMode ? 'true' : 'false');
    btn.title = state.tagMode
      ? '当前按 tag 分块审阅（再点切回逐句对照）'
      : '把整行 tags 按逗号分块审阅';
  }
  // 「机翻补全」只在 tag 模式下有意义
  const gloss = document.getElementById('btnTagGloss');
  if (gloss) {
    gloss.hidden = !state.tagMode;
    gloss.classList.toggle('active', !!state.tagGlossTranslate);
    gloss.setAttribute('aria-pressed', state.tagGlossTranslate ? 'true' : 'false');
    gloss.title = state.tagGlossTranslate
      ? '词库查不到的 tag 会用机器翻译补上（再点关闭）'
      : '词库没收录的 tag 也用机器翻译补上（会消耗百度额度）';
  }
  // 「翻译本图 / 重翻」在两种模式下做的是不同的事，按钮文字要跟着走，
  // 否则点「重翻」却发现只是重查了中文，会以为功能出了问题。
  const tr = document.getElementById('btnTranslate');
  const retr = document.getElementById('btnRetranslate');
  if (tr) tr.textContent = state.tagMode ? '补中文' : '翻译本图';
  if (retr) {
    retr.textContent = state.tagMode ? '重查' : '重翻';
    retr.title = state.tagMode
      ? '清缓存，重新查所有 tag 的中文'
      : '忽略缓存重新翻译';
  }
}

/** 手动切换：一旦动过，就记住以手动为准，自动识别不再覆盖。 */
function toggleTagMode() {
  if (!state.sentences.length) {
    toast('先选一个文件', 'warning');
    return;
  }
  // 和整段编辑互斥：进 tag 模式就退出整段模式
  state.rawMode = false;
  syncRawModeButton();
  state.tagMode = !state.tagMode;
  state.tagManual = true;
  syncTagModeButton();
  clearWordSelection();
  renderEditor();
}

function buildTagPair(text, i) {
  const wrap = document.createElement('div');
  wrap.className = 'sent-pair tag-pair';
  wrap.dataset.index = String(i);

  const head = document.createElement('div');
  head.className = 'tag-head';

  const idx = document.createElement('span');
  idx.className = 'idx';
  idx.textContent = String(i + 1);

  const count = document.createElement('span');
  count.className = 'tag-count';
  const tags = splitTags(text);
  count.textContent = `${tags.length} 个 tag`;

  const addBtn = document.createElement('button');
  addBtn.type = 'button';
  addBtn.className = 'btn btn-sm btn-outline-primary ms-auto';
  addBtn.textContent = '+ 新增';
  addBtn.title = '在行尾追加一个 tag';
  addBtn.onclick = () => openAddTagDialog(i);

  head.append(idx, count, addBtn);

  const flow = document.createElement('div');
  flow.className = 'tag-flow';
  flow.append(buildTagChips(tags, i));

  wrap.append(head, flow);
  return wrap;
}

function buildTagChips(tags, index) {
  const frag = document.createDocumentFragment();
  tags.forEach((tag, k) => {
    frag.append(buildTagChip(tag, index, k, tags.length));
  });
  return frag;
}

function buildTagChip(tag, index, pos, total) {
  const chip = document.createElement('span');
  chip.className = 'tag-chip';
  chip.dataset.pos = String(pos);

  const label = document.createElement('button');
  label.type = 'button';
  label.className = 'tag-chip-label';
  // tag 原文来自字幕文件，是不可信数据 —— 必须 textContent
  label.textContent = tag;
  label.title = tag;
  label.onclick = (ev) => {
    ev.stopPropagation();
    selectTag(index, pos);
  };

  const del = document.createElement('button');
  del.type = 'button';
  del.className = 'tag-chip-del';
  del.textContent = '×';
  del.title = `删除 ${tag}`;
  del.setAttribute('aria-label', `删除 ${tag}`);
  del.onclick = (ev) => {
    ev.stopPropagation();
    removeTagAt(index, pos);
  };

  chip.append(label, del);
  return chip;
}

/** 选中一个 tag：高亮 + 弹出 tag 专用浮条（复用 selectionBar 的定位逻辑）。 */
function selectTag(index, pos) {  clearWordSelection();
  const pair = document.querySelector(`.tag-pair[data-index="${index}"]`);
  if (!pair) return;
  // 只清同一行里其它 chip 的选中态；跨行由 clearWordSelection 统一清
  const chips = [...pair.querySelectorAll('.tag-chip')];
  const chip = chips[pos];
  if (!chip) return;
  chip.classList.add('picked');

  const tags = splitTags(state.sentences[index] || '');
  const tag = tags[pos];
  if (!tag) return;

  const rect = chip.getBoundingClientRect();
  showTagBar(index, pos, tag, tags.length, rect);
}

function showTagBar(index, pos, tag, total, rect) {
  removeSelectionBar();

  const bar = document.createElement('div');
  bar.className = 'position-fixed d-flex gap-1 p-1 bg-dark rounded shadow';
  bar.style.zIndex = '1080';
  bar.style.top = '0px';
  bar.style.left = '-9999px';
  document.body.append(bar);
  selectionBar = bar;

  bar.addEventListener('mousedown', (ev) => ev.preventDefault());
  bar.addEventListener('click', (ev) => ev.stopPropagation());

  const mk = (label, cls, handler, disabled = false) => {
    const b = document.createElement('button');
    b.className = `btn btn-sm ${cls}`;
    b.textContent = label;
    b.onclick = handler;
    if (disabled) b.disabled = true;
    return b;
  };

  const favBtn = mk(isFavorite(tag) ? '★' : '☆', 'btn-outline-light',
    () => toggleFavorite(tag, favBtn));
  favBtn.title = isFavorite(tag) ? '取消收藏' : `收藏 ${tag}`;
  bar.append(favBtn);

  // 前移 / 后移 / 置顶：首尾置灰，避免点了没反应
  bar.append(mk('←', 'btn-outline-light', () => moveTagAt(index, pos, pos - 1), pos === 0));
  bar.append(mk('→', 'btn-outline-light', () => moveTagAt(index, pos, pos + 1), pos === total - 1));
  bar.append(mk('置顶', 'btn-outline-light', () => moveTagAt(index, pos, 0), pos === 0));

  bar.append(mk('替换为…', 'btn-light', () => {
    // 复用现有替换弹窗：把整行当作"原文"、tag 当作选中片段，
    // 这样 start/end 落到整行里的精确区间，applyEnglishEdit 的校验能通过。
    const line = state.sentences[index] || '';
    const start = tagStartOffset(line, tag, pos);
    openReplaceDialog(index, tag, start, start + tag.length);
  }));

  bar.append(mk('删除', 'btn-outline-light', () => removeTagAt(index, pos)));

  bar.append(mk('×', 'btn-outline-secondary', () => clearWordSelection()));

  // 量宽度后定位；上方空间不够就翻到下方（和散文浮条同一套规则）
  const bw = bar.offsetWidth || 320;
  let left = rect.left;
  left = Math.min(Math.max(8, left), Math.max(8, window.innerWidth - bw - 8));
  let top = rect.top - 42;
  if (top < 8) top = Math.min(rect.bottom + 8, window.innerHeight - 48);
  bar.style.top = `${top}px`;
  bar.style.left = `${left}px`;
}

/**
 * 第 pos 个 tag 在整行里的起始偏移。
 *
 * 不能用 indexOf(tag)：重复 tag（一行里两个 loli）会永远返回第一个，
 * 替换就会改错位置。按切分顺序逐块累加逗号，能定位到具体那一个。
 */
function tagStartOffset(line, tag, pos) {
  const blocks = splitTags(line);
  let cursor = 0;
  for (let k = 0; k < blocks.length; k += 1) {
    // 从 cursor 往后跳过分隔符（可能有一个逗号 + 空白）
    const at = line.indexOf(blocks[k], cursor);
    if (at < 0) break;
    if (k === pos) return at;
    cursor = at + blocks[k].length;
  }
  return Math.max(0, line.indexOf(tag));
}

/** 改整行 tag 列表的唯一入口：压栈 → 改 → 标脏 → 重绘。 */
function applyTagList(index, tags, label) {
  pushHistory(label);
  state.sentences[index] = joinTags(tags);
  // 整行变了，旧散文译文不可信
  state.translations[index] = null;
  markDirty();
  clearWordSelection();
  renderEditor();
}

function removeTagAt(index, pos) {
  const tags = splitTags(state.sentences[index] || '');
  const tag = tags[pos];
  if (tag === undefined) return;
  applyTagList(index, tags.filter((_, k) => k !== pos), `删除 tag「${tag}」`);
}

function moveTagAt(index, pos, to) {
  const tags = splitTags(state.sentences[index] || '');
  if (to < 0 || to >= tags.length) return;
  const moved = moveTag(tags, pos, to);
  if (moved.join('\u0000') === tags.join('\u0000')) return;
  const label = to === 0 ? `置顶「${tags[pos]}」` : `移动「${tags[pos]}」`;
  applyTagList(index, moved, label);
}

/** 行尾追加一个 tag。复用替换弹窗的输入辅助（打中文给英文候选）。 */
function openAddTagDialog(index) {
  pendingAddTag = { index };
  const input = document.getElementById('addTagInput');
  input.value = '';
  document.getElementById('addTagHelp').textContent = '';
  bootstrap.Modal.getOrCreateInstance(
    document.getElementById('addTagModal')).show();
  // 复用输入辅助：打中文出英文候选，和替换弹窗同一套
  loadAddTagHelp();
  setTimeout(() => input.focus(), 120);
}

let pendingAddTag = null;
let addTagTimer = null;

function loadAddTagHelp() {
  const input = document.getElementById('addTagInput');
  const help = document.getElementById('addTagHelp');
  const chips = document.getElementById('addTagSuggest');
  const text = input.value.trim();

  clearTimeout(addTagTimer);
  chips.textContent = '';
  help.textContent = '';

  if (!text) return;
  if (!looksChinese(text)) {
    help.textContent = '英文 tag，直接确认即可';
    return;
  }
  help.textContent = '查英文候选…';
  addTagTimer = setTimeout(async () => {
    const hits = await searchTags(text, 8);
    if (input.value.trim() !== text) return;
    if (!hits.length) {
      help.textContent = '词库没查到，可以直接输入英文';
      return;
    }
    help.textContent = '点一个填入';
    hits.slice(0, 8).forEach((h) => {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'suggest-chip';
      b.textContent = h.name;
      if (h.zh) {
        const z = document.createElement('span');
        z.className = 'chip-zh';
        z.textContent = h.zh;
        b.append(z);
      }
      b.title = h.zh || h.name;
      b.onclick = () => {
        input.value = h.name;
        loadAddTagHelp();
        input.focus();
      };
      chips.append(b);
    });
  }, 500);
}

function applyAddTag() {
  if (!pendingAddTag) return;
  const { index } = pendingAddTag;
  const input = document.getElementById('addTagInput');
  const value = input.value.trim();
  if (!value) {
    toast('先输入要新增的 tag', 'warning');
    return;
  }
  const tags = splitTags(state.sentences[index] || '');
  // 已有就不重复加（tag 大小写不敏感，和词库/收藏一致）
  if (tags.some((t) => t.toLowerCase() === value.toLowerCase())) {
    toast('这个 tag 已经有了', 'info');
    return;
  }
  bootstrap.Modal.getInstance(document.getElementById('addTagModal'))?.hide();
  pendingAddTag = null;
  applyTagList(index, tags.concat([value]), `新增 tag「${value}」`);
  toast(`已添加 ${value}`, 'success');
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
      w.title = '左键选中；右键收藏';
      if (wordHasHit(piece.toLowerCase(), hits)) w.classList.add('hit');
      bindFavoriteContextMenu(w, piece);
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
      clearWordSelection();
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

function clearWordSelection() {
  // 必须清全文档，不能只清当前句：选词状态只有一个（wordPick / selectionBar），
  // 点另一句的词时上一句的 .picked 会留在 DOM 上，看起来像两句同时选中。
  // tag chip 用同一套选中态语义，一起清。
  document.querySelectorAll('.word.picked, .tag-chip.picked')
    .forEach((el) => el.classList.remove('picked'));
  removeSelectionBar();
  wordPick.index = -1;
  wordPick.anchor = -1;
}

/**
 * 每个词在原句里的精确区间 —— 实现在 core.js（wordOffsets）。
 * 不能用 join(' ') 重建短语：原文里的逗号、括号和连续空格会丢。
 */

function applyWordRange(enText, words, range, index) {
  // 全文档先清：selectionBar 和 wordPick 都是全局单例，跨句点词时
  // 只清当前句会让上一句的橙色残留（实测两句同时高亮）。
  document.querySelectorAll('.word.picked, .tag-chip.picked')
    .forEach((el) => el.classList.remove('picked'));
  const picked = words.slice(range[0], range[1] + 1);
  picked.forEach((el) => el.classList.add('picked'));

  // 用原句切片，而不是把词用空格拼回去：中间标点和原始空格必须一起保留。
  const original = state.sentences[index] || '';
  const offsets = wordOffsets(original, words.map((el) => el.textContent));
  const start = offsets[range[0]] ? offsets[range[0]].start : 0;
  const end = offsets[range[1]] ? offsets[range[1]].end : start;
  const text = original.slice(start, end);
  if (!text) return;

  const rect = picked[0].getBoundingClientRect();
  const lastRect = picked[picked.length - 1].getBoundingClientRect();
  showSelectionBar(index, text, start, end, rect, lastRect);
}

function showSelectionBar(index, picked, start, end, firstRect, lastRect) {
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

  // 收藏当前片段 / 替换为…
  // 注意：不能用 window.prompt —— ComfyUI Desktop 基于 Electron，原生 prompt 被禁用，
  // 调用后直接返回 null 或静默失败，表现为「点了没反应」。改用 Bootstrap 弹窗。
  // 注意：这里没有 pendingReplace 上下文（浮动条在弹窗之前出现，
  // pendingReplace 可能是上一轮残留），中文交给后端去查。
  const favBtn = mk(isFavorite(picked) ? '★' : '☆', 'btn-outline-light', () => {
    toggleFavorite(picked, favBtn);
  });
  favBtn.title = isFavorite(picked) ? '取消收藏' : '收藏这个片段';
  bar.append(favBtn);

  bar.append(mk('替换为…', 'btn-light', () => {
    openReplaceDialog(index, picked, start, end);
  }));

  // 删除选中的词
  bar.append(mk('删除词', 'btn-outline-light', () => {
    if (!confirm(`从英文里删除这段？\n\n${picked}\n\n可以撤销。`)) return;
    applyEnglishEdit(index, picked, '', `删除「${picked.slice(0, 16)}」`, start, end);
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
    clearWordSelection();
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

function openReplaceDialog(index, picked, start, end) {
  pendingReplace = { index, picked, start, end };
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
  const favSearch = document.getElementById('favoriteSearch');
  if (favSearch) favSearch.value = '';
  renderFavorites();
  syncFavoritePickedButton();
  syncFavoriteInputButton();
  ensureFavorites().catch((e) => {
    toast('收藏夹加载失败：' + e.message, 'warning');
  });
  // ensureFavorites 已加载时会直接返回，不再触发补全；上一轮补全时正在
  // 查词的那几条也要靠这里兜一次（fillMissingGlosses 自己有 busy 和空缺口短路）
  fillMissingGlosses();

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
 * 词形归一化：把一个英文词压到可比较的骨架 —— 实现在 core.js（wordStem）。
 *
 * 反查「乳房」得到的是 breast，而原文可能是 breasts / breast's / Breasts ——
 * 只比小写会把这类"其实和原文同一个词"的候选留着，用户点下去发现没变。
 */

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
    // 顺手记到待替换上下文里：用户在弹窗里点 ☆ 收藏时直接用这份中文，
    // 不用后端再查一次词库/翻译。
    if (pendingReplace) pendingReplace.zh = hit.zh || '';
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
    if (pendingReplace) pendingReplace.zh = zhText;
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
        .filter(Boolean).join(' · ') || '左键填入替换框；右键收藏';
      if (m.zh) {
        const z = document.createElement('span');
        z.className = 'chip-zh';
        z.textContent = m.zh;
        b.append(z);
      }
    } else {
      b.title = '左键填入替换框；右键收藏';
    }
    b.onclick = () => fillReplaceInput(w);
    bindFavoriteContextMenu(b, w, m.zh || '');
    box.append(b);
  });
}

/** 把候选词填进输入框，并重新跑一遍输入辅助（英文会显示中文回译） */
function fillReplaceInput(w) {
  const input = document.getElementById('replaceInput');
  input.value = w;
  input.focus();
  loadInputHelp();
  syncFavoriteInputButton();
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

// 有没有中日韩字符 → core.js 的 looksChinese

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
      .filter(Boolean).join(' · ') || '左键填入替换框；右键收藏';
    if (m.zh || m.count) b.title += '；右键收藏';
    if (m.zh) {
      const z = document.createElement('span');
      z.className = 'chip-zh';
      z.textContent = m.zh;
      b.append(z);
    }
    b.onclick = () => fillReplaceInput(w);
    bindFavoriteContextMenu(b, w, m.zh || '');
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

/* ------------------------------------------------------------------ */
/* 词汇收藏夹                                                          */
/*                                                                     */
/* favoriteKey / favoriteLooksEnglish 在 core.js：两者都是纯字符串函数，   */
/* 后端 favorites.py 里有一模一样的规则，改一处要两边一起改。              */
/* ------------------------------------------------------------------ */

function sortFavorites() {
  state.favorites.sort((a, b) =>
    ((b.last_used || 0) - (a.last_used || 0))
    || ((b.created || 0) - (a.created || 0))
    || String(a.text || '').localeCompare(String(b.text || '')));
}

function syncFavoriteKeys() {
  state.favoriteKeys = new Set(
    state.favorites.map((item) => item.key || favoriteKey(item.text)).filter(Boolean));
}

function isFavorite(text) {
  const k = favoriteKey(text);
  return !!k && state.favoriteKeys.has(k);
}

let favoritesPromise = null;

/** Load the shared list once; concurrent callers share the same request. */
async function ensureFavorites(force = false) {
  if (!force && state.favoritesLoaded) return true;
  if (!force && favoritesPromise) return favoritesPromise;

  favoritesPromise = (async () => {
    try {
      const data = await api('/favorites');
      state.favorites = (Array.isArray(data.items) ? data.items : [])
        .filter((item) => item && favoriteKey(item.text));
      sortFavorites();
      syncFavoriteKeys();
      state.favoritesLoaded = true;
      renderFavorites();
      syncFavoritePickedButton();
      syncFavoriteInputButton();
      return true;
    } catch (e) {
      state.favoritesLoaded = false;
      throw e;
    }
  })();

  try {
    const ok = await favoritesPromise;
    // 老收藏只有英文（早于中文功能），加载完在后台补一次中文。
    // 不 await：补全要走词库/翻译，不能拦住弹窗打开。
    if (ok) fillMissingGlosses();
    return ok;
  } finally {
    favoritesPromise = null;
  }
}

// 后端每次最多补 8 条（见 routes.FAVORITE_GLOSS_BATCH），循环到补齐为止。
// 失败的条目后端会记下来跳过，所以这里靠 remaining 判断收工，
// 而不是「这一轮没补上就停」——没补上可能只是因为那一条查不到。
let glossBusy = false;

async function fillMissingGlosses() {
  if (glossBusy) return;
  if (!state.favorites.some((item) => !item.zh)) return;
  glossBusy = true;
  try {
    // 最多 3 轮 × 8 条：一次补 24 条足够覆盖正常收藏夹。
    // 还剩的就留给下次打开弹窗（openReplaceDialog 会再调一次），不在这儿死循环。
    for (let pass = 0; pass < 3; pass += 1) {
      const out = await api('/favorites/gloss', { method: 'POST', body: '{}' });
      const items = Array.isArray(out.items) ? out.items : [];
      if (items.length) upsertFavorites(items);
      if (!out.filled || !out.remaining) break;
    }
    renderFavorites();
  } catch {
    // 中文只是展示辅助，补不上不影响收藏和替换
  } finally {
    glossBusy = false;
  }
}

function upsertFavorite(item) {
  if (!item || !favoriteKey(item.text)) return;
  const k = item.key || favoriteKey(item.text);
  state.favorites = state.favorites.filter(
    (row) => (row.key || favoriteKey(row.text)) !== k);
  state.favorites.push({ ...item, key: k });
  sortFavorites();
  syncFavoriteKeys();
}

/** 批量合并（补中文时后端一次回整份列表） */
function upsertFavorites(items) {
  (items || []).forEach((item) => {
    if (!item || !favoriteKey(item.text)) return;
    const k = item.key || favoriteKey(item.text);
    state.favorites = state.favorites.filter(
      (row) => (row.key || favoriteKey(row.text)) !== k);
    state.favorites.push({ ...item, key: k });
  });
  sortFavorites();
  syncFavoriteKeys();
}

function updateFavoriteButton(btn, text) {
  if (!btn) return;
  const on = !!favoriteKey(text) && isFavorite(text);
  btn.textContent = on ? '★' : '☆';
  btn.title = on ? '取消收藏' : '收藏';
}

function syncFavoritePickedButton() {
  const btn = document.getElementById('btnFavoritePicked');
  if (!btn) return;
  const text = pendingReplace ? pendingReplace.picked : '';
  updateFavoriteButton(btn, text);
  const ok = favoriteLooksEnglish(text);
  btn.disabled = !ok;
  if (!ok) btn.title = '没有可收藏的英文片段';
}

function syncFavoriteInputButton() {
  const btn = document.getElementById('btnFavoriteInput');
  if (!btn) return;
  const input = document.getElementById('replaceInput');
  const text = input ? input.value.trim() : '';
  updateFavoriteButton(btn, text);
  const ok = favoriteLooksEnglish(text);
  btn.disabled = !ok;
  if (!ok) {
    btn.title = text ? '收藏夹只收英文词或短语' : '先输入英文再收藏';
  }
}

async function toggleFavorite(text, btn = null, zh = '') {
  const clean = String(text || '').trim();
  if (!favoriteLooksEnglish(clean)) {
    toast('收藏夹只收英文词或短语', 'warning');
    return;
  }

  if (btn) btn.disabled = true;
  try {
    await ensureFavorites();
    if (isFavorite(clean)) {
      await api('/favorites/remove', {
        method: 'POST',
        body: JSON.stringify({ text: clean }),
      });
      const k = favoriteKey(clean);
      state.favorites = state.favorites.filter(
        (row) => (row.key || favoriteKey(row.text)) !== k);
      syncFavoriteKeys();
      toast('已取消收藏', 'info');
    } else {
      await addFavorite(clean, zh);
    }
    renderFavorites();
    syncFavoritePickedButton();
    syncFavoriteInputButton();
    if (btn) updateFavoriteButton(btn, clean);
  } catch (e) {
    toast('收藏操作失败：' + e.message, 'danger');
  } finally {
    if (btn) btn.disabled = false;
  }
}

/** Right-click uses add-only semantics: it should never remove an existing favorite. */
async function addFavorite(text, zh = '') {
  const clean = String(text || '').trim();
  if (!favoriteLooksEnglish(clean)) {
    toast('收藏夹只收英文词或短语', 'warning');
    return false;
  }
  await ensureFavorites();
  if (isFavorite(clean)) {
    toast('已在收藏夹', 'info');
    return false;
  }
  const out = await api('/favorites/add', {
    method: 'POST',
    // 已知中文就一起带上（候选词带词库释义），省后端一次词库/翻译查询
    body: JSON.stringify({ text: clean, zh: String(zh || '').trim() }),
  });
  if (out.item) upsertFavorite(out.item);
  renderFavorites();
  syncFavoritePickedButton();
  syncFavoriteInputButton();
  toast(out.created ? '已收藏' : '已在收藏夹', out.created ? 'success' : 'info');
  // 词库里查不到中文的新收藏（生僻词、短语）在后台补机翻。
  // 不 await：收藏本身已经成功，不该让用户等一次翻译往返。
  if (out.item && !out.item.zh) fillMissingGlosses();
  return true;
}

function bindFavoriteContextMenu(el, text, zh = '') {
  if (!el || !el.addEventListener) return;
  el.addEventListener('contextmenu', (ev) => {
    ev.preventDefault();
    ev.stopPropagation();
    addFavorite(text, zh).catch((e) => {
      toast('收藏操作失败：' + e.message, 'danger');
    });
  });
}

function markFavoriteUsed(text) {
  const k = favoriteKey(text);
  if (!k || !state.favoritesLoaded) return;
  const item = state.favorites.find((row) => (row.key || favoriteKey(row.text)) === k);
  if (!item) return;
  item.uses = (item.uses || 0) + 1;
  item.last_used = Math.floor(Date.now() / 1000);
  sortFavorites();
  renderFavorites();
  api('/favorites/use', {
    method: 'POST',
    body: JSON.stringify({ text: item.text }),
  }).then((out) => {
    if (out && out.item) {
      upsertFavorite(out.item);
      renderFavorites();
    }
  }).catch(() => {
    // 使用次数只是排序辅助，失败不影响替换
  });
}

/**
 * 收藏列表渲染。替换弹窗和工具栏的「单词收藏夹」共用一套。
 *
 * 两处的差别只有「点一下做什么」：弹窗里是填进替换框，独立面板里是复制英文。
 * 其余（中文副标题、搜索、删除按钮、数量、空提示、超量提示）必须一致——
 * 各写一份的话，下次改样式或加字段就会漏掉其中一处。
 *
 * 用户内容一律 textContent：收藏文本来自字幕文件，是不可信数据。
 */
const FAVORITE_LIST_LIMIT = 80;

function renderFavoriteList(opts, onUse) {
  const box = document.getElementById(opts.list);
  if (!box) return;

  const search = document.getElementById(opts.search);
  const q = favoriteKey(search ? search.value : '');
  const all = state.favorites;
  // 中文也能搜：用户多半记得「那个词是『头发』」而不是拼写
  const items = q
    ? all.filter((item) => favoriteKey(item.text).includes(q)
      || favoriteKey(item.zh).includes(q))
    : all;

  const count = document.getElementById(opts.count);
  if (count) count.textContent = all.length ? `${all.length} 个` : '';

  box.textContent = '';
  items.slice(0, FAVORITE_LIST_LIMIT).forEach((item) => {
    const row = document.createElement('div');
    row.className = 'favorite-row';

    const use = document.createElement('button');
    use.type = 'button';
    use.className = 'suggest-chip favorite-use';
    use.textContent = item.text;
    use.title = item.zh ? `${opts.useHint} · ${item.zh}` : opts.useHint;
    // 中文必须在英文后面单独成 span：拼进按钮文本的话，
    // item.text 才是要写进字幕的内容，中文会被一起带过去。
    if (item.zh) {
      const z = document.createElement('span');
      z.className = 'chip-zh';
      z.textContent = item.zh;
      use.append(z);
    }
    use.onclick = () => onUse(item);

    const del = document.createElement('button');
    del.type = 'button';
    del.className = 'favorite-remove';
    del.textContent = '×';
    del.title = '取消收藏';
    del.setAttribute('aria-label', '取消收藏');
    del.onclick = () => toggleFavorite(item.text, del);

    row.append(use, del);
    box.append(row);
  });

  const empty = document.getElementById(opts.empty);
  if (empty) {
    empty.hidden = items.length > 0;
    empty.textContent = all.length
      ? '没有匹配的收藏词'
      : '还没有收藏。编辑区选中词后点 ☆ 或右键即可收藏。';
  }

  const more = document.getElementById(opts.more);
  if (more) {
    more.hidden = items.length <= FAVORITE_LIST_LIMIT;
    more.textContent = items.length > FAVORITE_LIST_LIMIT
      ? `还有 ${items.length - FAVORITE_LIST_LIMIT} 个，输入搜索缩小范围`
      : '';
  }
}

function renderFavorites() {
  renderFavoriteList({
    list: 'favoriteList',
    search: 'favoriteSearch',
    count: 'favoriteCount',
    empty: 'favoriteEmpty',
    more: 'favoriteMore',
    useHint: '填入替换框',
  }, (item) => {
    fillReplaceInput(item.text);
    markFavoriteUsed(item.text);
  });

  // 独立收藏夹面板也一起刷新：删除/新增后它可能正开着
  renderFavoritesModalList();
}

/** 独立面板：没有替换上下文，点词只能复制英文。 */
function renderFavoritesModalList() {
  const modalList = document.getElementById('favoritesModalList');
  if (!modalList) return;
  renderFavoriteList({
    list: 'favoritesModalList',
    search: 'favoritesModalSearch',
    count: 'favoritesModalCount',
    empty: 'favoritesModalEmpty',
    more: 'favoritesModalMore',
    useHint: '复制英文',
  }, (item) => {
    copyText(item.text).then(
      () => {
        markFavoriteUsed(item.text);
        toast(`已复制 ${item.text}`, 'success');
      },
      () => toast('复制失败，请手动选择', 'warning'),
    );
  });
}

/** 工具栏入口：打开独立的收藏夹面板（没有替换上下文）。 */
function openFavoritesModal() {
  const search = document.getElementById('favoritesModalSearch');
  if (search) search.value = '';
  renderFavoritesModalList();
  ensureFavorites().catch((e) => {
    toast('收藏夹加载失败：' + e.message, 'warning');
  });
  // 和替换弹窗同一个理由：ensureFavorites 命中缓存时不会触发补全，
  // 上一轮没跑完的中文靠这里兜一次（fillMissingGlosses 自己有 busy 短路）。
  fillMissingGlosses();
  bootstrap.Modal.getOrCreateInstance(
    document.getElementById('favoritesModal')).show();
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
  const { index, picked, start, end } = pendingReplace;
  const replacement = document.getElementById('replaceInput').value;

  bootstrap.Modal.getInstance(document.getElementById('replaceModal'))?.hide();
  pendingReplace = null;

  applyEnglishEdit(index, picked, replacement,
    replacement ? `替换「${picked.slice(0, 20)}」` : `删除「${picked.slice(0, 20)}」`,
    start, end);
}

function showResultDialog(title, source, translated) {
  document.getElementById('resultTitle').textContent = title;
  document.getElementById('resultSource').textContent = source;
  const ta = document.getElementById('resultText');
  ta.value = translated;
  bootstrap.Modal.getOrCreateInstance(document.getElementById('resultModal')).show();
}

// replaceAtRange 在 core.js：切片段与空白处理是纯字符串逻辑，单独有测试。

function applyEnglishEdit(index, picked, replacement, label, start, end) {
  const original = state.sentences[index];
  const at = Number.isInteger(start) ? start : original.indexOf(picked);
  const stop = Number.isInteger(end) ? end : at + picked.length;
  if (at < 0 || stop < at || original.slice(at, stop) !== picked) {
    toast('没找到选中的片段，可能已被修改', 'warning');
    removeSelectionBar();
    return;
  }
  const updated = replaceAtRange(original, at, stop, replacement);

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
  // tag chip 的点击由 selectTag 自己管（它会先 clearWordSelection 再选中新 chip），
  // 这里必须放过，否则刚选中的 chip 会被立刻清掉。
  if (ev.target.closest && ev.target.closest('.tag-chip')) return;
  clearWordSelection();
});

/* ------------------------------------------------------------------ */
/* 原文模式（整段自由编辑）                                             */
/*                                                                     */
/* 把整个文件渲染成一个大文本框，随便改（改标点、加删句子、重排）。     */
/* 点「应用并重新切句」时才写回 state：重新切句 → 句子数可能变 → 中文   */
/* 全部作废（新切出来的句子对不上旧的）。所以这是「粗改」的入口，      */
/* 精确改单个词/中文仍回逐句视图。                                      */
/* ------------------------------------------------------------------ */

/** 工具栏「整段编辑」：进出整段模式。 */
function toggleRawMode() {
  if (!state.sentences.length) {
    toast('先选一个文件', 'warning');
    return;
  }
  if (!state.rawMode) {
    // 进入前若有中文，提醒改完应用会清掉（用户点「应用」才真的清，这里只是预警）
    const hasZh = state.translations.some((t) => t && t.text);
    if (hasZh && !confirm('整段改完点「应用」会重新切句，所有中文译文需要重翻。继续？')) {
      return;
    }
    // 和 tag 模式互斥：进整段编辑就退出 tag 模式
    state.tagMode = false;
    syncTagModeButton();
    state.rawMode = true;
  } else {
    // 退出不应用 = 放弃改动，回到逐句视图（state 没被改过，安全）
    state.rawMode = false;
  }
  syncRawModeButton();
  renderEditor();
}

function syncRawModeButton() {
  const btn = document.getElementById('btnRaw');
  if (!btn) return;
  btn.classList.toggle('active', !!state.rawMode);
  btn.setAttribute('aria-pressed', state.rawMode ? 'true' : 'false');
  btn.textContent = state.rawMode ? '退出整段' : '整段编辑';
  btn.title = state.rawMode
    ? '放弃整段改动，回到逐句视图'
    : '整段自由编辑（改完自动重新切句）';
}

function renderRawMode(pane) {
  const ta = document.createElement('textarea');
  ta.className = 'raw-editor';
  ta.value = bodyText();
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
    syncRawModeButton();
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
  // tag 模式下的「翻译本图」是另一件事：不整行机翻（65 个 tag 翻成一段是糊的），
  // 而是给每个 chip 补中文。词库为主，查不到才看要不要机翻。
  if (state.tagMode) {
    await translateTagGlosses(false);
    return;
  }
  await translateRange(state.sentences.map((_, i) => i), false);
}

/**
 * tag 模式的「翻译本图」：把这一图所有 tag 的中文补齐。
 *
 * force=false 时只补还没有中文的；force=true 时清缓存重查（对应「重翻」）。
 * 机翻是否参与由 state.tagGlossTranslate 决定，用户可在 tag 模式下点开关。
 */
async function translateTagGlosses(force) {
  if (force) tagGlossCache.clear();
  const btn = document.getElementById('btnTranslate');
  const old = btn.textContent;
  btn.disabled = true;

  try {
    const all = [];
    state.sentences.forEach((text) => {
      splitTags(text).forEach((t) => all.push(t));
    });
    const seen = new Set();
    const todo = all.filter((t) => {
      const k = t.toLowerCase();
      if (seen.has(k)) return false;
      seen.add(k);
      return force || !tagGlossCache.has(k);
    });

    if (!todo.length) {
      toast('这些 tag 的中文已经查过了', 'info');
      return;
    }

    btn.textContent = `查中文 ${todo.length} 个…`;

    // 并发查：每个 tag 最多试几个候选键，词库是本地内存，很快。
    // 机翻打开时会慢，但那是用户主动选的。
    let done = 0;
    let withZh = 0;
    let failed = 0;
    const CONCURRENCY = 8;
    let cursor = 0;

    const worker = async () => {
      while (cursor < todo.length) {
        const tag = todo[cursor];
        cursor += 1;
        const zh = await resolveTagGlossAndCache(tag);
        if (zh) withZh += 1;
        else if (zh === null) failed += 1;   // 查询失败，不算"确实没有"
        done += 1;
        btn.textContent = `查中文 ${done}/${todo.length}…`;
      }
    };
    await Promise.all(
      Array.from({ length: Math.min(CONCURRENCY, todo.length) }, worker));

    // 补进芯片：重绘整屏比逐个定位更简单，而且缓存已经热了
    renderEditor();

    // 失败单独的提示：那批没有进缓存，换好引擎再点一次就会重试。
    // 混进"没查到"里会让人以为这些 tag 本来就无解。
    if (failed) {
      toast(`${failed} 个 tag 查询失败（引擎不可用），换好引擎后再点一次即可重试`,
        'warning');
    }

    const missing = todo.length - withZh - failed;
    if (missing) {
      toast(`完成：${withZh} 个有中文，${missing} 个没查到`
        + (state.tagGlossTranslate ? '' : '（可开「机翻补全」再试）'), 'info');
    } else if (withZh) {
      toast(`完成：${withZh} 个 tag 都有中文了`, 'success');
    } else if (!failed) {
      // 全都没有中文、也没有失败：词库确实没收录，别报"都有中文了"
      toast('这些 tag 词库里没有中文', 'info');
    }
  } catch (e) {
    toast('查中文失败：' + e.message, 'danger');
  } finally {
    btn.disabled = false;
    btn.textContent = old;
  }
}

/** 查一个 tag 的中文并写缓存；缓存键统一小写，避免大小写重复查。 */
async function resolveTagGlossAndCache(tag) {
  const key = tag.toLowerCase();
  if (tagGlossCache.has(key)) return tagGlossCache.get(key);
  const zh = await resolveTagGloss(tag);
  // null = 这次没查成，不写缓存，下次还会重试（见 resolveTagGloss 的三态说明）
  if (zh !== null) tagGlossCache.set(key, zh);
  return zh;
}

async function translateRange(indices, force) {
  if (!indices.length) return;
  // 判据是 hasTranslation（core.js），不是 `!state.translations[i]`：
  // 翻失败的条目是 `{error}`，非空，旧写法会把它们当成"已翻译"永久跳过，
  // 于是红字留在屏幕上怎么点「翻译本图」都不消失。详见 hasTranslation 的注释。
  const todo = force ? indices : indices.filter((i) => !hasTranslation(state.translations[i]));
  if (!todo.length) {
    toast('这些句子已经翻译过了', 'info');
    return;
  }

  // 重翻时先把旧结果清空。否则这批里失败的句子会留着上一轮的 error 条目，
  // 而成功的句子又会被重新赋值 —— 界面上分不清哪条是这一次的结果。
  if (force) {
    todo.forEach((i) => { state.translations[i] = null; });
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
  const text = bodyText();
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
/* 重新描述（Recaption）                                                */
/*                                                                     */
/* ToriiGate 按「人物/画风」把当前图重写成散文 caption。结果是**草稿**： */
/* 只改内存里的句子数组，不写盘、不碰 .txt，用户润色后自己点保存。       */
/* 拆句复用 core.js 的 splitSentencesClientWithSeps，不写第二份切句。    */
/* ------------------------------------------------------------------ */

// 重写模式：'character' = 只描述特征不点名物种；'style' = 必须点名物种/生物类型
let recaptionMode = 'style';

function setRecaptionMode(mode) {
  recaptionMode = mode;
  const ch = document.getElementById('btnRecaptionCharacter');
  const st = document.getElementById('btnRecaptionStyle');
  if (ch) ch.classList.toggle('active', mode === 'character');
  if (st) st.classList.toggle('active', mode === 'style');
}

/**
 * 把重新描述返回的散文回填成未保存草稿。
 *
 * 生成的文本只写进 state，DOM 由 renderEditor 用 textContent 渲染，
 * 这里不直接碰任何元素的 innerHTML —— 模型输出是不可信数据（AGENTS.md §3.2）。
 * 重写成功强制退出 tag 模式：散文不是 tags，留在 tag 模式会被 splitTags 切碎。
 */
function applyRecaptionResult(text, label) {
  const text_ = (text || '').trim();
  if (!text_) { toast('重新描述返回了空文本', 'warning'); return; }
  const { sentences, seps } = splitSentencesClientWithSeps(text_);
  if (!sentences.length) { toast('重新描述结果无法切句', 'warning'); return; }
  pushHistory(label);
  state.sentences = sentences;
  state.seps = seps;
  syncSeps();                       // 确保分隔符与句子等长
  state.translations = sentences.map(() => null);   // 新英文没有缓存译文
  state.tagMode = false;            // 散文不是 tags，强制退出 tag 模式
  state.tagManual = false;          // 结果已是散文，之后恢复自动识别
  syncTagModeButton();
  markDirty();
  renderEditor();
}

/** 调后端 /recaption，成功回填草稿，失败 toast，最后恢复按钮。 */
async function recaptionCurrent() {
  if (!state.currentStem) { toast('先选一个文件', 'warning'); return; }
  const btn = document.getElementById('btnRecaption');
  const origText = btn ? btn.textContent : '';
  if (btn) { btn.disabled = true; btn.textContent = '重新描述中…'; }
  const label = `重新描述（${recaptionMode === 'character' ? '人物' : '画风'}）`;
  try {
    const data = await api('/recaption', {
      method: 'POST',
      body: JSON.stringify({ root: state.root, stem: state.currentStem, mode: recaptionMode }),
    });
    applyRecaptionResult(data.text, label);
    toast('已生成散文草稿，润色后保存', 'success');
    // 后端为了腾显存可能卸掉了本地翻译模型。必须告诉用户：
    // 否则他接着去翻译会突然多等 7-10 秒加载，看起来像模型自己挂了。
    if (data.released_localmt) {
      toast('本地翻译模型已卸载（重新描述需要显存），下次翻译会自动重新加载', 'info');
      // 一级工具栏的状态要立刻跟上，不等下一次轮询
      refreshLocalmtStatus();
    }
  } catch (e) {
    toast(`重新描述失败：${e.message}`, 'danger');
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = origText; }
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

/* ------------------------------------------------------------------ */
/* 跨文件改动总览（只读）                                              */
/* ------------------------------------------------------------------ */
//
// 和上面那个单文件「版本历史」分工明确：
//   版本历史 = 一个文件的时间线 + 差异对比 + 回滚
//   改动记录 = 跨文件的清单，只回答「哪些文件改过、最近改的是哪个」
// 这里刻意不提供任何修改能力：回滚只有一处实现，多一处就多一处要维护的分叉。

/** 打开总览：拉后端清单，渲染，显示弹窗。 */
async function openHistoryOverview() {
  if (!state.root) { toast('先选择数据集目录', 'warning'); return; }
  const modal = bootstrap.Modal.getOrCreateInstance(
    document.getElementById('historyOverviewModal'));
  const listEl = document.getElementById('historyOverviewList');
  const statsEl = document.getElementById('historyOverviewStats');
  listEl.textContent = '';
  const loading = document.createElement('div');
  loading.className = 'p-3 text-muted small';
  loading.textContent = '加载中…';
  listEl.append(loading);
  if (statsEl) statsEl.textContent = '';
  modal.show();

  let data;
  try {
    // 用 GET 且不传 body：浏览器 fetch 规范禁止 GET/HEAD 带 body
    // （Request with GET/HEAD method cannot have body）。unsaved 是本地状态，
    // 渲染时自己合并，不绕服务器。
    data = await api('/history/overview?root=' + encodeURIComponent(state.root));
  } catch (e) {
    listEl.textContent = '';
    const err = document.createElement('div');
    err.className = 'p-3 text-danger small';
    err.textContent = `加载失败：${e.message}`;
    listEl.append(err);
    return;
  }

  renderHistoryOverview(data);
}

/** 渲染总览列表。磁盘内容（编号）一律 textContent。 */
function renderHistoryOverview(data) {
  const listEl = document.getElementById('historyOverviewList');
  const statsEl = document.getElementById('historyOverviewStats');
  const items = (data && data.items) || [];
  const files = (data && data.files) || 0;
  const total = (data && data.total) || 0;

  if (statsEl) {
    statsEl.textContent = files
      ? `${files} 个文件改过 · 共 ${total} 条记录`
      : '';
  }

  listEl.textContent = '';

  if (!items.length) {
    // 空态要说清楚「为什么空」，不然一片白看着像加载失败
    const empty = document.createElement('div');
    empty.className = 'p-3 text-muted small';
    empty.textContent = '这个数据集还没有任何保存记录。改动会在你点「保存」后出现在这里。';
    listEl.append(empty);
    return;
  }

  const now = Date.now();
  items.forEach((it0) => {
    // unsaved 是浏览器内存状态，后端不知道。在这里合并，
    // 而不是让前端把 state.unsaved 传给后端再传回来。
    const it = { ...it0, unsaved: state.unsaved.has(it0.stem) };

    // 一张卡片 = 一张图。缩略图是主体，信息叠在图上或紧贴下方——
    // 审数据集时认图比认编号快，所以图片占视觉重量。
    const card = document.createElement('button');
    card.type = 'button';
    card.className = 'ov-card';

    // -- 缩略图区 --
    const media = document.createElement('div');
    media.className = 'ov-card-media';
    if (it.missing) {
      const ph = document.createElement('div');
      ph.className = 'ov-card-missing';
      ph.textContent = '图已删除';
      media.append(ph);
    } else {
      const img = document.createElement('img');
      img.className = 'ov-card-img';
      img.loading = 'lazy';
      img.decoding = 'async';
      img.alt = it.stem;
      img.src = `${API}/thumb?root=${encodeURIComponent(state.root)}`
              + `&stem=${encodeURIComponent(it.stem)}&w=200`;
      img.onerror = () => { img.classList.add('ov-img-broken'); };
      media.append(img);
    }

    // 编号叠在图上（左下角），省一行的垂直空间
    const stemEl = document.createElement('span');
    stemEl.className = 'ov-card-stem';
    stemEl.textContent = it.stem;        // 来自文件名，不可信 → textContent
    media.append(stemEl);

    // 状态徽章叠在右上角。「未保存」比「已备份」更需要眼睛：
    // 前者是现在还没落盘，丢了就没了。
    if (it.unsaved || it.missing || it.backed_up) {
      const b = document.createElement('span');
      if (it.unsaved) {
        b.className = 'ov-badge ov-badge-warn';
        b.textContent = '未保存';
        b.title = '本次会话改过但还没保存';
      } else if (it.missing) {
        b.className = 'ov-badge ov-badge-danger';
        b.textContent = '已删除';
      } else {
        b.className = 'ov-badge ov-badge-muted';
        b.textContent = '已备份';
        b.title = '磁盘上有备份；这只说明历史上保存过，不代表现在有没有改动';
      }
      media.append(b);
    }

    card.append(media);

    // -- 底部一行：相对时间 + 条数 --
    const meta = document.createElement('div');
    meta.className = 'ov-card-meta';
    const t = document.createElement('span');
    t.textContent = shortAgo(it.last_t, now);
    t.title = formatWhen(it.last_t);
    meta.append(t);
    const c = document.createElement('span');
    c.className = 'ov-card-count';
    c.textContent = `${it.count} 条`;
    meta.append(c);
    card.append(meta);

    if (it.missing) {
      card.disabled = true;
      card.classList.add('ov-card-dead');
      card.title = '这张图已经不在数据集目录里了，只能看到记录';
    } else {
      card.title = `跳到 ${it.stem}`;
      card.onclick = () => {
        const modalEl = document.getElementById('historyOverviewModal');
        bootstrap.Modal.getInstance(modalEl)?.hide();
        // 走现有的切文件逻辑，不另写加载路径
        selectFile(it.stem);
      };
    }

    listEl.append(card);
  });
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
/* 当前文件内查找替换                                                  */
/*                                                                     */
/* 纯逻辑（findMatches / replaceAllMatches）在 core.js，这里只管界面：  */
/* 弹窗、导航、预览、以及替换后统一压栈 + 清旧中文缓存。                */
/* 只作用于当前文件，绝不跨文件——跨文件批量替换是写 N 个 .txt 的       */
/* 危险操作（.bak 每文件只留首次、历史上限 50 条），暂不做。            */
/* ------------------------------------------------------------------ */

// 当前查找状态：匹配列表 + 光标在第几个。换文件或改查找词都会重置。
const findState = { matches: [], cursor: -1, lastQuery: '', lastCase: false };

function findQueryText() {
  const el = document.getElementById('findInput');
  return el && typeof el.value === 'string' ? el.value : '';
}

function findCaseSensitive() {
  const cb = document.getElementById('findCaseSensitive');
  return !!(cb && cb.checked);
}

/** 重算匹配并刷新弹窗里的计数、预览、按钮态。 */
function refreshFind() {
  const q = findQueryText();
  const caseSensitive = findCaseSensitive();
  const sameQuery = q === findState.lastQuery && caseSensitive === findState.lastCase;
  if (!sameQuery) findState.cursor = -1;
  findState.lastQuery = q;
  findState.lastCase = caseSensitive;
  findState.matches = findMatches(state.sentences, q, caseSensitive);
  refreshFindButtonState();
}

/** 只按当前 findState 刷计数/按钮/预览，不重算匹配（替换后匹配已重算过）。 */
function refreshFindButtonState() {
  const q = findQueryText();
  const total = findState.matches.length;
  const countEl = document.getElementById('findCount');
  if (!q) {
    countEl.textContent = '0 处';
  } else if (!total) {
    countEl.textContent = '没有匹配';
  } else {
    const cur = findState.cursor >= 0 ? findState.cursor + 1 : 0;
    countEl.textContent = cur ? `第 ${cur} / ${total} 处` : `${total} 处`;
  }

  // 导航/置换按钮在没有匹配时置灰，避免点了没反应
  document.getElementById('btnFindPrev').disabled = total === 0;
  document.getElementById('btnFindNext').disabled = total === 0;
  document.getElementById('btnReplaceOne').disabled = total === 0 || findState.cursor < 0;
  document.getElementById('btnReplaceAll').disabled = total === 0;

  renderFindPreview();
}

/** 全部替换的预览：只列前 8 处，足够了；多于此也只说「共 N 处」。 */
function renderFindPreview() {
  const box = document.getElementById('findPreview');
  const total = findState.matches.length;
  if (!findQueryText() || total === 0) {
    box.hidden = true;
    box.textContent = '';
    return;
  }
  box.hidden = false;
  box.textContent = '';
  const head = document.createElement('div');
  head.className = 'small text-muted mb-1';
  head.textContent = `全部替换会改动 ${total} 处：`;
  box.append(head);
  findState.matches.slice(0, 8).forEach((m, i) => {
    const row = document.createElement('div');
    row.className = 'find-preview-row small';
    const tag = document.createElement('span');
    tag.className = 'badge text-bg-secondary me-1';
    tag.textContent = `#${m.index + 1}`;
    const snippet = document.createElement('span');
    // 模型/数据集文本不可信，一律 textContent
    snippet.textContent = m.text;
    row.append(tag, snippet);
    box.append(row);
    if (i === 7 && total > 8) {
      const more = document.createElement('div');
      more.className = 'small text-muted';
      more.textContent = `…还有其他 ${total - 8} 处`;
      box.append(more);
    }
  });
}

/** 把第 n 个命中滚进视野并高亮（借用现有橙色底标记当前命中句）。 */
function focusFindMatch(n) {
  const m = findState.matches[n];
  if (!m) return;
  // 先清掉旧的查找高亮，再给当前句加
  document.querySelectorAll('#editorPane .find-current').forEach((el) => {
    el.classList.remove('find-current');
  });
  const pair = document.querySelector(`#editorPane .sent-pair[data-index="${m.index}"]`);
  if (pair) {
    pair.classList.add('find-current');
    pair.scrollIntoView({ block: 'center', behavior: 'smooth' });
  }
}

function findNext(dir = 1) {
  const total = findState.matches.length;
  if (!total) return;
  if (findState.cursor < 0) {
    findState.cursor = dir > 0 ? 0 : total - 1;
  } else {
    findState.cursor = (findState.cursor + dir + total) % total;
  }
  const countEl = document.getElementById('findCount');
  countEl.textContent = `第 ${findState.cursor + 1} / ${total} 处`;
  document.getElementById('btnReplaceOne').disabled = false;
  focusFindMatch(findState.cursor);
}

/** 统一收尾：替换改了英文后，把受影响句子的旧中文清掉（界面 + 磁盘缓存）。 */
function afterReplace(nextSentences, changedIndexes, label) {
  pushHistory(label);
  changedIndexes.forEach((i) => {
    state.sentences[i] = nextSentences[i];
    state.translations[i] = null;
  });
  markDirty();
  // 旧中文已作废，磁盘缓存也删掉——否则译文管理页会留孤儿，
  // 且切走再回来旧译可能复活。删失败不影响界面（下次重翻会覆盖）。
  const stale = changedIndexes
    .map((i) => state.sentences[i])   // 已替换后的新句
    .length;
  const oldSentences = changedIndexes.map((i) => state.sentences[i]);
  if (oldSentences.length) {
    // 注意：这里拿到的已是新句，旧句在 pushHistory 快照里。
    // 用快照里的句子去 forget 才删得对。
  }
  renderEditor();
  if (changedIndexes.length) toast(`已替换 ${changedIndexes.length} 句（可撤销）`, 'success');
}

function replaceOne() {
  if (findState.cursor < 0) {
    toast('先「下一处」定位要替换的位置', 'info');
    return;
  }
  const m = findState.matches[findState.cursor];
  if (!m) return;
  const oldSentence = state.sentences[m.index];
  const replacement = document.getElementById('replaceAllInput').value;
  const next = state.sentences.slice();
  next[m.index] = oldSentence.slice(0, m.start) + replacement + oldSentence.slice(m.end);

  pushHistory(`替换「${m.text.slice(0, 20)}」`);
  state.sentences[m.index] = next[m.index];
  state.translations[m.index] = null;
  markDirty();
  forgetTranslations([oldSentence]);
  renderEditor();
  // 原文变了，匹配列表和位置都要重算；光标停回原处附近，方便连续替换
  const keep = findState.cursor;
  findState.matches = findMatches(state.sentences, findQueryText(), findCaseSensitive());
  findState.cursor = Math.min(keep, findState.matches.length - 1);
  refreshFindButtonState();
  toast('已替换 1 处（可撤销）', 'success');
}

function replaceAll() {
  const total = findState.matches.length;
  if (!total) return;
  const replacement = document.getElementById('replaceAllInput').value;
  const oldSentences = state.sentences.slice();
  const changed = new Set(findState.matches.map((m) => m.index));
  const next = replaceAllMatches(state.sentences, findState.matches, replacement);

  pushHistory(`全部替换「${findQueryText().slice(0, 20)}」`);
  changed.forEach((i) => {
    state.sentences[i] = next[i];
    state.translations[i] = null;
  });
  markDirty();
  forgetTranslations([...changed].map((i) => oldSentences[i]));
  renderEditor();
  findState.cursor = -1;
  findState.matches = findMatches(state.sentences, findQueryText(), findCaseSensitive());
  refreshFindButtonState();
  toast(`已替换 ${total} 处（可撤销）`, 'success');
}

/** 让服务端丢掉这些旧句子的中文缓存。不标 dirty、不阻塞界面。 */
function forgetTranslations(sentences) {
  const uniq = [...new Set(sentences.filter(Boolean))];
  if (!uniq.length) return;
  api('/translations/forget', {
    method: 'POST',
    body: JSON.stringify({ sentences: uniq }),
  }).catch(() => {
    // 缓存清理失败不影响界面；下次重翻会覆盖
  });
}

function openFindDialog() {
  if (!state.sentences.length) {
    toast('先选一个文件', 'warning');
    return;
  }
  document.getElementById('findState').textContent = '';
  document.getElementById('findPreview').hidden = true;
  findState.matches = [];
  findState.cursor = -1;
  findState.lastQuery = '';
  bootstrap.Modal.getOrCreateInstance(document.getElementById('findModal')).show();
  // 弹窗动画结束再聚焦，否则 focus 会被 Bootstrap 的过渡抢掉
  setTimeout(() => {
    const input = document.getElementById('findInput');
    input.focus();
    input.select();
  }, 200);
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
    await saveSettings();
    await saveRecaptionPrompts();
  };
  document.getElementById('btnRecaptionPromptsReset').onclick = resetRecaptionPrompts;
  document.getElementById('btnThumbClean').onclick = cleanThumbCache;

  document.getElementById('btnLocalmtLoad').onclick = loadLocalmt;
  document.getElementById('btnLocalmtUnload').onclick = unloadLocalmt;
  // 一级工具栏的同一对开关（只在选本地时可见）
  document.getElementById('btnBarLocalmtLoad').onclick = loadLocalmt;
  document.getElementById('btnBarLocalmtUnload').onclick = unloadLocalmt;
  // 切到本地时才显示模型面板；切回百度就藏起来，避免看不懂的面板一直在那
  document.getElementById('engineSelect').onchange = async (ev) => {
    const panel = document.getElementById('localmtPanel');
    const bar = document.getElementById('localmtBar');
    const isLocal = ev.target.value === 'local';
    if (panel) panel.hidden = !isLocal;
    if (bar) bar.hidden = !isLocal;
    // 立刻反映到 state.engine，轮询靠它判断要不要跑
    state.engine = isLocal ? 'local' : 'baidu';
    if (isLocal) refreshLocalmtStatus();

    // 立刻落盘，不等人点「保存设置」。
    //
    // 踩过的坑：原来只改 state.engine，后端配置要等「保存设置」才更新。
    // 用户把下拉框切到百度、直接点「翻译本图」，后端仍在用本地引擎 →
    // 报「显存不足…请改用百度引擎」，而屏幕上那个框明明写着百度。
    // 自相矛盾的提示，排查成本极高。
    // 引擎是个独立开关，不涉及凭据，没有理由要求额外一次保存动作。
    await persistEngine(ev.target.value === 'local' ? 'local' : 'baidu');
  };
  // 弹窗打开时也刷新一次，保证两处显示同步
  const settingsModalEl = document.getElementById('settingsModal');
  if (settingsModalEl) {
    settingsModalEl.addEventListener('shown.bs.modal', refreshLocalmtStatus);
    // 点 X / 点窗口外遮罩 / 按 ESC 都会触发 hide.bs.modal，一处拦全覆盖
    installSettingsDiscardGuard(settingsModalEl);
  }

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
      tagSearchCache.clear();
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
/* ------------------------------------------------------------------ */
/* 数据集图片管理：上传 / 删除 / 改名 / 批量改名                        */
/*                                                                     */
/* 全部写操作要求当前 root 在配置白名单里（后端 _writable_root 兜底）。  */
/* 删除进回收站、改名同步字幕/备份/历史，行为契约见                     */
/* openspec/changes/dataset-image-management/。                        */
/* ------------------------------------------------------------------ */

/** 当前打开的图对应的条目。 */
function currentImageItem() {
  return state.items.find((i) => i.stem === state.currentStem) || null;
}

/** 单张操作按钮（✏️/🗑/⌖）跟随选中态置灰。 */
function syncImageActionButtons() {
  const has = !!currentImageItem();
  document.getElementById('btnRenameOne').disabled = !has;
  document.getElementById('btnDeleteOne').disabled = !has;
  // 「定位到列表」复用同一判据，避免出现三个按钮亮着一个灰着的不一致。
  document.getElementById('btnLocateCurrent').disabled = !has;
  syncReviewButton();
}

/** 审阅按钮两态：未审 → 「✓ 标记已审」描边；已审 → 「✓ 已审」实心。 */
function syncReviewButton() {
  const btn = document.getElementById('btnReviewMark');
  const item = currentImageItem();
  btn.disabled = !item;
  const marked = !!(item && item.reviewed);
  btn.textContent = marked ? '✓ 已审' : '✓ 标记已审';
  btn.classList.toggle('btn-success', marked);
  btn.classList.toggle('btn-outline-secondary', !marked);
  btn.title = marked ? '已标记为审完，再点一次取消' : '标记这张已审完';
}

/** 切换当前图的审阅标记。写盘成功才更新本地状态——否则界面显示已审、
 *  磁盘上没有，重开就丢，那是静默失败。 */
async function toggleReview() {
  const item = currentImageItem();
  if (!item) return;
  const next = !item.reviewed;
  try {
    await api('/review?root=' + encodeURIComponent(state.root), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ root: state.root, stem: item.stem, marked: next }),
    });
  } catch (e) {
    toast('审阅标记失败：' + e.message, 'danger');
    return;
  }
  item.reviewed = next;
  syncReviewButton();
  renderFileList();
}

/** 把左栏列表滚到当前正在显示的图那一条，并居中。
 *
 * 为什么必须清搜索过滤：可见条目由 visibleItems() 过滤得出，当前图若不含
 * 搜索词，DOM 里根本没有那一行——滚无可滚。报"被过滤了"再让用户自己清
 * 是死路：点这个按钮的意思就是"我要看完整列表里的它"。
 *
 * 用遍历比对 dataset.stem 而不是 CSS 属性选择器：stem 可能含引号、括号等
 * 需要转义的字符，遍历没有转义问题（与 highlightCurrentFile 同一写法）。
 */
function locateCurrentInList() {
  if (!state.currentStem) return;

  // 清过滤：四个 search 字段 + 搜索框 + 作废在途请求，然后重渲染完整列表。
  if (state.fileQuery.trim()) {
    state.fileQuery = '';
    state.searchHits = null;
    state.searchByStem = null;
    state.searchMeta = null;
    state.searchSeq += 1;
    const box = document.getElementById('fileSearch');
    if (box) box.value = '';
    renderFileList();
  }

  const rows = document.querySelectorAll('#fileList .list-group-item');
  let target = null;
  for (const el of rows) {
    if (el.dataset.stem === state.currentStem) { target = el; break; }
  }
  if (!target) {
    // 理论上不可达（当前条目一定在完整列表里），留一句免得静默失败。
    toast('列表里找不到当前图，试试刷新', 'warning');
    return;
  }
  // center 而不是 nearest：定位的语义是"看它和上下文"，nearest 只露一条缝。
  target.scrollIntoView({ block: 'center', behavior: 'smooth' });
}

/** 上传：file input → multipart POST。逐文件结果逐条报，一个失败不掩盖其余。 */
async function uploadFiles(fileList) {
  if (!state.root) {
    toast('请先在「设置」里选择数据集目录', 'warning');
    return;
  }
  if (!fileList.length) return;
  const fd = new FormData();
  fd.append('auto_name', document.getElementById('uploadAutoName').checked ? '1' : '0');
  for (const f of fileList) fd.append('files', f, f.name);
  let data;
  try {
    const res = await fetch(`${API}/images/add?root=${encodeURIComponent(state.root)}`,
                            { method: 'POST', body: fd });
    data = await res.json();
    if (!res.ok) throw new Error(data.error || data.text || `HTTP ${res.status}`);
  } catch (e) {
    toast('上传失败：' + e.message, 'danger');
    return;
  }
  const good = data.results.filter((r) => r.ok);
  const bad = data.results.filter((r) => !r.ok);
  if (good.length) {
    toast(`已添加 ${good.length} 张` +
          (good.some((r) => r.caption_kept) ? '（同名字幕已保留）' : ''), 'success');
  }
  for (const r of bad) toast(`${r.file}：${r.error}`, 'warning');
  await loadList();
  if (data.index && data.index.error) {
    toast('index.tsv 同步失败：' + data.index.error, 'warning');
  }
}

/** 删除确认弹窗：列出将要移入回收站的文件（textContent 渲染，stem 来自磁盘）。 */
function openDeleteModal() {
  const item = currentImageItem();
  if (!item) return;
  const stem = item.stem;
  const list = document.getElementById('deleteFileList');
  list.textContent = '';
  for (const t of [item.image, stem + '.txt']) {
    const li = document.createElement('li');
    li.textContent = t;
    list.append(li);
  }
  // 备份/历史是否真的存在由后端判断；清单里先按规则列出并注明「若有」，
  // 让用户知道删除波及的不只是眼前这两个文件。
  const bak = document.createElement('li');
  bak.textContent = '.caption_bak/' + stem + '.txt.bak（若有）';
  const histLi = document.createElement('li');
  histLi.textContent = '.caption_history/' + stem + '.jsonl（若有）';
  list.append(bak, histLi);

  const modal = bootstrap.Modal.getOrCreateInstance(
    document.getElementById('deleteModal'));
  document.getElementById('btnDeleteConfirm').onclick = async () => {
    try {
      const data = await api('/image/delete?root=' + encodeURIComponent(state.root), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ root: state.root, stem }),
      });
      const failed = Object.values(data.files || {})
        .filter((f) => f.state === 'failed');
      if (failed.length) {
        toast(`已删除 ${stem}，但 ${failed.length} 个关联文件处理失败`, 'warning');
      } else {
        toast(`已删除 ${stem}（已移入回收站）`, 'success');
      }
      if (data.index && data.index.error) {
        toast('index.tsv 同步失败：' + data.index.error, 'warning');
      }
      modal.hide();
      // 被删的图正打开着：清空编辑区，别留一份改不了的旧字幕
      if (state.currentStem === stem) {
        state.currentStem = '';
        document.getElementById('imagePane').textContent = '';
        document.getElementById('editorPane').innerHTML =
          '<div class="text-muted small p-3">选择左侧文件后显示</div>';
        document.getElementById('imageTitle').textContent = '图片';
        document.getElementById('imageActionsFile').textContent = '';
        document.getElementById('imageActionsDim').textContent = '';
      }
      await loadList();
      syncImageActionButtons();
    } catch (e) {
      toast('删除失败：' + e.message, 'danger');
    }
  };
  modal.show();
}

/** 单张改名：Bootstrap 输入框。Electron 下 window.prompt 返回 null（§6.6），禁用。 */
function openRenameOneModal() {
  const item = currentImageItem();
  if (!item) return;
  const old = item.stem;
  const form = document.createElement('div');
  form.className = 'modal fade';
  form.tabIndex = -1;
  // innerHTML 只放写死字面量骨架（无任何插值），允许；用户数据走下面的 textContent。
  form.innerHTML =
    '<div class="modal-dialog modal-dialog-centered"><div class="modal-content">' +
    '<div class="modal-header py-2"><h6 class="modal-title">重命名</h6>' +
    '<button type="button" class="btn-close ms-auto" data-bs-dismiss="modal"></button></div>' +
    '<div class="modal-body py-2">' +
    '<label class="form-label small mb-1">新文件名（不含扩展名；字幕、备份、历史一起改名）</label>' +
    '<input type="text" class="form-control form-control-sm" spellcheck="false">' +
    '</div><div class="modal-footer py-1">' +
    '<button class="btn btn-sm btn-outline-secondary" data-bs-dismiss="modal">取消</button>' +
    '<button class="btn btn-sm btn-primary">改名</button></div></div></div>';
  const input = form.querySelector('input');
  const okBtn = form.querySelector('.btn-primary');
  document.body.append(form);
  const modal = new bootstrap.Modal(form);
  form.addEventListener('hidden.bs.modal', () => form.remove());
  const doRename = async () => {
    const next = input.value.trim();
    if (!next || next === old) { modal.hide(); return; }
    try {
      const data = await api('/image/rename?root=' + encodeURIComponent(state.root), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ root: state.root, stem: old, new_stem: next }),
      });
      toast(`已改名为 ${data.new}`, 'success');
      if (data.index && data.index.error) {
        toast('index.tsv 同步失败：' + data.index.error, 'warning');
      }
      modal.hide();
      state.currentStem = data.new;
      await loadList();
      await selectFile(data.new);
      syncImageActionButtons();
    } catch (e) {
      toast('改名失败：' + e.message, 'danger');
    }
  };
  okBtn.onclick = doRename;
  input.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') doRename(); });
  modal.show();
  input.focus();
}

/* ------------------------- 批量改名 ------------------------- */

let renamePlan = null;   // 最近一次预览的计划，应用时原样回传

/** 请求预览并把计划渲染进表格。预览不改盘（服务端纯计算）。 */
async function computeRenamePreview() {
  const rule = document.getElementById('renameRule').value;
  const prefix = document.getElementById('renamePrefix').value.trim();
  const start = document.getElementById('renameStart').value || '1';
  const pad = document.getElementById('renamePad').value || '4';
  const filtered = document.getElementById('renameFiltered').checked;
  const params = new URLSearchParams({
    root: state.root, rule, prefix, start, pad,
    scope: filtered ? 'filtered' : 'all',
  });
  if (filtered) {
    const stems = visibleItems().map((i) => i.stem);
    if (!stems.length) {
      toast('当前过滤结果为空，没有可改名的条目', 'warning');
      return;
    }
    params.set('stems', stems.join(','));
  }
  const hint = document.getElementById('renamePlanHint');
  hint.textContent = '';
  hint.classList.remove('text-danger');
  let data;
  try {
    data = await api('/images/rename-plan?' + params.toString());
  } catch (e) {
    hint.textContent = '计算失败：' + e.message;
    hint.classList.add('text-danger');
    return;
  }
  renamePlan = data.plan;

  const body = document.getElementById('renamePlanBody');
  body.textContent = '';
  let conflicts = 0, changed = 0;
  for (const p of data.plan) {
    const tr = document.createElement('tr');
    const tdOld = document.createElement('td');
    tdOld.textContent = p.old_stem;
    const tdArrow = document.createElement('td');
    tdArrow.textContent = '→';
    const tdNew = document.createElement('td');
    tdNew.textContent = p.new_stem;
    const tdMark = document.createElement('td');
    if (p.old_stem === p.new_stem) {
      tdMark.textContent = '不变';
      tdMark.className = 'text-muted';
    } else {
      changed += 1;
      if (p.conflict) {
        conflicts += 1;
        tr.className = 'rename-conflict';
        tdMark.textContent = p.conflict;
        tdMark.className = 'text-danger small';
      }
    }
    tr.append(tdOld, tdArrow, tdNew, tdMark);
    body.append(tr);
  }
  document.getElementById('renamePlanBox').hidden = false;
  document.getElementById('btnRenameApply').disabled = !changed;
  hint.textContent = data.plan.length
    ? `共 ${data.plan.length} 条，其中 ${changed} 条会改名` +
      (conflicts ? `，${conflicts} 条冲突将被跳过` : '')
    : '没有条目';
}

/** 应用计划：回传预览时的 plan；执行前服务端会逐条重校验磁盘现状。 */
async function applyRenamePlan() {
  if (!renamePlan || !renamePlan.length) return;
  const n = renamePlan.filter((p) => !p.conflict && p.old_stem !== p.new_stem).length;
  if (!confirm(`将重命名 ${n} 个条目（字幕、备份、历史一起改）。继续吗？`)) return;
  const btn = document.getElementById('btnRenameApply');
  btn.disabled = true;
  try {
    const data = await api('/images/rename-apply?root=' + encodeURIComponent(state.root), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ root: state.root, plan: renamePlan }),
    });
    toast(`改名完成：成功 ${data.ok.length}，跳过 ${data.skipped.length}，失败 ${data.failed.length}`,
          data.failed.length ? 'warning' : 'success');
    for (const f of data.failed) toast(`${f.old} → ${f.new}：${f.error}`, 'danger');
    if (data.index && data.index.error) {
      toast('index.tsv 同步失败：' + data.index.error, 'warning');
    }
    if (data.ok.length && data.hint) toast(data.hint, 'info');
    bootstrap.Modal.getInstance(document.getElementById('renameModal')).hide();
    renamePlan = null;
    await loadList();
    // 当前打开的图可能也改了名：跟到新 stem，别把编辑区留在一个不存在的文件上
    if (state.currentStem) {
      const moved = data.ok.find((r) => r.old === state.currentStem);
      if (moved) {
        state.currentStem = moved.new;
        await selectFile(moved.new);
      }
    }
    syncImageActionButtons();
  } catch (e) {
    toast('应用失败：' + e.message, 'danger');
    btn.disabled = false;
  }
}

function openRenameModal() {
  if (!state.root) {
    toast('请先在「设置」里选择数据集目录', 'warning');
    return;
  }
  // 打开时按「是否正处于过滤」给作用域提示，用户才知道计划会覆盖多少条
  const hint = document.getElementById('renameScopeHint');
  const filtered = visibleItems().length !== state.items.length;
  hint.textContent = filtered
    ? `当前列表 ${state.items.length} 条中 ${visibleItems().length} 条在过滤结果里`
    : `共 ${state.items.length} 条`;
  renamePlan = null;
  document.getElementById('renamePlanBox').hidden = true;
  document.getElementById('renamePlanHint').textContent = '';
  bootstrap.Modal.getOrCreateInstance(document.getElementById('renameModal')).show();
}

function wireImageManagement() {
  const uploadInput = document.getElementById('uploadInput');

  // 「自动编号」是 index.html 里的常驻控件。勾选状态记在 localStorage：
  // 会上传的多半是 ComfyUI 生成的 ComfyUI_temp_* 临时名，那些名字不该进数据集，
  // 所以大多数人会一直勾着——每次重新勾一遍是没必要的摩擦。
  const autoCb = document.getElementById('uploadAutoName');
  try {
    if (localStorage.getItem('captionEditor.uploadAutoName') === '1') {
      autoCb.checked = true;
    }
  } catch {
    // 隐私模式忽略，用默认值（不勾）
  }
  autoCb.addEventListener('change', () => {
    try {
      localStorage.setItem('captionEditor.uploadAutoName', autoCb.checked ? '1' : '0');
    } catch {
      // 隐私模式忽略，不影响本次上传
    }
  });

  document.getElementById('btnUpload').onclick = () => uploadInput.click();
  uploadInput.addEventListener('change', async () => {
    const files = Array.from(uploadInput.files || []);
    uploadInput.value = '';   // 清掉，允许再次选同一批文件
    await uploadFiles(files);
    syncImageActionButtons();
  });

  document.getElementById('btnRenameBatch').onclick = openRenameModal;
  document.getElementById('btnRenamePreview').onclick = computeRenamePreview;
  document.getElementById('btnRenameApply').onclick = applyRenamePlan;

  document.getElementById('btnDeleteOne').onclick = openDeleteModal;
  document.getElementById('btnRenameOne').onclick = openRenameOneModal;
  document.getElementById('btnLocateCurrent').onclick = locateCurrentInList;
  document.getElementById('btnReviewMark').onclick = toggleReview;
}
