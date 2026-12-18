/* 图片格式转换：单张真实预览、批量只读计划与逐条执行。
 *
 * 目标格式每次打开必须重新选择，不预选、不记忆。设置改动会让旧预览/计划
 * 立即失效；批量执行按条发请求，用户可在当前图片写完后停止剩余项。
 */

let convertMode = 'single';
let convertStem = '';
let convertPreview = null;
let convertBatchPlan = null;
let convertBusy = false;
let convertCancelRequested = false;
let convertSeq = 0;
let convertWired = false;

function convertTargetLabel(target) {
  if (target === 'png') return 'PNG（无损）';
  if (target === 'jpg') return 'JPEG';
  if (target === 'webp') return 'WebP';
  return '未选择';
}

function convertReadOptionsFrom(targetValue, qualityValue, losslessValue,
                               backgroundValue, allowFirstFrameValue) {
  const target = String(targetValue || '').trim().toLowerCase();
  if (!target) return { error: '请选择目标格式' };
  if (!['png', 'jpg', 'webp'].includes(target)) {
    return { error: '目标格式只能是 PNG / JPEG / WebP' };
  }
  const quality = (qualityValue === '' || qualityValue === null
    || qualityValue === undefined) ? 90 : parseInt(qualityValue, 10);
  if (!Number.isFinite(quality) || quality < 1 || quality > 100) {
    return { error: '质量必须在 1–100 之间' };
  }
  const bg = String(backgroundValue || '#ffffff').trim().toLowerCase();
  if (!/^#[0-9a-f]{6}$/.test(bg)) {
    return { error: '背景色必须是 #RRGGBB 格式' };
  }
  return {
    options: {
      target,
      quality,
      lossless: target === 'webp' && !!losslessValue,
      background: bg,
      allow_first_frame: !!allowFirstFrameValue,
    },
  };
}

function convertReadOptions() {
  return convertReadOptionsFrom(
    document.getElementById('convertTarget').value,
    document.getElementById('convertQuality').value,
    document.getElementById('convertLossless').checked,
    document.getElementById('convertBg').value,
    document.getElementById('convertFirstFrame').checked);
}

function convertScopeStems(scope, selectedItems, filteredItems, allItems) {
  const source = scope === 'selected' ? selectedItems
    : scope === 'filtered' ? filteredItems
      : allItems;
  const out = [];
  const seen = new Set();
  for (const item of source || []) {
    const stem = typeof item === 'string' ? item : (item && item.stem);
    if (!stem || seen.has(stem)) continue;
    seen.add(stem);
    out.push(String(stem));
  }
  return out;
}

function convertCurrentBatchStems() {
  const scopeEl = document.getElementById('convertScope');
  const scope = (scopeEl && scopeEl.value) || 'filtered';
  return convertScopeStems(
    scope,
    typeof selectedVisibleItems === 'function' ? selectedVisibleItems() : [],
    typeof visibleItems === 'function' ? visibleItems() : [],
    Array.isArray(state.items) ? state.items : []);
}

function convertRenderLines(el, lines, tag = 'div') {
  if (!el) return;
  el.textContent = '';
  for (const line of lines || []) {
    if (!line) continue;
    const node = document.createElement(tag);
    node.textContent = String(line);
    el.append(node);
  }
}

function convertWarningLines(warnings, extra = []) {
  const out = [];
  for (const item of extra || []) if (item) out.push(item);
  for (const warning of warnings || []) {
    if (warning && warning.message) out.push(warning.message);
  }
  return out;
}

function convertSetHint(text, warning = false) {
  const el = document.getElementById('convertHint');
  if (!el) return;
  el.textContent = text || '';
  el.className = 'small mt-1 ' + (warning ? 'text-warning-emphasis' : 'text-muted');
}

function convertSyncControls() {
  const target = String(document.getElementById('convertTarget').value || '')
    .trim().toLowerCase();
  const qualityRow = document.getElementById('convertQualityRow');
  const losslessRow = document.getElementById('convertLosslessRow');
  const bgRow = document.getElementById('convertBgRow');
  const quality = document.getElementById('convertQuality');
  const lossless = document.getElementById('convertLossless');
  const qualityVal = document.getElementById('convertQualityVal');
  const preview = document.getElementById('btnConvertPreview');

  const hasTarget = !!target;
  const usesQuality = target === 'jpg' || target === 'webp';
  qualityRow.hidden = !usesQuality;
  losslessRow.hidden = target !== 'webp';
  bgRow.hidden = target !== 'jpg';
  quality.disabled = !!lossless.checked && target === 'webp';
  if (qualityVal) qualityVal.textContent = String(quality.value || 90);
  if (preview) preview.disabled = convertBusy || !hasTarget;
}

function convertSetFormDisabled(disabled) {
  for (const id of ['convertTarget', 'convertQuality', 'convertLossless',
    'convertBg', 'convertFirstFrame', 'convertScope']) {
    const el = document.getElementById(id);
    if (el) el.disabled = !!disabled;
  }
}

function convertDiscardToken(token) {
  if (!token) return;
  api('/image/convert/discard', {
    method: 'POST',
    body: JSON.stringify({ token }),
  }).catch(() => {});
}

function convertUpdateScopeHint() {
  if (convertMode !== 'batch') return;
  const scopeEl = document.getElementById('convertScope');
  const scope = (scopeEl && scopeEl.value) || 'filtered';
  const allItems = Array.isArray(state.items) ? state.items : [];
  const filteredItems = typeof visibleItems === 'function' ? visibleItems() : [];
  const selectedItems = typeof selectedVisibleItems === 'function'
    ? selectedVisibleItems() : [];
  const counts = {
    selected: convertScopeStems('selected', selectedItems, filteredItems, allItems).length,
    filtered: convertScopeStems('filtered', selectedItems, filteredItems, allItems).length,
    all: convertScopeStems('all', selectedItems, filteredItems, allItems).length,
  };
  const optSelected = document.getElementById('convertScopeSelected');
  const optFiltered = document.getElementById('convertScopeFiltered');
  const optAll = document.getElementById('convertScopeAll');
  if (optSelected) optSelected.textContent = `仅已勾选的图片（${counts.selected} 张）`;
  if (optFiltered) optFiltered.textContent = `当前列表显示的图片（${counts.filtered} 张）`;
  if (optAll) optAll.textContent = `整个数据集的全部图片（${counts.all} 张）`;

  const labels = { selected: '仅已勾选', filtered: '当前列表', all: '整个数据集' };
  document.getElementById('convertScopeHint').textContent =
    `${labels[scope] || scope} · ${counts[scope] || 0} 张`;

  let desc;
  if (scope === 'selected') {
    desc = counts.selected > 0
      ? `只转换已打勾的 ${counts.selected} 张图片。`
      : '当前没有勾选任何图片；请先关闭弹窗勾选，或改选其他范围。';
  } else if (scope === 'filtered') {
    desc = '只转换当前文件列表里看得到的图片（受搜索、审阅、相似度筛选影响）。';
    desc += counts.filtered === counts.all
      ? `当前没有筛选，${counts.all} 张就是全部图片。`
      : `当前显示 ${counts.filtered} 张，另外 ${counts.all - counts.filtered} 张被筛掉，不会转换。`;
  } else {
    desc = `不管勾选、搜索或筛选，转换整个数据集的 ${counts.all} 张图片。`;
    if (counts.filtered < counts.all) {
      desc += `包含当前列表里看不到的 ${counts.all - counts.filtered} 张。`;
    }
    desc += '需手动选择，避免误转整库。';
  }
  const descEl = document.getElementById('convertScopeDesc');
  if (descEl) descEl.textContent = desc;
}

function convertClearBoxes() {
  document.getElementById('convertSingleBox').hidden = true;
  document.getElementById('convertBatchBox').hidden = true;
  document.getElementById('convertBatchResult').hidden = true;
  document.getElementById('convertBatchProgress').textContent = '';
  document.getElementById('convertSingleWarnings').textContent = '';
  document.getElementById('convertBatchWarnings').textContent = '';
  document.getElementById('convertBatchIssueList').textContent = '';
  document.getElementById('btnConvertApply').hidden = true;
  document.getElementById('btnConvertApply').disabled = true;
  document.getElementById('btnConvertCancelRun').hidden = true;
  document.getElementById('convertFooterNote').textContent = '';
}

function convertInvalidateCurrent(hintText = '') {
  if (convertMode === 'single' && convertPreview && convertPreview.token) {
    convertDiscardToken(convertPreview.token);
  }
  convertSeq += 1;
  convertPreview = null;
  convertBatchPlan = null;
  if (!convertBusy) convertClearBoxes();
  if (hintText) convertSetHint(hintText, false);
}

function convertResetForm() {
  document.getElementById('convertTarget').value = '';
  document.getElementById('convertQuality').value = '90';
  document.getElementById('convertLossless').checked = false;
  document.getElementById('convertBg').value = '#ffffff';
  document.getElementById('convertFirstFrame').checked = false;
  const scope = document.getElementById('convertScope');
  if (scope) scope.value = 'filtered';
  convertClearBoxes();
  convertSyncControls();
}

function convertOpen(mode) {
  if (!state.root) {
    toast('请先在「设置」里选择数据集目录', 'warning');
    return;
  }
  if (mode === 'single') {
    const item = typeof currentImageItem === 'function' ? currentImageItem() : null;
    if (!item) return;
    convertStem = item.stem;
  } else if (!state.items.length) {
    toast('当前数据集没有图片', 'warning');
    return;
  }
  convertInvalidateCurrent();
  convertMode = mode;
  convertPreview = null;
  convertBatchPlan = null;
  convertCancelRequested = false;
  convertResetForm();

  if (mode === 'single') {
    const item = currentImageItem();
    document.getElementById('convertModalTitle').textContent =
      '图片格式转换 — ' + item.stem;
    document.getElementById('convertScopeHint').textContent = item.image || '';
    document.getElementById('convertBatchScopeRow').hidden = true;
    convertStem = item.stem;
    convertSetHint('先选择目标格式，再生成真实预览');
  } else {
    document.getElementById('convertModalTitle').textContent = '批量图片格式转换';
    document.getElementById('convertBatchScopeRow').hidden = false;
    const selectedCount = typeof selectedVisibleItems === 'function'
      ? selectedVisibleItems().length : 0;
    document.getElementById('convertScope').value =
      selectedCount > 0 ? 'selected' : 'filtered';
    convertUpdateScopeHint();
    convertSetHint('先选择目标格式，再生成只读预览计划');
  }
  bootstrap.Modal.getOrCreateInstance(
    document.getElementById('convertModal')).show();
}

function convertSettingsChanged() {
  convertSyncControls();
  if (convertBusy) {
    convertSeq += 1;
    convertSetHint('设置已变化，请重新生成预览');
    return;
  }
  convertInvalidateCurrent('设置已变化，请重新生成预览');
}

function convertRenderSinglePreview(data) {
  const box = document.getElementById('convertSingleBox');
  const compare = document.getElementById('convertCompare');
  box.hidden = false;
  const apply = document.getElementById('btnConvertApply');

  if (data.blocked) {
    compare.hidden = true;
    convertPreview = null;
    convertRenderLines(document.getElementById('convertSingleWarnings'),
      convertWarningLines(data.warnings, [data.message]));
    document.getElementById('convertSingleInfo').textContent =
      '勾选「仅转换第一帧」后重新生成预览';
    apply.hidden = true;
    apply.disabled = true;
    convertSetHint('检测到动图/多页图片，当前不会写入磁盘', true);
    return;
  }

  convertPreview = data;
  compare.hidden = false;
  const item = (state.items || []).find((it) => it.stem === convertStem) || null;
  const origImg = document.getElementById('convertOrigImg');
  const newImg = document.getElementById('convertNewImg');
  const version = item && item.image_mtime_ns
    ? `${item.image_mtime_ns}-${item.image_size || 0}` : String(Date.now());
  origImg.src = `${API}/image?root=${encodeURIComponent(state.root)}` +
    `&name=${encodeURIComponent((item && item.image) || data.source_image || '')}` +
    `&v=${encodeURIComponent(version)}`;
  newImg.src = data.preview_url || '';
  document.getElementById('convertOrigDim').textContent =
    `${data.source.width}×${data.source.height}`;
  document.getElementById('convertNewDim').textContent =
    `${data.result.width}×${data.result.height}`;
  const oldSize = Number(data.source.size || 0);
  const newSize = Number(data.result.size || 0);
  const diff = newSize - oldSize;
  const pct = oldSize > 0 ? Math.round((diff / oldSize) * 100) : 0;
  const delta = diff === 0 ? '大小相同'
    : `大小 ${diff > 0 ? '+' : ''}${fmtBytes(Math.abs(diff))}（${pct > 0 ? '+' : ''}${pct}%）`;
  document.getElementById('convertSingleInfo').textContent =
    `原图 ${data.source_image}（${fmtBytes(oldSize)}）→ ` +
    `${data.new_image}（${fmtBytes(newSize)}，${delta}）`;

  const extra = [];
  if (data.no_change) extra.push('转换结果与原文件逐字节相同，无需替换');
  if (data.reviewed) extra.push('应用后会清除这张图片的人工审阅标记');
  convertRenderLines(document.getElementById('convertSingleWarnings'),
    convertWarningLines(data.warnings, extra));

  document.getElementById('convertFooterNote').textContent =
    '原图归档到 original/；字幕、备份、历史不动';
  apply.hidden = false;
  apply.disabled = !data.allow_apply;
  apply.textContent = data.no_change ? '无需转换' : '替换原图';
  convertSetHint(data.no_change ? '转换结果与原文件相同，无需应用'
    : '确认无误后点「替换原图」', !!data.no_change);
}

function convertRenderBatchPlan(data) {
  convertBatchPlan = {
    data,
    options: data.options || convertReadOptions().options,
  };
  const box = document.getElementById('convertBatchBox');
  box.hidden = false;
  const counts = data.counts || {};
  const target = convertTargetLabel(data.target);
  const parts = [`目标 ${target}`, `可转换 ${counts.ready || 0}/${counts.total || 0}`];
  if (counts.blocked) parts.push(`拦截 ${counts.blocked}`);
  if (counts.conflict) parts.push(`冲突 ${counts.conflict}`);
  if (counts.missing) parts.push(`缺失 ${counts.missing}`);
  if (counts.error) parts.push(`无法读取 ${counts.error}`);
  document.getElementById('convertBatchSummary').textContent = parts.join(' · ');

  const warnLines = [];
  if (counts.reviewed_ready) {
    warnLines.push(`将清除 ${counts.reviewed_ready} 张已审图片的审阅标记`);
  }
  if (data.target === 'jpg' && counts.transparent) {
    const bg = (data.options && data.options.background) || '#ffffff';
    warnLines.push(`${counts.transparent} 张含透明通道，转 JPEG 时铺到 ${bg}`);
  }
  if (counts.same_format_lossy) {
    warnLines.push(`${counts.same_format_lossy} 张为同格式有损重压，存在代际损失`);
  }
  if (counts.bit_depth) {
    warnLines.push(`${counts.bit_depth} 张高位深图片会降为 8 位`);
  }
  if (counts.animated) {
    warnLines.push(`${counts.animated} 张动图/多页图默认跳过；需要时勾选「仅转换第一帧」后重新预览`);
  }
  convertRenderLines(document.getElementById('convertBatchWarnings'), warnLines);

  const issueLines = [];
  for (const item of data.items || []) {
    if (!item || item.status === 'ready') continue;
    const label = item.status === 'blocked' ? '跳过'
      : item.status === 'conflict' ? '冲突'
        : item.status === 'missing' ? '缺失'
          : item.status === 'error' ? '无法读取' : item.status;
    issueLines.push(`${item.stem}（${label}）：${item.reason || item.reason_code || '不可转换'}`);
  }
  if (issueLines.length > 20) {
    issueLines.length = 20;
    const extra = (data.items || []).filter((i) => i && i.status !== 'ready').length - 20;
    if (extra > 0) issueLines.push(`… 其余 ${extra} 条`);
  }
  convertRenderLines(document.getElementById('convertBatchIssueList'), issueLines, 'li');

  document.getElementById('convertBatchProgress').textContent = '';
  document.getElementById('convertBatchResult').hidden = true;
  const apply = document.getElementById('btnConvertApply');
  apply.hidden = false;
  apply.disabled = !(counts.ready > 0);
  apply.textContent = counts.ready > 0
    ? `开始转换 (${counts.ready})` : '没有可转换项';
  document.getElementById('convertFooterNote').textContent =
    '逐张原子写入；原图归档到 original/；字幕不动';
  convertSetHint(counts.ready > 0
    ? '确认计划后按顺序转换，可在当前图片写完后取消剩余'
    : '没有可转换项，请调整范围或选项', !(counts.ready > 0));
}

async function convertPreviewAction() {
  if (convertBusy) return;
  const read = convertReadOptions();
  if (read.error) {
    convertSetHint(read.error, true);
    return;
  }
  const opts = read.options;
  convertInvalidateCurrent();
  const seq = ++convertSeq;
  convertBusy = true;
  const btn = document.getElementById('btnConvertPreview');
  btn.disabled = true;
  btn.textContent = '生成预览中…';
  convertSetHint('正在编码预览…');
  try {
    if (convertMode === 'single') {
      const data = await api('/image/convert/preview', {
        method: 'POST',
        body: JSON.stringify({
          root: state.root, stem: convertStem, ...opts,
        }),
      });
      if (seq !== convertSeq) {
        if (data && data.token) convertDiscardToken(data.token);
        return;
      }
      convertRenderSinglePreview(data);
    } else {
      const stems = convertCurrentBatchStems();
      if (!stems.length) {
        convertSetHint('当前范围没有图片', true);
        return;
      }
      const data = await api('/images/convert-plan', {
        method: 'POST',
        body: JSON.stringify({ root: state.root, stems, ...opts }),
      });
      if (seq !== convertSeq) return;
      convertRenderBatchPlan(data);
    }
  } catch (e) {
    if (seq === convertSeq) {
      convertSetHint('预览失败：' + e.message, true);
    }
  } finally {
    convertBusy = false;
    btn.textContent = '生成预览';
    convertSyncControls();
  }
}

async function convertApplySingle() {
  if (convertBusy || !convertPreview || !convertPreview.allow_apply) return;
  const staged = convertPreview;
  convertBusy = true;
  const apply = document.getElementById('btnConvertApply');
  apply.disabled = true;
  document.getElementById('convertFooterNote').textContent = '写入中…';
  try {
    const data = await api('/image/convert/apply', {
      method: 'POST',
      body: JSON.stringify({
        root: state.root, stem: convertStem, token: staged.token,
      }),
    });
    const appliedStem = convertStem;
    convertPreview = null;
    convertBusy = false;
    // 先原地更新当前条目再拉清单：即使 /list 短暂失败，界面也立刻显示新后缀。
    const item = (state.items || []).find((it) => it.stem === appliedStem);
    if (item) {
      if (data.new_image) item.image = data.new_image;
      if (data.new_size !== undefined && data.new_size !== null) {
        item.image_size = Number(data.new_size);
      }
      if (data.new_mtime_ns !== undefined && data.new_mtime_ns !== null) {
        item.image_mtime_ns = data.new_mtime_ns;
      }
      if (data.reviewed_cleared) item.reviewed = false;
      if (typeof renderFileList === 'function') renderFileList();
      if (typeof renderImage === 'function') renderImage(item);
    }
    const modalEl = document.getElementById('convertModal');
    if (modalEl && modalEl.classList.contains('show')) {
      bootstrap.Modal.getOrCreateInstance(modalEl).hide();
    }
    let msg = `已转换为 ${String(data.ext || '').toUpperCase()}`;
    if (data.new_image) msg += `：${data.new_image}`;
    let kind = 'success';
    if (data.index && data.index.error) {
      msg += `；index.tsv 同步失败：${data.index.error}`;
      kind = 'warning';
    } else if (data.index && data.index.updated) {
      msg += '；index.tsv 已更新';
    } else if (data.index && data.index.reason) {
      msg += `；index.tsv 未改动（${data.index.reason}）`;
    }
    if (data.review_error) {
      msg += `；审阅标记清除失败：${data.review_error}`;
      kind = 'warning';
    } else if (data.reviewed_cleared) {
      msg += '；审阅标记已清除';
    }
    toast(msg, kind);
    if (typeof refreshImageAndList === 'function') {
      const refreshed = await refreshImageAndList(appliedStem);
      if (!refreshed) {
        toast('图片已替换，但列表同步失败；请刷新页面确认最新文件名', 'warning');
      }
    }
    if (typeof syncImageActionButtons === 'function') syncImageActionButtons();
  } catch (e) {
    convertBusy = false;
    apply.disabled = false;
    document.getElementById('convertFooterNote').textContent = '';
    convertSetHint('替换失败：' + e.message, true);
  }
}

function convertAggregateResult(agg, result) {
  if (!result) return;
  if (result.state === 'converted') {
    agg.converted += 1;
    agg.oldBytes += Number(result.old_size || 0);
    agg.newBytes += Number(result.new_size || 0);
  } else if (result.state === 'unchanged') {
    agg.unchanged += 1;
  } else if (result.state === 'blocked') {
    agg.blocked.push(result);
  } else if (result.state === 'failed') {
    agg.failed.push(result);
  } else {
    agg.skipped.push(result);
  }
}

function convertRenderBatchResult(agg, total, processed, cancelled, reviewError,
                                  excluded = 0) {
  const remaining = Math.max(0, total - processed);
  const lines = [];
  let summary = `可执行 ${total} 张` +
    (excluded ? `（计划已跳过 ${excluded} 张）` : '') +
    `：成功 ${agg.converted}，无变化 ${agg.unchanged}，` +
    `失败 ${agg.failed.length}，跳过 ${agg.blocked.length + agg.skipped.length}`;
  if (cancelled && remaining > 0) summary += `；已取消，剩余 ${remaining} 张未处理`;
  lines.push(summary);
  if (agg.converted) {
    lines.push(`已转换文件大小：${fmtBytes(agg.oldBytes)} → ${fmtBytes(agg.newBytes)}`);
  }
  if (reviewError) lines.push('审阅标记清除失败：' + reviewError);
  const bad = [
    ...agg.failed.map((r) => ({ ...r, _label: '失败' })),
    ...agg.blocked.map((r) => ({ ...r, _label: '跳过' })),
    ...agg.skipped.map((r) => ({ ...r, _label: '跳过' })),
  ];
  for (const r of bad.slice(0, 20)) {
    lines.push(`${r.stem}（${r._label}）：${r.error || r.reason || '未转换'}`);
  }
  if (bad.length > 20) lines.push(`… 其余 ${bad.length - 20} 条`);
  convertRenderLines(document.getElementById('convertBatchResult'), lines);
  document.getElementById('convertBatchResult').hidden = false;
}

function convertRequestCancel() {
  if (!convertBusy || convertMode !== 'batch') return;
  convertCancelRequested = true;
  const btn = document.getElementById('btnConvertCancelRun');
  if (btn) {
    btn.disabled = true;
    btn.textContent = '正在取消…';
  }
  convertSetHint('当前图片写完后停止，剩余项不会处理');
}

async function convertApplyBatch() {
  if (convertBusy || !convertBatchPlan) return;
  const plan = convertBatchPlan;
  const items = (plan.data.items || []).filter((it) => it && it.status === 'ready');
  if (!items.length) return;
  const excluded = Math.max(0, (plan.data.items || []).length - items.length);
  const opts = plan.options;
  const agg = {
    converted: 0, unchanged: 0, failed: [], blocked: [], skipped: [],
    oldBytes: 0, newBytes: 0,
  };
  let processed = 0;
  let cancelled = false;
  let reviewError = '';
  convertBusy = true;
  convertCancelRequested = false;
  convertSetFormDisabled(true);
  const apply = document.getElementById('btnConvertApply');
  const cancel = document.getElementById('btnConvertCancelRun');
  const preview = document.getElementById('btnConvertPreview');
  apply.disabled = true;
  preview.disabled = true;
  cancel.hidden = false;
  cancel.disabled = false;
  cancel.textContent = '取消剩余';
  document.getElementById('convertBatchProgress').textContent = `准备转换 ${items.length} 张…`;
  document.getElementById('convertBatchResult').hidden = true;
  convertSetHint('正在逐张转换，单张失败不会阻断其余图片');

  try {
    for (let i = 0; i < items.length; i += 1) {
      if (convertCancelRequested) {
        cancelled = true;
        break;
      }
      const item = items[i];
      document.getElementById('convertBatchProgress').textContent =
        `转换中 ${i + 1}/${items.length}：${item.stem}`;
      try {
        const data = await api('/images/convert-apply', {
          method: 'POST',
          body: JSON.stringify({
            root: state.root, ...opts,
            items: [{
              stem: item.stem, image: item.image,
              size: item.size, mtime_ns: item.mtime_ns,
            }],
          }),
        });
        processed += 1;
        for (const r of data.results || []) convertAggregateResult(agg, r);
        if (data.review_error) reviewError = data.review_error;
      } catch (e) {
        processed += 1;
        agg.failed.push({ stem: item.stem, state: 'failed', error: e.message });
      }
    }
    cancelled = cancelled || convertCancelRequested;
  } finally {
    convertBusy = false;
    convertCancelRequested = false;
    convertSetFormDisabled(false);
    cancel.hidden = true;
    cancel.disabled = false;
    cancel.textContent = '取消剩余';
    convertSyncControls();
  }

  const remaining = Math.max(0, items.length - processed);
  document.getElementById('convertBatchProgress').textContent =
    cancelled && remaining > 0 ? `已取消，剩余 ${remaining} 张未处理` : '执行完成';
  convertRenderBatchResult(agg, items.length, processed, cancelled, reviewError, excluded);
  convertSetHint(cancelled && remaining > 0
    ? '已完成当前图片后停止；如需继续，请关闭后重新打开'
    : '转换完成，结果见上方汇总', false);
  convertBatchPlan = null;
  apply.hidden = true;
  apply.disabled = true;
  let refreshed = true;
  if (agg.converted > 0 && typeof refreshImageAndList === 'function') {
    refreshed = await refreshImageAndList();
  }
  if (typeof syncImageActionButtons === 'function') syncImageActionButtons();
  const badCount = agg.failed.length + agg.blocked.length + agg.skipped.length;
  if (agg.converted > 0) {
    let msg = `批量转换完成：成功 ${agg.converted} 张`;
    if (agg.unchanged) msg += `，无变化 ${agg.unchanged} 张`;
    if (badCount) msg += `，跳过/失败 ${badCount} 张`;
    toast(msg, badCount || !refreshed ? 'warning' : 'success');
    if (!refreshed) {
      toast('图片已转换，但列表同步失败；请刷新页面查看最新文件名', 'warning');
    }
  } else {
    const parts = [];
    if (agg.unchanged) parts.push(`无变化 ${agg.unchanged} 张`);
    if (badCount) parts.push(`跳过/失败 ${badCount} 张`);
    toast('没有图片被转换' + (parts.length ? '：' + parts.join('，') : ''), 'warning');
  }
}

function convertCleanupOnClose() {
  if (convertPreview && convertPreview.token) {
    convertDiscardToken(convertPreview.token);
  }
  convertSeq += 1;
  convertPreview = null;
  convertBatchPlan = null;
  convertBusy = false;
  convertCancelRequested = false;
  convertStem = '';
  convertClearBoxes();
}

function syncConvertBatchButton() {
  const btn = document.getElementById('btnConvertBatch');
  if (!btn) return;
  btn.disabled = !state.root || !Array.isArray(state.items) || state.items.length === 0;
}

function wireImageConversion() {
  if (convertWired) return;
  convertWired = true;

  document.getElementById('btnConvertOne').onclick = () => convertOpen('single');
  document.getElementById('btnConvertBatch').onclick = () => convertOpen('batch');
  document.getElementById('btnConvertPreview').onclick = convertPreviewAction;
  document.getElementById('btnConvertApply').onclick = () => (
    convertMode === 'batch' ? convertApplyBatch() : convertApplySingle());
  document.getElementById('btnConvertCancelRun').onclick = convertRequestCancel;

  for (const id of ['convertTarget', 'convertQuality', 'convertLossless',
    'convertBg', 'convertFirstFrame']) {
    const el = document.getElementById(id);
    if (!el) continue;
    el.addEventListener('input', convertSettingsChanged);
    el.addEventListener('change', convertSettingsChanged);
  }
  const scope = document.getElementById('convertScope');
  if (scope) {
    scope.addEventListener('change', () => {
      convertUpdateScopeHint();
      if (!convertBusy) {
        convertInvalidateCurrent('范围已变化，请重新生成预览');
      }
    });
  }

  const modalEl = document.getElementById('convertModal');
  if (modalEl) {
    modalEl.addEventListener('hide.bs.modal', (ev) => {
      if (!convertBusy) return;
      ev.preventDefault();
      if (convertMode === 'batch') convertRequestCancel();
    });
    modalEl.addEventListener('hidden.bs.modal', convertCleanupOnClose);
  }
  syncConvertBatchButton();
}
