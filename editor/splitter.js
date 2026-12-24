"use strict";
/* splitter.ts —— 三栏布局的可拖拽分隔条（splitter / sash，TypeScript 源文件）
 *
 * 这里是唯一源文件；editor/splitter.js 由 `npm run build` 生成，不要手改产物。
 *
 * 只在 ≥992px 生效：此时 #mainRow 由 Bootstrap 栅格切成 CSS Grid，
 * 两条 .pane-splitter 占独立列，拖动改变左右两栏的宽度，编辑栏吃掉剩余空间。
 * <992px 是堆叠布局，分隔条由 CSS 隐藏，本文件不介入。
 *
 * 宽度存成「占行宽的比例」而不是像素：窗口变宽时三栏按同一比例伸展，
 * 不会出现「左栏还是 300px，图片栏突然多出半屏」的割裂感。
 *
 * 加载顺序见 tests/script_order.js：core.js 之后、app-*.js 之前。
 */
const PANE_WIDTHS_KEY = 'captionEditor.paneWidths';
// 拖拽/键盘调整时的下限。编辑栏最窄 340px，再窄逐句卡片就放不下操作条。
const PANE_MIN_WIDTH = { left: 150, image: 220, editor: 340 };
// 两条 12px 分隔条 + 四段 4px grid 间距。必须与 style.css 的
// --ce-splitter-w 和 column-gap 保持一致，否则拖到边缘会差几个像素。
const PANE_FIXED_WIDTH = 40;
function paneLayoutWide() {
    if (typeof window.matchMedia === 'function') {
        return window.matchMedia('(min-width: 992px)').matches;
    }
    return window.innerWidth >= 992;
}
function clampPaneWidth(value, min, max) {
    return Math.min(Math.max(value, min), Math.max(min, max));
}
/** 读取上次拖拽保存的比例；非法值当没存过，交给 CSS 默认比例。 */
function loadPaneWidths() {
    try {
        const raw = localStorage.getItem(PANE_WIDTHS_KEY);
        if (!raw)
            return null;
        const saved = JSON.parse(raw);
        const left = Number(saved && saved.left);
        const image = Number(saved && saved.image);
        if (!(left > 0 && left < 1 && image > 0 && image < 1))
            return null;
        return { left, image };
    }
    catch (e) {
        return null;
    }
}
function savePaneWidths(widths) {
    try {
        localStorage.setItem(PANE_WIDTHS_KEY, JSON.stringify({
            left: Math.round(widths.left * 10000) / 10000,
            image: Math.round(widths.image * 10000) / 10000,
        }));
    }
    catch (e) {
        // 隐私模式写不进去，本次拖拽仍然生效
    }
}
function paneColumnWidths(row) {
    const leftEl = row.querySelector('.pane-col-left');
    const imageEl = row.querySelector('.pane-col-image');
    const total = row.getBoundingClientRect().width;
    if (!leftEl || !imageEl || !total)
        return null;
    return {
        left: leftEl.getBoundingClientRect().width / total,
        image: imageEl.getBoundingClientRect().width / total,
    };
}
function setPaneAria(row, widths) {
    const leftSplitter = row.querySelector('#splitterLeft');
    const imageSplitter = row.querySelector('#splitterImage');
    if (leftSplitter) {
        const pct = Math.round(widths.left * 100);
        leftSplitter.setAttribute('aria-valuenow', String(pct));
        leftSplitter.setAttribute('aria-valuetext', `文件列表占 ${pct}%`);
    }
    if (imageSplitter) {
        const pct = Math.round(widths.image * 100);
        imageSplitter.setAttribute('aria-valuenow', String(pct));
        imageSplitter.setAttribute('aria-valuetext', `图片栏占 ${pct}%`);
    }
}
/**
 * 把比例写进 CSS 变量。
 * 窗口变窄时先按编辑栏下限等比压缩左右两栏，避免右栏被挤到 0。
 * 只影响本次渲染，不回写 localStorage——用户保存的比例要在宽窗口恢复。
 */
function applyPaneWidths(row, widths) {
    const total = row.getBoundingClientRect().width;
    if (!total)
        return;
    // 以「最小宽度之上还剩多少空间」来分配，既保证下限，也保证
    // 左栏 + 图片栏不会把编辑栏挤到 340px 以下。
    const maxTotal = total - PANE_FIXED_WIDTH - PANE_MIN_WIDTH.editor;
    const baseTotal = PANE_MIN_WIDTH.left + PANE_MIN_WIDTH.image;
    const extra = Math.max(0, maxTotal - baseTotal);
    const leftExtra = Math.max(0, widths.left * total - PANE_MIN_WIDTH.left);
    const imageExtra = Math.max(0, widths.image * total - PANE_MIN_WIDTH.image);
    const wantedExtra = leftExtra + imageExtra;
    const scale = wantedExtra > extra && wantedExtra > 0 ? extra / wantedExtra : 1;
    const leftPx = PANE_MIN_WIDTH.left + leftExtra * scale;
    const imagePx = PANE_MIN_WIDTH.image + imageExtra * scale;
    // 窗口窄到连三个下限都放不下时（正常不会发生在 ≥992px），退回最小比例，
    // 宁可让编辑栏更窄，也不把左右两栏写成 0。
    if (leftPx + imagePx > maxTotal) {
        const fallback = maxTotal > 0 ? maxTotal / (leftPx + imagePx) : 0;
        setPanePx(row, leftPx * fallback, imagePx * fallback, total);
        return;
    }
    setPanePx(row, leftPx, imagePx, total);
}
function setPanePx(row, leftPx, imagePx, total) {
    setPaneAria(row, { left: leftPx / total, image: imagePx / total });
    row.style.setProperty('--ce-left-w', `${(leftPx / total * 100).toFixed(3)}%`);
    row.style.setProperty('--ce-image-w', `${(imagePx / total * 100).toFixed(3)}%`);
}
function resetPaneWidths(row) {
    row.style.removeProperty('--ce-left-w');
    row.style.removeProperty('--ce-image-w');
    try {
        localStorage.removeItem(PANE_WIDTHS_KEY);
    }
    catch (e) {
        // 隐私模式忽略
    }
    const measured = paneColumnWidths(row);
    if (measured)
        setPaneAria(row, measured);
}
// 用户意图的比例：优先取已保存值，没有就量当前渲染值。
// 窗口缩窄时 applyPaneWidths 会按下限夹紧渲染宽度，但 localStorage 里
// 用户保存的比例不能被夹紧后的量测值覆盖（见 AGENTS §5.29）。
function intendedPaneWidths(row) {
    return loadPaneWidths() || paneColumnWidths(row);
}
function startPaneDrag(ev, row, splitter, which) {
    if (ev.button !== undefined && ev.button !== 0)
        return;
    if (!paneLayoutWide())
        return;
    ev.preventDefault();
    const total = row.getBoundingClientRect().width;
    const current = intendedPaneWidths(row);
    if (!current || !total)
        return;
    const startLeft = current.left * total;
    const startImage = current.image * total;
    const startX = ev.clientX;
    let pending = { left: current.left, image: current.image };
    splitter.classList.add('dragging');
    document.body.classList.add('ce-pane-resizing');
    try {
        splitter.setPointerCapture(ev.pointerId);
    }
    catch (e) {
        // 老浏览器没有 pointer capture，window 上的监听仍然有效
    }
    const onMove = (moveEv) => {
        const dx = moveEv.clientX - startX;
        if (which === 'left') {
            const maxLeft = total - PANE_FIXED_WIDTH - PANE_MIN_WIDTH.editor - startImage;
            const leftPx = clampPaneWidth(startLeft + dx, PANE_MIN_WIDTH.left, maxLeft);
            pending = { left: leftPx / total, image: startImage / total };
        }
        else {
            const maxImage = total - PANE_FIXED_WIDTH - PANE_MIN_WIDTH.editor - startLeft;
            const imagePx = clampPaneWidth(startImage + dx, PANE_MIN_WIDTH.image, maxImage);
            pending = { left: startLeft / total, image: imagePx / total };
        }
        applyPaneWidths(row, pending);
    };
    const stopDrag = () => {
        window.removeEventListener('pointermove', onMove);
        window.removeEventListener('pointerup', stopDrag);
        window.removeEventListener('pointercancel', stopDrag);
        splitter.classList.remove('dragging');
        document.body.classList.remove('ce-pane-resizing');
        savePaneWidths(pending);
    };
    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', stopDrag);
    window.addEventListener('pointercancel', stopDrag);
}
function nudgePane(row, which, deltaPx) {
    if (!paneLayoutWide())
        return;
    const total = row.getBoundingClientRect().width;
    const current = intendedPaneWidths(row);
    if (!current || !total)
        return;
    let leftPx = current.left * total;
    let imagePx = current.image * total;
    if (which === 'left') {
        const maxLeft = total - PANE_FIXED_WIDTH - PANE_MIN_WIDTH.editor - imagePx;
        leftPx = clampPaneWidth(leftPx + deltaPx, PANE_MIN_WIDTH.left, maxLeft);
    }
    else {
        const maxImage = total - PANE_FIXED_WIDTH - PANE_MIN_WIDTH.editor - leftPx;
        imagePx = clampPaneWidth(imagePx + deltaPx, PANE_MIN_WIDTH.image, maxImage);
    }
    const next = { left: leftPx / total, image: imagePx / total };
    applyPaneWidths(row, next);
    savePaneWidths(next);
}
/**
 * 启动分隔条。DOMContentLoaded 后由 app-core.js 调用一次。
 */
function initPaneSplitters() {
    const row = document.getElementById('mainRow');
    if (!row || typeof row.querySelectorAll !== 'function')
        return;
    const splitters = Array.from(row.querySelectorAll('.pane-splitter'));
    if (splitters.length !== 2)
        return;
    const widths = loadPaneWidths();
    if (widths && paneLayoutWide()) {
        applyPaneWidths(row, widths);
    }
    else if (paneLayoutWide()) {
        // 没保存过比例：把 CSS 默认布局的实际比例写进 ARIA，读屏才能知道当前值。
        const measured = paneColumnWidths(row);
        if (measured)
            setPaneAria(row, measured);
    }
    splitters.forEach((splitter) => {
        const which = splitter.id === 'splitterLeft' ? 'left' : 'image';
        splitter.addEventListener('pointerdown', (ev) => {
            startPaneDrag(ev, row, splitter, which);
        });
        splitter.addEventListener('dblclick', (ev) => {
            ev.preventDefault();
            resetPaneWidths(row);
        });
        splitter.addEventListener('keydown', (ev) => {
            if (ev.key === 'Enter') {
                ev.preventDefault();
                ev.stopPropagation();
                resetPaneWidths(row);
                return;
            }
            if (ev.key !== 'ArrowLeft' && ev.key !== 'ArrowRight')
                return;
            // 冒泡到 document 时全局快捷键会把方向键当「上一张/下一张」（AGENTS §5.21）。
            ev.preventDefault();
            ev.stopPropagation();
            const step = ev.shiftKey ? 2 : 12;
            nudgePane(row, which, ev.key === 'ArrowRight' ? step : -step);
        });
    });
    // 窗口缩放后按保存的比例重新夹紧；只有宽屏才需要。
    // 每次现读 localStorage，不复用启动时的快照——拖拽/微调写盘后，
    // 旧快照会在第一次 resize 时把刚拖的比例盖回去。
    window.addEventListener('resize', () => {
        if (!paneLayoutWide())
            return;
        const saved = loadPaneWidths();
        if (saved)
            applyPaneWidths(row, saved);
    });
}
