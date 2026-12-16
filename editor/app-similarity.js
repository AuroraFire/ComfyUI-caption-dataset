/* app-similarity.js —— 图像相似度筛选（与当前图相似 / 重复组）
 *
 * 纯逻辑在 core.js（normalizeSimilarityMode / similarityFilterAndSort /
 * duplicateOrderedItems / duplicateKeepPlan / similarityStatusText）；这里只管：
 *   - 左栏控件与图卡片「找相似」按钮
 *   - 触发后台索引构建并轮询进度
 *   - 取分数（相似模式）/ 分组（重复组模式）并驱动 renderFileList
 *
 * 索引在服务端按数据集缓存；这里只认「已保存」的阈值/排序（localStorage），
 * 模式与锁定参照每次打开页面都从关闭开始，不把旧参照带进新会话。
 */

let similarityPollTimer = null;
let similarityGroupsTimer = null;
let similarityGroupsSeq = 0;

/** 数据集切换时把相似度视图整个复位（模式/数据/轮询/勾选）。 */
function resetSimilarityState() {
  stopSimilarityPoll();
  clearTimeout(similarityGroupsTimer);
  similarityGroupsTimer = null;
  similarityGroupsSeq += 1;
  state.simMode = 'off';
  state.simRefStem = null;
  state.simScores = null;
  state.simGroups = null;
  state.simStatus = null;
  state.simSeq = (state.simSeq || 0) + 1;
  syncSimilarityControls();
}

function stopSimilarityPoll() {
  if (similarityPollTimer) {
    clearInterval(similarityPollTimer);
    similarityPollTimer = null;
  }
}

/** 可见条目套上相似度视图：similar 过滤排序 / duplicates 按组分顺序平铺。 */
function applySimilarityView(items) {
  const mode = normalizeSimilarityMode(state.simMode);
  if (mode === 'similar' && state.simScores) {
    return similarityFilterAndSort(items, {
      refStem: state.simRefStem,
      scores: state.simScores,
      threshold: state.simThreshold,
      sort: state.simSort,
    });
  }
  if (mode === 'duplicates' && Array.isArray(state.simGroups)) {
    return duplicateOrderedItems(items, state.simGroups);
  }
  return items;
}

/** 列表行右侧的相似度徽标；没有相似度信息时返回 null。 */
function similarityRowBadge(stem) {
  const mode = normalizeSimilarityMode(state.simMode);
  if (mode === 'similar' && state.simScores) {
    if (stem === state.simRefStem) {
      return { text: '参照', title: '参照图（100%）', ref: true };
    }
    const s = similarityScoreOf(state.simScores, stem);
    if (s === null) return null;
    return { text: similarityPercent(s),
             title: `相似度 ${(Math.max(0, s) * 100).toFixed(1)}%` };
  }
  if (mode === 'duplicates' && Array.isArray(state.simGroups)) {
    const g = state.simGroups.find((x) => ((x && x.stems) || []).includes(stem));
    if (!g) return null;
    const s = g.scores ? g.scores[stem] : null;
    if (typeof s !== 'number') return { text: '重复', title: '重复组成员' };
    return { text: similarityPercent(s),
             title: `组内最大相似度 ${(Math.max(0, s) * 100).toFixed(1)}%` };
  }
  return null;
}

/** 图卡片底部「找相似」按钮的状态：无当前图禁用，当前图正是参照时高亮。 */
function syncFindSimilarButton() {
  const btn = document.getElementById('btnFindSimilar');
  if (!btn) return;
  const has = !!state.currentStem && state.items.some((i) => i.stem === state.currentStem);
  btn.disabled = !has;
  const isRef = normalizeSimilarityMode(state.simMode) === 'similar'
    && state.simRefStem === state.currentStem;
  btn.classList.toggle('btn-outline-primary', isRef);
  btn.classList.toggle('btn-outline-secondary', !isRef);
  btn.title = isRef
    ? '当前图已是相似筛选的参照'
    : '以当前图为参照，筛出相似的图';
}

/** 把 state 同步到左栏控件（模式、阈值、参照 chip、状态行、每组留首张）。 */
function syncSimilarityControls() {
  const mode = normalizeSimilarityMode(state.simMode);
  const modeSel = document.getElementById('similarityMode');
  if (modeSel) modeSel.value = mode;
  const controls = document.getElementById('similarityControls');
  if (controls) controls.hidden = mode === 'off';

  const sortSel = document.getElementById('similaritySort');
  if (sortSel) {
    sortSel.value = normalizeSimilaritySort(state.simSort);
    sortSel.hidden = mode !== 'similar';
  }

  const refChip = document.getElementById('similarityRefChip');
  if (refChip) {
    const showRef = mode === 'similar' && !!state.simRefStem;
    refChip.hidden = !showRef;
    const refName = document.getElementById('similarityRefName');
    if (refName) refName.textContent = showRef ? state.simRefStem : '';
  }

  const slider = document.getElementById('similarityThreshold');
  if (slider) slider.value = String(state.simThreshold);
  const thText = document.getElementById('similarityThresholdText');
  if (thText) thText.textContent = similarityPercent(state.simThreshold);

  const presetSim = document.getElementById('btnSimilarPreset');
  if (presetSim) {
    presetSim.classList.toggle('active',
      Math.abs(state.simThreshold - SIMILARITY_PRESETS.similar) < 1e-9);
  }
  const presetDup = document.getElementById('btnDuplicatePreset');
  if (presetDup) {
    presetDup.classList.toggle('active',
      Math.abs(state.simThreshold - SIMILARITY_PRESETS.duplicate) < 1e-9);
  }

  const statusEl = document.getElementById('similarityStatus');
  if (statusEl) {
    if (mode === 'off') {
      statusEl.textContent = '';
      statusEl.dataset.tone = '';
    } else {
      const r = similarityStatusText(state.simStatus);
      statusEl.textContent = r.text;
      statusEl.dataset.tone = r.tone;
    }
  }

  const keepBtn = document.getElementById('btnKeepOnePerGroup');
  if (keepBtn) keepBtn.hidden = !(mode === 'duplicates' && Array.isArray(state.simGroups));
  syncFindSimilarButton();
}

function similarityStatusError(message) {
  state.simStatus = {
    ...(state.simStatus || {}),
    build: { ...((state.simStatus && state.simStatus.build) || {}),
              running: false, last_error: message || '未知错误' },
  };
  syncSimilarityControls();
}

/**
 * 切换模式。similar 必须锁定一张参照图（默认当前图，也可显式传 refStem）；
 * 切模式/关筛选都会清空批量勾选（可见集合变了）。
 */
function setSimilarityMode(mode, opts = {}) {
  const next = normalizeSimilarityMode(mode);
  if (next === 'similar') {
    const ref = opts.refStem !== undefined ? opts.refStem : (state.simRefStem || state.currentStem);
    if (!ref) {
      toast('先选一张图再开启相似筛选', 'warning');
      syncSimilarityControls();
      return;
    }
    state.simRefStem = ref;
  } else {
    state.simRefStem = null;
  }
  state.simMode = next;
  state.simScores = null;
  state.simGroups = null;
  state.simSeq = (state.simSeq || 0) + 1;
  stopSimilarityPoll();
  clearFileSelection();
  syncSimilarityControls();
  renderFileList();
  if (next === 'off') return;
  refreshSimilarityForMode();
}

function setSimilarityThreshold(value) {
  const next = normalizeSimilarityThreshold(value);
  if (next === state.simThreshold) {
    syncSimilarityControls();
    return;
  }
  state.simThreshold = next;
  try {
    localStorage.setItem('captionEditor.simThreshold', String(next));
  } catch {
    // 隐私模式忽略
  }
  clearFileSelection();
  const mode = normalizeSimilarityMode(state.simMode);
  syncSimilarityControls();
  if (mode === 'similar') {
    // 分数已在本地，阈值变化只需重绘
    renderFileList();
  } else if (mode === 'duplicates') {
    renderFileList();
    scheduleSimilarityGroupsFetch();
  }
}

function setSimilaritySort(sort) {
  state.simSort = normalizeSimilaritySort(sort);
  try {
    localStorage.setItem('captionEditor.simSort', state.simSort);
  } catch {
    // 隐私模式忽略
  }
  clearFileSelection();
  syncSimilarityControls();
  renderFileList();
}

/** 图卡片「找相似」：把当前图设为（或改设为）锁定参照并开启筛选。 */
function findSimilarForCurrent() {
  if (!state.currentStem) {
    toast('先选一张图', 'warning');
    return;
  }
  setSimilarityMode('similar', { refStem: state.currentStem });
}

/** 列表刷新（删除/改名/上传等）后，若相似度视图开着就重新取状态/数据。 */
function refreshSimilarityAfterList() {
  if (normalizeSimilarityMode(state.simMode) === 'off') {
    syncSimilarityControls();
    return;
  }
  state.simScores = null;
  state.simGroups = null;
  refreshSimilarityForMode();
}

function maybeToastHiddenCurrent() {
  const mode = normalizeSimilarityMode(state.simMode);
  if (mode === 'off' || !state.currentStem) return;
  const visible = visibleItems();
  if (!visible.length) return;
  if (!visible.some((i) => i.stem === state.currentStem)) {
    toast('当前图不在筛选结果中，列表已按筛选隐藏', 'info');
  }
}

async function refreshSimilarityForMode() {
  const mode = normalizeSimilarityMode(state.simMode);
  const root = state.root;
  if (!root || mode === 'off') return;
  if (mode === 'similar' && !state.items.some((i) => i.stem === state.simRefStem)) {
    resetSimilarityState();
    clearFileSelection();
    renderFileList();
    toast('参照图已不存在，已关闭相似筛选', 'info');
    return;
  }
  const seq = (state.simSeq || 0) + 1;
  state.simSeq = seq;
  try {
    const st = await api(`/similarity/status?root=${encodeURIComponent(root)}`);
    if (seq !== state.simSeq || root !== state.root) return;
    state.simStatus = st;
    syncSimilarityControls();
    if (st.python_exists === false || st.model_exists === false) {
      toast('图像相似度运行环境或模型未就绪，请在环境检查里查看', 'warning');
      return;
    }
    const build = st.build || {};
    if (build.running) {
      startSimilarityPolling(seq);
      return;
    }
    if (build.busy_other) {
      startSimilarityPolling(seq);
      return;
    }
    const idxState = (st.index && st.index.state) || 'missing';
    if (idxState !== 'ready') {
      let out;
      try {
        out = await api(`/similarity/build?root=${encodeURIComponent(root)}`,
                        { method: 'POST' });
      } catch (e) {
        if (seq === state.simSeq) {
          similarityStatusError(e.message);
          toast('构建相似度索引失败：' + e.message, 'danger');
        }
        return;
      }
      if (seq !== state.simSeq) return;
      if (out && out.started === false && out.reason === 'already_running') {
        startSimilarityPolling(seq);
        return;
      }
      state.simStatus = {
        ...(state.simStatus || {}),
        build: { ...(build || {}), running: true, done: 0,
                 total: (st.index && st.index.missing + st.index.changed) || 0 },
      };
      syncSimilarityControls();
      startSimilarityPolling(seq);
      return;
    }
    await fetchSimilarityData(seq);
  } catch (e) {
    if (seq !== state.simSeq) return;
    similarityStatusError(e.message);
    toast('读取相似度状态失败：' + e.message, 'warning');
  }
}

function startSimilarityPolling(seq) {
  stopSimilarityPoll();
  const tick = async () => {
    if (seq !== state.simSeq) {
      stopSimilarityPoll();
      return;
    }
    try {
      const st = await api(`/similarity/status?root=${encodeURIComponent(state.root)}`);
      if (seq !== state.simSeq) return;
      state.simStatus = st;
      syncSimilarityControls();
      const build = st.build || {};
      if (build.running) return;
      if (build.busy_other) return;
      stopSimilarityPoll();
      if (build.last_error) {
        toast('相似度索引构建失败：' + build.last_error, 'danger');
        return;
      }
      if (st.index && st.index.state === 'ready') {
        await fetchSimilarityData(seq);
      } else {
        // 索引状态变了（例如另一数据集构建结束后仍有改动）→ 再走一遍增量构建
        refreshSimilarityForMode();
      }
    } catch (e) {
      if (seq !== state.simSeq) return;
      stopSimilarityPoll();
      similarityStatusError(e.message);
      toast('读取相似度状态失败：' + e.message, 'warning');
    }
  };
  similarityPollTimer = setInterval(tick, 1500);
  tick();
}

async function fetchSimilarityData(seq) {
  const mode = normalizeSimilarityMode(state.simMode);
  const root = state.root;
  if (mode === 'off' || !root) return;
  if (mode === 'similar') {
    const ref = state.simRefStem;
    if (!ref) return;
    try {
      const data = await api(
        `/similarity/scores?root=${encodeURIComponent(root)}&stem=${encodeURIComponent(ref)}`);
      if (seq !== state.simSeq || normalizeSimilarityMode(state.simMode) !== 'similar'
          || state.simRefStem !== ref) return;
      state.simScores = new Map(Object.entries(data.scores || {}));
      state.simGroups = null;
      renderFileList();
      maybeToastHiddenCurrent();
    } catch (e) {
      if (seq !== state.simSeq) return;
      toast('读取相似度分数失败：' + e.message, 'warning');
    }
    return;
  }
  if (mode === 'duplicates') {
    await fetchDuplicateGroups(++similarityGroupsSeq);
  }
}

async function fetchDuplicateGroups(token) {
  const root = state.root;
  const seq = state.simSeq;
  const th = normalizeSimilarityThreshold(state.simThreshold);
  if (normalizeSimilarityMode(state.simMode) !== 'duplicates') return;
  try {
    const data = await api(
      `/similarity/groups?root=${encodeURIComponent(root)}&threshold=${th.toFixed(2)}`);
    if (seq !== state.simSeq || token !== similarityGroupsSeq) return;
    if (normalizeSimilarityMode(state.simMode) !== 'duplicates') return;
    state.simGroups = Array.isArray(data.groups) ? data.groups : [];
    state.simScores = null;
    clearFileSelection();
    renderFileList();
    maybeToastHiddenCurrent();
  } catch (e) {
    if (seq !== state.simSeq || token !== similarityGroupsSeq) return;
    toast('读取重复组失败：' + e.message, 'warning');
  }
}

function scheduleSimilarityGroupsFetch() {
  clearTimeout(similarityGroupsTimer);
  const token = ++similarityGroupsSeq;
  similarityGroupsTimer = setTimeout(() => {
    if (normalizeSimilarityMode(state.simMode) !== 'duplicates') return;
    fetchDuplicateGroups(token);
  }, 250);
}

async function rebuildSimilarityIndex() {
  if (!state.root) return;
  const btn = document.getElementById('btnSimilarityRebuild');
  if (btn) btn.disabled = true;
  try {
    const out = await api(
      `/similarity/build?root=${encodeURIComponent(state.root)}&force=1`,
      { method: 'POST' });
    if (out && out.started === false && out.reason === 'already_running') {
      toast('已有相似度构建在进行中', 'info');
    } else {
      toast('已开始重建相似度索引', 'info');
    }
    refreshSimilarityForMode();
  } catch (e) {
    toast('触发重建失败：' + e.message, 'danger');
  } finally {
    if (btn) btn.disabled = false;
  }
}

/** 每组留首张：只勾选当前可见的、每组除代表外的条目，用户仍可手动调整。 */
function keepOnePerDuplicateGroup() {
  if (!Array.isArray(state.simGroups)) return;
  const visibleStems = new Set(visibleItems().map((i) => i.stem));
  const picked = duplicateKeepPlan(state.simGroups, visibleStems);
  if (!state.selected) state.selected = new Set();
  state.selected.clear();
  picked.forEach((s) => state.selected.add(s));
  renderFileList();
  if (picked.length) toast(`已勾选 ${picked.length} 张（每组保留首张）`, 'info');
  else toast('没有可自动勾选的重复项', 'info');
}

function wireSimilarityControls() {
  const modeSel = document.getElementById('similarityMode');
  if (modeSel) {
    modeSel.onchange = () => {
      const next = normalizeSimilarityMode(modeSel.value);
      if (next === 'similar' && !state.currentStem) {
        toast('先选一张图再开启相似筛选', 'warning');
        syncSimilarityControls();
        return;
      }
      setSimilarityMode(next);
    };
  }
  const slider = document.getElementById('similarityThreshold');
  if (slider) slider.addEventListener('input', () => setSimilarityThreshold(slider.value));
  const sortSel = document.getElementById('similaritySort');
  if (sortSel) sortSel.onchange = () => setSimilaritySort(sortSel.value);
  const presetSim = document.getElementById('btnSimilarPreset');
  if (presetSim) presetSim.onclick = () => setSimilarityThreshold(SIMILARITY_PRESETS.similar);
  const presetDup = document.getElementById('btnDuplicatePreset');
  if (presetDup) presetDup.onclick = () => setSimilarityThreshold(SIMILARITY_PRESETS.duplicate);
  const clearRef = document.getElementById('btnClearSimilarityRef');
  if (clearRef) clearRef.onclick = () => setSimilarityMode('off');
  const rebuild = document.getElementById('btnSimilarityRebuild');
  if (rebuild) rebuild.onclick = rebuildSimilarityIndex;
  const find = document.getElementById('btnFindSimilar');
  if (find) find.onclick = findSimilarForCurrent;
  const keepBtn = document.getElementById('btnKeepOnePerGroup');
  if (keepBtn) keepBtn.onclick = keepOnePerDuplicateGroup;
  syncSimilarityControls();
}
