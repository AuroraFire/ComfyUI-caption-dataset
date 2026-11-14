/**
 * ComfyUI 前端扩展：为字幕编辑器提供快捷键与菜单入口。
 *
 * 编辑器本身是独立页面 /caption-editor。这个扩展只做导航，不碰画布逻辑。
 *
 * 关于入口的三条冗余路径（任何一条可用即可）：
 *   1. keybindings 字段 + commandService —— 支持它的前端会出现在快捷键设置里
 *   2. 菜单按钮 —— 时机敏感，画布容器可能晚于 setup() 出现，所以轮询等待
 *   3. document 捕获阶段监听 —— 最后的兜底，不依赖任何前端 API
 *
 * 三条都失效也不会抛错影响画布：最坏情况是只能手输网址。
 */

import { app } from "../../scripts/app.js";

console.log("[caption-dataset] 扩展脚本已执行（模块顶层）");

const EDITOR_URL = "/caption-editor";
const OPEN_EDITOR = "CaptionEditor.Open";
const BTN_ID = "caption-editor-menu-item";

// Ctrl+Alt+E. Ctrl+Shift+E is already taken by Comfy.Graph.ConvertToSubgraph and the
// frontend refuses to register a duplicate (visible as a red toast), so this combo was
// picked by reading the built-in table: ctrl+alt only occupies Enter (Interrupt).
// Note: with Alt held, Chrome reports the *layout* character, so a non-QWERTY layout may
// deliver a different key — the handler therefore accepts the physical code too.
const HOTKEY = { ctrl: true, alt: true, key: "e" };

/**
 * 在 ComfyUI 内部打开编辑器。
 *
 * 为什么不用 window.open：
 * ComfyUI Desktop 是 Electron 应用，window.open 会被交给系统浏览器处理，
 * 结果是跳到外部 Chrome 而不是留在 ComfyUI 里。所以改成同文档的全屏浮层，
 * 用 iframe 载入编辑器 —— 整个过程不离开 ComfyUI，画布状态也不受影响。
 *
 * 浮层自己带关闭按钮和 Esc 退出，编辑器页内的「← 画布」通过 postMessage
 * 通知这里关掉浮层（见编辑器里的 backToCanvas）。
 */
const OVERLAY_ID = "caption-editor-overlay";

function openEditor() {
  if (document.getElementById(OVERLAY_ID)) {
    // 已经开着就切到前台，不要重复创建
    document.getElementById(OVERLAY_ID).style.display = "flex";
    return;
  }

  const overlay = document.createElement("div");
  overlay.id = OVERLAY_ID;
  overlay.style.cssText = [
    "position:fixed",
    "inset:0",
    // 必须压过画布上所有面板与浮层（ComfyUI 自身的浮层用到 1000+）
    "z-index:2147483000",
    "display:flex",
    "flex-direction:column",
    "background:#1a1a1e",
  ].join(";");

  // 顶部条：只留关闭按钮和 Esc 提示。
  // 标题不重复写——编辑器自己的导航栏已经有「散文字幕编辑器」了。
  const bar = document.createElement("div");
  bar.style.cssText = [
    "display:flex",
    "align-items:center",
    "justify-content:flex-end",
    "gap:8px",
    "padding:4px 10px",
    "background:#232327",
    "border-bottom:1px solid #34343a",
    "color:#ddd",
    "font-size:12px",
    "flex:0 0 auto",
  ].join(";");

  const hint = document.createElement("span");
  hint.textContent = "Esc 关闭返回画布";
  hint.style.cssText = "font-size:11px;color:#888";

  const close = document.createElement("button");
  close.type = "button";
  close.textContent = "✕ 关闭";
  close.style.cssText = [
    "padding:3px 10px",
    "border-radius:4px",
    "border:1px solid #4a4a52",
    "background:#2d2d33",
    "color:#e8e8ea",
    "font-size:12px",
    "cursor:pointer",
  ].join(";");
  close.onclick = closeEditor;

  bar.append(hint, close);

  const frame = document.createElement("iframe");
  // 不带 from=tab：这个标记只用于「独立标签页」场景，浮层里不需要
  frame.src = EDITOR_URL;
  frame.style.cssText = "flex:1 1 auto;width:100%;border:0;display:block";

  overlay.append(bar, frame);
  document.body.appendChild(overlay);

  // Esc 关闭。挂在 window 上而不是 iframe 内 —— 焦点在 iframe 里时
  // 键盘事件不会冒泡到父文档，所以 iframe 也会自己发消息过来。
  window.addEventListener("keydown", onOverlayKeydown, true);
  window.addEventListener("message", onEditorMessage);

  // 打开后给 iframe 焦点，方便直接操作
  setTimeout(() => {
    try {
      frame.focus();
    } catch {
      // 忽略
    }
  }, 100);
}

function onOverlayKeydown(ev) {
  if (ev.key !== "Escape") return;
  if (!document.getElementById(OVERLAY_ID)) return;
  ev.preventDefault();
  ev.stopPropagation();
  closeEditor();
}

function onEditorMessage(ev) {
  // 只接受同源消息，避免任意页面发指令
  if (ev.origin !== window.location.origin) return;
  if (ev.data && ev.data.type === "caption-editor:close") {
    closeEditor();
  }
}

function closeEditor() {
  const overlay = document.getElementById(OVERLAY_ID);
  if (!overlay) return;
  overlay.remove();
  window.removeEventListener("keydown", onOverlayKeydown, true);
  window.removeEventListener("message", onEditorMessage);
}

/** 注册命令，供命令面板和快捷键绑定使用。前端版本差异大，逐个试。 */
function registerCommand() {
  const spec = {
    id: OPEN_EDITOR,
    label: "打开字幕编辑器",
    icon: "pi pi-pencil",
    function: openEditor,
  };
  const candidates = [
    () => app.extensionManager?.command?.registerCommand?.(spec),
    () => app.extensionManager?.commandStore?.registerCommand?.(spec),
    () => app.commandService?.registerCommand?.(spec),
    () => app.registerCommand?.(spec),
  ];
  for (const fn of candidates) {
    try {
      if (fn() !== undefined && fn() !== false) return true;
    } catch {
      // 换下一个
    }
  }
  return false;
}

/** 绑定快捷键，同时兼容两种服务命名。 */
function bindHotkey() {
  const services = [
    app.extensionManager?.keybinding,
    app.extensionManager?.keybindingService,
    app.keybindingService,
  ];
  for (const svc of services) {
    try {
      if (svc?.addKeybinding) {
        svc.addKeybinding({ combo: HOTKEY, commandId: OPEN_EDITOR });
        return true;
      }
    } catch {
      // 换下一个
    }
  }
  return false;
}

/** 判断事件是否命中我们的组合键。 */
function isHotkey(ev) {
  if (!ev.ctrlKey || !ev.altKey || ev.shiftKey) return false;
  // Alt 按下时 key 可能是布局字符，所以同时认物理键位
  return ev.key === "e" || ev.key === "E" || ev.code === "KeyE";
}

const POS_KEY = "captionEditor.buttonPos";
const HIDDEN_KEY = "captionEditor.buttonHidden";

/**
 * 把按钮做成可拖拽的浮动按钮。
 *
 * 之前的做法是绝对定位在画布顶部居中，结果正好压住工作流标签栏
 * （标签栏 y≈16~53，按钮 y≈24~53，完全重叠）。浮动按钮让用户自己决定位置，
 * 位置存 localStorage，下次打开还在原处。
 *
 * 三个坑：
 *  1. `.comfy-menu` 在当前前端里是 display:none 的遗留容器，插进去等于隐形。
 *  2. setup() 时容器可能还没渲染，所以轮询等待。
 *  3. 拖拽结束要用 pointerup 而不是 mouseup —— 后者在触屏和触控板上会漏。
 */
function installMenuButton() {
  if (document.getElementById(BTN_ID)) return true;

  // 用户右键隐藏过就不再重建。快捷键始终可用，所以不会失去入口。
  try {
    if (localStorage.getItem(HIDDEN_KEY) === "1") return true;
  } catch {
    // 忽略
  }

  const candidates = ["#graph-canvas-container", ".graph-canvas-container", "#graph-canvas"];
  let host = null;
  for (const sel of candidates) {
    const el = document.querySelector(sel);
    if (!el) continue;
    const cs = getComputedStyle(el);
    if (cs.display === "none" || cs.visibility === "hidden") continue;
    if (!el.getBoundingClientRect().width) continue;
    host = el;
    break;
  }
  if (!host) return false;

  const btn = document.createElement("button");
  btn.id = BTN_ID;
  btn.type = "button";
  btn.textContent = "字幕编辑器";
  btn.title = "打开散文字幕编辑器（Ctrl+Alt+E）· 可拖动";

  // 默认放左下角：避开顶部标签栏、右侧面板和底部工具栏
  const saved = loadPos();
  const base = [
    "position:absolute",
    "z-index:1200",
    "padding:5px 12px",
    "border-radius:6px",
    "border:1px solid #4a4a52",
    "background:rgba(38,38,42,.94)",
    "color:#e8e8ea",
    "font-size:12px",
    "line-height:1.6",
    "cursor:grab",
    "white-space:nowrap",
    "user-select:none",
    "box-shadow:0 2px 8px rgba(0,0,0,.35)",
    "touch-action:none",
  ];
  if (saved) {
    base.push(`left:${saved.left}px`, `top:${saved.top}px`);
  } else {
    // 默认落点：左侧工具栏右边、底部状态栏上方。
    // left 要避开左侧图标栏（约 60px），bottom 要避开 fps 那类角标（约 120px）。
    base.push("left:72px", "bottom:140px");
  }
  btn.style.cssText = base.join(";");

  // 拖动与点击要区分：移动超过阈值才算拖拽，否则仍当作点击打开编辑器
  let dragging = false;
  let moved = false;
  let startX = 0;
  let startY = 0;
  let originLeft = 0;
  let originTop = 0;

  btn.addEventListener("pointerdown", (ev) => {
    if (ev.button !== 0) return;
    dragging = true;
    moved = false;
    startX = ev.clientX;
    startY = ev.clientY;

    const hostRect = host.getBoundingClientRect();
    const btnRect = btn.getBoundingClientRect();
    originLeft = btnRect.left - hostRect.left;
    originTop = btnRect.top - hostRect.top;

    btn.style.cursor = "grabbing";
    // 一旦开始拖，就把 bottom 换成 top，避免两种定位基准混用
    btn.style.bottom = "auto";
    btn.style.left = `${originLeft}px`;
    btn.style.top = `${originTop}px`;

    btn.setPointerCapture?.(ev.pointerId);
  });

  btn.addEventListener("pointermove", (ev) => {
    if (!dragging) return;
    const dx = ev.clientX - startX;
    const dy = ev.clientY - startY;
    if (!moved && Math.abs(dx) + Math.abs(dy) < 4) return;
    moved = true;

    const hostRect = host.getBoundingClientRect();
    // 限制在容器内，别拖丢
    const maxLeft = Math.max(0, hostRect.width - btn.offsetWidth - 2);
    const maxTop = Math.max(0, hostRect.height - btn.offsetHeight - 2);
    const left = Math.min(maxLeft, Math.max(0, originLeft + dx));
    const top = Math.min(maxTop, Math.max(0, originTop + dy));
    btn.style.left = `${left}px`;
    btn.style.top = `${top}px`;
  });

  const endDrag = (ev) => {
    if (!dragging) return;
    dragging = false;
    btn.style.cursor = "grab";
    try {
      btn.releasePointerCapture?.(ev.pointerId);
    } catch {
      // 忽略
    }
    if (moved) {
      savePos(parseFloat(btn.style.left) || 0, parseFloat(btn.style.top) || 0);
    }
  };
  btn.addEventListener("pointerup", endDrag);
  btn.addEventListener("pointercancel", endDrag);

  btn.addEventListener("click", (ev) => {
    // 拖拽结束时浏览器仍会发 click，这里必须拦掉，否则拖完就跳转
    if (moved) {
      ev.preventDefault();
      ev.stopPropagation();
      moved = false;
      return;
    }
    openEditor();
  });

  // 右键：隐藏按钮 / 重置位置。
  // 不给「永久删除」的选项——用户找不到按钮时会以为功能坏了。
  btn.addEventListener("contextmenu", (ev) => {
    ev.preventDefault();
    ev.stopPropagation();
    const choice = confirm(
      "字幕编辑器按钮\n\n" +
      "确定 = 隐藏按钮（用 Ctrl+Alt+E 仍可打开编辑器，\n" +
      "在 ComfyUI 设置里或在控制台运行下面命令可恢复：\n" +
      "localStorage.removeItem('captionEditor.buttonHidden')）\n\n" +
      "取消 = 保持显示",
    );
    if (!choice) return;
    try {
      localStorage.setItem(HIDDEN_KEY, "1");
    } catch {
      // 忽略
    }
    btn.remove();
  });

  try {
    if (getComputedStyle(host).position === "static") {
      host.style.position = "relative";
    }
  } catch {
    // 忽略
  }

  host.appendChild(btn);
  return true;
}

function loadPos() {
  try {
    const raw = localStorage.getItem(POS_KEY);
    if (!raw) return null;
    const p = JSON.parse(raw);
    if (typeof p.left === "number" && typeof p.top === "number") return p;
  } catch {
    // 忽略损坏的值
  }
  return null;
}

function savePos(left, top) {
  try {
    localStorage.setItem(POS_KEY, JSON.stringify({ left, top }));
  } catch {
    // 隐私模式下写不进去，忽略
  }
}

function waitForMenuButton(attempt = 0) {
  if (installMenuButton()) return;
  if (attempt > 40) return; // ~10 秒后放弃，不无限轮询
  setTimeout(() => waitForMenuButton(attempt + 1), 250);
}

/** 兜底：不依赖前端 API 的键盘监听，捕获阶段先于画布拿到事件。 */
function installKeyFallback() {
  document.addEventListener(
    "keydown",
    (ev) => {
      const t = ev.target;
      const typing =
        t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.isContentEditable);
      if (typing) return;

      if (isHotkey(ev)) {
        ev.preventDefault();
        ev.stopPropagation();
        openEditor();
      }
    },
    true,
  );
}

app.registerExtension({
  name: "CaptionEditor.Hotkey",

  // 支持读取该字段的前端会把快捷键显示在「设置 → 快捷键」里
  keybindings: [{ combo: HOTKEY, commandId: OPEN_EDITOR }],

  async setup() {
    const cmdOk = registerCommand();
    if (cmdOk) bindHotkey();

    installKeyFallback();
    waitForMenuButton();

    console.log(
      `[caption-dataset] 字幕编辑器入口就绪：Ctrl+Alt+E → ${EDITOR_URL}` +
        (cmdOk ? "（命令已注册）" : "（仅快捷键+菜单）"),
    );
  },
});
