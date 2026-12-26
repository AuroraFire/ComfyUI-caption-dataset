"use strict";
/* app-editor.js —— 从 editor/app.js 拆出（1345 行）。（TypeScript 源文件）
 *
 * 这里是唯一源文件；editor/app-editor.js 由 `npm run build` 生成，不要手改产物。
 *
 * 所有 editor/*.js 都是普通 <script>，共享全局作用域，按 tests/script_order.js
 * 的顺序加载。**跨文件调用是隐式的**：函数声明挂在全局对象上，写错名字或漏搬
 * 只有运行时才 undefined。改完跑 tests/run_all.py（含 check_globals.js）。
 *
 * 拆分只按功能块移动，代码一个字符没改。原文件的分块标题保留在下面。
 */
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
    if (magCleanup)
        magCleanup();
    magCleanup = null;
    magApi = null;
    // 悬浮是鼠标特有的交互：触屏设备整个功能不启用，保持原样
    if (!window.matchMedia('(hover: hover) and (pointer: fine)').matches)
        return;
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
    let lastEvent = null; // 滚动、改倍率后用最后一次的鼠标位置重算
    let lastCursorY = null; // 面板该贴上缘还是下缘，由光标在 pane 里的位置决定
    let enabled = state.magOn;
    let zoomIdx = MAG_ZOOMS.indexOf(state.magZoom);
    if (zoomIdx < 0)
        zoomIdx = 1;
    const clamp = (v, lo, hi) => Math.min(Math.max(v, lo), hi);
    function placePanel() {
        // pane 是 overflow:auto 的滚动容器，absolute 元素会跟着内容滚走；
        // fixed + 每次按 pane 可视矩形重算，面板才能一直钉在 pane 可视区里
        const r = pane.getBoundingClientRect();
        if (r.width < 60 || r.bottom < 0 || r.top > window.innerHeight) {
            hide();
            return;
        }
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
        if (!enabled || !img.naturalWidth)
            return;
        lastCursorY = e.clientY;
        const r = img.getBoundingClientRect();
        const cx = e.clientX - r.left;
        const cy = e.clientY - r.top;
        // 光标落在图外（留白/滚动出去）就收起
        if (cx < 0 || cy < 0 || cx > r.width || cy > r.height) {
            hide();
            return;
        }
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
        if (!enabled)
            return;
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
        if (to && stage.contains(to))
            return;
        hide();
    }
    // 头部 +/- 的禁用态由当前倍率决定。
    // 必须让 setZoom 自己调，不要指望各个调用方记得同步：
    // 滚轮、按钮、切图三条路径都要正确，漏一处就会出现"4× 了 + 还能点"。
    function syncZoomButtons() {
        const out = document.getElementById('btnMagOut');
        const inc = document.getElementById('btnMagIn');
        if (out)
            out.disabled = zoomIdx === 0;
        if (inc)
            inc.disabled = zoomIdx === MAG_ZOOMS.length - 1;
    }
    function setZoom(idx) {
        zoomIdx = clamp(idx, 0, MAG_ZOOMS.length - 1);
        state.magZoom = MAG_ZOOMS[zoomIdx];
        const text = MAG_ZOOMS[zoomIdx] + '×';
        zoomTag.textContent = text;
        // 头部的倍率显示和 +/- 按钮跟着同步；面板可能是隐藏的，两边都要更新
        const headLabel = document.getElementById('magZoomLabel');
        if (headLabel)
            headLabel.textContent = text;
        syncZoomButtons();
        if (lastEvent)
            update(lastEvent);
    }
    // 供头部按钮调用：关掉时收回面板；开着且光标还在图上，立刻显示出来
    function setOn(on) {
        enabled = !!on;
        // 重开开关时把 +/- 的禁用态重新对一遍（倍率可能已变过）
        syncZoomButtons();
        if (!enabled) {
            hide();
            return;
        }
        if (lastEvent) {
            panel.hidden = false;
            placePanel();
            update(lastEvent);
        }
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
        if (panel.hidden)
            return;
        placePanel();
        if (lastEvent)
            update(lastEvent);
        else
            hide();
    }, { capture: true, passive: true, signal });
    window.addEventListener('resize', () => {
        if (panel.hidden)
            return;
        placePanel();
        if (lastEvent)
            update(lastEvent);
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
        if (!enabled || !e.altKey)
            return;
        // 到上下限也拦下来：用户按着 Alt 显然是在调倍率，
        // 这时让页面跟着滚一下反而突兀
        e.preventDefault();
        const next = clamp(zoomIdx + (e.deltaY < 0 ? 1 : -1), 0, MAG_ZOOMS.length - 1);
        if (next === zoomIdx)
            return;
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
    if (state.rawMode) {
        renderRawMode(pane);
        return;
    }
    if (!state.sentences.length) {
        renderEmptyCaption(pane);
        updateWordCount();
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
    wireSentenceDrag(pane);
    updateWordCount();
}
/** 空字幕文件的空状态：说明事实，并给出两条真正可用的路径。 */
function renderEmptyCaption(pane) {
    const box = document.createElement('div');
    box.className = 'text-muted small p-3';
    const title = document.createElement('div');
    title.textContent = '这个文件还没有字幕。';
    const hint = document.createElement('div');
    hint.className = 'mt-1';
    hint.textContent = '可以点右上角「重新描述」生成草稿，或点「整段编辑」直接写。';
    box.append(title, hint);
    pane.append(box);
}
/**
 * 整句拖拽：只从 ⠿ 手柄发起（见 buildPair 里的说明）。
 *
 * 提交走 reorderSentences（core.js）：句子换位、seps 走位置槽、新末句清空。
 * 压一次撤销栈，Ctrl+Z 能回到拖动前——和删句/替换同一套快照机制。
 *
 * 拖完必须重绘：句子序号、每句的中文、选词区间都按 index 定位，
 * 换了位置就得整体重算。不重绘的后果是「序号还是旧的、中文对错了句」。
 */
function wireSentenceDrag(pane) {
    if (pane.querySelectorAll('.sent-pair.has-grip').length < 2)
        return;
    enableDragReorder({
        container: pane,
        itemSelector: '.sent-pair.has-grip',
        handleSelector: '.sent-grip',
        orientation: 'vertical',
        onCommit: ({ from, to }) => {
            if (from === to)
                return;
            const { sentences, seps } = reorderSentences(state.sentences, state.seps, from, to);
            pushHistory(`拖动第 ${from + 1} 句到第 ${to + 1} 位`);
            state.sentences = sentences;
            state.seps = seps;
            // 句子内容变了位置，旧译文按句子内容缓存，这里不跟随搬——
            // 译文数组按 index 对应句子，整体重排后必须同步搬，否则中文会串句。
            state.translations = moveInArray(state.translations, from, to);
            markDirty();
            clearWordSelection();
            renderEditor();
            toast(`已把第 ${from + 1} 句移到第 ${to + 1} 位（可撤销）`, 'info');
        },
    });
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
    if (!q || !meta || meta.q !== q)
        return null;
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
        if (!piece)
            return;
        if (k % 2 === 1) {
            // 奇数下标 = 被捕获的单词
            const w = document.createElement('span');
            w.className = 'word';
            w.textContent = piece;
            w.dataset.word = piece;
            w.title = '左键选中；右键收藏';
            if (wordHasHit(piece.toLowerCase(), hits))
                w.classList.add('hit');
            bindFavoriteContextMenu(w, piece);
            frag.append(w);
        }
        else {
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
            const sorted = [wordPick.anchor, pos].sort((x, y) => x - y);
            range = [sorted[0], sorted[1]];
        }
        else {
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
    const firstOff = offsets[range[0]];
    const lastOff = offsets[range[1]];
    const start = firstOff ? firstOff.start : 0;
    const end = lastOff ? lastOff.end : start;
    const text = original.slice(start, end);
    if (!text)
        return;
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
        if (!confirm(`从英文里删除这段？\n\n${picked}\n\n可以撤销。`))
            return;
        applyEnglishEdit(index, picked, '', `删除「${picked.slice(0, 16)}」`, start, end);
    }));
    // 查一下这句的中文，把选中的英文单独翻出来供参考
    bar.append(mk('翻译选中', 'btn-outline-light', async () => {
        try {
            const out = await api('/translate', {
                method: 'POST',
                body: JSON.stringify({ sentences: [picked] }),
            });
            const r = (out.results || [])[0];
            const text = r && r.translated ? r.translated
                : (r && r.error ? `失败：${r.error}` : '(无结果)');
            showResultDialog('选中片段译文', picked, text);
        }
        catch (e) {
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
    if (top < 8)
        top = Math.min(lastRect.bottom + 8, window.innerHeight - 48);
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
    if (aliasEl) {
        aliasEl.textContent = '';
        aliasEl.hidden = true;
    }
    const input = document.getElementById('replaceInput');
    input.value = '';
    renderSuggest([]);
    document.getElementById('replaceSuggestWrap').hidden = true;
    removeSelectionBar();
    const favSearch = document.getElementById('favoriteSearch');
    if (favSearch)
        favSearch.value = '';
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
//
// `searchEpoch` 在保存设置时自增，作为缓存键的一部分：切换语义检索开关后
// 同一个词的结果形状会变（关闭只有字面结果，开启会补足到 limit），
// 若键里不含版本号，切完开关会一直拿到切换前的旧结果，直到缓存写满或手动刷新。
// 只认「已保存」的状态：服务端行为只在保存时变，读 DOM 反而可能与真实配置不符。
let searchEpoch = 0;
const tagSearchCache = new Map();
/** 作废全部搜索结果缓存。保存设置后调用（数据源可能已变）。 */
function invalidateTagSearchCache() {
    searchEpoch += 1;
    tagSearchCache.clear();
}
async function searchTags(q, limit = 12) {
    const key = `${q}\u0000${limit}\u0000${searchEpoch}`;
    if (tagSearchCache.has(key))
        return tagSearchCache.get(key);
    try {
        const out = await api(`/tags/search?q=${encodeURIComponent(q)}&limit=${limit}`);
        const items = Array.isArray(out.items) ? out.items : [];
        // 缓存上限兜底：弹窗里可能来回试很多词，别让它无限涨
        if (tagSearchCache.size > 200)
            tagSearchCache.clear();
        tagSearchCache.set(key, items);
        return items;
    }
    catch {
        return [];
    }
}
async function lookupTag(name) {
    try {
        const out = await api(`/tags/lookup?name=${encodeURIComponent(name)}`);
        return out.found ? out.item : null;
    }
    catch {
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
    if (!word)
        return;
    // 词库能直接命中就省一次翻译调用
    const hit = await lookupTag(word);
    if (token !== replaceToken)
        return;
    if (hit) {
        const zh = document.getElementById('replaceOriginalZh');
        zh.textContent = hit.zh ? `≈ ${hit.zh}` : '';
        zh.title = `Danbooru tag · 热度 ${hit.count.toLocaleString()}`
            + (hit.category ? ` · ${hit.category}` : '');
        // 顺手记到待替换上下文里：用户在弹窗里点 ☆ 收藏时直接用这份中文，
        // 不用后端再查一次词库/翻译。
        if (pendingReplace)
            pendingReplace.zh = hit.zh || '';
        await loadTagSuggestions(word, token, hit);
        return;
    }
    // 词库没有 → 用机器翻译给个意思，再用中文反查英文候选。
    // tooltip 必须清掉：上面那次命中的热度会留在 title 上，
    // 让人以为这个词也是 Danbooru tag（实测 countershaded 挂着 breasts 的热度）。
    const zhEl = document.getElementById('replaceOriginalZh');
    zhEl.title = '机器翻译，仅供参考';
    const zhText = await translateOne(word, 'en', 'zh');
    if (token !== replaceToken)
        return;
    if (zhText) {
        zhEl.textContent = '≈ ' + zhText;
        if (pendingReplace)
            pendingReplace.zh = zhText;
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
    if (token !== replaceToken)
        return;
    const original = wordStem(word);
    // 语义扩展项（source=semantic）优先保留：它们是「字面没命中、由向量检索补上」
    // 的候选，正是这个功能存在的理由，不能被同词干过滤或 slice 截掉。
    const semantic = items.filter((i) => i && i.source === 'semantic' && i.name);
    const literal = items.filter((i) => i && i.source !== 'semantic' && i.name);
    const siblings = [
        ...semantic.map((i) => i.name),
        ...literal.map((i) => i.name).filter((n) => wordStem(n) !== original),
    ].slice(0, 6);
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
    if (token !== replaceToken)
        return;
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
        // 语义扩展项前置一个 ≈，标题里标来源——让用户知道这条是「猜的」，
        // 与确定命中的字面结果区分开（source 由后端给，默认 exact）。
        const isSemantic = !!(m && m.source === 'semantic');
        if (isSemantic) {
            b.classList.add('suggest-semantic');
            const mark = document.createElement('span');
            mark.className = 'chip-sem';
            mark.textContent = '≈';
            b.prepend(mark);
        }
        const semNote = isSemantic ? '语义扩展' : '';
        // 有热度/中文就带上，帮用户判断哪个更常见
        if (m) {
            b.title = [semNote, m.zh || '',
                m.count ? `热度 ${m.count.toLocaleString()}` : '']
                .filter(Boolean).join(' · ') || '左键填入替换框；右键收藏';
            if (m.zh) {
                const z = document.createElement('span');
                z.className = 'chip-zh';
                z.textContent = m.zh;
                b.append(z);
            }
        }
        else {
            b.title = '左键填入替换框；右键收藏';
        }
        b.onclick = () => fillReplaceInput(w);
        bindFavoriteContextMenu(b, w, m ? m.zh || '' : '');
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
    }
    catch {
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
            if (token !== replaceToken)
                return;
            if (document.getElementById('replaceInput').value.trim() !== text)
                return;
            if (dictHits.length) {
                showInputChips(dictHits.map((i) => i.name), dictHits);
            }
            else {
                // 词库没收录这个中文说法，退回机器翻译
                const en = await translateOne(text, 'zh', 'en');
                if (token !== replaceToken)
                    return;
                if (document.getElementById('replaceInput').value.trim() !== text)
                    return;
                const names = dedupe(expandEnglish(en));
                showInputChips(names, names.map((n) => ({ name: n })));
            }
        }, 600);
    }
    else {
        // 英文 → 回一句中文，帮用户确认没写错
        modeEl.textContent = '';
        wrap.hidden = true;
        inputHelpTimer = setTimeout(async () => {
            const token = replaceToken;
            const zh = await translateOne(text, 'en', 'zh');
            if (token !== replaceToken)
                return;
            if (document.getElementById('replaceInput').value.trim() !== text)
                return;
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
        // 与「还能怎么说」列表一致：语义扩展项前置 ≈，标题标来源。
        const isSemantic = !!(m && m.source === 'semantic');
        if (isSemantic) {
            b.classList.add('suggest-semantic');
            const mark = document.createElement('span');
            mark.className = 'chip-sem';
            mark.textContent = '≈';
            b.prepend(mark);
        }
        const semNote = isSemantic ? '语义扩展' : '';
        b.title = [semNote, m.zh || '', m.count ? `热度 ${m.count.toLocaleString()}` : '']
            .filter(Boolean).join(' · ') || '左键填入替换框；右键收藏';
        if (m.zh || m.count)
            b.title += '；右键收藏';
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
/* 原文模式（整段自由编辑）                                             */
/*                                                                     */
/* 把整个文件渲染成一个大文本框，随便改（改标点、加删句子、重排）。     */
/* 点「应用并重新切句」时才写回 state：重新切句 → 句子数可能变 → 中文   */
/* 全部作废（新切出来的句子对不上旧的）。所以这是「粗改」的入口，      */
/* 精确改单个词/中文仍回逐句视图。                                      */
/* ------------------------------------------------------------------ */
/** 工具栏「整段编辑」：进出整段模式。 */
function toggleRawMode() {
    if (!state.currentStem) {
        toast('先选一个文件', 'warning');
        return;
    }
    if (!state.rawMode) {
        // 进入前若有中文，提醒改完应用会清掉（用户点「应用」才真的清，这里只是预警）
        const hasZh = state.translations.some((t) => t && 'text' in t && t.text);
        if (hasZh && !confirm('整段改完点「应用」会重新切句，所有中文译文需要重翻。继续？')) {
            return;
        }
        // 和 tag 模式互斥：进整段编辑就退出 tag 模式
        state.tagMode = false;
        syncTagModeButton();
        state.rawMode = true;
    }
    else {
        // 退出不应用 = 放弃改动，回到逐句视图（state 没被改过，安全）
        state.rawMode = false;
    }
    syncRawModeButton();
    renderEditor();
}
function syncRawModeButton() {
    const btn = document.getElementById('btnRaw');
    if (!btn)
        return;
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
    if (force)
        tagGlossCache.clear();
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
            if (seen.has(k))
                return false;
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
                if (zh)
                    withZh += 1;
                else if (zh === null)
                    failed += 1; // 查询失败，不算"确实没有"
                done += 1;
                btn.textContent = `查中文 ${done}/${todo.length}…`;
            }
        };
        await Promise.all(Array.from({ length: Math.min(CONCURRENCY, todo.length) }, worker));
        // 补进芯片：重绘整屏比逐个定位更简单，而且缓存已经热了
        renderEditor();
        // 失败单独的提示：那批没有进缓存，换好引擎再点一次就会重试。
        // 混进"没查到"里会让人以为这些 tag 本来就无解。
        if (failed) {
            toast(`${failed} 个 tag 查询失败（引擎不可用），换好引擎后再点一次即可重试`, 'warning');
        }
        const missing = todo.length - withZh - failed;
        if (missing) {
            toast(`完成：${withZh} 个有中文，${missing} 个没查到`
                + (state.tagGlossTranslate ? '' : '（可开「机翻补全」再试）'), 'info');
        }
        else if (withZh) {
            toast(`完成：${withZh} 个 tag 都有中文了`, 'success');
        }
        else if (!failed) {
            // 全都没有中文、也没有失败：词库确实没收录，别报"都有中文了"
            toast('这些 tag 词库里没有中文', 'info');
        }
    }
    catch (e) {
        toast('查中文失败：' + e.message, 'danger');
    }
    finally {
        btn.disabled = false;
        btn.textContent = old;
    }
}
/** 查一个 tag 的中文并写缓存；缓存键统一小写，避免大小写重复查。 */
async function resolveTagGlossAndCache(tag) {
    const key = tag.toLowerCase();
    if (tagGlossCache.has(key))
        return tagGlossCache.get(key);
    const zh = await resolveTagGloss(tag);
    // null = 这次没查成，不写缓存，下次还会重试（见 resolveTagGloss 的三态说明）
    if (zh !== null)
        tagGlossCache.set(key, zh);
    return zh;
}
async function translateRange(indices, force) {
    if (!indices.length)
        return;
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
            if (!r)
                return;
            if (r.error) {
                state.translations[srcIndex] = { error: r.error };
            }
            else {
                state.translations[srcIndex] = { text: r.translated };
            }
        });
        renderEditor();
        const cached = out.cached || 0;
        if (out.errors) {
            toast(`完成，${out.errors} 句失败（缓存命中 ${cached}）`, 'warning');
        }
        else {
            toast(`翻译完成，缓存命中 ${cached} 句`, 'success');
        }
    }
    catch (e) {
        toast('翻译失败：' + e.message, 'danger');
        if (/模型|gguf|显存|model|memory/i.test(e.message || '')) {
            toast('可打开「设置 › 模型准备」下载低显存模型或切换本地模型路径', 'info');
        }
    }
    finally {
        btn.disabled = false;
        btn.textContent = old;
    }
}
/* ------------------------------------------------------------------ */
/* 保存                                                                */
/* ------------------------------------------------------------------ */
async function save() {
    if (!state.currentStem)
        return;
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
    }
    catch (e) {
        toast('保存失败：' + e.message, 'danger');
    }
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
    if (!sameQuery)
        findState.cursor = -1;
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
    }
    else if (!total) {
        countEl.textContent = '没有匹配';
    }
    else {
        const cur = findState.cursor >= 0 ? findState.cursor + 1 : 0;
        countEl.textContent = cur ? `第 ${cur} / ${total} 处` : `${total} 处`;
    }
    // 导航/置换按钮在没有匹配时置灰，避免点了没反应
    document.getElementById('btnFindPrev').disabled = total === 0;
    document.getElementById('btnFindNext').disabled = total === 0;
    document.getElementById('btnReplaceOne').disabled =
        total === 0 || findState.cursor < 0;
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
    if (!m)
        return;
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
    if (!total)
        return;
    if (findState.cursor < 0) {
        findState.cursor = dir > 0 ? 0 : total - 1;
    }
    else {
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
    const oldSentences = changedIndexes.map((i) => state.sentences[i]);
    if (oldSentences.length) {
        // 注意：这里拿到的已是新句，旧句在 pushHistory 快照里。
        // 用快照里的句子去 forget 才删得对。
    }
    renderEditor();
    if (changedIndexes.length)
        toast(`已替换 ${changedIndexes.length} 句（可撤销）`, 'success');
}
function replaceOne() {
    if (findState.cursor < 0) {
        toast('先「下一处」定位要替换的位置', 'info');
        return;
    }
    const m = findState.matches[findState.cursor];
    if (!m)
        return;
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
    if (!total)
        return;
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
    if (!uniq.length)
        return;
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
