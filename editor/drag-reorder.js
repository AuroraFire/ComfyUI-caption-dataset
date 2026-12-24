"use strict";
/* drag-reorder.js —— 三处拖拽排序共用的 pointer 拖拽内核（TypeScript 源文件）
 *
 * 这里是唯一源文件；editor/drag-reorder.js 由 `npm run build` 生成，不要手改产物。
 *
 * tag chip / 散文整句 / 左栏文件列表都用它。做成一个内核而不是各写一份的原因：
 * 「什么时候算拖拽」「落点怎么算」「拖完怎么不误触发一次 click」这三件事
 * 每处都要一模一样，任何一处漏掉，表现都是「偶尔莫名打开了一个文件」
 * 或「拖了没反应」这类极难复现的问题。
 *
 * 为什么不用 HTML5 原生 draggable：
 *   1. Electron 里原生拖拽生成系统级幽灵快照，样式不可控；
 *   2. 触屏与手写板上原生 drag 事件不触发（pointer 事件三者统一）；
 *   3. dragover 必须 preventDefault 才允许 drop，漏一处整个功能静默失效。
 *
 * 为什么拖动期间只加 class、不插入 DOM 节点：
 *   插入指示元素会改变布局 → 被拖元素位置跳动 → 落点计算抖动，
 *   实测表现为指示线来回闪。改成在目标条目上挂 ::before/::after 画线。
 *
 * 加载顺序见 tests/script_order.js：本文件在 core.js 之后、app-*.js 之前。
 */
// 按下后移动超过这个距离才算拖拽。太小则手抖就触发（点击变拖拽），
// 太大则要拖很长才「解锁」（像卡住）。5px 是常见校准值。
const DRAG_THRESHOLD = 5;
// 拖到容器边缘多少像素内开始自动滚动，以及每次滚多少
const DRAG_EDGE = 28;
const DRAG_SCROLL_STEP = 14;
/**
 * 给 container 里的 itemSelector 元素启用拖拽重排。
 *
 * container        事件委托与落点计算的容器
 * itemSelector     条目的选择器
 * handleSelector   只从这个子元素发起拖拽（整句的 ⠿）
 * ignoreSelector   这些子元素上按下不拖（tag 的 × 按钮）
 * orientation      'vertical' 一列（列表视图）；'flow' 可换行的流/网格
 *                  （tag、缩略图网格），落点按「先比行、再比列」的阅读顺序算；
 *                  也可传返回它的函数（左栏缩略图视图两列网格 vs 列表视图一列）
 * lineClass        指示线样式类（保留解构兼容原入参）
 * canDrag          返回 false 时这次按下不进入拖拽
 * onCommit         ({from, to}) => void，to 是移动后的最终下标
 * 返回 { destroy() }；container/itemSelector 缺失或 onCommit 非函数时返回 null。
 */
function enableDragReorder(opts) {
    const { container, itemSelector, handleSelector = null, ignoreSelector = null, orientation = 'vertical', lineClass = 'list-line', canDrag = null, onCommit, } = (opts || {});
    if (!container || !itemSelector || typeof onCommit !== 'function')
        return null;
    // lineClass 保留解构与默认值以兼容原入参，原实现未读取它
    void lineClass;
    const items = () => [...container.querySelectorAll(itemSelector)];
    let ctx = null;
    function lineTarget(ev) {
        // orientation 允许传函数：左栏在缩略图视图下是两列网格（flow），
        // 切回列表视图又变成一列（vertical），同一个容器两种排法。
        const orient = typeof orientation === 'function' ? orientation() : orientation;
        const list = items();
        let target = null;
        let after = false;
        for (let i = 0; i < list.length; i += 1) {
            const el = list[i];
            if (ctx && el === ctx.item)
                continue;
            const r = el.getBoundingClientRect();
            if (orient === 'vertical') {
                if (ev.clientY < r.top + r.height / 2) {
                    target = el;
                    after = false;
                    break;
                }
                target = el;
                after = true;
                continue;
            }
            // flow / grid：先判断是不是在更靠下的行，是就跳到下一行继续找；
            // 同一行里按水平中点判断前后。这样换行的 chip 流与两列网格都对。
            if (ev.clientY < r.top) {
                target = el;
                after = false;
                break;
            }
            if (ev.clientY <= r.bottom) {
                if (ev.clientX < r.left + r.width / 2) {
                    target = el;
                    after = false;
                    break;
                }
                target = el;
                after = true;
                continue;
            }
            target = el;
            after = true;
        }
        return { target, after };
    }
    function clearMarks() {
        container.querySelectorAll('.drag-drop-before, .drag-drop-after')
            .forEach((el) => el.classList.remove('drag-drop-before', 'drag-drop-after'));
    }
    function autoScroll(ev) {
        // 找最近的可滚动祖先：左栏是 #fileList 自己，正文是 #editorPane
        let box = container;
        while (box && box !== document.body) {
            const style = getComputedStyle(box);
            if (/(auto|scroll)/.test(style.overflowY) && box.scrollHeight > box.clientHeight)
                break;
            box = box.parentElement;
        }
        if (!box || box === document.body)
            return;
        const r = box.getBoundingClientRect();
        if (ev.clientY < r.top + DRAG_EDGE)
            box.scrollTop -= DRAG_SCROLL_STEP;
        else if (ev.clientY > r.bottom - DRAG_EDGE)
            box.scrollTop += DRAG_SCROLL_STEP;
    }
    function onPointerDown(ev) {
        if (ev.button !== 0 || ctx)
            return;
        const target = ev.target;
        const item = target.closest && target.closest(itemSelector);
        if (!item || !container.contains(item))
            return;
        if (handleSelector && !(target.closest && target.closest(handleSelector)))
            return;
        if (ignoreSelector && target.closest && target.closest(ignoreSelector))
            return;
        // 输入控件与按钮不参与拖拽：在它们上面按下，用户想的是「操作这个控件」
        if (target.closest && target.closest('input, textarea, select, button')
            && !(handleSelector && target.closest(handleSelector)))
            return;
        if (canDrag && !canDrag())
            return;
        ctx = {
            item,
            pointerId: ev.pointerId,
            startX: ev.clientX,
            startY: ev.clientY,
            started: false,
            drop: null,
        };
        window.addEventListener('pointermove', onPointerMove, true);
        window.addEventListener('pointerup', onPointerUp, true);
        window.addEventListener('pointercancel', onPointerUp, true);
    }
    function onPointerMove(ev) {
        if (!ctx)
            return;
        if (!ctx.started) {
            const dx = ev.clientX - ctx.startX;
            const dy = ev.clientY - ctx.startY;
            if (Math.hypot(dx, dy) < DRAG_THRESHOLD)
                return;
            ctx.started = true;
            ctx.item.classList.add('dragging');
            container.classList.add('drag-active');
            // 阈值一过就阻止默认行为：拦住文字选中与原生拖影。
            // 放在这里而不是 pointerdown，是为了「只是点一下」时不打断输入焦点。
            ev.preventDefault();
        }
        autoScroll(ev);
        const { target, after } = lineTarget(ev);
        clearMarks();
        if (target) {
            target.classList.add(after ? 'drag-drop-after' : 'drag-drop-before');
            const list = items();
            const srcIdx = list.indexOf(ctx.item);
            const insertAt = list.indexOf(target) + (after ? 1 : 0);
            // 把「插入到第 insertAt 个之前」换算成移动后的最终下标
            let to = insertAt > srcIdx ? insertAt - 1 : insertAt;
            if (to < 0)
                to = 0;
            if (to > list.length - 1)
                to = list.length - 1;
            ctx.drop = { target, after, from: srcIdx, to };
        }
        else {
            ctx.drop = null;
        }
    }
    function onPointerUp() {
        if (!ctx)
            return;
        const snap = ctx;
        ctx = null;
        window.removeEventListener('pointermove', onPointerMove, true);
        window.removeEventListener('pointerup', onPointerUp, true);
        window.removeEventListener('pointercancel', onPointerUp, true);
        snap.item.classList.remove('dragging');
        container.classList.remove('drag-active');
        clearMarks();
        if (!snap.started)
            return; // 只是点了一下，交给原有 click 逻辑
        // 拖完吞掉随之而来的一次 click，否则会顺带选中/打开被拖的那一条。
        const swallow = (e) => { e.stopPropagation(); e.preventDefault(); };
        window.addEventListener('click', swallow, { capture: true, once: true });
        // 兜底：某些情况下 click 根本不来（拖到容器外松手），下一轮任务清掉它，
        // 免得监听器一直挂着吞掉用户后面真正的那次点击。
        setTimeout(() => window.removeEventListener('click', swallow, true), 0);
        if (!snap.drop)
            return;
        if (snap.drop.from === snap.drop.to)
            return; // 原地落位：不算改动
        onCommit({ from: snap.drop.from, to: snap.drop.to });
    }
    container.addEventListener('pointerdown', onPointerDown);
    return {
        destroy() { container.removeEventListener('pointerdown', onPointerDown); },
    };
}
