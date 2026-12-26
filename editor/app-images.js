/* app-images.js —— 从 editor/app.js 拆出（542 行）。

所有 editor/*.js 都是普通 <script>，共享全局作用域，按 tests/script_order.js
的顺序加载。**跨文件调用是隐式的**：函数声明挂在全局对象上，写错名字或漏搬
只有运行时才 undefined。改完跑 tests/run_all.py（含 check_globals.js）。

拆分只按功能块移动，代码一个字符没改。原文件的分块标题保留在下面。
*/

/* ------------------------------------------------------------------ */
/* 工作流加工（调用本机 ComfyUI 的 API 格式工作流）                      */
/*                                                                     */
/* 三段式：run 只产出暂存 → 弹窗预览 → apply 才动磁盘。                 */
/* 推理要 60–90 秒（8 GB 卡、9 步），期间按钮禁用并显示「加工中…」。      */
/* **不做进度条**：ComfyUI 不给中间进度，要做就得订阅它的 WebSocket，    */
/* 复杂度远超收益；用户看到的是一个明确的等待态，不是假装有进度。        */
/* ------------------------------------------------------------------ */

let washState = null;   // {token, stem, origSize, newSize} —— 当前预览对应的暂存

/** 工具栏下拉框当前选中的工作流 id。目录未加载时为空串，后端回退到配置值。 */
function currentWashWorkflow() {
  const el = document.getElementById('washWorkflowSelect');
  return el ? String(el.value || '') : '';
}

/** 工具栏切换工作流：立即落盘（与翻译引擎同一先例），不等「保存设置」。 */
async function persistWashWorkflow(workflow) {
  const id = String(workflow || '');
  if (!id) return;
  try {
    const out = await api('/config', {
      method: 'POST',
      body: JSON.stringify({ comfy_wash_workflow: id }),
    });
    if (out && out.config) {
      state.config = out.config;
      applyWashFields(out.config);
    }
  } catch (e) {
    toast(`切换加工工作流失败：${e.message}`, 'danger');
    // 落盘失败就把界面拉回服务端的真实状态，避免下拉框显示一个没生效的选择。
    if (state.config) applyWashFields(state.config);
  }
}

/** 工作流加工：跑一次推理，成功后弹预览。 */
async function washCurrent() {
  if (!state.currentStem) { toast('先选一个文件', 'warning'); return; }

  // 未保存草稿先拦一次。换图本身不丢草稿，但换完再改字幕容易把两份改动
  // 搅在一起，让用户先处理干净更安全。
  // 注意 state.unsaved 是 Set<stem>（见 app-core.js 的 state 定义），
  // 不是布尔值 —— 写成 if (state.unsaved) 会永远为真（空 Set 也是真值）。
  if (state.unsaved.has(state.currentStem)) {
    toast('当前文件有未保存的改动，请先保存再加工图片', 'warning');
    return;
  }

  // 局部编辑不是一次固定推理：先让用户画区域、填指令。
  if (currentWashWorkflow() === 'localedit') {
    openLocalEditModal();
    return;
  }

  const btn = document.getElementById('btnWash');
  const origText = btn ? btn.textContent : '';
  if (btn) { btn.disabled = true; btn.textContent = '加工中…'; }
  try {
    const data = await api('/wash/run', {
      method: 'POST',
      body: JSON.stringify({
        root: state.root,
        stem: state.currentStem,
        // 显式带选择：切换下拉框的落盘请求可能还没回来，不能靠配置先更新。
        workflow: currentWashWorkflow(),
      }),
    });
    washState = {
      token: data.token,
      stem: data.stem || state.currentStem,
      origSize: data.orig_size || null,
      newSize: data.new_size || null,
    };
    openWashModal(data);
    if (data.released_localmt) {
      toast('本地翻译模型已卸载（加工需要显存），下次翻译会自动重新加载', 'info');
      if (typeof refreshLocalmtStatus === 'function') refreshLocalmtStatus();
    }
  } catch (e) {
    toast(`工作流加工失败：${e.message}`, 'danger');
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = origText; }
  }
}

function fmtDim(size) {
  return Array.isArray(size) && size.length === 2 && size[0] > 0
    ? `${size[0]}×${size[1]}` : '—';
}

/** 填并打开预览弹窗。结果图地址来自服务端暂存，不是 ComfyUI 的 /view。 */
function openWashModal(data) {
  const origImg = document.getElementById('washOrigImg');
  const newImg = document.getElementById('washNewImg');
  // 原图的 URL 形状必须与 renderImage 一致（参数名是 name 而非 stem）。
  // 加时间戳绕缓存：替换后同一个 URL 的内容会变。
  const item = (state.items || []).find(it => it.stem === washState.stem);
  if (origImg && item) {
    origImg.src = `${API}/image?root=${encodeURIComponent(state.root)}` +
      `&name=${encodeURIComponent(item.image)}&v=${Date.now()}`;
  }
  if (newImg) newImg.src = data.preview_url || '';

  document.getElementById('washOrigDim').textContent = fmtDim(washState.origSize);
  document.getElementById('washNewDim').textContent = fmtDim(washState.newSize);
  const wfLabel = data.workflow_label || '工作流加工';
  document.getElementById('washJobLabel').textContent = data.template
    ? `${wfLabel}（${String(data.template).replace(/\.api\.json$|\.json$/i, '')}）`
    : wfLabel;

  const note = document.getElementById('washSizeNote');
  const changed = washState.origSize && washState.newSize &&
    (washState.origSize[0] !== washState.newSize[0] ||
     washState.origSize[1] !== washState.newSize[1]);
  if (changed) {
    note.className = 'small mt-2 text-warning-emphasis';
    note.textContent = `⚠ 尺寸变了：${fmtDim(washState.origSize)} → ${fmtDim(washState.newSize)}` +
      '（Qwen 工作流按 1024 像素预算重算输出，不是错误）';
  } else {
    note.className = 'small mt-2 text-success';
    note.textContent = '尺寸与原图一致';
  }
  document.getElementById('washFooterNote').textContent = '';
  const apply = document.getElementById('btnWashApply');
  const discard = document.getElementById('btnWashDiscard');
  if (apply) apply.disabled = false;
  if (discard) discard.disabled = false;

  bootstrap.Modal.getOrCreateInstance(document.getElementById('washModal')).show();
}

/** 用户点「替换原图」：落地 + 刷新界面（后端已顺带清审阅标记）。 */
async function applyWash() {
  if (!washState) return;
  const apply = document.getElementById('btnWashApply');
  const discard = document.getElementById('btnWashDiscard');
  if (apply) apply.disabled = true;
  if (discard) discard.disabled = true;
  document.getElementById('washFooterNote').textContent = '写入中…';
  try {
    const data = await api('/wash/apply', {
      method: 'POST',
      body: JSON.stringify({ root: state.root, stem: washState.stem, token: washState.token }),
    });
    const stem = washState.stem;
    washState = null;                       // 先清，避免 hidden 事件又去 discard
    bootstrap.Modal.getOrCreateInstance(document.getElementById('washModal')).hide();

    // 索引结果如实说出来：没更新（旧 md5 对不上）也是有用信息，
    // 静默过去会让人以为索引已经同步了。
    const idx = data.index;
    let msg = '已替换原图，原图归档到 original/';
    if (idx && idx.error) msg += `；索引同步失败：${idx.error}`;
    else if (idx && idx.updated) msg += '；index.tsv 已更新';
    else if (idx && idx.reason) msg += `；index.tsv 未改动（${idx.reason}）`;
    if (data.reviewed_cleared) msg += '；审阅标记已清除';
    toast(msg, 'success');

    await refreshImageAndList(stem);
  } catch (e) {
    document.getElementById('washFooterNote').textContent = '';
    if (apply) apply.disabled = false;
    if (discard) discard.disabled = false;
    toast(`替换失败：${e.message}`, 'danger');
  }
}

/** 放弃这次结果。删除失败不打断用户——用户已经明确不要了。 */
async function discardWash() {
  const token = washState && washState.token;
  washState = null;
  const modalEl = document.getElementById('washModal');
  if (modalEl && modalEl.classList.contains('show')) {
    bootstrap.Modal.getOrCreateInstance(modalEl).hide();
  }
  if (!token) return;
  try {
    await api('/wash/discard', { method: 'POST', body: JSON.stringify({ token }) });
  } catch (e) {
    // 删不掉只是留个文件，下次加工会被清；不值得再弹错误打断用户。
    console.warn('discard staging failed:', e.message);
  }
}

/** 替换后刷新：当前图与清单。缩略图 URL 没变，不刷新会继续显示旧图。
 *
 * 不复用 loadList()：它先把列表清成「加载中…」再重建，替换完闪一下很难看。
 * 这里原地更新 items 后调 renderFileList() 重渲（不打「加载中」）。
 * 缩略图会重新生成：缓存键含 mtime+size，替换后自然失效。
 */
async function refreshImageAndList(stem) {
  let ok = false;
  try {
    const data = await api(`/list?root=${encodeURIComponent(state.root)}`);
    if (data && Array.isArray(data.items)) {
      state.items = data.items;
      const stats = data.stats || {};
      const fc = document.getElementById('fileCount');
      if (fc && stats.total) fc.textContent = `${stats.captioned}/${stats.total} 已标注`;
      if (typeof renderFileList === 'function') renderFileList();
      const cur = state.items.find(it => it.stem === state.currentStem);
      if (cur && typeof renderImage === 'function') renderImage(cur);
    }
    ok = true;
  } catch (e) { /* 清单刷新失败不盖住成功提示，由调用方决定是否提示 */ }
  if (typeof syncReviewButton === 'function') syncReviewButton();
  return ok;
}

function wireWash() {
  const btn = document.getElementById('btnWash');
  if (btn) btn.onclick = washCurrent;
  // 工具栏直接切换工作流：change 即落盘，用户不必先进设置。
  const sel = document.getElementById('washWorkflowSelect');
  if (sel) sel.onchange = () => persistWashWorkflow(sel.value);
  const apply = document.getElementById('btnWashApply');
  if (apply) apply.onclick = applyWash;
  const discard = document.getElementById('btnWashDiscard');
  if (discard) discard.onclick = discardWash;
  // 用 × / 点遮罩关窗时也要清暂存，否则会一直挂到下次 run。
  const modalEl = document.getElementById('washModal');
  if (modalEl) {
    modalEl.addEventListener('hidden.bs.modal', () => {
      if (washState) discardWash();
    });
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
    if (/模型|gguf|显存|model|mmproj|CUDA|memory/i.test(String(e.message || ''))) {
      toast('如需下载或更换本地模型，可打开「设置 › 模型准备」', 'info');
    }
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
  const convert = document.getElementById('btnConvertOne');
  if (convert) convert.disabled = !has;
  syncReviewButton();
  syncFindSimilarButton();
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
  // 当前图可能被刚改的状态筛掉（未审视图里标已审、已审视图里取消）。
  // 行消失是正确行为，但必须说明原因，否则看起来像文件被删了。
  const hiddenByFilter =
    (state.reviewFilter === 'unreviewed' && next)
    || (state.reviewFilter === 'reviewed' && !next);
  if (hiddenByFilter) {
    toast(next ? '已标记已审，列表已按筛选隐藏' : '已取消已审，列表已按筛选隐藏', 'info');
  }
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

  // 相似度筛选也可能把当前图藏起来（重复组模式里当前图可能不在任何组）。
  // 先关掉，否则下面遍历 DOM 时那一行根本不存在。
  if (normalizeSimilarityMode(state.simMode) !== 'off') setSimilarityMode('off');

  // 审阅筛选也可能把当前图藏起来。先恢复「全部」，否则下面遍历 DOM 时
  // 那一行根本不存在——和搜索过滤是同一类问题。
  if (state.reviewFilter !== 'all') setReviewFilter('all');

  // 清过滤：四个 search 字段 + 搜索框 + 作废在途请求，然后重渲染完整列表。
  // 走 setFileQuery 是为了和搜索框共用同一条路径（含清空勾选）。
  if (state.fileQuery.trim()) {
    const box = document.getElementById('fileSearch');
    if (box) box.value = '';
    setFileQuery('', { schedule: false });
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

/* ------------------------- 批量删除（多选） ------------------------- */

let batchDeletePlan = null;   // 最近一次 delete-plan，应用时只提交其中存在的条目

/** 当前可见条目里被勾选的那些，保持列表顺序。
 *
 * 只算 visibleItems()：搜索 / 筛选后隐藏的条目即使还在 state.selected 里，
 * 也不会被批量操作带走。
 */
function selectedVisibleItems() {
  const picked = state.selected || new Set();
  return visibleItems().filter((it) => picked.has(it.stem));
}

/** 一行/一格的勾选框。点它只改选择，不冒泡触发行点击（selectFile）。 */
function makeFileSelectCheckbox(item) {
  const cb = document.createElement('input');
  cb.type = 'checkbox';
  cb.className = 'file-select' + (state.thumbMode ? ' thumb' : '');
  cb.checked = !!(state.selected && state.selected.has(item.stem));
  cb.title = '勾选用于批量操作（删除 / 转换）';
  cb.setAttribute('aria-label', `勾选 ${item.stem}`);
  cb.onclick = (ev) => { ev.stopPropagation(); };
  cb.onchange = () => toggleFileSelection(item.stem, cb.checked);
  return cb;
}

function toggleFileSelection(stem, checked) {
  if (!state.selected) state.selected = new Set();
  if (checked) state.selected.add(stem);
  else state.selected.delete(stem);
  syncSelectionUI();
}

/** 全选框只作用于当前 visibleItems()，不碰被过滤掉的条目。 */
function selectAllVisible(checked) {
  if (!state.selected) state.selected = new Set();
  for (const it of visibleItems()) {
    if (checked) state.selected.add(it.stem);
    else state.selected.delete(it.stem);
  }
  renderFileList();   // 让每行复选框跟着变；renderFileList 末尾会 syncSelectionUI
}

/** 清空勾选。换数据集、改搜索词、批量操作收尾都走这里。 */
function clearFileSelection() {
  if (state.selected) state.selected.clear();
  document.querySelectorAll('#fileList input.file-select').forEach((cb) => {
    cb.checked = false;
  });
  syncSelectionUI();
}

/** 全选框的 checked / indeterminate 与批量操作按钮的计数。 */
function syncSelectionUI() {
  const items = visibleItems();
  const picked = state.selected || new Set();
  const n = items.reduce((acc, it) => acc + (picked.has(it.stem) ? 1 : 0), 0);

  const all = document.getElementById('checkAllFiles');
  if (all) {
    all.disabled = items.length === 0;
    all.checked = items.length > 0 && n === items.length;
    all.indeterminate = n > 0 && n < items.length;
  }
  const btn = document.getElementById('btnBatchDelete');
  if (btn) {
    btn.disabled = n === 0;
    btn.textContent = n ? `批量删除 (${n})` : '批量删除';
  }
  if (typeof syncConvertBatchButton === 'function') syncConvertBatchButton();
}

/** 从预览结果里挑出真正要提交的 stem：去重、跳过不存在项。 */
function stemsToDelete(items, missing) {
  const skip = new Set(missing || []);
  const out = [], seen = new Set();
  for (const it of items || []) {
    const stem = it && it.stem ? String(it.stem) : '';
    if (!stem || it.exists === false || skip.has(stem) || seen.has(stem)) continue;
    seen.add(stem);
    out.push(stem);
  }
  return out;
}

/** 第一次请求：只读预览。确认框里列前 10 个，missing 单独显示且不提交。 */
async function openBatchDelete() {
  if (!state.root) {
    toast('请先在「设置」里选择数据集目录', 'warning');
    return;
  }
  const stems = selectedVisibleItems().map((it) => it.stem);
  if (!stems.length) {
    toast('先勾选要删除的图片', 'warning');
    return;
  }
  batchDeletePlan = null;
  const btn = document.getElementById('btnBatchDelete');
  btn.disabled = true;
  btn.textContent = '检查中…';
  try {
    const data = await api('/images/delete-plan', {
      method: 'POST',
      body: JSON.stringify({ root: state.root, stems }),
    });
    batchDeletePlan = { items: data.items || [], missing: data.missing || [] };
    renderBatchDeleteModal();
    bootstrap.Modal.getOrCreateInstance(
      document.getElementById('batchDeleteModal')).show();
  } catch (e) {
    toast('删除预览失败：' + e.message, 'danger');
  } finally {
    syncSelectionUI();
  }
}

function renderBatchDeleteModal() {
  const items = batchDeletePlan ? batchDeletePlan.items : [];
  const missing = batchDeletePlan ? batchDeletePlan.missing : [];
  const targets = stemsToDelete(items, missing);

  document.getElementById('batchDeleteSummary').textContent =
    `将删除 ${targets.length} 张图片（移入回收站，可从回收站恢复）`;

  const list = document.getElementById('batchDeleteList');
  list.textContent = '';
  for (const stem of targets.slice(0, 10)) {
    const li = document.createElement('li');
    li.textContent = stem;
    list.append(li);
  }
  if (targets.length > 10) {
    const li = document.createElement('li');
    li.textContent = `… 其余 ${targets.length - 10} 张`;
    list.append(li);
  }

  const miss = document.getElementById('batchDeleteMissing');
  miss.textContent = missing.length
    ? `以下 ${missing.length} 张已不存在，将跳过：` +
      missing.slice(0, 10).join('、') + (missing.length > 10 ? ' …' : '')
    : '';

  const confirm = document.getElementById('btnBatchDeleteConfirm');
  confirm.disabled = targets.length === 0;
  confirm.textContent = '移入回收站';
  confirm.onclick = applyBatchDelete;
}

/** 确认后按每批 10 个顺序执行。一批失败只把这一批记失败，后面的照常跑。 */
async function applyBatchDelete() {
  if (!batchDeletePlan) return;
  const targets = stemsToDelete(batchDeletePlan.items, batchDeletePlan.missing);
  if (!targets.length) {
    toast('没有可删除的图片', 'warning');
    return;
  }
  const total = targets.length;
  const modalEl = document.getElementById('batchDeleteModal');
  const confirm = document.getElementById('btnBatchDeleteConfirm');
  confirm.disabled = true;
  // 一次批量删除可能分成多个 chunk 请求；共用一个批次号，
  // 撤销按钮才能一次把整批搬回来。
  const batchId = 'b' + Date.now().toString(36) + '-'
    + Math.random().toString(36).slice(2, 10);

  const deleted = [], failed = [], partial = [];
  let indexError = '', reviewError = '';

  try {
    for (let i = 0; i < total; i += 10) {
      const chunk = targets.slice(i, i + 10);
      confirm.textContent = `删除中 ${Math.min(i + chunk.length, total)}/${total}…`;
      let data;
      try {
        data = await api('/images/delete-apply', {
          method: 'POST',
          body: JSON.stringify({ root: state.root, stems: chunk, batch_id: batchId }),
        });
      } catch (e) {
        // 这一批没成功：整批记失败，绝不把剩下的当成已删除。
        failed.push(...chunk);
        continue;
      }
      for (const r of data.results || []) {
        if (!r || !r.stem) continue;
        if (r.state === 'deleted') deleted.push(r.stem);
        else if (r.state === 'partial') {
          deleted.push(r.stem);
          partial.push(r);
        } else if (r.state === 'failed') failed.push(r.stem);
      }
      if (data.index && data.index.error) indexError = data.index.error;
      if (data.review_error) reviewError = data.review_error;
    }

    const skipped = Math.max(0, total - deleted.length - failed.length);
    let msg = `批量删除完成：成功 ${deleted.length}，失败 ${failed.length}`;
    if (skipped) msg += `，跳过 ${skipped}`;
    if (partial.length) msg += `（${partial.length} 张有伴生文件未删净）`;
    if (deleted.length) msg += ' · Ctrl+Z 可撤销';
    toast(msg, failed.length || partial.length ? 'warning' : 'success');
    if (failed.length) console.warn('批量删除失败明细', failed);
    if (partial.length) console.warn('批量删除部分完成明细', partial);
    if (indexError) toast('index.tsv 同步失败：' + indexError, 'warning');
    if (reviewError) toast('审阅标记清除失败：' + reviewError, 'warning');

    const modal = bootstrap.Modal.getInstance(modalEl);
    if (modal) modal.hide();
    batchDeletePlan = null;
    clearFileSelection();
    // 真正删掉的条目才可撤销；快照在服务端按 batchId 保存。
    if (deleted.length) {
      pushUndoEntry({
        kind: 'delete',
        batchId,
        root: state.root,
        stems: deleted.slice(),
        label: `批量删除 ${deleted.length} 张图片`,
      });
    }
    // 只清「真的被删掉的那张」。传 state.currentStem 本身会让函数恒真，
    // 把一张没勾选的当前图也清空——批量删别的图时编辑区不该受影响。
    if (deleted.includes(state.currentStem)) clearEditorForDeleted(state.currentStem);
    await loadList();
    syncImageActionButtons();
  } finally {
    confirm.disabled = false;
    confirm.textContent = '移入回收站';
    syncSelectionUI();
  }
}

/** 被删的图正打开着：清空编辑区，别留一份改不了的旧字幕。单张/批量共用。 */
function clearEditorForDeleted(stem) {
  if (!stem || state.currentStem !== stem) return false;
  state.currentStem = '';
  document.getElementById('imagePane').textContent = '';
  document.getElementById('editorPane').innerHTML =
    '<div class="text-muted small p-3">选择左侧文件后显示</div>';
  document.getElementById('imageTitle').textContent = '图片';
  document.getElementById('imageActionsFile').textContent = '';
  document.getElementById('imageActionsDim').textContent = '';
  return true;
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
      clearEditorForDeleted(stem);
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

/* --------------------- 触发词批量前置 --------------------- */

let triggerPlan = null;   // 最近一次预览；执行时只回传触发词，服务端会重算分类

async function computeTriggerPreview() {
  const raw = document.getElementById('triggerInput').value;
  const hint = document.getElementById('triggerPlanHint');
  const box = document.getElementById('triggerPlanBox');
  hint.textContent = '';
  hint.classList.remove('text-danger');
  box.hidden = true;
  const words = [...new Set(raw.split(/[\n,]+/).map((w) => w.trim()).filter(Boolean))];
  if (!words.length) {
    hint.textContent = '先填触发词（逗号分隔）。';
    return;
  }
  let data;
  try {
    data = await api('/triggers/plan?root=' + encodeURIComponent(state.root)
      + '&triggers=' + encodeURIComponent(words.join(', ')));
  } catch (e) {
    hint.textContent = '计算失败：' + e.message;
    hint.classList.add('text-danger');
    return;
  }
  triggerPlan = { triggers: data.triggers };

  // 一次预览同时给前置与移除两个方向；文件每张只读一遍
  const pre = data.prepend || {}, rem = data.remove || {};
  const mod = (pre.modified || []).length;
  const skip = (pre.skipped || []).length;
  const miss = (pre.missing || []).length;
  const errs = (pre.errors || []).length;
  const matched = (rem.matched || []).length;
  document.getElementById('triggerPlanSummary').textContent =
    `前置：将修改 ${mod} 张，跳过 ${skip} 张（开头已含），无字幕 ${miss} 张`
    + `；移除：可移除 ${matched} 张`
    + (errs ? `；读取失败 ${errs} 张` : '');
  document.getElementById('btnTriggerApply').disabled = mod === 0;
  document.getElementById('btnTriggerRemove').disabled = matched === 0;
  box.hidden = false;
  hint.textContent = (mod || matched)
    ? '两个方向都会给每张先做首次备份并记一条版本历史，可逐张还原。'
    : '没有可操作的字幕。';
}

async function applyTriggers() {
  // 防抖窗口内点击（或输入法上屏又触发了 input）：triggerPlan 可能只剩计时器、
  // 触发词还没带回来，但旧预览还挂在屏上——现场重算一次再执行，
  // 绝不把 undefined 的 triggers 发给服务端（实测会得到 400 缺少触发词）。
  if (!triggerPlan || !Array.isArray(triggerPlan.triggers) || !triggerPlan.triggers.length) {
    await computeTriggerPreview();
    if (!triggerPlan || !Array.isArray(triggerPlan.triggers) || !triggerPlan.triggers.length) {
      toast('预览还没算出来：请确认触发词已填写', 'warning');
      return;
    }
  }
  // 未保存草稿保护：执行成功后会重载当前文件，草稿会被磁盘内容覆盖
  if (state.unsaved && state.unsaved.size) {
    toast('当前文件有未保存的改动：请先保存或撤销，再执行批量前置', 'warning');
    return;
  }
  const btn = document.getElementById('btnTriggerApply');
  btn.disabled = true;
  try {
    const data = await api('/triggers/apply', {
      method: 'POST',
      body: JSON.stringify({ root: state.root, triggers: triggerPlan.triggers }),
    });
    const failN = (data.failed || []).length;
    toast(`已前置 ${data.modified.length} 张，跳过 ${data.skipped.length} 张`
      + (failN ? `，失败 ${failN} 张（明细见控制台）` : ''),
      failN ? 'warning' : 'success');
    if (failN) console.warn('触发词前置失败明细', data.failed);
    await finishTriggerAction();
  } catch (e) {
    toast('批量前置失败：' + e.message, 'danger');
  } finally {
    btn.disabled = false;
  }
}

/** 批量前置 / 移除共用的收尾：关弹窗、重载列表与当前文件。 */
async function finishTriggerAction() {
  const modal = bootstrap.Modal.getInstance(document.getElementById('triggerModal'));
  if (modal) modal.hide();
  await loadList();
  if (state.currentStem) await selectFile(state.currentStem);
}

/** 批量移除：前置的逆操作。打错触发词时只填错词即可单独收回。 */
async function applyTriggerRemove() {
  // 与前置同一道防抖窗口防护：执行前现场补算，绝不发空 triggers
  if (!triggerPlan || !Array.isArray(triggerPlan.triggers) || !triggerPlan.triggers.length) {
    await computeTriggerPreview();
    if (!triggerPlan || !Array.isArray(triggerPlan.triggers) || !triggerPlan.triggers.length) {
      toast('预览还没算出来：请确认触发词已填写', 'warning');
      return;
    }
  }
  if (state.unsaved && state.unsaved.size) {
    toast('当前文件有未保存的改动：请先保存或撤销，再执行批量移除', 'warning');
    return;
  }
  const n = (await api('/triggers/plan?root=' + encodeURIComponent(state.root)
    + '&triggers=' + encodeURIComponent(triggerPlan.triggers.join(', '))));
  const cnt = ((n.remove || {}).matched || []).length;
  if (!cnt) { toast('没有可移除的字幕', 'warning'); return; }
  if (!confirm(`将从 ${cnt} 张字幕的开头移除这批触发词（每张有首次备份与版本历史）。继续吗？`)) return;
  const btn = document.getElementById('btnTriggerRemove');
  btn.disabled = true;
  try {
    const data = await api('/triggers/remove', {
      method: 'POST',
      body: JSON.stringify({ root: state.root, triggers: triggerPlan.triggers }),
    });
    const failN = (data.failed || []).length;
    toast(`已从 ${data.modified.length} 张移除`
      + (failN ? `，失败 ${failN} 张（明细见控制台）` : ''),
      failN ? 'warning' : 'success');
    if (failN) console.warn('触发词移除失败明细', data.failed);
    await finishTriggerAction();
  } catch (e) {
    toast('批量移除失败：' + e.message, 'danger');
  } finally {
    btn.disabled = false;
  }
}

/* ------------------------- 批量改名 ------------------------- */

let renamePlan = null;   // 最近一次预览的计划，应用时原样回传
// true = 本次预览是「左栏拖拽后的按顺序换号」。此时隐藏规则行（顺序已定），
// 关窗要回滚列表顺序，应用后也不能让改名弹窗关掉时把顺序又拉回服务器值。
let renameReorderMode = false;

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
  renderRenamePlan(data.plan);
}

/**
 * 左栏拖拽落位后的顺序换号预览。
 *
 * 走同一个弹窗（#renameModal）但隐藏规则行：顺序已经由拖动确定，让用户再填
 * 「前缀 / 起始号 / 补零」等于给他一次改坏命名风格的机会，而他要的只是换顺序。
 *
 * 计划由服务端算（rule=reorder），保证与真正执行时的算法同源；拖动过程中
 * 前端只改了 state.items 的顺序，没有任何磁盘动作。
 */
async function openReorderPreview(order) {
  renameReorderMode = true;
  const params = new URLSearchParams({
    root: state.root, rule: 'reorder', order: order.join(','),
  });
  const hint = document.getElementById('renamePlanHint');
  hint.textContent = '按新的列表顺序换号…';
  hint.classList.remove('text-danger');
  document.getElementById('renamePlanBox').hidden = true;
  let data;
  try {
    data = await api('/images/rename-plan?' + params.toString());
  } catch (e) {
    renameReorderMode = false;
    hint.textContent = '计算失败：' + e.message;
    hint.classList.add('text-danger');
    await loadList();          // 顺序退回服务器顺序
    return;
  }
  renderRenamePlan(data.plan);
  document.getElementById('renameRuleRow').hidden = true;
  document.getElementById('renameScopeHint').textContent = '拖动后的新顺序';
  bootstrap.Modal.getOrCreateInstance(document.getElementById('renameModal')).show();
}

/** 把计划渲染进表格（两种入口共用）。 */
function renderRenamePlan(plan) {
  renamePlan = plan;

  const body = document.getElementById('renamePlanBody');
  body.textContent = '';
  let conflicts = 0, changed = 0;
  for (const p of plan) {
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
  const hint = document.getElementById('renamePlanHint');
  hint.textContent = plan.length
    ? `共 ${plan.length} 条，其中 ${changed} 条会改名` +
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
    renameReorderMode = false;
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
  renameReorderMode = false;
  document.getElementById('renameRuleRow').hidden = false;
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

  // 批量删除：全选框只作用于当前可见条目，按钮计数由 syncSelectionUI 维护。
  document.getElementById('checkAllFiles').addEventListener('change', (ev) => {
    selectAllVisible(ev.target.checked);
  });
  document.getElementById('btnBatchDelete').onclick = openBatchDelete;

  // 触发词批量前置。弹窗每次打开清空输入框：触发词不持久化（规格写明）。
  // 预览带 350ms 输入防抖——每敲一个字都扫一遍 177 个字幕太浪费。
  const triggerModalEl = document.getElementById('triggerModal');
  document.getElementById('btnTriggers').onclick = () => {
    if (!state.root) {
      toast('请先在「设置」里选择数据集目录', 'warning');
      return;
    }
    document.getElementById('triggerInput').value = '';
    document.getElementById('triggerPlanHint').textContent = '';
    document.getElementById('triggerPlanBox').hidden = true;
    document.getElementById('btnTriggerApply').disabled = true;
    document.getElementById('btnTriggerRemove').disabled = true;
    triggerPlan = null;
    bootstrap.Modal.getOrCreateInstance(triggerModalEl).show();
  };
  document.getElementById('triggerInput').addEventListener('input', () => {
    clearTimeout(triggerPlan && triggerPlan.__t);
    // 输入一变，旧预览立即作废：按钮禁用，等新预览落地再亮。
    // 不做这一步的话，350ms 窗口内点应用会拿丢掉的 triggers 去 400（实测踩过）。
    document.getElementById('btnTriggerApply').disabled = true;
    const t = setTimeout(computeTriggerPreview, 350);
    triggerPlan = { __t: t };
  });
  document.getElementById('btnTriggerApply').onclick = applyTriggers;
  document.getElementById('btnTriggerRemove').onclick = applyTriggerRemove;
  if (triggerModalEl) triggerModalEl.addEventListener('shown.bs.modal', () => {
    document.getElementById('triggerInput').focus();
  });
  document.getElementById('btnRenamePreview').onclick = computeRenamePreview;
  document.getElementById('btnRenameApply').onclick = applyRenamePlan;

  // 关窗复位：规则行要恢复（下次从「批量改名」按钮进来还要能填规则），
  // 若这次是拖拽入口进来的，顺序回到服务器值——拖动只改了内存里的顺序，
  // 用户取消就意味着放弃，不能让列表留在一个磁盘上并不存在的顺序。
  const renameModalEl = document.getElementById('renameModal');
  if (renameModalEl) {
    renameModalEl.addEventListener('hidden.bs.modal', async () => {
      const wasReorder = renameReorderMode;
      document.getElementById('renameRuleRow').hidden = false;
      document.getElementById('renameScopeHint').textContent = '';
      renameReorderMode = false;
      if (wasReorder && state.root) await loadList();
    });
  }

  document.getElementById('btnDeleteOne').onclick = openDeleteModal;
  document.getElementById('btnRenameOne').onclick = openRenameOneModal;
  document.getElementById('btnLocateCurrent').onclick = locateCurrentInList;
  document.getElementById('btnReviewMark').onclick = toggleReview;
  wireWash();
  if (typeof wireLocalEdit === 'function') wireLocalEdit();
  if (typeof wireImageConversion === 'function') wireImageConversion();
}
