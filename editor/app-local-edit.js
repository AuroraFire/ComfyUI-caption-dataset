/* app-local-edit.js —— 工作流加工「局部编辑」的绘制弹窗。
 *
 * 与 image pane 的放大镜/缩放完全分开：进入局部编辑后，pointer 事件只属于
 * 这张 overlay canvas，不会和悬浮放大镜抢鼠标。
 *
 * 前端只记矢量笔画（原图像素坐标），不生成大图。后端 `localedit.py` 负责把
 * 区域画成 mask 与带彩色标记的参考图，避免把几 MB 图片塞进 JSON。
 *
 * 数据形状（发给 /wash/run）：
 *   regions: [{color, instruction,
 *              strokes: [{width, points: [[x,y], ...]}],
 *              rects: [{x, y, w, h}]}]
 */

const LOCAL_EDIT_PALETTE = {
  red: '#ff0000',
  blue: '#0060ff',
  green: '#00cc40',
  yellow: '#ffd200',
  magenta: '#ff00c8',
  cyan: '#00d2dc',
  orange: '#ff8000',
  purple: '#963cff',
};

const LOCAL_EDIT_MAX_REGIONS = 4;

let localEditRegions = [];
let localEditActive = 0;
let localEditTool = 'brush';
let localEditBrush = 24;
let localEditColors = ['red', 'blue', 'green', 'yellow'];
let localEditDrawing = null;
let localEditHistory = [];
let localEditImg = null;
let localEditBusy = false;
let localEditWired = false;

function localEditColor(name) {
  return LOCAL_EDIT_PALETTE[name] || '#ff0000';
}

function localEditHexRgb(hex) {
  const s = String(hex || '').replace('#', '');
  return [parseInt(s.slice(0, 2), 16) || 0,
          parseInt(s.slice(2, 4), 16) || 0,
          parseInt(s.slice(4, 6), 16) || 0];
}

/** 从图片里挑 4 个「出现最少」的候选颜色，降低标记与画面主色重合的概率。 */
function pickLocalEditColors(img) {
  const names = Object.keys(LOCAL_EDIT_PALETTE);
  try {
    const canvas = document.createElement('canvas');
    canvas.width = 64;
    canvas.height = 64;
    const ctx = canvas.getContext('2d', { willReadFrequently: true });
    if (!ctx) return names.slice(0, 4);
    ctx.drawImage(img, 0, 0, 64, 64);
    const data = ctx.getImageData(0, 0, 64, 64).data;
    const counts = {};
    names.forEach((n) => { counts[n] = 0; });
    const rgbs = names.map((n) => [n, localEditHexRgb(LOCAL_EDIT_PALETTE[n])]);
    for (let i = 0; i < data.length; i += 4) {
      const r = data[i], g = data[i + 1], b = data[i + 2];
      let best = null;
      let bestD = 1e9;
      for (const [n, rgb] of rgbs) {
        const d = (r - rgb[0]) ** 2 + (g - rgb[1]) ** 2 + (b - rgb[2]) ** 2;
        if (d < bestD) { bestD = d; best = n; }
      }
      if (best && bestD < 70 * 70) counts[best] += 1;
    }
    return names.slice().sort((a, b) => counts[a] - counts[b]).slice(0, 4);
  } catch {
    return names.slice(0, 4);
  }
}

function localEditActiveRegion() {
  return localEditRegions[localEditActive] || null;
}

function localEditAddRegion() {
  if (localEditRegions.length >= LOCAL_EDIT_MAX_REGIONS) return;
  const used = new Set(localEditRegions.map((r) => r.color));
  const color = localEditColors.find((c) => !used.has(c))
    || Object.keys(LOCAL_EDIT_PALETTE).find((c) => !used.has(c))
    || 'red';
  localEditRegions.push({ color, instruction: '', strokes: [], rects: [] });
  localEditActive = localEditRegions.length - 1;
  renderLocalEditRegions();
  drawLocalEditOverlay();
}

function localEditDeleteRegion(index) {
  if (index < 0 || index >= localEditRegions.length) return;
  if (localEditRegions.length <= 1) {
    // 只剩一个时不删行：清空它，避免界面出现「没有区域」的空白。
    localEditRegions[0] = { ...localEditRegions[0], instruction: '', strokes: [], rects: [] };
    localEditHistory = [];
  } else {
    localEditRegions.splice(index, 1);
    localEditHistory = localEditHistory.filter((h) => h.regionIndex !== index)
      .map((h) => (h.regionIndex > index
        ? { ...h, regionIndex: h.regionIndex - 1 } : h));
    if (localEditActive >= localEditRegions.length) {
      localEditActive = localEditRegions.length - 1;
    }
  }
  renderLocalEditRegions();
  drawLocalEditOverlay();
}

function localEditUndo() {
  const last = localEditHistory.pop();
  if (!last) return;
  const region = localEditRegions[last.regionIndex];
  if (!region) return;
  const list = last.kind === 'rect' ? region.rects : region.strokes;
  const pos = list.indexOf(last.op);
  if (pos !== -1) list.splice(pos, 1);
  drawLocalEditOverlay();
}

function localEditClearActive() {
  const region = localEditActiveRegion();
  if (!region) return;
  region.strokes = [];
  region.rects = [];
  localEditHistory = localEditHistory.filter((h) => h.regionIndex !== localEditActive);
  drawLocalEditOverlay();
}

function renderLocalEditRegions() {
  const box = document.getElementById('localEditRegions');
  if (!box) return;
  box.textContent = '';
  localEditRegions.forEach((region, i) => {
    const row = document.createElement('div');
    row.className = 'local-edit-region' + (i === localEditActive ? ' active' : '');
    row.onclick = (ev) => {
      // 点输入框/删除按钮时不要重渲染：会把正在编辑的 input 整个换掉。
      if (ev.target && /^(INPUT|BUTTON)$/.test(ev.target.tagName || '')) return;
      localEditActive = i;
      renderLocalEditRegions();
      drawLocalEditOverlay();
    };

    const dot = document.createElement('span');
    dot.className = 'local-edit-dot';
    dot.style.background = localEditColor(region.color);

    const label = document.createElement('span');
    label.className = 'local-edit-region-label';
    label.textContent = `区域 ${i + 1}`;

    const input = document.createElement('input');
    input.type = 'text';
    input.className = 'form-control form-control-sm';
    input.placeholder = '例如：改成黑色头发 / 去掉手表';
    input.value = region.instruction;
    input.addEventListener('input', () => { region.instruction = input.value; });
    input.addEventListener('focus', () => {
      localEditActive = i;
      // 只换 active 样式，不重建 DOM，保证输入焦点不丢。
      const rows = document.querySelectorAll('.local-edit-region');
      rows.forEach((el, idx) => el.classList.toggle('active', idx === i));
      drawLocalEditOverlay();
    });

    const del = document.createElement('button');
    del.type = 'button';
    del.className = 'btn btn-sm btn-outline-danger local-edit-del';
    del.textContent = '×';
    del.title = '删除这个区域';
    del.onclick = (ev) => {
      ev.stopPropagation();
      localEditDeleteRegion(i);
    };

    row.append(dot, label, input, del);
    box.appendChild(row);
  });
  const add = document.getElementById('btnLocalAddRegion');
  if (add) add.disabled = localEditRegions.length >= LOCAL_EDIT_MAX_REGIONS;
}

function localEditCanvasScale() {
  const canvas = document.getElementById('localEditCanvas');
  if (!canvas || !localEditImg || !localEditImg.naturalWidth) return 1;
  const rect = canvas.getBoundingClientRect();
  return rect.width ? localEditImg.naturalWidth / rect.width : 1;
}

function drawLocalEditOverlay() {
  const canvas = document.getElementById('localEditCanvas');
  if (!canvas || !localEditImg) return;
  const displayW = canvas.clientWidth || canvas.width;
  const displayH = canvas.clientHeight || canvas.height;
  if (!displayW || !displayH) return;
  if (canvas.width !== displayW) canvas.width = displayW;
  if (canvas.height !== displayH) canvas.height = displayH;
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  const scale = displayW / (localEditImg.naturalWidth || displayW);

  const paint = (region, alpha) => {
    const color = localEditColor(region.color);
    ctx.save();
    ctx.strokeStyle = color;
    ctx.fillStyle = color;
    ctx.globalAlpha = alpha;
    for (const s of region.strokes) {
      if (!s.points.length) continue;
      ctx.lineWidth = Math.max(1, s.width * scale);
      ctx.lineJoin = 'round';
      ctx.lineCap = 'round';
      ctx.beginPath();
      s.points.forEach((p, i) => {
        if (i === 0) ctx.moveTo(p[0] * scale, p[1] * scale);
        else ctx.lineTo(p[0] * scale, p[1] * scale);
      });
      ctx.stroke();
    }
    for (const r of region.rects) {
      const x = r.x * scale, y = r.y * scale;
      const w = r.w * scale, h = r.h * scale;
      ctx.globalAlpha = alpha * 0.18;
      ctx.fillRect(x, y, w, h);
      ctx.globalAlpha = alpha;
      ctx.lineWidth = Math.max(1, 2);
      ctx.strokeRect(x, y, w, h);
    }
    ctx.restore();
  };

  localEditRegions.forEach((region, i) => paint(region, i === localEditActive ? 0.95 : 0.55));

  if (localEditDrawing) {
    const region = localEditRegions[localEditDrawing.regionIndex];
    if (region) {
      const color = localEditColor(region.color);
      ctx.save();
      ctx.strokeStyle = color;
      ctx.fillStyle = color;
      ctx.globalAlpha = 1;
      ctx.lineCap = 'round';
      ctx.lineJoin = 'round';
      if (localEditDrawing.kind === 'brush') {
        ctx.lineWidth = Math.max(1, localEditDrawing.width * scale);
        ctx.beginPath();
        localEditDrawing.points.forEach((p, i) => {
          if (i === 0) ctx.moveTo(p[0] * scale, p[1] * scale);
          else ctx.lineTo(p[0] * scale, p[1] * scale);
        });
        ctx.stroke();
      } else {
        const r = localEditDrawing.rect;
        ctx.globalAlpha = 0.2;
        ctx.fillRect(r.x * scale, r.y * scale, r.w * scale, r.h * scale);
        ctx.globalAlpha = 1;
        ctx.lineWidth = 2;
        ctx.strokeRect(r.x * scale, r.y * scale, r.w * scale, r.h * scale);
      }
      ctx.restore();
    }
  }
}

function localEditPos(ev) {
  const canvas = document.getElementById('localEditCanvas');
  const rect = canvas.getBoundingClientRect();
  const w = localEditImg.naturalWidth || rect.width;
  const h = localEditImg.naturalHeight || rect.height;
  return [
    Math.max(0, Math.min(w - 1, (ev.clientX - rect.left) * w / rect.width)),
    Math.max(0, Math.min(h - 1, (ev.clientY - rect.top) * h / rect.height)),
  ];
}

function onLocalEditPointerDown(ev) {
  if (localEditBusy || !localEditImg) return;
  if (!localEditRegions.length) localEditAddRegion();
  const region = localEditActiveRegion();
  if (!region) return;
  ev.preventDefault();
  const pt = localEditPos(ev);
  const canvas = document.getElementById('localEditCanvas');
  if (canvas.setPointerCapture) canvas.setPointerCapture(ev.pointerId);
  if (localEditTool === 'rect') {
    localEditDrawing = {
      kind: 'rect', regionIndex: localEditActive,
      start: pt, rect: { x: pt[0], y: pt[1], w: 0, h: 0 },
    };
  } else {
    localEditDrawing = {
      kind: 'brush', regionIndex: localEditActive,
      width: localEditBrush, points: [pt],
    };
  }
  drawLocalEditOverlay();
}

function onLocalEditPointerMove(ev) {
  if (!localEditDrawing) return;
  ev.preventDefault();
  const pt = localEditPos(ev);
  if (localEditDrawing.kind === 'brush') {
    const points = localEditDrawing.points;
    const last = points[points.length - 1];
    if (Math.hypot(pt[0] - last[0], pt[1] - last[1]) >= 1.5) points.push(pt);
  } else {
    const a = localEditDrawing.start;
    localEditDrawing.rect = {
      x: Math.min(a[0], pt[0]), y: Math.min(a[1], pt[1]),
      w: Math.abs(pt[0] - a[0]), h: Math.abs(pt[1] - a[1]),
    };
  }
  drawLocalEditOverlay();
}

function onLocalEditPointerUp(ev) {
  if (!localEditDrawing) return;
  const drawing = localEditDrawing;
  localEditDrawing = null;
  const region = localEditRegions[drawing.regionIndex];
  if (!region) { drawLocalEditOverlay(); return; }
  if (drawing.kind === 'brush') {
    const op = { width: drawing.width, points: drawing.points };
    region.strokes.push(op);
    localEditHistory.push({ regionIndex: drawing.regionIndex,
                            kind: 'stroke', op });
  } else {
    const r = drawing.rect;
    if (r.w >= 2 && r.h >= 2) {
      const op = { x: Math.round(r.x), y: Math.round(r.y),
                   w: Math.round(r.w), h: Math.round(r.h) };
      region.rects.push(op);
      localEditHistory.push({ regionIndex: drawing.regionIndex,
                              kind: 'rect', op });
    }
  }
  const canvas = document.getElementById('localEditCanvas');
  if (canvas && canvas.releasePointerCapture) {
    try { canvas.releasePointerCapture(ev.pointerId); } catch { /* 已释放 */ }
  }
  drawLocalEditOverlay();
}

function localEditValidate() {
  if (!localEditRegions.length) return '请先标记至少一个区域';
  for (let i = 0; i < localEditRegions.length; i += 1) {
    const r = localEditRegions[i];
    if (!r.instruction.trim()) return `区域 ${i + 1} 还没有填写指令`;
    if (!r.strokes.length && !r.rects.length) return `区域 ${i + 1} 还没有画标记`;
  }
  return '';
}

function localEditPayload() {
  return {
    regions: localEditRegions.map((r) => ({
      color: r.color,
      instruction: r.instruction.trim(),
      strokes: r.strokes.map((s) => ({
        width: Math.round(s.width),
        points: s.points.map((p) => [Math.round(p[0]), Math.round(p[1])]),
      })),
      rects: r.rects.map((r2) => ({
        x: Math.round(r2.x), y: Math.round(r2.y),
        w: Math.round(r2.w), h: Math.round(r2.h),
      })),
    })),
  };
}

async function localEditGenerate() {
  if (localEditBusy) return;
  const problem = localEditValidate();
  if (problem) { toast(problem, 'warning'); return; }
  if (!state.currentStem) { toast('先选一张图', 'warning'); return; }

  const btn = document.getElementById('btnLocalGenerate');
  const note = document.getElementById('localEditFooterNote');
  localEditBusy = true;
  if (btn) { btn.disabled = true; btn.textContent = '生成中…'; }
  if (note) note.textContent = '生成中，约 60–90 秒…';
  try {
    const data = await api('/wash/run', {
      method: 'POST',
      body: JSON.stringify({
        root: state.root,
        stem: state.currentStem,
        workflow: 'localedit',
        ...localEditPayload(),
      }),
    });
    washState = {
      token: data.token,
      stem: data.stem || state.currentStem,
      origSize: data.orig_size || null,
      newSize: data.new_size || null,
    };
    if (data.released_localmt) {
      toast('本地翻译模型已卸载（加工需要显存），下次翻译会自动重新加载', 'info');
      if (typeof refreshLocalmtStatus === 'function') refreshLocalmtStatus();
    }
    const modalEl = document.getElementById('localEditModal');
    const showResult = () => openWashModal(data);
    if (modalEl && modalEl.classList.contains('show')) {
      modalEl.addEventListener('hidden.bs.modal', showResult, { once: true });
      bootstrap.Modal.getOrCreateInstance(modalEl).hide();
    } else {
      showResult();
    }
  } catch (e) {
    toast(`局部编辑失败：${e.message}`, 'danger');
    if (note) note.textContent = '';
  } finally {
    localEditBusy = false;
    if (btn) { btn.disabled = false; btn.textContent = '生成预览'; }
  }
}

function resetLocalEditState() {
  localEditRegions = [];
  localEditActive = 0;
  localEditDrawing = null;
  localEditHistory = [];
  localEditTool = 'brush';
  localEditImg = null;
  localEditBusy = false;
  localEditColors = ['red', 'blue', 'green', 'yellow'];
  const note = document.getElementById('localEditFooterNote');
  if (note) note.textContent = '';
  const brushBtn = document.getElementById('btnLocalBrush');
  const rectBtn = document.getElementById('btnLocalRect');
  if (brushBtn && rectBtn) {
    brushBtn.classList.add('active');
    rectBtn.classList.remove('active');
  }
}

function openLocalEditModal() {
  if (!state.currentStem) { toast('先选一张图', 'warning'); return; }
  const item = (state.items || []).find((it) => it.stem === state.currentStem);
  if (!item) { toast('当前图片不在列表里，请重新选择', 'warning'); return; }
  resetLocalEditState();
  const img = document.getElementById('localEditImg');
  const modalEl = document.getElementById('localEditModal');
  if (!img || !modalEl) return;
  img.onload = () => {
    localEditImg = img;
    localEditColors = pickLocalEditColors(img);
    localEditActive = 0;
    localEditRegions = [{ color: localEditColors[0], instruction: '',
                          strokes: [], rects: [] }];
    const canvas = document.getElementById('localEditCanvas');
    if (canvas) {
      canvas.width = img.clientWidth || img.naturalWidth;
      canvas.height = img.clientHeight || img.naturalHeight;
    }
    renderLocalEditRegions();
    drawLocalEditOverlay();
  };
  img.onerror = () => toast('原图加载失败，无法绘制', 'danger');
  img.src = `${API}/image?root=${encodeURIComponent(state.root)}` +
    `&name=${encodeURIComponent(item.image)}&v=${Date.now()}`;
  bootstrap.Modal.getOrCreateInstance(modalEl).show();
}

function wireLocalEdit() {
  if (localEditWired) return;
  localEditWired = true;
  const canvas = document.getElementById('localEditCanvas');
  if (canvas) {
    canvas.addEventListener('pointerdown', onLocalEditPointerDown);
    canvas.addEventListener('pointermove', onLocalEditPointerMove);
    canvas.addEventListener('pointerup', onLocalEditPointerUp);
    canvas.addEventListener('pointercancel', onLocalEditPointerUp);
  }
  const brushBtn = document.getElementById('btnLocalBrush');
  const rectBtn = document.getElementById('btnLocalRect');
  if (brushBtn) brushBtn.onclick = () => {
    localEditTool = 'brush';
    brushBtn.classList.add('active');
    if (rectBtn) rectBtn.classList.remove('active');
  };
  if (rectBtn) rectBtn.onclick = () => {
    localEditTool = 'rect';
    rectBtn.classList.add('active');
    if (brushBtn) brushBtn.classList.remove('active');
  };
  const size = document.getElementById('localBrushSize');
  if (size) size.oninput = () => { localEditBrush = Number(size.value) || 24; };
  const undo = document.getElementById('btnLocalUndo');
  if (undo) undo.onclick = localEditUndo;
  const clear = document.getElementById('btnLocalClear');
  if (clear) clear.onclick = localEditClearActive;
  const add = document.getElementById('btnLocalAddRegion');
  if (add) add.onclick = localEditAddRegion;
  const gen = document.getElementById('btnLocalGenerate');
  if (gen) gen.onclick = localEditGenerate;
  const modalEl = document.getElementById('localEditModal');
  if (modalEl) {
    modalEl.addEventListener('hidden.bs.modal', resetLocalEditState);
    modalEl.addEventListener('shown.bs.modal', () => {
      // 图片可能先于布局加载完（缓存命中），等弹窗真正显示后再按显示尺寸画一次。
      const c = document.getElementById('localEditCanvas');
      const im = document.getElementById('localEditImg');
      if (c && im && im.naturalWidth) {
        c.width = im.clientWidth || im.naturalWidth;
        c.height = im.clientHeight || im.naturalHeight;
        localEditImg = im;
        drawLocalEditOverlay();
      }
    });
  }
  // 尺寸变化后 canvas 的 CSS 尺寸会变，内部像素也要重设，否则标记错位。
  window.addEventListener('resize', () => {
    if (localEditImg) drawLocalEditOverlay();
  });
}