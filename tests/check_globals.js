/* 全局符号检查：拆成多个普通 <script> 之后，跨文件调用是隐式的。
 *
 * editor/ 下的文件都是普通 <script>，共享全局作用域（AGENTS.md §6.1：
 * 不能用 ES module，否则 Electron 里的行为要重新验）。拆文件之后，
 * app-fav.js 里调用 app-tag.js 的函数不会有编译期检查——写错名字或漏搬
 * 一个函数，只有运行时才 undefined。
 *
 * 做法：**真跑一遍**，不信任何正则。
 *
 * 第一版试图剥离注释再做正则匹配，连踩两个坑：
 *   1. 把 `/* ... *\/` 整块替成空格会把跨行注释压成一行，之后所有 `^`
 *      行首锚点失效（514 行压成 376 行，25 个 function 只匹配到 8 个）
 *   2. 加回换行后仍然全灭——因为剥离器把正则字面量里的 `'` 当成字符串开头，
 *      一路吞到文件尾
 * 没有正经 JS 词法分析就必然踩这类坑。改成用 vm 执行、对全局对象做差集：
 * 这既是浏览器里的真实语义，也不依赖任何猜测。
 *
 * 只查**函数声明**（它们才挂在全局对象上；const/let 在全局词法域里，
 * Object.keys 拿不到）。跨文件调用查的就是函数，够用。
 *
 *     node tests/check_globals.js
 *
 * 退出码 0/1。
 */

'use strict';

const fs = require('fs');
const path = require('path');
const vm = require('vm');

const HERE = __dirname;                    // tests/
const EDITOR = path.join(path.dirname(HERE), 'editor');

// 加载顺序来自单一真相源 tests/script_order.js（test_editor_frontend.js
// 也 require 它），并额外核对 index.html 里的 <script> 顺序与之一致。
const { SCRIPTS: ORDER } = require('./script_order');

/* 够让这些脚本加载完的最小 DOM 桩。脚本顶层只做两件事：声明 + 注册监听器，
 * 真正的初始化在 DOMContentLoaded 里（测试沙箱不派发，所以不会执行，也就
 * 不会发请求）。与 test_editor_frontend.js 的桩保持同一份形状。 */
function makeDocumentStub() {
  const innerHTMLLog = [];
  function makeEl(tag) {
    const el = {
      tagName: String(tag).toUpperCase(), className: '', id: '', title: '',
      hidden: false, children: [], attributes: {}, dataset: {}, style: {},
      _text: '',
      classList: {
        _set: new Set(),
        add(...n) { n.forEach((x) => this._set.add(x)); },
        remove(...n) { n.forEach((x) => this._set.delete(x)); },
        contains(n) { return this._set.has(n); },
        toggle(n, f) { const on = f === undefined ? !this._set.has(n) : !!f;
          if (on) this._set.add(n); else this._set.delete(n); return on; },
      },
      get textContent() { return this._text; },
      set textContent(v) { this._text = String(v); this.children.length = 0; },
      get innerHTML() { return this._inner; },
      set innerHTML(v) { this._inner = String(v); innerHTMLLog.push(String(v)); },
      append(...n) { n.forEach((x) => { if (x && typeof x === 'object') this.children.push(x);
                                        else this._text += String(x); }); },
      appendChild(n) { this.append(n); return n; },
      setAttribute(k, v) { this.attributes[k] = String(v); },
      getAttribute(k) { return this.attributes[k] === undefined ? null : this.attributes[k]; },
      removeAttribute(k) { delete this.attributes[k]; },
      addEventListener() {}, removeEventListener() {},
      querySelector() { return null; }, querySelectorAll() { return []; },
      closest() { return null; }, focus() {}, blur() {}, click() {},
      contains() { return false; },
      getBoundingClientRect() { return { top: 0, left: 0, right: 0, bottom: 0, width: 0, height: 0 }; },
      remove() {},
    };
    return el;
  }
  const byId = new Map();
  return {
    documentElement: makeEl('html'),
    body: makeEl('body'),
    createElement: makeEl,
    createTextNode: (t) => ({ _text: String(t) }),
    createDocumentFragment: () => makeEl('#fragment'),
    getElementById(id) {
      if (!byId.has(id)) { const el = makeEl('div'); el.id = id; byId.set(id, el); }
      return byId.get(id);
    },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    addEventListener() {}, removeEventListener() {},
    _innerHTMLLog: innerHTMLLog,
  };
}

function makeSandbox() {
  const sandbox = {
    console,
    document: makeDocumentStub(),
    window: {
      matchMedia: () => ({ matches: false, addEventListener() {}, removeEventListener() {} }),
      addEventListener() {}, removeEventListener() {},
      getSelection: () => null,
      location: { search: '', pathname: '/', href: '/' },
      localStorage: undefined,
      setTimeout: () => 0, clearTimeout() {},
      open() { return null; },
    },
    localStorage: {
      _m: new Map(),
      getItem(k) { return this._m.has(k) ? this._m.get(k) : null; },
      setItem(k, v) { this._m.set(k, String(v)); },
      removeItem(k) { this._m.delete(k); },
    },
    location: { search: '', pathname: '/', href: '/', reload() {} },
    history: { length: 1, back() {}, pushState() {} },
    navigator: { clipboard: { writeText: async () => {} }, userAgent: 'node' },
    CSS: { escape: (s) => String(s) },
    fetch: async () => { throw new Error('检查期间不应发起请求'); },
    setTimeout: () => 0,
    clearTimeout() {},
    setInterval: () => 0,
    clearInterval: () => {},
    matchMedia: () => ({ matches: false, addEventListener() {}, removeEventListener() {} }),
    alert() {}, confirm: () => true, prompt: () => '',
    URLSearchParams, URL, setImmediate, process,
    bootstrap: {
      Toast: class { constructor() {} show() {} },
      Modal: {
        getOrCreateInstance: () => ({ show() {}, hide() {} }),
        getInstance: () => ({ hide() {} }),
      },
    },
  };
  vm.createContext(sandbox);
  return sandbox;
}

const failures = [];

function main() {
  const present = ORDER.filter((f) => fs.existsSync(path.join(EDITOR, f)));
  const missing = ORDER.filter((f) => !fs.existsSync(path.join(EDITOR, f)));
  if (missing.length) {
    console.log(`  提示：这些文件还不存在（拆文件过程中正常）：${missing.join(', ')}`);
  }
  if (!present.length) {
    console.log('editor/ 下没有可加载的脚本');
    process.exit(1);
  }

  const sandbox = makeSandbox();
  // vm 上下文自带的键（Object/Array/... 等）先记下来，后面做差集要排除。
  const baseline = new Set(Object.keys(sandbox));

  const owner = new Map();      // 函数名 -> [文件]
  for (const file of present) {
    // 快照要连**值**一起记：function 声明在全局对象上是「赋值」语义，
    // 同名第二次声明会静默覆盖，不产生新键。只比键集合抓不到这种覆盖
    // （第一版就是这么漏的，实测造一个重复声明确认过）。
    const before = new Map();
    for (const k of Object.keys(sandbox)) before.set(k, sandbox[k]);

    let src;
    try {
      src = fs.readFileSync(path.join(EDITOR, file), 'utf8');
    } catch (e) {
      failures.push(`${file} 读取失败：${e.message}`);
      continue;
    }
    try {
      vm.runInContext(src, sandbox, { filename: file });
    } catch (e) {
      // 加载失败是最严重的问题：浏览器里同样会中断后续脚本
      failures.push(`${file} 加载失败：${e.message}`);
      continue;
    }

    for (const k of Object.keys(sandbox)) {
      if (baseline.has(k)) continue;            // vm 自带的键，不算我们声明的
      // 新键，或值被替换（= 同名函数被覆盖）都算这个文件声明了它
      const isNew = !before.has(k);
      const replaced = !isNew && before.get(k) !== sandbox[k];
      if (!isNew && !replaced) continue;
      if (!owner.has(k)) owner.set(k, []);
      owner.get(k).push(file);
    }
  }

  // 1. 同名函数跨文件重复声明 —— 后加载的静默覆盖前者（§2 记的老坑）
  for (const [name, where] of owner) {
    if (where.length > 1) {
      failures.push(`函数「${name}」在 ${where.join(' 与 ')} 里都声明了——后加载的会静默覆盖前者`);
    }
  }

  // 2. 加载过程中出现的 ReferenceError 已经被上面捕获。这里再补一条：
  //    core.js 必须在最前（app-*.js 都依赖它）。
  if (present[0] !== 'core.js') {
    failures.push(`加载顺序第一个应当是 core.js，实际是 ${present[0]}`);
  }

  // 3. index.html 的 <script> 顺序必须与 script_order.js 一致。
  //    这是最容易漂移的地方：拆文件时忘了往 html 里加标签，浏览器里那个文件
  //    根本没加载，而 node 侧检查全绿——因为 node 读的是文件系统。
  try {
    const html = fs.readFileSync(path.join(EDITOR, 'index.html'), 'utf8');
    const tags = [...html.matchAll(/<script\s+src="[^"]*?\/web\/([^"]+)"><\/script>/g)]
      .map((m) => m[1])
      .filter((f) => !f.startsWith('vendor/'));   // 本地化的第三方库不参与顺序核对
    const expected = ORDER.filter((f) => present.includes(f));
    if (tags.join(',') !== expected.join(',')) {
      failures.push(`index.html 的脚本顺序是 [${tags.join(', ')}]，`
                  + `应为 [${expected.join(', ')}]`);
    }
  } catch (e) {
    failures.push(`读取 index.html 失败：${e.message}`);
  }

  console.log('');
  console.log(`检查了 ${present.length} 个文件，发现 ${owner.size} 个全局函数。`);
  if (failures.length) {
    console.log(`失败 ${failures.length} 项：`);
    for (const f of failures) console.log('  ✗ ' + f);
    process.exit(1);
  }
  console.log('✓ 全局符号检查通过');
}

main();
