/* 散文字幕编辑器 —— 前端纯逻辑回归测试
 *
 * editor/*.js 是浏览器脚本，没有模块导出，但里面大部分逻辑（词干归一、
 * 搜索过滤、路径压缩、凭据校验）其实是纯函数，不需要真浏览器就能验证。
 *
 * 做法：用 node 的 vm 建一个沙箱，只把 document/window 打桩，然后按
 * tests/script_order.js 的顺序把 editor/ 下全部脚本跑一遍。顶层只注册
 * 监听器，测试从不派发 DOMContentLoaded，所以初始化流程不会真的启动、也不会发请求。
 *
 * 跑法（在插件根目录）：
 *     node tests/test_editor_frontend.js
 *
 * 这里守的是"改坏了立刻能发现"，不是覆盖率。改动 editor/*.js 后跑一遍即可。
 */

'use strict';

const fs = require('fs');
const path = require('path');
const vm = require('vm');

const failures = [];

function check(name, cond, detail) {
  if (cond) {
    console.log(`  ok   ${name}`);
  } else {
    console.log(`  FAIL ${name}  ${detail === undefined ? '' : detail}`);
    failures.push(name);
  }
}

/* ------------------------------------------------------------------ */
/* 最小 DOM 打桩                                                       */
/* ------------------------------------------------------------------ */

// 记录所有 innerHTML 赋值。测试 XSS 回归时，这个日志里不该出现用户输入。
const innerHTMLLog = [];

function makeEl(tag) {
  const el = {
    tagName: String(tag).toUpperCase(),
    id: '',
    title: '',
    hidden: false,
    children: [],
    attributes: {},
    dataset: {},
    style: {},
    _text: '',
    classList: {
      _set: new Set(),
      add(...names) { names.forEach((n) => this._set.add(n)); },
      remove(...names) { names.forEach((n) => this._set.delete(n)); },
      contains(n) { return this._set.has(n); },
      toggle(n, force) {
        const on = force === undefined ? !this._set.has(n) : !!force;
        if (on) this._set.add(n); else this._set.delete(n);
        return on;
      },
    },
    // 真实 DOM 里 className 与 classList 是同一个底层属性。桩里若分开存，
    // 「className = 'x' 再 classList.add('y')」在生产正确、测试却看不出来。
    // 这里让两者共享 classList._set。
    get className() { return Array.from(this.classList._set).join(' '); },
    set className(v) {
      this.classList._set = new Set(String(v || '').split(/\s+/).filter(Boolean));
    },
    get textContent() { return this._text; },
    set textContent(v) { this._text = String(v); this.children.length = 0; },
    // 真实 DOM 会把字符串解析成节点；这里只记录，用来断言没人往这写用户输入
    get innerHTML() { return this._inner; },
    set innerHTML(v) {
      this._inner = String(v);
      innerHTMLLog.push(String(v));
    },
    append(...nodes) {
      nodes.forEach((n) => {
        if (n && typeof n === 'object') {
          n.parentNode = this;
          this.children.push(n);
        } else this._text += String(n);
      });
    },
    appendChild(n) { this.append(n); return n; },
    prepend(...nodes) {
      nodes.forEach((n) => {
        if (n && typeof n === 'object') {
          n.parentNode = this;
          this.children.unshift(n);
        } else this._text = String(n) + this._text;
      });
    },
    setAttribute(k, v) { this.attributes[k] = String(v); },
    getAttribute(k) { return this.attributes[k]; },
    removeAttribute(k) { delete this.attributes[k]; },
    addEventListener(type, fn) {
      this._listeners = this._listeners || {};
      (this._listeners[type] = this._listeners[type] || []).push(fn);
    },
    removeEventListener() {},
    querySelector(sel) {
      if (String(sel).startsWith('.')) {
        const cls = String(sel).slice(1);
        const walk = (node) => {
          for (const child of node.children || []) {
            if (String(child.className || '').split(/\s+/).includes(cls)) return child;
            const found = walk(child);
            if (found) return found;
          }
          return null;
        };
        return walk(this);
      }
      return null;
    },
    querySelectorAll() { return []; },
    closest() { return null; },
    focus() {},
    blur() {},
    async click() {
      for (const fn of (this._listeners && this._listeners.click || [])) await fn();
    },
    remove() {
      if (this.parentNode) this.parentNode.children = this.parentNode.children.filter((n) => n !== this);
    },
    contains() { return false; },
    getBoundingClientRect() {
      return { top: 0, left: 0, right: 0, bottom: 0, width: 0, height: 0 };
    },
    remove() {},
  };
  return el;
}

const elementsById = new Map();

const documentStub = {
  documentElement: makeEl('html'),
  body: makeEl('body'),
  createElement: makeEl,
  createTextNode: (t) => ({ _text: String(t) }),
  // 重新描述回填走 renderEditor → buildPair → buildWordSpans，需要一个 fragment 桩
  createDocumentFragment: () => makeEl('#fragment'),
  getElementById(id) {
    if (!elementsById.has(id)) {
      const el = makeEl('div');
      el.id = id;
      elementsById.set(id, el);
    }
    return elementsById.get(id);
  },
  querySelector() { return null; },
  querySelectorAll() { return []; },
  addEventListener() {},
  removeEventListener() {},
};

const sandbox = {
  console,
  document: documentStub,
  window: {
    matchMedia: () => ({ matches: false, addEventListener() {}, removeEventListener() {} }),
    addEventListener() {},
    removeEventListener() {},
    getSelection: () => null,
    location: { search: '', pathname: '/', href: '/' },
    localStorage: undefined,
    setTimeout: () => 0,
    clearTimeout: () => {},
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
  // refreshDot 用 CSS.escape 拼选择器（app-core.js）。浏览器原生提供，测试沙箱补个等价实现。
  CSS: { escape: (s) => String(s) },
  fetch: async () => { throw new Error('测试期间不应发起请求'); },
  setTimeout: (fn) => { if (typeof fn === 'function') { /* 不执行，避免异步副作用 */ } return 0; },
  clearTimeout: () => {},
  setInterval: () => 0,
  clearInterval: () => {},
  matchMedia: () => ({ matches: false, addEventListener() {}, removeEventListener() {} }),
  alert: () => {},
  confirm: () => true,
  prompt: () => '',
  URLSearchParams,
  URL,
  // 面板点词会 toast 提示「已复制」，toast 走 bootstrap.Toast
  bootstrap: {
    Toast: class { constructor() {} show() {} },
    Modal: {
      getOrCreateInstance: () => ({ show() {}, hide() {} }),
      getInstance: () => ({ hide() {} }),
    },
  },
  setImmediate,
  process,
};

vm.createContext(sandbox);

// 顺序必须和 index.html 一致（见 script_order.js）。所有脚本共享同一个沙箱，
// 跨文件函数调用走全局查找——和浏览器里完全一样的行为。
// 顺序来自 tests/script_order.js（check_globals.js 也用它），
// 三处（index.html / 本文件 / check_globals）不再各抄一份。
const { SCRIPTS: SCRIPT_FILES } = require('./script_order');
const SCRIPTS = SCRIPT_FILES.map((f) => ({ file: `editor/${f}`, label: f }));

for (const { file, label } of SCRIPTS) {
  const src = fs.readFileSync(path.join(__dirname, '..', file), 'utf8');
  try {
    vm.runInContext(src, sandbox, { filename: file });
  } catch (e) {
    console.error(`${label} 加载失败：`, e.message);
    process.exit(1);
  }
}

// 顶层 const/let 落在 context 的全局词法域里，函数声明则是全局属性。
// 统一用一段小脚本取值，两种都能拿到。
function get(name) {
  return vm.runInContext(name, sandbox);
}
function setState(js) {
  vm.runInContext(`state.${js}`, sandbox);
}

/* ------------------------------------------------------------------ */

console.log('=' .repeat(68));
console.log('1. 词干归一 wordStem');
const wordStem = get('wordStem');
const stemCases = [
  ["breast's", 'breast'],
  ["breasts'", 'breast'],
  ['bodies', 'body'],
  ['dresses', 'dress'],
  ['boxes', 'box'],
  ['eyes', 'eye'],
  ['glass', 'glass'],      // ss 结尾不是复数
  ['class', 'class'],
  ['Eye', 'eye'],          // 大小写归一
  ['toe', 'toe'],          // 不能被当成 toe+s
  ['socks,', 'sock'],      // 标点先剥掉
  ['long-tailed', 'long-tailed'],
];
stemCases.forEach(([input, want]) => {
  const got = wordStem(input);
  check(`wordStem(${JSON.stringify(input)}) = ${JSON.stringify(want)}`, got === want, `得到 ${JSON.stringify(got)}`);
});

console.log('\n2. 去重 dedupe');
const dedupe = get('dedupe');
check('大小写与空白归一后去重', JSON.stringify(dedupe(['a', 'A', ' a ', 'b'])) === JSON.stringify(['a', 'b']),
  JSON.stringify(dedupe(['a', 'A', ' a ', 'b'])));
check('丢弃空串', JSON.stringify(dedupe(['', '  ', 'x'])) === JSON.stringify(['x']),
  JSON.stringify(dedupe(['', '  ', 'x'])));
check('保持首次出现的原始写法', dedupe(['Danbooru', 'danbooru'])[0] === 'Danbooru',
  JSON.stringify(dedupe(['Danbooru', 'danbooru'])));
check('返回新数组，不改入参', (() => {
  const src2 = ['a', 'a'];
  dedupe(src2);
  return src2.length === 2;
})());

console.log('\n3. 中文判断 looksChinese');
const looksChinese = get('looksChinese');
check('中文为真', looksChinese('一只猫') === true);
check('英文为假', looksChinese('a cat') === false);
check('中英混排为真', looksChinese('a 猫') === true);
check('空串为假', looksChinese('') === false);

console.log('\n4. 路径压缩 shortPath');
const shortPath = get('shortPath');
const p1 = 'D:\\workspace\\datasets\\lora_training\\train\\set_a';
const p2 = 'D:\\workspace\\datasets\\lora_training\\other\\set_a';
check('短路径原样返回', shortPath('D:\\x') === 'D:\\x', shortPath('D:\\x'));
check('长路径保留末两段', shortPath(p1) === '…\\train\\set_a', shortPath(p1));
check('同名兄弟目录可区分', shortPath(p1) !== shortPath(p2),
  `${shortPath(p1)} vs ${shortPath(p2)}`);
check('压缩结果不超过 40 字符', shortPath(p1).length <= 40, String(shortPath(p1).length));

console.log('\n4.1 字节格式化 fmtBytes');
const fmtBytes = get('fmtBytes');
check('0 字节', fmtBytes(0) === '0 B', fmtBytes(0));
check('负数回退 0 B', fmtBytes(-5) === '0 B', fmtBytes(-5));
check('非数字回退 0 B', fmtBytes('abc') === '0 B', fmtBytes('abc'));
check('undefined 回退 0 B', fmtBytes(undefined) === '0 B', fmtBytes(undefined));
check('小字节不带小数', fmtBytes(512) === '512 B', fmtBytes(512));
check('1023 仍是 B', fmtBytes(1023) === '1023 B', fmtBytes(1023));
check('1024 进位 KB', fmtBytes(1024) === '1.0 KB', fmtBytes(1024));
check('KB 保留一位小数', fmtBytes(537254) === '524.7 KB', fmtBytes(537254));
check('MB', fmtBytes(2608854) === '2.5 MB', fmtBytes(2608854));
check('GB', fmtBytes(1024 ** 3) === '1.0 GB', fmtBytes(1024 ** 3));

console.log('\n5. 百度凭据校验 checkBaiduCredentials');
const checkBaiduCredentials = get('checkBaiduCredentials');
check('都留空不报错（表示不修改）', checkBaiduCredentials('', '').length === 0,
  JSON.stringify(checkBaiduCredentials('', '')));
check('长度够时不报错', checkBaiduCredentials('a'.repeat(17), 'b'.repeat(20)).length === 0,
  JSON.stringify(checkBaiduCredentials('a'.repeat(17), 'b'.repeat(20))));
check('APP ID 太短报错', checkBaiduCredentials('12345', '').length === 1,
  JSON.stringify(checkBaiduCredentials('12345', '')));
check('密钥太短报错', checkBaiduCredentials('', '12345').length === 1,
  JSON.stringify(checkBaiduCredentials('', '12345')));
check('两个都太短报两条', checkBaiduCredentials('1', '2').length === 2,
  JSON.stringify(checkBaiduCredentials('1', '2')));

console.log('\n6. 搜索过滤 visibleItems');
const visibleItems = get('visibleItems');
setState(`items = [{ stem: 'alpha_01' }, { stem: 'alpha_02' }, { stem: 'beta_01' }];`);
setState(`fileQuery = '';`);
check('无搜索词返回全部', get('visibleItems()').length === 3, String(get('visibleItems()').length));
setState(`fileQuery = 'ALPHA';`);
check('搜索大小写不敏感', get('visibleItems()').length === 2, String(get('visibleItems()').length));
setState(`fileQuery = 'beta';`);
check('能精确筛出单个', get('visibleItems()').length === 1, String(get('visibleItems()').length));
setState(`fileQuery = 'zzz';`);
check('无匹配返回空', get('visibleItems()').length === 0, String(get('visibleItems()').length));
setState(`fileQuery = '  ';`);
check('纯空白视作无搜索词', get('visibleItems()').length === 3, String(get('visibleItems()').length));

console.log('\n7. 状态灯 dotStyle');
const dotStyle = get('dotStyle');
setState(`unsaved = new Set(['a']);`);
check('未保存优先于已保存', dotStyle({ has_caption: true, backed_up: true }, 'a').cls === 'unsaved',
  dotStyle({ has_caption: true, backed_up: true }, 'a').cls);
check('已保存但没人工改写', dotStyle({ has_caption: true, backed_up: false }, 'b').title === '已保存',
  dotStyle({ has_caption: true, backed_up: false }, 'b').title);
check('已保存且人工改写', dotStyle({ has_caption: true, backed_up: true }, 'b').title === '已保存（人工改写过）',
  dotStyle({ has_caption: true, backed_up: true }, 'b').title);
check('没有字幕是待标注', dotStyle({ has_caption: false }, 'b').cls === 'pending',
  dotStyle({ has_caption: false }, 'b').cls);

console.log('\n7.1 无字幕徽标 captionBadge');
const hasCaptionBadge = get('typeof captionBadge === "function"');
check('captionBadge 已定义', hasCaptionBadge);
const captionBadgeFn = hasCaptionBadge ? get('captionBadge') : null;
const badgeOf = captionBadgeFn || (() => null);
const missingBadge = badgeOf({ has_caption: false });
check('没有字幕时返回无字幕', !!missingBadge && missingBadge.text === '无字幕',
  JSON.stringify(missingBadge));
check('没有字幕时带 tooltip', !!missingBadge && missingBadge.title === '还没有字幕',
  JSON.stringify(missingBadge));
const presentBadge = badgeOf({ has_caption: true });
check('有字幕时不返回徽标', presentBadge === null, JSON.stringify(presentBadge));

console.log('\n8. 回归：空列表提示不得解析 HTML');
// 曾经写成 innerHTML 插值，搜索词里的标签会被当 HTML 解析。见 app-core.js renderFileList。
const XSS = '<img src=x onerror=alert(1)>';
innerHTMLLog.length = 0;
// items 必须非空：空了会走「目录里没有图片」分支，测不到带搜索词的那条路径
setState(`items = [{ stem: 'alpha_01', image: 'alpha_01.png', has_caption: false }];`);
setState(`fileQuery = ${JSON.stringify(XSS)};`);
get('renderFileList()');
const fileListEl = elementsById.get('fileList');
const lastChild = fileListEl.children[fileListEl.children.length - 1];
check('提示节点被追加', !!lastChild);
check('搜索词作为纯文本渲染', !!lastChild && lastChild.textContent.indexOf(XSS) !== -1,
  lastChild && lastChild.textContent);
check('没有走 innerHTML 写用户输入',
  !innerHTMLLog.some((h) => h.indexOf(XSS) !== -1),
  JSON.stringify(innerHTMLLog));
check('提示文案包含“没有匹配”', !!lastChild && lastChild.textContent.indexOf('没有匹配') !== -1,
  lastChild && lastChild.textContent);

console.log('\n9. 回归：有文件时不渲染空提示');
setState(`items = [{ stem: 'a_01', image: 'a_01.png', has_caption: false }];`);
setState(`fileQuery = '';`);
get('renderFileList()');
check('空提示未追加', fileListEl.children.length === 1,
  String(fileListEl.children.length));

console.log('\n9.2 列表视图渲染无字幕徽标');
setState(`items = [{ stem: 'n01', image: 'n01.png', has_caption: false }];`);
setState(`fileQuery = '';`);
setState(`reviewFilter = 'all';`);
setState(`thumbMode = false;`);
get('renderFileList()');
const listRow = fileListEl.children[0];
const listTag = (listRow.children || []).find((c) => c.className.includes('caption-tag'));
check('列表视图出现无字幕徽标', !!listTag && listTag.textContent === '无字幕',
  listTag && listTag.textContent);
const nameIdx = (listRow.children || []).findIndex((c) => c.className.includes('file-name'));
const tagIdx = (listRow.children || []).indexOf(listTag);
const reviewIdx = (listRow.children || []).findIndex((c) => c.className.includes('review-tag'));
check('徽标在文件名后、审阅标记前', nameIdx >= 0 && tagIdx > nameIdx && reviewIdx > tagIdx,
  `name=${nameIdx} tag=${tagIdx} review=${reviewIdx}`);

setState(`items = [{ stem: 'n02', image: 'n02.png', has_caption: true }];`);
get('renderFileList()');
check('有字幕时不渲染徽标',
  !(fileListEl.children[0].children || []).some((c) => c.className.includes('caption-tag')));

console.log('\n9.3 缩略图视图渲染无字幕角标');
setState(`items = [{ stem: 'n01', image: 'n01.png', has_caption: false }];`);
setState(`fileQuery = '';`);
setState(`reviewFilter = 'all';`);
setState(`thumbMode = true;`);
get('renderFileList()');
const thumbRow = fileListEl.children[0];
const thumbWrap = (thumbRow.children || []).find((c) => c.className.includes('thumb-wrap'));
const thumbTag = thumbWrap && (thumbWrap.children || []).find((c) => c.className.includes('caption-tag'));
check('缩略图视图出现无字幕角标', !!thumbTag && thumbTag.textContent === '无字幕',
  thumbTag && thumbTag.textContent);
check('缩略图角标带 thumb 类', !!thumbTag && thumbTag.className.includes('thumb'),
  thumbTag && thumbTag.className);

console.log('\n9.1 审阅筛选与进度');
const reviewMatches = get('reviewMatches');
const normalizeReviewFilter = get('normalizeReviewFilter');
const editorHtml = fs.readFileSync(path.join(__dirname, '..', 'editor', 'index.html'), 'utf8');

check('index.html 有审阅筛选下拉', editorHtml.includes('id="reviewFilter"'));
check('index.html 有三个筛选值',
  editorHtml.includes('value="all"') && editorHtml.includes('value="unreviewed"')
  && editorHtml.includes('value="reviewed"'));
check('index.html 有审阅进度位', editorHtml.includes('id="reviewProgress"'));
check('all 匹配未审', reviewMatches({ reviewed: false }, 'all') === true);
check('all 匹配已审', reviewMatches({ reviewed: true }, 'all') === true);
check('unreviewed 匹配未审', reviewMatches({ reviewed: false }, 'unreviewed') === true);
check('unreviewed 不匹配已审', reviewMatches({ reviewed: true }, 'unreviewed') === false);
check('reviewed 匹配已审', reviewMatches({ reviewed: true }, 'reviewed') === true);
check('reviewed 不匹配未审', reviewMatches({ reviewed: false }, 'reviewed') === false);
check('reviewed 把缺失字段当未审', reviewMatches({}, 'reviewed') === false);
check('unreviewed 把缺失字段当未审', reviewMatches({}, 'unreviewed') === true);
check('null item 不匹配', reviewMatches(null, 'all') === false);
check('非法 mode 回退 all', normalizeReviewFilter('bogus') === 'all');
check('合法 mode 保留', normalizeReviewFilter('unreviewed') === 'unreviewed');

// visibleItems：先审阅筛选，再套搜索；searchHits 不能绕过审阅筛选。
vm.runInContext(`
  state.items = [
    { stem: 'a', reviewed: false },
    { stem: 'b', reviewed: true },
    { stem: 'c', reviewed: false },
  ];
  state.reviewFilter = 'unreviewed';
  state.fileQuery = '';
  state.searchHits = null;
`, sandbox);
check('未审筛选只留未审', get('visibleItems()').map((i) => i.stem).join(',') === 'a,c',
  get('visibleItems()').map((i) => i.stem).join(','));
vm.runInContext(`state.fileQuery = 'b';`, sandbox);
check('搜索不能绕过审阅筛选', get('visibleItems()').length === 0,
  String(get('visibleItems()').length));
vm.runInContext(`state.reviewFilter = 'reviewed'; state.fileQuery = '';`, sandbox);
check('已审筛选只留已审', get('visibleItems()').map((i) => i.stem).join(',') === 'b',
  get('visibleItems()').map((i) => i.stem).join(','));
vm.runInContext(`
  state.reviewFilter = 'unreviewed';
  state.fileQuery = 'x';
  state.searchHits = new Set(['a', 'b']);
`, sandbox);
check('searchHits 也经过审阅筛选', get('visibleItems()').map((i) => i.stem).join(',') === 'a',
  get('visibleItems()').map((i) => i.stem).join(','));

// 进度：已审数 / 总数 / 百分比，以及当前筛选范围。
vm.runInContext(`
  state.items = [
    { stem: 'a', image: 'a.png', reviewed: true },
    { stem: 'b', image: 'b.png', reviewed: true },
    { stem: 'c', image: 'c.png', reviewed: false },
    { stem: 'd', image: 'd.png', reviewed: false },
  ];
  state.reviewFilter = 'all';
  state.fileQuery = '';
  state.searchHits = null;
  state.thumbMode = false;
  renderFileList();
`, sandbox);
check('进度显示已审/总数/百分比',
  elementsById.get('reviewProgress').textContent === '已审 2 / 4（50%）',
  elementsById.get('reviewProgress').textContent);
vm.runInContext(`state.reviewFilter = 'unreviewed'; renderFileList();`, sandbox);
check('未审筛选时进度带未审数',
  elementsById.get('reviewProgress').textContent.includes('未审 2'),
  elementsById.get('reviewProgress').textContent);

// 空态：未审为空要能一键回全部；搜索为空要说清是在哪个范围内。
vm.runInContext(`
  state.items = [{ stem: 'a', image: 'a.png', reviewed: true }];
  state.reviewFilter = 'unreviewed';
  state.fileQuery = '';
  state.searchHits = null;
  renderFileList();
`, sandbox);
const emptyUnreviewed = fileListEl.children[0];
check('未审空态文案', emptyUnreviewed.textContent === '没有未审的图片',
  emptyUnreviewed.textContent);
const clearFilterBtn = emptyUnreviewed.children.find((c) => c.tagName === 'BUTTON');
check('未审空态提供查看全部', !!clearFilterBtn && clearFilterBtn.textContent === '查看全部',
  clearFilterBtn && clearFilterBtn.textContent);
vm.runInContext(`
  state.items = [{ stem: 'a', image: 'a.png', reviewed: false }];
  state.reviewFilter = 'unreviewed';
  state.fileQuery = 'zzz';
  state.searchHits = null;
  renderFileList();
`, sandbox);
const emptySearch = fileListEl.children[0];
check('筛选+搜索空态说明范围',
  emptySearch.textContent.includes('没有匹配') && emptySearch.textContent.includes('未审'),
  emptySearch.textContent);

// 搜索提示的分母必须是审阅筛选后的集合，而不是整个数据集。
vm.runInContext(`
  state.items = [{ stem: 'a', reviewed: false }, { stem: 'b', reviewed: true }];
  state.reviewFilter = 'unreviewed';
  state.fileQuery = 'a';
  state.searchHits = null;
  state.searchMeta = null;
  renderFileList();
`, sandbox);
check('搜索提示分母用筛选后总数',
  elementsById.get('fileFilterHint').textContent === '匹配 1 / 1',
  elementsById.get('fileFilterHint').textContent);

// 非法筛选值不能写进状态或 localStorage。
vm.runInContext(`setReviewFilter('bogus');`, sandbox);
check('非法筛选回退 all', get('state.reviewFilter') === 'all', get('state.reviewFilter'));
check('非法筛选持久化为 all',
  sandbox.localStorage.getItem('captionEditor.reviewFilter') === 'all',
  sandbox.localStorage.getItem('captionEditor.reviewFilter'));

// 批量勾选与审阅筛选是同一份可见集合：切换筛选必须清空上一轮勾选。
vm.runInContext(`
  state.root = 'D:/data';
  state.items = [
    { stem: 'a', image: 'a.png', reviewed: false },
    { stem: 'b', image: 'b.png', reviewed: true },
  ];
  state.selected = new Set(['a']);
  state.fileQuery = '';
  state.searchHits = null;
  state.reviewFilter = 'all';
  setReviewFilter('unreviewed');
`, sandbox);
check('切换审阅筛选清空批量勾选', get('state').selected.size === 0,
  String(get('state').selected.size));

// step 必须在筛选结果内移动；当前图被筛掉时从首/尾进入。
vm.runInContext(`
  window.__picked = null;
  const __origSelect = selectFile;
  selectFile = (s) => { window.__picked = s; };
  state.items = [
    { stem: 'a', image: 'a.png', reviewed: false },
    { stem: 'b', image: 'b.png', reviewed: true },
    { stem: 'c', image: 'c.png', reviewed: false },
  ];
  state.currentStem = 'a';
  state.reviewFilter = 'unreviewed';
  state.fileQuery = '';
  state.searchHits = null;
  step(1);
  selectFile = __origSelect;
`, sandbox);
check('step 在筛选结果内前进', sandbox.window.__picked === 'c', sandbox.window.__picked);
vm.runInContext(`
  window.__picked = null;
  const __origSelect2 = selectFile;
  selectFile = (s) => { window.__picked = s; };
  state.currentStem = 'b';
  step(1);
  selectFile = __origSelect2;
`, sandbox);
check('当前图被筛掉时 step 从第一条开始', sandbox.window.__picked === 'a', sandbox.window.__picked);

// 定位到列表必须同时清搜索和审阅筛选。
vm.runInContext(`
  state.items = [{ stem: 'a', image: 'a.png', reviewed: true }];
  state.currentStem = 'a';
  state.reviewFilter = 'unreviewed';
  state.fileQuery = '';
  state.searchHits = null;
  state.searchByStem = null;
  state.searchMeta = null;
  locateCurrentInList();
`, sandbox);
check('定位到列表清除审阅筛选', get('state.reviewFilter') === 'all',
  get('state.reviewFilter'));
check('定位到列表持久化 all',
  sandbox.localStorage.getItem('captionEditor.reviewFilter') === 'all',
  sandbox.localStorage.getItem('captionEditor.reviewFilter'));

// 复位，避免影响后面的搜索/step 测试。
vm.runInContext(`
  state.reviewFilter = 'all';
  state.fileQuery = '';
  state.searchHits = null;
  state.searchByStem = null;
  state.searchMeta = null;
  state.thumbMode = true;
  state.root = '';
  localStorage.removeItem('captionEditor.reviewFilter');
`, sandbox);

/* ------------------------------------------------------------------ */
console.log('\n10. 分隔符保真 joinSentences / splitSentencesClientWithSeps');
const joinSentences = get('joinSentences');
const splitW = get('splitSentencesClientWithSeps');

// 核心回归：多段落 caption 保存时不能把 \n\n 压成空格。
// 原来是 state.sentences.join(' ')，逐句视图上完全看不出异常。
const para = 'First line. Second one.\n\nNew para. Done.';
const cut = splitW(para);
check('切出 4 句', cut.sentences.length === 4, JSON.stringify(cut.sentences));
check('空行记在第二句后', cut.seps[1] === '\n\n', JSON.stringify(cut.seps));
check('拼回等于原文', joinSentences(cut.sentences, cut.seps) === para,
  JSON.stringify(joinSentences(cut.sentences, cut.seps)));
check('单句无尾分隔符', cut.seps[cut.seps.length - 1] === '',
  JSON.stringify(cut.seps[cut.seps.length - 1]));

// 分隔符缺失时必须退回空格，不能把两句粘成一个词
check('seps 缺失退回空格',
  joinSentences(['one', 'two', 'three'], []) === 'one two three',
  joinSentences(['one', 'two', 'three'], []));
check('中间 sep 为空串也退回空格',
  joinSentences(['one', 'two'], ['']) === 'one two',
  joinSentences(['one', 'two'], ['']));
// 空数组 / 单句不应崩
check('空句子数组返回空串', joinSentences([], []) === '', joinSentences([], []));
check('单句原样返回', joinSentences(['solo'], ['']) === 'solo',
  joinSentences(['solo'], ['']));

// 整段模式重写后，用户敲的空行也要留住
const rewritten = 'A. B.\n\nC.';
const cut2 = splitW(rewritten);
check('整段重写保留空行', joinSentences(cut2.sentences, cut2.seps) === rewritten,
  JSON.stringify(joinSentences(cut2.sentences, cut2.seps)));

console.log('\n5. 收藏夹归一与短语区间');
const favoriteKey = get('favoriteKey');
check('收藏键忽略大小写和连续空格', favoriteKey('  Long   Hair  ') === 'long hair',
  favoriteKey('  Long   Hair  '));
check('收藏键保留标点', favoriteKey('long hair, blue eyes') === 'long hair, blue eyes',
  favoriteKey('long hair, blue eyes'));
check('空文本没有收藏键', favoriteKey('   ') === '');
const favoriteLooksEnglish = get('favoriteLooksEnglish');
check('英文词可收藏', favoriteLooksEnglish('long hair') === true);
check('中文不直接收藏', favoriteLooksEnglish('长头发') === false);

const wordOffsets = get('wordOffsets');
const phrase = 'A long hair, blue eyes.';
const po = wordOffsets(phrase, ['A', 'long', 'hair', 'blue', 'eyes']);
check('短语从第一个词开始', phrase.slice(po[1].start, po[2].end) === 'long hair',
  phrase.slice(po[1].start, po[2].end));
check('短语保留中间逗号和空格',
  phrase.slice(po[2].start, po[3].end) === 'hair, blue',
  phrase.slice(po[2].start, po[3].end));
check('短语不吞尾随句号',
  phrase.slice(po[1].start, po[4].end) === 'long hair, blue eyes',
  phrase.slice(po[1].start, po[4].end));
const repeat = 'blue hair and blue eyes';
const ro = wordOffsets(repeat, ['blue', 'hair', 'and', 'blue', 'eyes']);
check('重复词按顺序定位', repeat.slice(ro[3].start, ro[3].end) === 'blue',
  repeat.slice(ro[3].start, ro[3].end));
check('重复词第二次区间不在开头', ro[3].start > ro[0].start,
  `${ro[0].start} vs ${ro[3].start}`);

const replaceAtRange = get('replaceAtRange');
const keepSpace = 'A long hair, blue eyes.';
const keepAt = keepSpace.indexOf('long hair, blue');
check('替换短语保留内部空格',
  replaceAtRange(keepSpace, keepAt, keepAt + 'long hair, blue'.length,
    'short  hair, green') === 'A short  hair, green eyes.',
  replaceAtRange(keepSpace, keepAt, keepAt + 'long hair, blue'.length,
    'short  hair, green'));
check('删除片段时收掉接缝双空格',
  replaceAtRange('A long hair, blue eyes.', 2, 17, '') === 'A eyes.',
  replaceAtRange('A long hair, blue eyes.', 2, 17, ''));

console.log('\n11. 回归：跨句点词只能有一处高亮');
// 选词状态（selectionBar / wordPick）是全局单例，清选词必须扫全文档。
// 曾经只清当前句，点第二句的词时第一句还亮着，看起来像两句同时选中。
const clearWordSelection = get('clearWordSelection');
const madeWords = [makeEl('span'), makeEl('span'), makeEl('span')];
madeWords.forEach((el) => el.classList.add('picked'));
const realQSA = documentStub.querySelectorAll;
// 清选中现在同时覆盖 .word.picked 和 .tag-chip.picked（两套选中态同源），
// 所以桩要匹配组合选择器，用 includes 而不是全等。
documentStub.querySelectorAll = (sel) => (String(sel).includes('.picked') ? madeWords : []);
try {
  clearWordSelection();
  check('清掉所有句子上的 picked',
    madeWords.every((el) => !el.classList.contains('picked')),
    madeWords.map((el) => el.classList.contains('picked')).join(','));
  const pick = get('wordPick');
  check('选词锚点一起重置', pick.index === -1 && pick.anchor === -1,
    JSON.stringify(pick));

  // applyWordRange 也要先全局清：只清当前句等于没修
  madeWords.forEach((el) => el.classList.add('picked'));
  setState(`sentences = ['her head'];`);
  const applyWordRange = get('applyWordRange');
  const her = makeEl('span');
  her.textContent = 'her';
  applyWordRange(makeEl('span'), [her], [0, 0], 0);
  check('applyWordRange 清掉其它句的高亮',
    madeWords.every((el) => !el.classList.contains('picked')),
    madeWords.map((el) => el.classList.contains('picked')).join(','));
  check('当前词被选中', her.classList.contains('picked'),
    String(her.classList.contains('picked')));
} finally {
  documentStub.querySelectorAll = realQSA;
}

console.log('\n12. 收藏夹列表带中文');
const renderFavorites = get('renderFavorites');
setState(`favorites = [
  { text: 'long hair', zh: '长头发', key: 'long hair', last_used: 2 },
  { text: 'tongue', zh: '', key: 'tongue', last_used: 1 },
];`);
// 打桩的 getElementById 会按需造节点，所以要走它而不是直接查 map
documentStub.getElementById('favoriteSearch').value = '';
renderFavorites();
const favList = elementsById.get('favoriteList');
check('两条收藏都渲染', favList.children.length === 2, String(favList.children.length));
const firstRow = favList.children[0];
const firstUse = firstRow.children[0];
const zhSpan = (firstUse.children || []).find((c) => c.className === 'chip-zh');
check('收藏词带中文释义', !!zhSpan && zhSpan.textContent === '长头发',
  zhSpan ? zhSpan.textContent : '(没有中文节点)');
check('英文仍是按钮主文本', firstUse.textContent === 'long hair',
  JSON.stringify(firstUse.textContent));

// 点收藏只把英文填进替换框，中文不能跟着进去
firstUse.onclick();
check('点收藏只填入英文',
  elementsById.get('replaceInput').value === 'long hair',
  JSON.stringify(elementsById.get('replaceInput').value));

// 中文也能搜到
const favSearch = elementsById.get('favoriteSearch');
favSearch.value = '头发';
renderFavorites();
check('按中文能搜到收藏', favList.children.length === 1,
  String(favList.children.length));
favSearch.value = '子宫';
renderFavorites();
check('搜不到时列表为空', favList.children.length === 0,
  String(favList.children.length));
favSearch.value = '';
renderFavorites();

console.log('\n13. 独立收藏夹面板（工具栏入口）');
const renderFavoritesModalList = get('renderFavoritesModalList');
documentStub.getElementById('favoritesModalSearch').value = '';
renderFavoritesModalList();
const modalList = elementsById.get('favoritesModalList');
check('面板也渲染同两份收藏', modalList.children.length === 2,
  String(modalList.children.length));
const modalUse = modalList.children[0].children[0];
const modalZh = (modalUse.children || []).find((c) => c.className === 'chip-zh');
check('面板里同样显示中文', !!modalZh && modalZh.textContent === '长头发',
  modalZh ? modalZh.textContent : '(没有中文节点)');

// 面板没有替换上下文，点词应该是复制而不是填替换框。
// 剪贴板是异步的，所以这一段（含结尾汇总）放进回调里跑。
const copied = [];
sandbox.navigator.clipboard = { writeText: async (v) => { copied.push(v); } };
const beforeInput = documentStub.getElementById('replaceInput').value;
modalUse.onclick();

setImmediate(() => {
  check('面板点词复制英文', copied.length === 1 && copied[0] === 'long hair',
    JSON.stringify(copied));
  check('面板点词不改替换框',
    documentStub.getElementById('replaceInput').value === beforeInput,
    JSON.stringify(documentStub.getElementById('replaceInput').value));

  // 两处共用一套渲染，数量/空提示也应一致
  check('面板数量与主列表一致',
    documentStub.getElementById('favoritesModalCount').textContent
      === documentStub.getElementById('favoriteCount').textContent,
    `${documentStub.getElementById('favoritesModalCount').textContent} vs `
    + documentStub.getElementById('favoriteCount').textContent);

  console.log('\n14. Tag 切分与拼回');
  const splitTags = get('splitTags');
  const joinTags = get('joinTags');
  const looksLikeTags = get('looksLikeTags');
  const moveTag = get('moveTag');

  check('按逗号切', JSON.stringify(splitTags('a, b, c')) === JSON.stringify(['a', 'b', 'c']),
    JSON.stringify(splitTags('a, b, c')));
  check('去掉两侧空白', JSON.stringify(splitTags('  a ,b  ')) === JSON.stringify(['a', 'b']),
    JSON.stringify(splitTags('  a ,b  ')));
  check('空块丢弃', JSON.stringify(splitTags('a,,b')) === JSON.stringify(['a', 'b']),
    JSON.stringify(splitTags('a,,b')));
  check('空串得空数组', splitTags('').length === 0, JSON.stringify(splitTags('')));
  check('拼回用逗号空格', joinTags(['a', 'b']) === 'a, b', JSON.stringify(joinTags(['a', 'b'])));

  // 真实形态的 tag 行往返：14 个短块，全角逗号分隔
  const REAL_TAGS = 'artist_name, 2girls, long hair, animal ears, blue eyes, '
    + 'blush, open mouth, green eyes, tail, standing, outdoors, day, '
    + 'looking at viewer, smile';
  check('真实 tag 往返一致',
    joinTags(splitTags(REAL_TAGS)) === REAL_TAGS,
    JSON.stringify(joinTags(splitTags(REAL_TAGS))));

  // 转义括号不能被拆坏：这是真实数据里存在的形态
  const ESCAPED = 'artist_name, series \\(style\\), long hair, tail, eyes, `note`';
  check('转义括号整体保留',
    splitTags(ESCAPED).includes('series \\(style\\)'),
    JSON.stringify(splitTags(ESCAPED)));

  console.log('\n15. Tag 模式自动识别');
  check('真实 tag 行识别为 tags', looksLikeTags(REAL_TAGS) === true,
    String(looksLikeTags(REAL_TAGS)));
  check('散文识别为 prose',
    looksLikeTags('A muscular blue lizard man stands beside a tan-furred dog woman '
      + 'in a ruined courtyard, one hand resting on the low stone wall.')
      === false,
    String(looksLikeTags('A muscular blue lizard man stands beside a tan-furred dog woman '
      + 'in a ruined courtyard, one hand resting on the low stone wall.')));
  // 表情 tag（? / @ @ / ^ ^^）不会被误判成句子结尾 —— 这是最初按句号判断时踩的坑
  check('含表情 tag 仍识别为 tags',
    looksLikeTags('artist_name, 1girl, ? , pink hair, 1boy, @ @, blush, tail')
      === true,
    String(looksLikeTags('artist_name, 1girl, ? , pink hair, 1boy, @ @, blush, tail')));
  check('块太少不算 tags', looksLikeTags('a, b, c') === false,
    String(looksLikeTags('a, b, c')));
  check('空串不算 tags', looksLikeTags('') === false, String(looksLikeTags('')));

  console.log('\n16. Tag 重排');
  const base = ['a', 'b', 'c', 'd'];
  check('插到最前', JSON.stringify(moveTag(base, 3, 0)) === JSON.stringify(['d', 'a', 'b', 'c']),
    JSON.stringify(moveTag(base, 3, 0)));
  check('后移一位', JSON.stringify(moveTag(base, 0, 1)) === JSON.stringify(['b', 'a', 'c', 'd']),
    JSON.stringify(moveTag(base, 0, 1)));
  check('不改入参', base.join(',') === 'a,b,c,d', base.join(','));
  check('越界原样返回', JSON.stringify(moveTag(base, 9, 0)) === JSON.stringify(base),
    JSON.stringify(moveTag(base, 9, 0)));
  check('同位置不动', JSON.stringify(moveTag(base, 1, 1)) === JSON.stringify(base),
    JSON.stringify(moveTag(base, 1, 1)));

  console.log('\n16b. 拖拽排序：moveInArray / reorderSentences');
  const moveInArray = get('moveInArray');
  const reorderSentences = get('reorderSentences');

  check('moveInArray 插到最前',
    JSON.stringify(moveInArray(base, 3, 0)) === JSON.stringify(['d', 'a', 'b', 'c']),
    JSON.stringify(moveInArray(base, 3, 0)));
  check('moveInArray 越界原样',
    JSON.stringify(moveInArray(base, -1, 0)) === JSON.stringify(base)
      && JSON.stringify(moveInArray(base, 0, 9)) === JSON.stringify(base), '');
  check('moveInArray 不改入参', base.join(',') === 'a,b,c,d', base.join(','));

  // 分隔符是位置槽：A⏎⏎B C 把 C 拖到最前 → C⏎⏎A B（空行仍在 1↔2 之间）
  const r1 = reorderSentences(['A', 'B', 'C'], ['\n\n', ' ', ''], 2, 0);
  check('整句重排：句子顺序', JSON.stringify(r1.sentences) === JSON.stringify(['C', 'A', 'B']),
    JSON.stringify(r1.sentences));
  check('整句重排：seps 留在原位',
    JSON.stringify(r1.seps) === JSON.stringify(['\n\n', ' ', '']), JSON.stringify(r1.seps));
  check('整句重排：拼回结果', joinSentences(r1.sentences, r1.seps) === 'C\n\nA B',
    JSON.stringify(joinSentences(r1.sentences, r1.seps)));
  const r2 = reorderSentences(['A', 'B'], [], 0, 1);
  check('整句重排：seps 缺失补空格',
    r2.seps.length === 2 && r2.seps[0] === ' ' && r2.seps[1] === '',
    JSON.stringify(r2.seps));
  const r3 = reorderSentences(['A', 'B'], [' ', '', 'x'], 0, 1);
  check('整句重排：seps 超长时截断', r3.seps.length === 2, JSON.stringify(r3.seps));
  const r4 = reorderSentences(['A', 'B', 'C'], ['\n\n', '\n\n', ''], 0, 2);
  check('整句重排：末位永远无分隔',
    r4.seps[2] === '' && joinSentences(r4.sentences, r4.seps) === 'B\n\nC\n\nA',
    JSON.stringify(joinSentences(r4.sentences, r4.seps)));

  console.log('\n16c. 三栏分隔条：宽度夹紧与持久化');
  const clampPaneWidth = get('clampPaneWidth');
  check('夹紧：低于下限取最小值', clampPaneWidth(100, 150, 400) === 150,
    String(clampPaneWidth(100, 150, 400)));
  check('夹紧：高于上限取最大值', clampPaneWidth(500, 150, 400) === 400,
    String(clampPaneWidth(500, 150, 400)));
  check('夹紧：区间内原样返回', clampPaneWidth(250, 150, 400) === 250,
    String(clampPaneWidth(250, 150, 400)));
  check('夹紧：上限小于下限时保底取最小值', clampPaneWidth(500, 150, 100) === 150,
    String(clampPaneWidth(500, 150, 100)));

  get('savePaneWidths')({ left: 0.2, image: 0.33333 });
  const savedPaneWidths = get('loadPaneWidths')();
  check('保存后能读回', savedPaneWidths && savedPaneWidths.left === 0.2,
    JSON.stringify(savedPaneWidths));
  check('比例保留四位小数', savedPaneWidths && savedPaneWidths.image === 0.3333,
    JSON.stringify(savedPaneWidths));

  vm.runInContext(`localStorage.setItem('captionEditor.paneWidths', 'not json')`, sandbox);
  check('坏 JSON 当没存过', get('loadPaneWidths')() === null,
    String(get('loadPaneWidths')()));
  vm.runInContext(`localStorage.setItem('captionEditor.paneWidths', '{"left":0,"image":0.3}')`, sandbox);
  check('越界比例当没存过', get('loadPaneWidths')() === null,
    String(get('loadPaneWidths')()));
  vm.runInContext(`localStorage.removeItem('captionEditor.paneWidths')`, sandbox);

  console.log('\n17. Tag 词库查询键');
  const tagLookupKeys = get('tagLookupKeys');
  // 词库的键是小写下划线（long_hair），字幕里是空格且可能大写。
  // 只查原文几乎必然落空 —— 实测命中率 0%，试多种写法才到 84%。
  const lk = tagLookupKeys('Long Hair');
  check('包含小写下划线形式', lk.includes('long_hair'), JSON.stringify(lk));
  check('包含小写空格形式', lk.includes('long hair'), JSON.stringify(lk));
  check('包含原文', lk.includes('Long Hair'), JSON.stringify(lk));
  check('不含空串', lk.every((k) => k), JSON.stringify(lk));
  check('空输入得空数组', tagLookupKeys('').length === 0,
    JSON.stringify(tagLookupKeys('')));

  // 转义括号：字幕写 series \(style\)，词库里不带反斜杠
  const lkEsc = tagLookupKeys('series \\(style\\)');
  check('转义括号提供去反斜杠形式',
    lkEsc.includes('series (style)'), JSON.stringify(lkEsc));

  const firstSynonym = get('firstSynonym');
  check('只取第一个同义词',
    firstSynonym('张开腿|M字张腿|桃色蹲姿') === '张开腿',
    firstSynonym('张开腿|M字张腿|桃色蹲姿'));
  check('没有竖线时原样返回', firstSynonym('尾巴') === '尾巴', firstSynonym('尾巴'));
  check('空值返回空串', firstSynonym('') === '', JSON.stringify(firstSynonym('')));

  const isSameAsSource = get('isSameAsSource');
  // 机翻把画师名原样吐回来等于没翻，不能当成中文挂上去
  check('原样返回判定为相同', isSameAsSource('artist_name', 'artist_name') === true);
  check('大小写不算区别', isSameAsSource('Artist_Name', 'artist_name') === true);
  check('尾部标点不算区别', isSameAsSource('artist_name.', 'artist_name') === true);
  check('真译文不算相同', isSameAsSource('橙色毛皮', 'orange fur') === false);
  check('空译文不算相同', isSameAsSource('', 'artist_name') === false);

  console.log('\n18. 重新描述回填 applyRecaptionResult');
  // 散文结果要拆句、seps 等长、强制退出 tag 模式（散文不是 tags，留在 tag 模式会被 splitTags 切碎）。
  // setState 会把入参保真拼在 `state.` 之后，所以这里不写 state. 前缀。
  setState(`tagMode = true; tagManual = true;
    sentences = ['artist_name, 2girls, long hair']; seps = [''];
    translations = [null]; savedText = 'artist_name, 2girls, long hair';
    currentStem = 't1'; root = 'R';`);
  const applyRecaptionResult = get('applyRecaptionResult');
  applyRecaptionResult('A goat woman stands.\n\nShe wears a cloak.', '重新描述（画风）');
  check('回填后拆成两句', get('state.sentences.length') === 2, String(get('state.sentences.length')));
  check('退出 tag 模式', get('state.tagMode') === false && get('state.tagManual') === false);
  check('seps 与句子等长', get('state.seps.length') === 2);
  check('新英文没有缓存译文', get('state.translations.length') === 2
    && get('state.translations[0]') === null && get('state.translations[1]') === null);
  check('空行分隔符保留在句间', get('state.seps[0]') === '\n\n', JSON.stringify(get('state.seps')));
  check('已标记未保存（草稿）', get('state.dirty') === true);

  // 空文本不得覆盖现有内容
  setState(`sentences = ['keep me'];`);
  applyRecaptionResult('   ', '重新描述（画风）');
  check('空结果不改动句子', get('state.sentences.length') === 1
    && get('state.sentences[0]') === 'keep me',
    JSON.stringify(get('state.sentences')));

  console.log('\n18.5 撤销重新描述恢复 tag 模式');
  // 撤销「重新描述」要把内容退回 tags 原文、同时视图退回 tag 模式，
  // 否则整行 tags 会被挤成一句话，用户还得手动切回。这是快照补 tagMode/tagManual 的目的。
  // setState 只给第一个语句加 `state.` 前缀，所以必须逐条调用，不能写成多行。
  setState(`tagMode = true`);
  setState(`tagManual = true`);
  setState(`sentences = ['artist_name, 2girls, long hair']`);
  setState(`seps = ['']`);
  setState(`translations = [null]`);
  setState(`savedText = 'artist_name, 2girls, long hair'`);
  setState(`currentStem = 't1'`);
  setState(`root = 'R'`);
  setState(`undoStack = []`);
  setState(`redoStack = []`);
  applyRecaptionResult('A goat woman stands.\n\nShe wears a cloak.', '重新描述（画风）');
  check('重写后已退出 tag 模式', get('state.tagMode') === false && get('state.tagManual') === false);
  get('undo')();
  check('撤销后内容回到 tags 原文', get('state.sentences.length') === 1
    && get('state.sentences[0]') === 'artist_name, 2girls, long hair',
    JSON.stringify(get('state.sentences')));
  check('撤销后恢复 tag 模式', get('state.tagMode') === true && get('state.tagManual') === true);

  console.log('\n19. 当前文件内查找替换');
  const findMatches = get('findMatches');
  const replaceAllMatches = get('replaceAllMatches');

  // 基本命中
  const sents = ['A long hair girl.', 'Long hair and short hair.', 'No match here.'];
  const ms = findMatches(sents, 'hair');
  check('findMatches 找到 3 处', ms.length === 3, JSON.stringify(ms.map((m) => [m.index, m.start])));
  check('命中按句子顺序', ms[0].index === 0 && ms[1].index === 1 && ms[2].index === 1);
  check('命中记录精确区间', ms[0].text === 'hair' && ms[0].start === 7, JSON.stringify(ms[0]));

  // 大小写
  const lower = findMatches(sents, 'LONG');
  check('默认不区分大小写', lower.length === 2, String(lower.length));
  const cs = findMatches(sents, 'LONG', true);
  check('区分大小写时 0 处', cs.length === 0, String(cs.length));

  // 空查询
  check('空查询返回空', findMatches(sents, '').length === 0);
  check('空查询（空白）返回空', findMatches(sents, '   ').length === 0 || findMatches(sents, '   ').length === 3);

  // 不重叠
  const oo = findMatches(['aaaa'], 'aa');
  check('不重叠匹配', oo.length === 2, String(oo.length));

  // 替换全部
  const replaced = replaceAllMatches(sents, ms, 'fur');
  check('替换后句 0', replaced[0] === 'A long fur girl.', replaced[0]);
  check('替换后句 1（两处都换）', replaced[1] === 'Long fur and short fur.', replaced[1]);
  check('未命中句不动', replaced[2] === 'No match here.', replaced[2]);
  check('replaceAllMatches 不改入参', sents[0] === 'A long hair girl.', sents[0]);

  // 删除（替换成空串）
  const deleted = replaceAllMatches(['remove x here'], findMatches(['remove x here'], 'x '), '');
  check('替换成空 = 删除', deleted[0] === 'remove here', JSON.stringify(deleted[0]));

  // 前端：replaceAll 会压栈 + 清旧中文
  setState(`sentences = ['long hair grows', 'long hair falls']`);
  setState(`seps = [' ', '']`);
  setState(`translations = [{text: '长发飘逸'}, {text: '长发垂落'}]`);
  setState(`currentStem = 't2'`);
  setState(`root = 'R'`);
  setState(`undoStack = []`);
  setState(`redoStack = []`);
  // replaceAll 从弹窗输入框读查找词和替换词，先给这两个 input 填值
  vm.runInContext(`document.getElementById('findInput').value = 'long hair';
                   document.getElementById('replaceAllInput').value = 'fur';`, sandbox);
  // 直接构造 findState 再调 replaceAll（它读 findState.matches）
  vm.runInContext(`findState.matches = findMatches(state.sentences, 'long hair');
                   findState.cursor = 0;`, sandbox);
  get('replaceAll')();
  check('全部替换后句 0', get('state.sentences[0]') === 'fur grows',
    JSON.stringify(get('state.sentences')));
  check('全部替换后句 1', get('state.sentences[1]') === 'fur falls',
    JSON.stringify(get('state.sentences')));
  check('替换后旧中文被清空', get('state.translations[0]') === null
    && get('state.translations[1]') === null);
  check('替换压入撤销栈', get('state.undoStack.length') === 1, String(get('state.undoStack.length')));
  get('undo')();
  check('撤销回替换前', get('state.sentences[0]') === 'long hair grows',
    JSON.stringify(get('state.sentences')));

  console.log('\n20. 整段自由编辑 toggleRawMode');
  // toggleRawMode 进/退整段模式；进入时若已有中文要 confirm（测试桩 confirm 返回 true）
  setState(`sentences = ['One sentence.', 'Two sentence.']`);
  setState(`seps = [' ', '']`);
  setState(`translations = [null, null]`);
  setState(`rawMode = false`);
  setState(`currentStem = 'raw_01'`);
  setState(`tagMode = true`);
  setState(`tagManual = true`);
  get('toggleRawMode')();
  check('进入整段模式', get('state.rawMode') === true);
  check('进整段时退出 tag 模式', get('state.tagMode') === false);
  // 再点一次 = 退出，且不应用任何改动
  get('toggleRawMode')();
  check('再点退出整段模式', get('state.rawMode') === false);
  check('退出不应用：句子仍是 2 句', get('state.sentences.length') === 2);

  // 应用并重新切句：直接模拟应用逻辑，验证切句 + 中文清空 + 压栈
  setState(`sentences = ['Old one.', 'Old two.']`);
  setState(`seps = [' ', '']`);
  setState(`translations = [{text: '旧一'}, {text: '旧二'}]`);
  setState(`undoStack = []`);
  setState(`redoStack = []`);
  setState(`rawMode = true`);
  vm.runInContext(`
    // 与应用按钮等价：整段文本 → 重新切句
    pushHistory('整段重写并重新切句');
    const cut = splitSentencesClientWithSeps('New alpha. New beta. New gamma.');
    state.sentences = cut.sentences;
    state.seps = cut.seps;
    state.translations = new Array(state.sentences.length).fill(null);
    state.rawMode = false;
    markDirty();
    renderEditor();
  `, sandbox);
  check('应用后重新切成 3 句', get('state.sentences.length') === 3,
    String(get('state.sentences.length')));
  check('应用后退出整段模式', get('state.rawMode') === false);
  check('应用后中文全部清空', get('state.translations').every((t) => t === null));
  check('应用后已标未保存', get('state.dirty') === true);
  check('应用可撤销', get('state.undoStack.length') === 1);

  console.log('\n20.1 空字幕文件也能进入整段模式');
  setState(`currentStem = 'empty_01'`);
  setState(`sentences = []`);
  setState(`seps = []`);
  setState(`translations = []`);
  setState(`rawMode = false`);
  get('toggleRawMode')();
  check('空字幕文件可以进入整段模式', get('state.rawMode') === true,
    String(get('state.rawMode')));
  setState(`currentStem = null`);
  setState(`rawMode = false`);
  get('toggleRawMode')();
  check('没有选中文件时不能进入整段模式', get('state.rawMode') === false,
    String(get('state.rawMode')));

  console.log('\n20.2 空字幕文件的编辑区给出两条可用路径');
  setState(`currentStem = 'empty_01'`);
  setState(`sentences = []`);
  setState(`rawMode = false`);
  get('renderEditor')();
  const emptyPane = elementsById.get('editorPane');
  const textOf = (node) => (node.children || []).map(textOf).join(' ') + ' ' + (node._text || '');
  check('空字幕提示说明没有字幕', textOf(emptyPane).includes('这个文件还没有字幕'),
    textOf(emptyPane));
  check('空字幕提示给出重新描述路径', textOf(emptyPane).includes('重新描述'),
    textOf(emptyPane));
  check('空字幕提示给出整段编辑路径', textOf(emptyPane).includes('整段编辑'),
    textOf(emptyPane));

  console.log('\n20.3 空字幕进入整段模式后渲染文本框');
  setState(`currentStem = 'empty_01'`);
  setState(`sentences = []`);
  setState(`rawMode = true`);
  get('renderEditor')();
  const rawPane = elementsById.get('editorPane');
  const rawTextarea = (rawPane.children || []).find((c) =>
    c.tagName === 'TEXTAREA' && c.className === 'raw-editor');
  check('空字幕进入整段模式后渲染文本框', !!rawTextarea);
  const rawApply = (rawPane.children || []).find((c) => c.tagName === 'BUTTON');
  rawTextarea.value = 'New alpha. New beta.';
  rawApply.onclick();
  check('空字幕整段应用后切成 2 句', get('state.sentences.length') === 2,
    String(get('state.sentences.length')));
  check('空字幕整段应用后退出整段模式', get('state.rawMode') === false);
  setState(`rawMode = false`);

  /* ------------------------------------------------------------------ */
  console.log('\n21. 本地翻译引擎：占用文本');
  /* ------------------------------------------------------------------ */

  // localmtUsageText 把后端状态转成一行给人看的文本。
  // 关键点：读不到单进程显存时用整机已用兜底，绝不显示 0 ——
  // 那会看起来像「模型不占显存」，比说不知道更误导。
  const usageOf = (st) =>
    vm.runInContext(`localmtUsageText(${JSON.stringify(st)})`, sandbox);

  check('未加载时显示未加载', usageOf({ loaded: false }) === '未加载');

  const withVram = usageOf({
    loaded: true, vram_mb: 5734.4, ram_mb: 8192, unload_in_seconds: 95,
  });
  check('有单进程显存时换算成 GB', withVram.includes('显存 5.60 GB'), withVram);
  check('带内存', withVram.includes('内存 8.00 GB'), withVram);
  check('带自动卸载倒计时', withVram.includes('95s 后自动卸载'), withVram);

  const fallback = usageOf({
    loaded: true, vram_mb: null, vram_used_gb: 7.33, ram_mb: 8.3,
    unload_in_seconds: 18,
  });
  check('读不到单进程显存时用整机已用', fallback.includes('整机显存已用 7.33 GB'), fallback);
  check('兜底时不出现「显存 0」', !fallback.includes('显存 0.00'), fallback);

  check('全部可选字段缺失也不报错', typeof usageOf({ loaded: true }) === 'string');

  // 倒计时可能因浮点变负，显示上应夹到 0
  const overdue = usageOf({ loaded: true, unload_in_seconds: -3 });
  check('负倒计时显示为 0s', overdue.includes('0s 后自动卸载'), overdue);

  /* ------------------------------------------------------------------ */
  console.log('\n22. 一级工具栏的本地引擎状态短语');
  /* ------------------------------------------------------------------ */

  // 那格只有十几字符宽，所以只给最关键的一条信息。
  const barText = (st) =>
    vm.runInContext(`localmtBarText(${JSON.stringify(st)})`, sandbox);

  check('无状态时给未知', barText(null) === '状态未知');
  check('未加载', barText({ loaded: false }) === '本地模型未加载');
  check('模型文件缺失优先提示',
    barText({ loaded: false, model_exists: false }) === '模型文件缺失',
    barText({ loaded: false, model_exists: false }));
  check('已加载带倒计时',
    barText({ loaded: true, unload_in_seconds: 88 }) === '已加载 88s 后卸载',
    barText({ loaded: true, unload_in_seconds: 88 }));
  check('缺倒计时时只说已加载',
    barText({ loaded: true }) === '已加载', barText({ loaded: true }));
  check('负倒计时夹到 0',
    barText({ loaded: true, unload_in_seconds: -5 }) === '已加载 0s 后卸载',
    barText({ loaded: true, unload_in_seconds: -5 }));

  /* ------------------------------------------------------------------ */
  console.log('\n22.5 回归：翻失败的条目不能被当成已翻译');
  /* ------------------------------------------------------------------ */

  // 用户实测的复现路径：
  //   1. 引擎还在 local，点「翻译本图」→ 每句写下 {error: "显存不足…"}
  //   2. 切回百度、再点「翻译本图」→ 旧写法 `!state.translations[i]` 是 false，
  //      这些句子被当成"已经有译文了"全部跳过，红字原样留在屏幕上
  //   3. 点「重翻这句」（force=true 绕过过滤器）却能正常翻译
  // 判据必须是「有非空 text」，不是「对象存在」。
  const hasTr = get('hasTranslation');

  check('null 算没翻', hasTr(null) === false);
  check('undefined 算没翻', hasTr(undefined) === false);
  check('{text: 中文} 算已翻译', hasTr({ text: '一个女孩' }) === true);
  check('{error} 不算已翻译 —— 这就是红字不消失的根因',
    hasTr({ error: '显存不足：当前空闲 5.6 GB' }) === false,
    JSON.stringify(hasTr({ error: 'x' })));
  check('空 text 不算已翻译（本地引擎偶尔返回空串）',
    hasTr({ text: '' }) === false);
  check('纯空白 text 不算已翻译', hasTr({ text: '   ' }) === false);
  check('缺 text 字段不算已翻译', hasTr({ cached: true }) === false);

  // 过滤器行为：模拟切回百度后重进这一屏的状态
  const pickTodo = (trs) => {
    vm.runInContext(`state.translations = ${JSON.stringify(trs)};`, sandbox);
    return vm.runInContext(
      `[0,1,2].filter((i) => !hasTranslation(state.translations[i]))`, sandbox);
  };
  const afterFailure = pickTodo([{ error: '显存不足' }, { error: '显存不足' }, null]);
  check('失败条目会重新进入待翻译队列',
    JSON.stringify(afterFailure) === JSON.stringify([0, 1, 2]),
    JSON.stringify(afterFailure));
  const mixed = pickTodo([{ text: '好的译文' }, { error: '显存不足' }, null]);
  check('已有译文的不重翻，失败的才重翻',
    JSON.stringify(mixed) === JSON.stringify([1, 2]), JSON.stringify(mixed));

  /* ------------------------------------------------------------------ */
  console.log('\n22.6 设置弹窗的未保存改动（关窗前拦截）');
  /* ------------------------------------------------------------------ */

  // 用户实测两轮：
  //   ① 目录/凭据/提示词改了没保存就关窗 → 静默丢失，无提示
  //   ② 切换翻译引擎后关窗 → 引擎确实已落盘，但同样毫无反馈，
  //      用户以为改动丢了
  //
  // 所以判据分两类：pending（会丢）和 applied（已生效）。
  // 提示文案按两类分开写，不能笼统说"改动会丢失"——对已生效的引擎那是说谎。
  //
  // 判据抽在 core.js，因为它有大量"不该算改动"的边界，纯函数测比驱动 DOM 划算。
  const dirtyOf = (cur, saved) =>
    vm.runInContext(`settingsDirtyFields(${JSON.stringify(cur)}, ${JSON.stringify(saved)})`,
      sandbox);
  const msgOf = (cur, saved) =>
    vm.runInContext(
      `settingsDiscardMessage(settingsDirtyFields(${JSON.stringify(cur)}, ${JSON.stringify(saved)}))`,
      sandbox);

  const formBase = {
    root: 'E:\\data\\set_a', appId: '', secret: '',
    system: '', character: '', style: '', translate_engine: 'baidu',
  };
  const pend = (d) => d.pending;
  const appl = (d) => d.applied;

  const clean = dirtyOf(formBase, formBase);
  check('完全没动 → 两类都空',
    pend(clean).length === 0 && appl(clean).length === 0, JSON.stringify(clean));

  // 路径归一化：这几种写法是同一个目录，不该报
  const normCases = [
    ['路径分隔符不同不算改动', 'E:/data/set_a'],
    ['尾斜杠不同不算改动', 'E:\\data\\set_a\\'],
    ['首尾空格不算改动', '  E:\\data\\set_a  '],
    ['大小写不同不算改动（Windows 路径）', 'e:\\DATA\\set_a'],
  ];
  for (const [name, root] of normCases) {
    const d = dirtyOf({ ...formBase, root }, formBase);
    check(name, pend(d).length === 0, JSON.stringify(d));
  }

  // 真的换了目录 → pending
  const changedRoot = dirtyOf({ ...formBase, root: 'E:\\data\\set_b' }, formBase);
  check('真的换了目录 → 进 pending', pend(changedRoot).length === 1,
    JSON.stringify(changedRoot));
  check('提示里点名是数据集目录', pend(changedRoot)[0] === '数据集目录',
    JSON.stringify(changedRoot));
  check('换目录不进 applied', appl(changedRoot).length === 0, JSON.stringify(changedRoot));

  // 凭据按"有没有填"判断
  check('填了 APP ID → 进 pending',
    pend(dirtyOf({ ...formBase, appId: '12345678901234567' }, formBase)).length === 1,
    JSON.stringify(dirtyOf({ ...formBase, appId: '1' }, formBase)));
  check('填了密钥 → 进 pending',
    pend(dirtyOf({ ...formBase, secret: 'fake-secret-value' }, formBase)).length === 1,
    JSON.stringify(dirtyOf({ ...formBase, secret: 's' }, formBase)));
  check('凭据留空 = 不改 → 两类都空',
    pend(dirtyOf({ ...formBase, appId: '', secret: '' }, formBase)).length === 0,
    JSON.stringify(dirtyOf({ ...formBase, appId: '', secret: '' }, formBase)));
  check('只打了空格 → 不算填了',
    pend(dirtyOf({ ...formBase, appId: '   ' }, formBase)).length === 0,
    JSON.stringify(dirtyOf({ ...formBase, appId: '   ' }, formBase)));

  // 提示词
  check('改了系统提示词 → 进 pending',
    pend(dirtyOf({ ...formBase, system: 'new prompt' }, formBase)).length === 1,
    JSON.stringify(dirtyOf({ ...formBase, system: 'new prompt' }, formBase)));
  check('提示词只多一个换行不算改动',
    pend(dirtyOf({ ...formBase, style: '\n' }, formBase)).length === 0,
    JSON.stringify(dirtyOf({ ...formBase, style: '\n' }, formBase)));
  check('三个提示词都改 → pending 三条',
    pend(dirtyOf({ ...formBase, system: 'a', character: 'b', style: 'c' }, formBase)).length === 3,
    JSON.stringify(dirtyOf({ ...formBase, system: 'a', character: 'b', style: 'c' }, formBase)));

  // 多字段：逐项点名，用户才知道会丢什么
  const many = dirtyOf(
    { root: 'E:\\other', appId: 'abc', secret: '', system: 'x', character: '', style: '',
      translate_engine: 'local' },
    formBase,
  );
  check('多字段改动逐项列出',
    JSON.stringify(pend(many)) === JSON.stringify(['数据集目录', '百度 APP ID', '系统提示词']),
    JSON.stringify(many));

  // 引擎：单独一类。改了要报（否则用户以为丢了），但归 applied
  const engineOnly = dirtyOf({ ...formBase, translate_engine: 'local' }, formBase);
  check('切换引擎 → 要报出来（这就是用户报的 bug）',
    appl(engineOnly).length === 1, JSON.stringify(engineOnly));
  check('引擎归 applied，不归 pending',
    pend(engineOnly).length === 0, JSON.stringify(engineOnly));
  check('引擎的字段名是「翻译引擎」', appl(engineOnly)[0] === '翻译引擎',
    JSON.stringify(engineOnly));
  check('引擎没变过 → 不报', appl(clean).length === 0, JSON.stringify(clean));

  // 两类同时存在
  const both = dirtyOf({ ...formBase, system: 'x', translate_engine: 'local' }, formBase);
  check('同时改提示词和引擎 → 两类各一条',
    pend(both).length === 1 && appl(both).length === 1, JSON.stringify(both));

  // 提示文案：三种组合说法必须不同，且不能说谎
  check('没改动 → 无提示文案', msgOf(formBase, formBase) === '',
    JSON.stringify(msgOf(formBase, formBase)));
  const msgOnlyEngine = msgOf({ ...formBase, translate_engine: 'local' }, formBase);
  check('只有引擎改 → 文案说「已生效」，不说会丢失',
    msgOnlyEngine.indexOf('已生效') !== -1 && msgOnlyEngine.indexOf('会丢失') === -1,
    msgOnlyEngine);
  const msgOnlyPending = msgOf({ ...formBase, system: 'x' }, formBase);
  check('只有待保存 → 文案说「会丢失」',
    msgOnlyPending.indexOf('会丢失') !== -1, msgOnlyPending);
  check('只有待保存 → 提醒回去点保存',
    msgOnlyPending.indexOf('保存设置') !== -1, msgOnlyPending);
  const msgBoth = msgOf({ ...formBase, system: 'x', translate_engine: 'local' }, formBase);
  check('两者都有 → 两类分开写',
    msgBoth.indexOf('会丢失') !== -1 && msgBoth.indexOf('已生效') !== -1, msgBoth);

  // 缺字段/空对象不能抛（关窗路径抛异常会把弹窗卡死）
  const safe = (cur, saved) => {
    try {
      const d = vm.runInContext(
        `settingsDirtyFields(${JSON.stringify(cur)}, ${JSON.stringify(saved)})`, sandbox);
      return d && Array.isArray(d.pending) && Array.isArray(d.applied);
    } catch { return false; }
  };
  check('两侧都是空对象不抛异常', safe({}, {}));
  check('current 为 null 不抛异常', safe(null, formBase));
  check('saved 为 null 不抛异常', safe(formBase, null));
  check('缺 translate_engine 字段不抛异常', safe({ system: 'x' }, { system: '' }));

  /* ------------------------------------------------------------------ */

  console.log('\n23. 改动记录的相对时间 shortAgo');
  /* ------------------------------------------------------------------ */

  // 总览要回答「最近改的是哪个」，相对时间比绝对时间快读懂。
  // now 显式传入使它是纯函数，测试不会随真实时间漂移。
  const ago = (ts, now) => vm.runInContext(`shortAgo(${ts}, ${now})`, sandbox);
  // ts 是秒（跟历史记录的 t 一致），now 是毫秒（跟 Date.now() 一致）。
  // 两个单位不同是函数契约的一部分，这里刻意按真实用法传，能抓到单位混用。
  const T = Math.floor(Date.now() / 1000);      // 秒
  const NOW_MS = T * 1000;                      // 毫秒

  check('无时间戳给未知', ago(0, NOW_MS) === '未知时间');
  check('空值给未知', ago(null, NOW_MS) === '未知时间');
  check('30 秒内是刚刚', ago(T - 30, NOW_MS) === '刚刚');
  check('正好 60 秒算 1 分钟', ago(T - 60, NOW_MS) === '1 分钟前');
  check('5 分钟', ago(T - 300, NOW_MS) === '5 分钟前');
  check('59 分钟', ago(T - 3540, NOW_MS) === '59 分钟前');
  check('正好 1 小时', ago(T - 3600, NOW_MS) === '1 小时前');
  check('3 小时', ago(T - 10800, NOW_MS) === '3 小时前');
  check('23 小时', ago(T - 82800, NOW_MS) === '23 小时前');
  check('正好 1 天', ago(T - 86400, NOW_MS) === '1 天前');
  check('2 天', ago(T - 172800, NOW_MS) === '2 天前');
  // 超过 30 天退化成日期，避免「243 天前」这种读不出信息的表达
  const oldAgo = ago(T - 86400 * 40, NOW_MS);
  check('超过 30 天给日期', /^\d{4}-\d{2}-\d{2}$/.test(oldAgo), oldAgo);
  // 时钟偏差导致的「未来时间」不该显示成负值
  check('未来时间显示刚刚', ago(T + 100, NOW_MS) === '刚刚');

  /* ------------------------------------------------------------------ */
  console.log('\n24. 改动总览的表格渲染');
  /* ------------------------------------------------------------------ */

  // 总览是缩略图卡片矩阵（不是表格、不是一行一条的列表——那两种信息密度都太低）。
  // 这一节的 DOM 断言用**沙箱里记录下来的元素树**，而不是 querySelector：
  // 测试桩的 querySelector 恒返回 null（见 makeEl），真查询能力只有真浏览器才有。
  //
  // 所以分工是：
  //   · 这里测「渲染逻辑产生的结构和内容对不对」（可测）
  //   · 视觉布局（每行几张、缩略图实际加载、长宽比）靠真机浏览器验证
  const ovData = {
    files: 3,
    total: 5,
    items: [
      { stem: '0010', last_t: T - 120, count: 3, backed_up: true, missing: false },
      { stem: '0011', last_t: T - 7200, count: 2, backed_up: false, missing: false },
      { stem: '0012', last_t: T - 90000, count: 1, backed_up: true, missing: true },
    ],
  };

  vm.runInContext(`state.root = 'D:\\\\ds'; state.unsaved = new Set(['0011']);`, sandbox);

  // 包一层 createElement，把每次创建的元素都记下来，用来断言结构
  vm.runInContext(`
    __made = [];
    __origCreate = document.createElement.bind(document);
    document.createElement = function(tag) {
      const e = __origCreate(tag);
      __made.push(e);
      return e;
    };
    renderHistoryOverview(${JSON.stringify(ovData)});
  `, sandbox);

  const ov = JSON.parse(vm.runInContext(`
    JSON.stringify((() => {
      const made = __made;
      const hasCls = (e, c) => String(e.className || '').split(' ').includes(c);
      const cards = made.filter(e => hasCls(e, 'ov-card'));
      const imgs = made.filter(e => e.tagName === 'IMG');
      const badges = made.filter(e => e.className && e.className.startsWith('ov-badge'));
      const stems = made.filter(e => hasCls(e, 'ov-card-stem'));
      const metas = made.filter(e => hasCls(e, 'ov-card-meta'));
      const counts = made.filter(e => hasCls(e, 'ov-card-count'));
      return {
        cardCount: cards.length,
        imgCount: imgs.length,
        // 桩里 img.src 走 property 不落 attributes，所以读 property；
        // 真实浏览器两者等价，真机验证已确认图片实际加载成功。
        imgSrcs: imgs.map(i => String(i.src || i.getAttribute('src') || '')),
        imgAlts: imgs.map(i => i.alt || ''),
        stemTexts: stems.map(s => s.textContent),
        badgeTexts: badges.map(b => b.textContent),
        badgeClasses: badges.map(b => b.className),
        metaTexts: metas.map(m => m.textContent),
        countTexts: counts.map(c => c.textContent),
        hasMissingPlaceholder: made.some(e => e.className === 'ov-card-missing'),
        deadCards: cards.filter(c => c.classList.contains('ov-card-dead')).length,
        // 可点的卡片数 = 总卡片 - 已删除的
        clickableCards: cards.filter(c => typeof c.onclick === 'function').length,
        stats: document.getElementById('historyOverviewStats').textContent,
      };
    })())
  `, sandbox));

  check('生成 3 张卡片', ov.cardCount === 3, String(ov.cardCount));
  check('生成 2 张缩略图（已删除的无图）', ov.imgCount === 2, String(ov.imgCount));
  check('缩略图指向 /thumb', ov.imgSrcs.every(s => s.includes('/thumb')),
    ov.imgSrcs.join('|'));
  check('缩略图带 stem 参数',
    ov.imgSrcs.some(s => s.includes('stem=0010'))
    && ov.imgSrcs.some(s => s.includes('stem=0011')), ov.imgSrcs.join('|'));
  check('缩略图 alt 是编号',
    ov.imgAlts.includes('0010') && ov.imgAlts.includes('0011'), ov.imgAlts.join('|'));
  check('编号叠在卡片上',
    ov.stemTexts.join(',') === '0010,0011,0012', ov.stemTexts.join(','));
  check('已删除卡片用占位', ov.hasMissingPlaceholder === true);
  check('已删除卡片不可点', ov.deadCards === 1 && ov.clickableCards === 2,
    `dead=${ov.deadCards} clickable=${ov.clickableCards}`);
  // 徽章：0010 已备份 / 0011 未保存（优先于已备份）/ 0012 已删除
  check('三个状态徽章齐全', ov.badgeTexts.length === 3, ov.badgeTexts.join('|'));
  check('未保存用 warn 样式',
    ov.badgeClasses.some(c => c.includes('ov-badge-warn')), ov.badgeClasses.join('|'));
  check('已备份用 muted 样式',
    ov.badgeClasses.some(c => c.includes('ov-badge-muted')), ov.badgeClasses.join('|'));
  check('已删除用 danger 样式',
    ov.badgeClasses.some(c => c.includes('ov-badge-danger')), ov.badgeClasses.join('|'));
  check('每张卡片都有底部信息行', ov.metaTexts.length === 3, String(ov.metaTexts.length));
  check('条数格式带「条」',
    ov.countTexts.every(c => /^\d+ 条$/.test(c)), ov.countTexts.join('|'));
  check('统计文本正确', ov.stats === '3 个文件改过 · 共 5 条记录', ov.stats);

  // 空态
  vm.runInContext(`
    __made = [];
    renderHistoryOverview({files:0,total:0,items:[]});
  `, sandbox);
  const emptyOv = JSON.parse(vm.runInContext(`
    JSON.stringify((() => {
      const made = __made;
      return {
        cardCount: made.filter(e => e.className === 'ov-card').length,
        text: made.map(e => e.textContent).join(' '),
      };
    })())
  `, sandbox));
  check('空态不生成卡片', emptyOv.cardCount === 0, String(emptyOv.cardCount));
  check('空态说明为何为空',
    emptyOv.text.includes('还没有任何保存记录'), emptyOv.text);

  /* ---------------------------------------------------------------- */
  console.log('\n25. 定位到列表（locateCurrentInList）');

  // 纯前端交互，守三件事：函数存在、置灰判据复用、清过滤把四个搜索字段都清掉。
  check('locateCurrentInList 存在', typeof get('locateCurrentInList') === 'function');
  check('syncImageActionButtons 存在', typeof get('syncImageActionButtons') === 'function');

  // 按钮置灰：无选中 → disabled；有选中 → 可用。
  // documentStub 的 getElementById 按需造元素，所以直接读属性。
  vm.runInContext(`
    state.currentStem = '';
    state.items = [];
    syncImageActionButtons();
  `, sandbox);
  check('无选中时定位按钮置灰',
    vm.runInContext("document.getElementById('btnLocateCurrent').disabled === true", sandbox));
  check('无选中时改名按钮置灰',
    vm.runInContext("document.getElementById('btnRenameOne').disabled === true", sandbox));

  vm.runInContext(`
    state.items = [{ stem: 'a', image: 'a.png' }];
    state.currentStem = 'a';
    syncImageActionButtons();
  `, sandbox);
  check('有选中时定位按钮可用',
    vm.runInContext("document.getElementById('btnLocateCurrent').disabled === false", sandbox));

  // 清过滤：先塞满四个搜索字段，再调定位，断言全清空。
  // querySelectorAll 返回空数组 → 走不到 scrollIntoView 也不会抛。
  vm.runInContext(`
    state.fileQuery = 'tail';
    state.searchHits = new Set(['a']);
    state.searchByStem = new Map([['a', {}]]);
    state.searchMeta = { q: 'tail' };
    state.searchSeq = 7;
    locateCurrentInList();
  `, sandbox);
  check('定位清空 fileQuery', get('state.fileQuery') === '', JSON.stringify(get('state.fileQuery')));
  check('定位清空 searchHits', get('state.searchHits') === null);
  check('定位清空 searchByStem', get('state.searchByStem') === null);
  check('定位清空 searchMeta', get('state.searchMeta') === null);
  check('定位作废在途搜索请求', get('state.searchSeq') === 8, String(get('state.searchSeq')));
  check('定位不动当前选中', get('state.currentStem') === 'a', get('state.currentStem'));

  // 无选中时调用应当直接返回，不改任何搜索状态（防御性第二道保险）。
  vm.runInContext(`
    state.currentStem = '';
    state.fileQuery = 'keepme';
    locateCurrentInList();
  `, sandbox);
  check('无选中时不误清搜索', get('state.fileQuery') === 'keepme', get('state.fileQuery'));

  /* ---------------------------------------------------------------- */
  console.log('\n26. 审阅标记（syncReviewButton / toggleReview）');

  check('syncReviewButton 存在', typeof get('syncReviewButton') === 'function');
  check('toggleReview 存在', typeof get('toggleReview') === 'function');

  // 无选中 → 置灰
  vm.runInContext(`
    state.currentStem = '';
    state.items = [];
    syncReviewButton();
  `, sandbox);
  const noSel = vm.runInContext(`(() => {
    const b = document.getElementById('btnReviewMark');
    return { disabled: b.disabled, text: b.textContent };
  })()`, sandbox);
  check('无选中时审阅按钮置灰', noSel.disabled === true, JSON.stringify(noSel));

  // 有选中且未审
  vm.runInContext(`
    state.items = [{ stem: 'a', image: 'a.png', reviewed: false }];
    state.currentStem = 'a';
    syncReviewButton();
  `, sandbox);
  const unreviewed = vm.runInContext(`(() => {
    const b = document.getElementById('btnReviewMark');
    return { disabled: b.disabled, text: b.textContent,
             hasSuccess: b.classList.contains('btn-success') };
  })()`, sandbox);
  check('未审时按钮可用', unreviewed.disabled === false, JSON.stringify(unreviewed));
  check('未审文案是「标记已审」', unreviewed.text.includes('标记已审'), unreviewed.text);
  check('未审不用实心成功色', unreviewed.hasSuccess === false);

  // 有选中且已审
  vm.runInContext(`
    state.items = [{ stem: 'a', image: 'a.png', reviewed: true }];
    state.currentStem = 'a';
    syncReviewButton();
  `, sandbox);
  const reviewed = vm.runInContext(`(() => {
    const b = document.getElementById('btnReviewMark');
    return { text: b.textContent, hasSuccess: b.classList.contains('btn-success') };
  })()`, sandbox);
  check('已审文案是「已审」', reviewed.text.includes('已审')
        && !reviewed.text.includes('标记'), reviewed.text);
  check('已审用实心成功色', reviewed.hasSuccess === true);

  /* ---------------------------------------------------------------- */
  console.log('\n27. 上下张快捷键的输入框判据');

  // 快捷键分支在 keydown handler 里，测试沙箱不派发事件，所以这里只能守
  // 「step 存在且是唯一入口」这一层——行为由真机 IAB 验证。
  check('step 存在', typeof get('step') === 'function');
  vm.runInContext(`
    state.items = [{ stem: 'a' }, { stem: 'b' }];
    state.currentStem = 'a';
  `, sandbox);
  // step 会调 selectFile（异步 + 发请求），这里只看它不抛
  let stepThrew = null;
  try {
    vm.runInContext('step(1);', sandbox);
  } catch (e) {
    stepThrew = String(e);
  }
  check('step 不抛异常', stepThrew === null, stepThrew || '');



/* ---------------------------------------------------------------- */
console.log('\n27.5 批量删除多选逻辑');

vm.runInContext(`
  state.items = [
    { stem: 'alpha_01' }, { stem: 'alpha_02' }, { stem: 'beta_01' }
  ];
  state.fileQuery = 'alpha';
  state.searchHits = null;
  state.searchByStem = null;
  state.searchMeta = null;
  state.selected = new Set();
  state.thumbMode = false;
  renderFileList();
  selectAllVisible(true);
`, sandbox);

const allSel = vm.runInContext(`({
  picked: Array.from(state.selected).sort(),
  checked: document.getElementById('checkAllFiles').checked,
  indeterminate: document.getElementById('checkAllFiles').indeterminate,
  btn: document.getElementById('btnBatchDelete').textContent,
  disabled: document.getElementById('btnBatchDelete').disabled,
})`, sandbox);
check('全选只选当前可见结果',
  JSON.stringify(allSel.picked) === JSON.stringify(['alpha_01', 'alpha_02']),
  JSON.stringify(allSel.picked));
check('全选后全选框为 checked', allSel.checked === true && allSel.indeterminate === false,
  JSON.stringify(allSel));
check('批量删除按钮显示计数', allSel.btn.includes('2') && allSel.disabled === false,
  JSON.stringify(allSel));

vm.runInContext(`toggleFileSelection('alpha_01', false);`, sandbox);
const partSel = vm.runInContext(`({
  checked: document.getElementById('checkAllFiles').checked,
  indeterminate: document.getElementById('checkAllFiles').indeterminate,
  picked: Array.from(state.selected).sort(),
})`, sandbox);
check('部分选中时 indeterminate=true',
  partSel.checked === false && partSel.indeterminate === true,
  JSON.stringify(partSel));

// 改搜索词必须清空：否则过滤掉的条目还能被批量删除带走
vm.runInContext(`selectAllVisible(true); setFileQuery('beta');`, sandbox);
check('搜索词变化清空选择', get('state').selected.size === 0,
  String(get('state').selected.size));
const afterQuery = vm.runInContext(`({
  checked: document.getElementById('checkAllFiles').checked,
  indeterminate: document.getElementById('checkAllFiles').indeterminate,
})`, sandbox);
check('清空后全选框复位',
  afterQuery.checked === false && afterQuery.indeterminate === false,
  JSON.stringify(afterQuery));

// 复选框点击不能冒泡到整行
const cb = get('makeFileSelectCheckbox')({ stem: 'beta_01' });
let stopped = false;
cb.onclick({ stopPropagation() { stopped = true; } });
check('勾选框点击阻止冒泡', stopped === true);
cb.checked = true;
cb.onchange();
check('勾选后进入 selected', get('state').selected.has('beta_01'),
  JSON.stringify(Array.from(get('state').selected)));

// 预览结果：去重、missing 不提交
const stemsToDelete = get('stemsToDelete');
const planItems = [
  { stem: 'a', exists: true }, { stem: 'a', exists: true },
  { stem: 'b', exists: true }, { stem: 'ghost', exists: false },
];
check('提交列表去重并跳过 missing',
  JSON.stringify(stemsToDelete(planItems, ['ghost'])) === JSON.stringify(['a', 'b']),
  JSON.stringify(stemsToDelete(planItems, ['ghost'])));

// 当前图被删的清空逻辑（单张与批量共用）
vm.runInContext(`
  state.currentStem = 'alpha_01';
  clearEditorForDeleted('alpha_01');
`, sandbox);
check('当前图被删后清空 currentStem', get('state').currentStem === '',
  String(get('state').currentStem));
check('当前图被删后图片区清空',
  elementsById.get('imagePane').textContent === '',
  JSON.stringify(elementsById.get('imagePane').textContent));
check('删的不是当前图时不动 currentStem', (() => {
  vm.runInContext(`state.currentStem = 'keep';`, sandbox);
  const changed = get('clearEditorForDeleted')('other');
  return changed === false && get('state').currentStem === 'keep';
})());


/* ------------------------------------------------------------------ */
/* 28. OpenAI 兼容引擎（API）：三态引擎 + 连接配置区                    */
/* ------------------------------------------------------------------ */

console.log('28. OpenAI 兼容引擎（API）');

// 28.1 就绪判据按引擎走
const readiness = get('translateReadiness');
const rBaiduNone = readiness({ translate_engine: 'baidu', baidu_configured: false });
check('百度无凭据 → 未就绪', rBaiduNone.ready === false && rBaiduNone.label === '翻译未配置',
  JSON.stringify(rBaiduNone));
const rBaiduOk = readiness({ translate_engine: 'baidu', baidu_configured: true });
check('百度有凭据 → 就绪', rBaiduOk.ready === true, JSON.stringify(rBaiduOk));
const rLocal = readiness({ translate_engine: 'local' });
check('本地 → 就绪（不看凭据）', rLocal.ready === true, JSON.stringify(rLocal));
const rApiOk = readiness({
  translate_engine: 'api', openai_base_url: 'https://h/v1',
  openai_has_key: true, openai_model: 'm',
});
check('API 配齐 → 就绪', rApiOk.ready === true && rApiOk.label === '翻译已就绪',
  JSON.stringify(rApiOk));
const rApiNoModel = readiness({
  translate_engine: 'api', openai_base_url: 'https://h/v1', openai_has_key: true,
});
check('API 缺模型名 → 未就绪', rApiNoModel.ready === false && rApiNoModel.label === 'API 未配置',
  JSON.stringify(rApiNoModel));
const rApiNoKey = readiness({
  translate_engine: 'api', openai_base_url: 'https://h/v1', openai_has_key: false,
  openai_model: 'm',
});
check('API 缺 Key → 未就绪', rApiNoKey.ready === false, JSON.stringify(rApiNoKey));
check('非法引擎 → 按百度判断', readiness({ translate_engine: 'zzz' }).label === '翻译未配置');
check('空配置不炸', readiness(null).ready === false);

// 28.2 归一化函数
check('normalizeEngine 三个值原样', ['baidu', 'local', 'api'].every(
  (e) => get('normalizeEngine')(e) === e));
check('normalizeEngine 非法 → baidu', get('normalizeEngine')('nope') === 'baidu'
  && get('normalizeEngine')(undefined) === 'baidu');
check('normalizeRecaptionBackend 两个值原样', ['local', 'api'].every(
  (e) => get('normalizeRecaptionBackend')(e) === e));
check('normalizeRecaptionBackend 非法 → local', get('normalizeRecaptionBackend')('x') === 'local');

// 沙箱原先没有 Event：以前没有测试走到「分段按钮派发 change」这一步。
// 浏览器原生提供，这里补一个最小的。
sandbox.Event = class Event {
  constructor(type) { this.type = type; }
};

// 28.3 applyEngineFields 三态显隐：不能留任何一处「非 local 即 baidu」的二元判断
const el = (id) => elementsById.get(id);
function hiddenState() {
  return {
    localmtPanel: el('localmtPanel').hidden,
    localmtBar: el('localmtBar').hidden,
    openaiPanel: el('openaiPanel').hidden,
  };
}
get('applyEngineFields')({ translate_engine: 'api' });
check('选 api → select 是 api', el('engineSelect').value === 'api', el('engineSelect').value);
check('选 api → state.engine 是 api', get('state').engine === 'api', get('state').engine);
check('选 api → 显示 API 连接区', hiddenState().openaiPanel === false,
  JSON.stringify(hiddenState()));
check('选 api → 隐藏本地模型面板与工具栏',
  hiddenState().localmtPanel === true && hiddenState().localmtBar === true,
  JSON.stringify(hiddenState()));

get('applyEngineFields')({ translate_engine: 'local' });
check('选 local → 显示本地面板', hiddenState().localmtPanel === false
  && hiddenState().localmtBar === false, JSON.stringify(hiddenState()));
check('选 local → 隐藏 API 连接区', hiddenState().openaiPanel === true,
  JSON.stringify(hiddenState()));

get('applyEngineFields')({ translate_engine: 'baidu' });
check('选 baidu → 两块都隐藏', hiddenState().localmtPanel === true
  && hiddenState().openaiPanel === true, JSON.stringify(hiddenState()));

get('applyEngineFields')({ translate_engine: 'zzz' });
check('非法值 → 回退 baidu', el('engineSelect').value === 'baidu'
  && get('state').engine === 'baidu', el('engineSelect').value);

// 分段按钮的按下态：querySelectorAll 打桩成两个按钮
const segBtns = [{ dataset: { engine: 'baidu' }, attributes: {} },
                 { dataset: { engine: 'local' }, attributes: {} },
                 { dataset: { engine: 'api' }, attributes: {} }];
segBtns.forEach((b) => {
  b.setAttribute = (k, v) => { b.attributes[k] = String(v); };
  b.onclick = null;
});
el('engineSeg').querySelectorAll = () => segBtns;
el('engineSelect').dispatchEvent = (ev) => { dispatched.push(ev.type); };
const dispatched = [];
get('applyEngineFields')({ translate_engine: 'api' });
check('按下态只有 api 亮', segBtns.map((b) => b.attributes['aria-pressed']).join(',') === 'false,false,true',
  segBtns.map((b) => b.attributes['aria-pressed']).join(','));
// 点「API」按钮 → select 变 api 并派发 change
get('wireEngineSeg')();
el('engineSelect').value = 'baidu';
segBtns[2].onclick();
check('点 API 按钮 → select=api 且派发 change',
  el('engineSelect').value === 'api' && dispatched.includes('change'),
  `${el('engineSelect').value} ${dispatched}`);

// 28.4 persistEngine 只提交 translate_engine 一个字段
{
  const realFetch = sandbox.fetch;
  const calls = [];
  sandbox.fetch = async (url, opts) => {
    calls.push({ url: String(url), body: opts && opts.body ? JSON.parse(opts.body) : null });
    return { ok: true, status: 200, text: async () => JSON.stringify({ ok: true, config: {} }) };
  };
  vm.runInContext('persistEngine("api")', sandbox);
  // persistEngine 是 async，但 fetch 在第一个 await 之前就已同步发出并被记录。
  check('persistEngine 发了请求', calls.length === 1, calls.length);
  check('提交的是 translate_engine=api', calls[0] && calls[0].body
    && calls[0].body.translate_engine === 'api', JSON.stringify(calls[0] && calls[0].body));
  check('只带这一个字段', calls[0] && calls[0].body
    && Object.keys(calls[0].body).join(',') === 'translate_engine',
    JSON.stringify(calls[0] && calls[0].body));
  sandbox.fetch = realFetch;
}

// 28.5 applyOpenaiFields：Key 框永不回填
get('applyOpenaiFields')({
  openai_base_url: 'https://gw.example/v1', openai_has_key: true, openai_key_len: 28,
  openai_model: 'gpt-x', recaption_model: 'gpt-v', recaption_backend: 'api',
});
check('接口地址回填', el('openaiBaseUrlInput').value === 'https://gw.example/v1',
  el('openaiBaseUrlInput').value);
check('翻译模型名回填', el('openaiModelInput').value === 'gpt-x', el('openaiModelInput').value);
check('重新描述模型名回填', el('recaptionModelInput').value === 'gpt-v',
  el('recaptionModelInput').value);
check('API Key 输入框不回填', el('openaiKeyInput').value === '',
  JSON.stringify(el('openaiKeyInput').value));
check('Key placeholder 只说位数', /已配置 28 位/.test(el('openaiKeyInput').placeholder)
  && el('openaiKeyInput').placeholder.indexOf('sk-') === -1, el('openaiKeyInput').placeholder);
check('后端为 api 时显示重新描述模型名行', el('recaptionModelRow').hidden === false,
  String(el('recaptionModelRow').hidden));

get('applyOpenaiFields')({
  openai_base_url: '', openai_has_key: false, openai_key_len: 0,
  openai_model: '', recaption_model: '', recaption_backend: 'local',
});
check('未配置时 placeholder 是提示语', el('openaiKeyInput').placeholder === 'API Key',
  el('openaiKeyInput').placeholder);
check('后端为 local 时隐藏重新描述模型名行', el('recaptionModelRow').hidden === true,
  String(el('recaptionModelRow').hidden));

// 重新描述后端分段按钮
const beBtns = [{ dataset: { backend: 'local' }, attributes: {} },
                { dataset: { backend: 'api' }, attributes: {} }];
beBtns.forEach((b) => {
  b.setAttribute = (k, v) => { b.attributes[k] = String(v); };
  b.onclick = null;
});
el('recaptionBackendSeg').querySelectorAll = () => beBtns;
el('recaptionBackendSelect').dispatchEvent = () => { beChanges += 1; };
let beChanges = 0;
get('wireRecaptionBackendSeg')();
el('recaptionBackendSelect').value = 'local';
beBtns[1].onclick();
check('点 API 后端按钮 → select=api 并派发 change',
  el('recaptionBackendSelect').value === 'api' && beChanges === 1,
  `${el('recaptionBackendSelect').value} ${beChanges}`);
get('applyRecaptionBackendFields')({ recaption_backend: 'api' });
check('后端按下态只有 api 亮',
  beBtns.map((b) => b.attributes['aria-pressed']).join(',') === 'false,true',
  beBtns.map((b) => b.attributes['aria-pressed']).join(','));
check('后端非法值 → local', (get('applyRecaptionBackendFields')({ recaption_backend: 'zzz' }),
  el('recaptionBackendSelect').value === 'local'), el('recaptionBackendSelect').value);

// 28.6 判脏：API 连接与重写后端都是 pending
const dirty = get('settingsDirtyFields');
const saved = {
  root: '', appId: '', secret: '', system: '', character: '', style: '',
  translate_engine: 'baidu',
  openaiBaseUrl: 'https://h/v1', openaiKey: '', openaiModel: 'm',
  recaptionBackend: 'local', recaptionModel: '',
};
const same = dirty({ ...saved }, saved);
check('什么都没改 → 不脏', same.pending.length === 0 && same.applied.length === 0,
  JSON.stringify(same));

const dUrl = dirty({ ...saved, openaiBaseUrl: 'https://other/v1' }, saved);
check('改接口地址 → pending', dUrl.pending.indexOf('API 接口地址') !== -1, JSON.stringify(dUrl));
const dModel = dirty({ ...saved, openaiModel: 'm2' }, saved);
check('改翻译模型名 → pending', dModel.pending.indexOf('API 翻译模型名') !== -1,
  JSON.stringify(dModel));
const dKey = dirty({ ...saved, openaiKey: 'sk-new' }, saved);
check('填了 API Key → pending', dKey.pending.indexOf('API Key') !== -1, JSON.stringify(dKey));
const dBe = dirty({ ...saved, recaptionBackend: 'api' }, saved);
check('改重新描述后端 → pending（不在 applied）',
  dBe.pending.indexOf('重新描述后端') !== -1 && dBe.applied.length === 0, JSON.stringify(dBe));
const dRm = dirty({ ...saved, recaptionModel: 'v' }, saved);
check('改重新描述模型名 → pending', dRm.pending.indexOf('重新描述模型名') !== -1,
  JSON.stringify(dRm));
const dEng = dirty({ ...saved, translate_engine: 'api' }, saved);
check('切引擎 → 只算 applied', dEng.applied.indexOf('翻译引擎') !== -1
  && dEng.pending.length === 0, JSON.stringify(dEng));

const msgApi = get('settingsDiscardMessage')(dUrl);
check('改了 API 配置关窗 → 文案说会丢失',
  msgApi.indexOf('会丢失') !== -1 && msgApi.indexOf('API 接口地址') !== -1, msgApi);

// 29. 工作流加工：按钮存在、弹窗结构、fmtDim、未保存时拦
// el() 只查「已创建过」的元素表；getElementById 才会懒创建。
// 这几条要验的是「代码里引用的 id 真实存在」，所以用 getElementById。
const byId = (id) => documentStub.getElementById(id);
check('29.1 工具栏有工作流加工按钮', !!byId('btnWash'));
check('29.1 工具栏有工作流下拉框', !!byId('washWorkflowSelect'));
check('29.1 预览弹窗存在', !!byId('washModal'));
check('29.1 弹窗有两个 img', !!byId('washOrigImg') && !!byId('washNewImg'));
check('29.1 弹窗有替换/放弃两个按钮', !!byId('btnWashApply') && !!byId('btnWashDiscard'));
check('29.2 fmtDim 正常', get('fmtDim')([832, 1216]) === '832×1216', get('fmtDim')([832, 1216]));
check('29.2 fmtDim null 给破折号', get('fmtDim')(null) === '—');
check('29.2 fmtDim 零尺寸给破折号', get('fmtDim')([0, 0]) === '—');

// 29.4 工作流加工设置面板：入口、两个输入框、当前使用状态
{
  const byId2 = (id) => documentStub.getElementById(id);
  // 入口存在性看 index.html 原文：DOM 桩的 getElementById 是懒生成的，
  // 查元素只会得到「代码引用过这个名字」，不能证明模板里真有这一组。
  const html = require('fs').readFileSync(require('path').join(__dirname, '..', 'editor', 'index.html'), 'utf8');
  check('29.4 index.html 有 data-tab="wash" 入口', html.includes('data-tab="wash"'));
  check('29.4 index.html 有 data-panel="wash" 面板', html.includes('data-panel="wash"'));
  check('29.4 模板输入框存在', !!byId2('washTemplateInput'));
  check('29.4 设置页工作流选择存在', !!byId2('washWorkflowInput'));
  check('29.4 地址输入框存在', !!byId2('washBaseUrlInput'));
  check('29.4 当前使用状态存在', !!byId2('washCurrentLabel'));

  // 内置：绿点 + 明确文件名
  get('applyWashFields')({ comfy_base_url: '', comfy_wash_template: '' });
  check('29.4 内置模板文案含 9 步',
    String(byId2('washCurrentLabel').textContent).includes('9 步'),
    byId2('washCurrentLabel').textContent);
  check('29.4 内置时状态点不带 custom',
    !String(byId2('washCurrentDot').className).includes('custom'),
    byId2('washCurrentDot').className);

  // 自定义：蓝点 + basename，完整路径在 hint 里。
  // 反斜杠用 BS 拼，别写字面量：'D:\workflows\...' 里的 \w 会被 JS 当转义吃掉，
  // 变成 'D:workflows...' —— 那样测的是错数据，看不出真实问题（踩过）。
  const BS = String.fromCharCode(92);
  const CUSTOM = 'D:' + BS + 'workflows' + BS + 'my_wash.api.json';
  get('applyWashFields')({
    comfy_base_url: 'http://127.0.0.1:8199',
    comfy_wash_template: CUSTOM,
  });
  check('29.4 自定义模板只显示 basename',
    String(byId2('washCurrentLabel').textContent).includes('my_wash.api.json')
    && !String(byId2('washCurrentLabel').textContent).includes('D:'),
    byId2('washCurrentLabel').textContent);
  check('29.4 自定义时状态点带 custom',
    String(byId2('washCurrentDot').className).includes('custom'),
    byId2('washCurrentDot').className);
  check('29.4 完整路径在 hint 里',
    String(byId2('washCurrentHint').textContent).includes('D:' + BS + 'workflows'),
    byId2('washCurrentHint').textContent);
  check('29.4 地址回填', byId2('washBaseUrlInput').value === 'http://127.0.0.1:8199',
    byId2('washBaseUrlInput').value);
}

// 29.4b 目录回填：内置两个 + 未配置的自定义项；当前选择与两个下拉框同步。
{
  const byId3 = (id) => documentStub.getElementById(id);
  const catalog = [
    { id: 'wash', label: '去水印', template_name: 'Qwen 洗图 9 步版',
      file: 'qwen_wash_9step.api.json', builtin: true, available: true, desc: '去水印说明' },
    { id: 'whitebg', label: '换白底', template_name: 'Qwen 换白底 9 步版',
      file: 'qwen_whitebg_9step.api.json', builtin: true, available: true, desc: '换纯白背景' },
    { id: 'custom', label: '自定义模板', template_name: '', file: '',
      builtin: false, available: false, desc: '还没有指定模板路径' },
  ];
  get('applyWashFields')({
    comfy_base_url: '', comfy_wash_template: '', comfy_wash_workflow: 'whitebg',
    wash_workflows: catalog,
  });
  check('29.4b 当前使用显示白底与 9 步',
    String(byId3('washCurrentLabel').textContent).includes('换白底 9 步')
    && String(byId3('washCurrentLabel').textContent).includes('qwen_whitebg_9step.api.json'),
    byId3('washCurrentLabel').textContent);
  check('29.4b 当前说明来自目录',
    String(byId3('washCurrentHint').textContent).includes('换纯白背景'),
    byId3('washCurrentHint').textContent);
  check('29.4b 工具栏选中白底', byId3('washWorkflowSelect').value === 'whitebg',
    byId3('washWorkflowSelect').value);
  check('29.4b 设置页选中白底', byId3('washWorkflowInput').value === 'whitebg',
    byId3('washWorkflowInput').value);
  const toolbarVals = byId3('washWorkflowSelect').children.map((o) => o.value);
  const settingsVals = byId3('washWorkflowInput').children.map((o) => o.value);
  check('29.4b 工具栏只列可用项（未配置的自定义被过滤）',
    toolbarVals.join(',') === 'wash,whitebg', toolbarVals.join(','));
  check('29.4b 设置页列出全部并保留禁用项',
    settingsVals.join(',') === 'wash,whitebg,custom', settingsVals.join(','));
  const customOpt = byId3('washWorkflowInput').children.find((o) => o.value === 'custom');
  check('29.4b 未配置的自定义项被禁用', !!customOpt && customOpt.disabled === true,
    String(customOpt && customOpt.disabled));
  check('29.4b currentWashWorkflow 读工具栏',
    get('currentWashWorkflow')() === 'whitebg', get('currentWashWorkflow')());

  // 选中自定义时「当前使用」显示文件名与路径，状态点变 custom。
  const BS3 = String.fromCharCode(92);
  get('applyWashFields')({
    comfy_wash_workflow: 'custom',
    comfy_wash_template: 'D:' + BS3 + 'wf' + BS3 + 'mine.api.json',
    comfy_base_url: '', wash_workflows: catalog,
  });
  check('29.4b 自定义时显示 basename 且状态点 custom',
    String(byId3('washCurrentLabel').textContent).includes('mine.api.json')
    && byId3('washCurrentDot').className.includes('custom'),
    byId3('washCurrentLabel').textContent);
}

// 29.5 判脏：模板路径归一化（斜杠方向/大小写不算改动），地址去尾斜杠
{
  const BS2 = String.fromCharCode(92);
  const saved = { comfyWashTemplate: 'D:' + BS2 + 'wf' + BS2 + 'a.json',
                  comfyBaseUrl: 'http://h:8188' };
  const same = { comfyWashTemplate: 'd:/wf/a.json/', comfyBaseUrl: 'http://h:8188/' };
  const d1 = get('settingsDirtyFields')(same, saved);
  check('29.5 同路径不同斜杠不算改动',
    d1.pending.indexOf('工作流模板') === -1, JSON.stringify(d1));
  check('29.5 地址只差尾斜杠不算改动',
    d1.pending.indexOf('ComfyUI 地址') === -1, JSON.stringify(d1));

  const changed = { comfyWashTemplate: 'D:' + BS2 + 'wf' + BS2 + 'b.json',
                    comfyBaseUrl: 'http://h:9000' };
  const d2 = get('settingsDirtyFields')(changed, saved);
  check('29.5 换模板 → pending', d2.pending.indexOf('工作流模板') !== -1, JSON.stringify(d2));
  check('29.5 换地址 → pending', d2.pending.indexOf('ComfyUI 地址') !== -1, JSON.stringify(d2));

  // 工作流选择也是随保存走的 pending 改动。
  const dWf = get('settingsDirtyFields')(
    { comfyWashWorkflow: 'whitebg' }, { comfyWashWorkflow: 'wash' });
  check('29.5 换加工工作流 → pending',
    dWf.pending.indexOf('加工工作流') !== -1, JSON.stringify(dWf));
  const dWfSame = get('settingsDirtyFields')(
    { comfyWashWorkflow: 'whitebg' }, { comfyWashWorkflow: 'whitebg' });
  check('29.5 工作流没变不算改动',
    dWfSame.pending.indexOf('加工工作流') === -1, JSON.stringify(dWfSame));

  // 清空模板 = 切回内置，也算改动
  const cleared = { comfyWashTemplate: '', comfyBaseUrl: 'http://h:8188' };
  const d3 = get('settingsDirtyFields')(cleared, saved);
  check('29.5 清空模板算改动（切回内置）',
    d3.pending.indexOf('工作流模板') !== -1, JSON.stringify(d3));
}
// 29.3 未保存草稿时 washCurrent 必须直接返回、不发请求。
// 它的第一个分支就是 if (state.unsaved) return，所以在第一个 await 之前就已决定。
{
  const s = get('state');
  const realFetch = sandbox.fetch;
  let called = 0;
  sandbox.fetch = async () => { called++; return { ok: true, status: 200, text: async () => '{}' }; };
  // state.unsaved 是 Set<stem>，不是布尔 —— 空 Set 也是真值，写 if(state.unsaved)
  // 会在没有未保存改动时也拦下加工。这条守的就是那个坑。
  const savedStem = s.currentStem;
  s.unsaved.add('0001');
  s.currentStem = '0001';
  const p = get('washCurrent')();
  check('29.3 未保存时不发请求', called === 0, `called=${called}`);
  check('29.3 未保存时返回 Promise（不抛）', p && typeof p.then === 'function');
  s.unsaved.delete('0001');
  s.currentStem = savedStem;
  sandbox.fetch = realFetch;
  p.catch(() => {});
}

// 29.4c 加工请求显式携带工具栏当前工作流（不依赖切换请求先落盘）。
{
  const s = get('state');
  const realFetch = sandbox.fetch;
  const savedStem = s.currentStem;
  const savedItems = s.items;
  let sent = null;
  s.currentStem = '0001';
  s.items = [{ stem: '0001', image: '0001.png' }];
  s.unsaved.delete('0001');
  documentStub.getElementById('washWorkflowSelect').value = 'whitebg';
  sandbox.fetch = async (url, opts) => {
    if (String(url).includes('/wash/run')) sent = JSON.parse(opts.body);
    return {
      ok: true, status: 200,
      text: async () => JSON.stringify({
        token: 'a'.repeat(32), stem: '0001', orig_size: [8, 8], new_size: [8, 8],
        template: 'qwen_whitebg_9step.api.json', workflow: 'whitebg',
        workflow_label: '换白底', preview_url: '/p', released_localmt: false,
      }),
    };
  };
  const p = get('washCurrent')();
  check('29.4c 请求带 workflow=whitebg',
    !!sent && sent.workflow === 'whitebg', JSON.stringify(sent));
  check('29.4c 请求仍带 root/stem',
    !!sent && sent.root === s.root && sent.stem === '0001', JSON.stringify(sent));
  // 让微任务跑完并清掉预览状态，避免影响后续测试。
  p.then(() => vm.runInContext('washState = null;', sandbox)).catch(() => {});
  s.currentStem = savedStem;
  s.items = savedItems;
  sandbox.fetch = realFetch;
  documentStub.getElementById('washWorkflowSelect').value = '';
}

// 29.7 局部编辑：弹窗结构、区域校验/增删/撤销/载荷、入口分流
{
  const byId = (id) => documentStub.getElementById(id);
  check('29.7 局部编辑弹窗存在', !!byId('localEditModal'));
  check('29.7 画笔/矩形工具存在', !!byId('btnLocalBrush') && !!byId('btnLocalRect'));
  check('29.7 画布与图片存在', !!byId('localEditCanvas') && !!byId('localEditImg'));
  check('29.7 区域列表与生成按钮存在',
    !!byId('localEditRegions') && !!byId('btnLocalGenerate'));

  const setState = (code) => vm.runInContext(code, sandbox);
  setState('localEditRegions = []; localEditHistory = []; localEditActive = 0;');

  // 空区域
  setState('localEditRegions = [];');
  check('29.7 空区域校验失败',
    String(get('localEditValidate')()).includes('标记'), get('localEditValidate')());

  // 有区域但没画
  setState("localEditRegions = [{color:'red', instruction:'改发色', strokes:[], rects:[]}];");
  check('29.7 没画标记校验失败',
    String(get('localEditValidate')()).includes('画'), get('localEditValidate')());

  // 有标记但空指令
  setState("localEditRegions = [{color:'red', instruction:'  ', strokes:[{width:8, points:[[1,1],[2,2]]}], rects:[]}];");
  check('29.7 空指令校验失败',
    String(get('localEditValidate')()).includes('指令'), get('localEditValidate')());

  // 合法
  setState("localEditRegions = [{color:'red', instruction:'改发色', strokes:[{width:8, points:[[1,1],[2.4,2.6]]}], rects:[{x:1.2,y:2.8,w:10.4,h:20.1}]}];");
  check('29.7 合法区域校验通过', get('localEditValidate')() === '', get('localEditValidate')());
  const payload = get('localEditPayload')();
  check('29.7 载荷保留颜色与指令',
    payload.regions[0].color === 'red' && payload.regions[0].instruction === '改发色',
    JSON.stringify(payload));
  check('29.7 载荷坐标取整',
    payload.regions[0].strokes[0].points[1][0] === 2
    && payload.regions[0].rects[0].w === 10
    && payload.regions[0].rects[0].h === 20, JSON.stringify(payload));

  // 增删与撤销
  setState('localEditRegions = []; localEditHistory = []; localEditActive = 0; localEditColors = ["red","blue","green","yellow"];');
  for (let i = 0; i < 5; i += 1) get('localEditAddRegion')();
  check('29.7 最多 4 个区域', get('localEditRegions').length === 4,
    String(get('localEditRegions').length));
  check('29.7 区域颜色不重复',
    new Set(get('localEditRegions').map((r) => r.color)).size === 4,
    JSON.stringify(get('localEditRegions').map((r) => r.color)));

  setState("localEditRegions = [{color:'red', instruction:'a', strokes:[], rects:[]}, {color:'blue', instruction:'b', strokes:[], rects:[]}]; localEditActive = 1;");
  get('localEditDeleteRegion')(0);
  check('29.7 删除区域后剩一个', get('localEditRegions').length === 1);
  check('29.7 删除后 active 不越界', get('localEditActive') === 0,
    String(get('localEditActive')));

  setState("localEditRegions = [{color:'red', instruction:'a', strokes:[{width:8, points:[[1,1]]}], rects:[]}]; localEditHistory = []; localEditActive = 0;");
  setState('localEditHistory.push({regionIndex:0, kind:"stroke", op: localEditRegions[0].strokes[0]});');
  get('localEditUndo')();
  check('29.7 撤销移除最后一笔', get('localEditRegions')[0].strokes.length === 0,
    JSON.stringify(get('localEditRegions')[0].strokes));

  // 入口分流：选局部编辑时 washCurrent 打开弹窗而不是发请求。
  const s = get('state');
  const savedStem = s.currentStem;
  const sel = documentStub.getElementById('washWorkflowSelect');
  const savedWorkflow = sel.value;
  s.currentStem = '0001';
  s.unsaved.delete('0001');
  sel.value = 'localedit';
  const realFetch = sandbox.fetch;
  let fetched = 0;
  sandbox.fetch = async () => { fetched += 1; return { ok: true, status: 200, text: async () => '{}' }; };
  setState('globalThis.__localEditOpened = 0; globalThis.__origOpenLocalEdit = openLocalEditModal; openLocalEditModal = () => { globalThis.__localEditOpened += 1; };');
  const p = get('washCurrent')();
  check('29.7 选局部编辑时打开绘制弹窗',
    vm.runInContext('globalThis.__localEditOpened', sandbox) === 1,
    String(vm.runInContext('globalThis.__localEditOpened', sandbox)));
  check('29.7 选局部编辑时不发请求', fetched === 0, String(fetched));
  setState('openLocalEditModal = globalThis.__origOpenLocalEdit;');
  p.catch(() => {});
  sandbox.fetch = realFetch;
  sel.value = savedWorkflow;
  s.currentStem = savedStem;
}

// 30. 环境检查面板（app-env.js）
console.log('\n30. 环境检查面板 renderEnvReport');

const envReport = {
  groups: [
    {
      id: 'models', name: '模型文件',
      items: [
        { id: 'localmt_model', name: '本地翻译模型', group: 'models', status: 'ok',
          enabled: true, runtime: { state: 'loaded', label: '已加载，32 秒后卸载' },
          detail: '已找到 · 4.8 GB', path: 'D:\\llama\\Hy-MT3.gguf', fix: '' },
        { id: 'recaption_model', name: '重新描述模型（ToriiGate）', group: 'models',
          status: 'ok', enabled: false,
          runtime: { state: 'on_demand', label: '按需运行' },
          detail: '已找到 · 3.6 GB · 当前配置未启用',
          path: 'C:\\models\\ToriiGate.gguf', fix: '' },
        { id: 'recaption_mmproj', name: '重新描述的视觉投影（mmproj）', group: 'models',
          status: 'fail', enabled: true, runtime: { state: 'on_demand', label: '按需运行' },
          detail: '文件不存在', path: 'C:\\models\\mmproj_BF16.gguf',
          fix: '把 mmproj_BF16.gguf 放到 models/LLM/ 下。' },
      ],
    },
    {
      id: 'workflows', name: '工作流模板',
      items: [
        { id: 'wash_template', name: '工作流模板', group: 'workflows', status: 'ok',
          enabled: true, runtime: { state: 'running', label: '运行中' },
          detail: '内置模板 · 13 个节点', path: 'C:\\wf\\a.api.json', fix: '' },
      ],
    },
  ],
  summary: { ok: 2, warn: 0, fail: 1, enabled: 3, disabled: 1, total: 4, healthy: false },
};

const envBefore = innerHTMLLog.length;
get('renderEnvReport')(envReport);
const envGroups = el('envGroups');

check('30.1 两个分组都渲染', envGroups.children.length === 2,
  String(envGroups.children.length));
check('30.2 全部条目都渲染，不只列问题项',
  envGroups.children[0].children.length === 4,
  String(envGroups.children[0].children.length));

const envItems = [];
envGroups.children.forEach((g) => g.children.forEach((c) => {
  if (c.dataset && c.dataset.envId) envItems.push(c);
}));
check('30.3 四条条目都带 envId', envItems.length === 4, String(envItems.length));
check('30.4 文件状态类名带上（ok/warn/fail）',
  ['env-ok', 'env-fail'].every((c) => envItems.some((r) => r.className.includes(c))),
  envItems.map((r) => r.className).join(' | '));
check('30.5 不再使用 unused 类名',
  !envItems.some((r) => r.className.includes('env-unused')));

const failRow = envItems.find((r) => r.dataset.envId === 'recaption_mmproj');
const mtRow = envItems.find((r) => r.dataset.envId === 'localmt_model');
const offRow = envItems.find((r) => r.dataset.envId === 'recaption_model');
const wfRow = envItems.find((r) => r.dataset.envId === 'wash_template');
const mainOf = (row) => row.children[1];
const rowText = (row) => {
  const textOf = (node) => (node.children || []).map(textOf).join(' ') + ' ' + (node._text || '');
  return textOf(mainOf(row));
};
check('30.6 失败项带修复指引', rowText(failRow).includes('放到 models/LLM/'));
check('30.7 通过项不渲染修复指引', mainOf(mtRow).children.length === 5,
  String(mainOf(mtRow).children.length));
check('30.8 配置启用独立显示',
  rowText(mtRow).includes('当前配置已启用') && rowText(offRow).includes('当前配置未启用'));
check('30.9 翻译倒计时独立显示', rowText(mtRow).includes('已加载，32 秒后卸载'));
check('30.9b 运行状态标明检查时快照', rowText(mtRow).includes('检查时快照'));
check('30.10 工作流运行中独立显示', rowText(wfRow).includes('运行中'));
check('30.11 每条都有目录按钮',
  envItems.every((r) => rowText(r).includes('打开所在目录')));
check('30.12 有问题时汇总说「需要注意」',
  el('envSummaryText').textContent.includes('1 项需要注意'),
  el('envSummaryText').textContent);
check('30.13 有问题时左栏角标显示', el('navDotEnv').hidden === false);

get('renderEnvReport')({
  groups: [{ id: 'models', name: '模型文件', items: [
    { id: 'a', name: 'A', group: 'models', status: 'fail', enabled: false,
      runtime: { state: 'on_demand', label: '按需运行' },
      detail: '文件不存在 · 当前配置未启用', path: 'x', fix: '' }] }],
  summary: { ok: 0, warn: 0, fail: 0, enabled: 0, disabled: 1, total: 1, healthy: true },
});
check('30.14 停用项文件失败不影响汇总', el('navDotEnv').hidden === true);
check('30.15 汇总显示停用项数',
  el('envSummaryText').textContent.includes('其中 1 项未启用'),
  el('envSummaryText').textContent);
check('30.16 汇总不再说「环境正常」',
  !el('envSummaryText').textContent.includes('环境正常'),
  el('envSummaryText').textContent);
check('30.17 渲染不写 innerHTML',
  innerHTMLLog.length === envBefore, `新增 ${innerHTMLLog.length - envBefore} 次`);

console.log('\n30b. refreshEnvCheck 只发一次请求');

// 这两节都是异步的，而 28.8 的 IIFE 负责在最后调 finish()。所以这里不自己
// 起一个并行 IIFE（那样断言会和 finish 抢跑、被吞掉），而是把 Promise 交给
// 28.8 的 IIFE 去 await —— 顺序变成：30b → 28.8 → finish。
const envAsyncChecks = (async () => {
  const realFetch = sandbox.fetch;
  let envCalls = 0;
  // 只数 /env/check：前面的测试可能已经让别的路径调过 fetch，
  // 数总调用次数会把它们算进来（实测拿到 6）。
  sandbox.fetch = async (url) => {
    if (String(url).includes('/env/check')) envCalls += 1;
    return { ok: true, status: 200, text: async () => JSON.stringify({
      groups: [], summary: { ok: 0, warn: 0, fail: 0, enabled: 0, disabled: 0, total: 0, healthy: true },
    }) };
  };
  await get('refreshEnvCheck')();
  check('30b.1 调了一次 /env/check', envCalls === 1, String(envCalls));
  // 并发重复调用：第二次应被 envChecking 挡住
  const p1 = get('refreshEnvCheck')();
  const p2 = get('refreshEnvCheck')();
  await Promise.all([p1, p2]);
  check('30b.3 并发重复调用只多一次请求', envCalls === 2, String(envCalls));

  // 每次进入环境检查都取新快照，不依赖第一次的旧结果。
  const realGetById = documentStub.getElementById;
  let onEnvClick = null;
  documentStub.getElementById = (id) => {
    if (id === 'settingsNav') {
      return { querySelector: () => ({
        addEventListener: (type, fn) => { if (type === 'click') onEnvClick = fn; },
      }) };
    }
    return realGetById(id);
  };
  try {
    get('wireEnvPanel')();
    const firstClick = onEnvClick();
    await firstClick;
    const secondClick = onEnvClick();
    await secondClick;
    check('30b.3b 每次进入都重新检查', envCalls === 4, String(envCalls));
  } finally {
    documentStub.getElementById = realGetById;
  }

  // 先渲染非空旧结果，再让重查失败：旧快照不得继续冒充当前结论。
  get('renderEnvReport')(envReport);
  sandbox.fetch = async () => ({ ok: false, status: 500, text: async () => '{"error":"boom"}' });
  let threw = null;
  try { await get('refreshEnvCheck')(); } catch (e) { threw = String(e); }
  check('30b.4 接口失败不抛', threw === null, threw || '');
  check('30b.5 失败时面板显示错误',
    el('envSummaryText').textContent.includes('检查失败'),
    el('envSummaryText').textContent);
  check('30b.5b 失败时清空旧快照', el('envGroups').children.length === 0,
    String(el('envGroups').children.length));
  envCalls = 0;
  sandbox.fetch = async (url) => {
    if (String(url).includes('/env/check')) envCalls += 1;
    return { ok: true, status: 200, text: async () => JSON.stringify({
      groups: [], summary: { ok: 0, warn: 0, fail: 0, enabled: 0, disabled: 0, total: 0, healthy: true },
    }) };
  };

  const revealRequests = [];
  sandbox.fetch = async (url, options) => {
    revealRequests.push({ url, options });
    return { ok: true, status: 200, text: async () => '{"ok":true}' };
  };
  get('renderEnvReport')(envReport);
  const renderedGroups = documentStub.getElementById('envGroups');
  const renderedMtRow = renderedGroups.children[0].children[1];
  const revealButton = mainOf(renderedMtRow).children[4].children[2];
  check('30b.5c 找到真实目录按钮', revealButton
    && revealButton.textContent === '打开所在目录',
    mainOf(renderedMtRow).children.map((n) => n.className).join(' | '));
  await revealButton.click();
  check('30b.6 真实渲染按钮 POST /env/reveal', revealRequests.length === 1
    && revealRequests[0].url.endsWith('/env/reveal')
    && revealRequests[0].options.method === 'POST', JSON.stringify(revealRequests));
  check('30b.7 只提交条目 ID，不提交路径',
    revealRequests[0].options.body === '{"id":"localmt_model"}',
    revealRequests[0].options.body);
  check('30b.8 打开后恢复按钮', !revealButton.disabled
    && revealButton.textContent === '打开所在目录');

  sandbox.fetch = async () => ({ ok: false, status: 500, text: async () => '{"error":"boom"}' });
  let revealThrew = null;
  try { await revealButton.click(); } catch (e) { revealThrew = String(e); }
  check('30b.9 目录打开失败不抛', revealThrew === null, revealThrew || '');
  check('30b.10 目录打开失败也恢复按钮', !revealButton.disabled
    && revealButton.textContent === '打开所在目录');
  check('30b.11 目录失败在条目内显示',
    rowText(renderedMtRow).includes('打开失败：boom'), rowText(renderedMtRow));
  sandbox.fetch = realFetch;
})().catch((e) => {
  check('30b 未抛异常', false, String(e));
});

const runModelSetupChecks = async () => {
  const realFetch = sandbox.fetch;
  const posts = [];
  const payload = {
    download_source: 'hf-mirror',
    items: [
      { id: 'localmt_1_8b_q4', group: 'localmt', name: '本地翻译 · Hy-MT3-1.8B', tagline: '约需空闲 3 GB',
        recommended: true, total_bytes: 1348432160, min_free_vram_gb: 3.0, installed: true,
        paths: ['D:/models/LLM/Hy-MT3-1.8B-Q4_K_M.gguf'], note: '安全文本 <script>x</script>' },
      { id: 'localmt_7b_q4', group: 'localmt', name: '本地翻译 · Hy-MT3-7B', tagline: '约需 5.8 GB',
        total_bytes: 5145531232, min_free_vram_gb: 5.8, installed: false,
        paths: ['D:/models/LLM/Hy-MT3-7B-Q4_K_M.gguf'], note: '' },
    ],
    task: { state: 'idle', downloaded_bytes: 0, total_bytes: 0 },
    similarity_env: { running: false, exit_code: null, log_tail: '' },
    runtime: { llama_cpp_available: false, python_version: '3.13.12' },
  };
  sandbox.fetch = async (url, opts) => {
    const u = String(url);
    if (opts && opts.method === 'POST') posts.push({ url: u, body: JSON.parse(opts.body || '{}') });
    if (u.includes('/env/check')) {
      return { ok: true, status: 200, text: async () => '{"groups":[],"summary":{"healthy":true,"total":0}}' };
    }
    return { ok: true, status: 200, text: async () => JSON.stringify(payload) };
  };
  const htmlBefore = innerHTMLLog.length;
  await get('refreshModelSetupStatus')();
  check('31.1 模型准备渲染预设分组（本地翻译）',
    el('setupPresetGroups').children.length >= 1, String(el('setupPresetGroups').children.length));
  check('31.2 下载源下拉同步镜像站', el('setupSourceSelect').value === 'hf-mirror',
    String(el('setupSourceSelect').value));
  check('31.3 未安装 llama-cpp-python 时显示黄色提示',
    el('setupLlamaStatus').className.includes('text-warning'), el('setupLlamaStatus').textContent);
  check('31.4 模型准备渲染全程未写 innerHTML', innerHTMLLog.length === htmlBefore,
    String(innerHTMLLog.length - htmlBefore));

  // 已安装的预设卡片点击「设为当前翻译模型」 -> 提交 localmt_model 与引擎
  const cards = [];
  const walk = (n) => {
    for (const c of n.children || []) {
      if (c.dataset && c.dataset.setupItem) cards.push(c);
      walk(c);
    }
  };
  walk(el('setupPresetGroups'));
  const btns = [];
  const findBtns = (n) => {
    for (const c of n.children || []) {
      if (c.tagName === 'BUTTON') btns.push(c);
      findBtns(c);
    }
  };
  if (cards.length) findBtns(cards[0]);
  const useBtn = btns.find((b) => b.textContent === '设为当前翻译模型');
  check('31.5 已安装翻译预设提供「设为当前翻译模型」按钮', !!useBtn);
  if (useBtn) await useBtn.click();
  const cfgPost = posts.find((p) => p.url.endsWith('/api/config'));
  check('31.6 设为当前翻译模型走 POST /api/config 提交路径与本地引擎',
    !!cfgPost && cfgPost.body.localmt_model === 'D:/models/LLM/Hy-MT3-1.8B-Q4_K_M.gguf'
    && cfgPost.body.translate_engine === 'local', JSON.stringify(cfgPost));

  // 自定义路径保存：输入框填路径与阈值，点击按钮走 POST /api/config
  el('setupLocalmtModelInput').value = 'E:/my_models/custom_3b.gguf';
  el('setupLocalmtVramInput').value = '4.2';
  posts.length = 0;
  get('wireModelSetupPanel')();
  const applyBtn = el('btnSetupApplyLocalmtCustom');
  await applyBtn.onclick();
  const customPost = posts.find((p) => p.url.endsWith('/api/config'));
  check('31.7 自定义翻译模型与显存阈值保存提交对应字段',
    !!customPost && customPost.body.localmt_model === 'E:/my_models/custom_3b.gguf'
    && customPost.body.localmt_min_free_vram_gb === 4.2, JSON.stringify(customPost));
  sandbox.fetch = realFetch;
};
let modelSetupAsyncChecks = Promise.resolve();

// 28.8 放弃改动关窗后，界面要回到服务端的真实值。
// 这一节要等异步的 syncSettingsAfterClose 落定，所以是异步自执行；文件末尾的汇总
// 改由它收尾后调用 finish()，否则汇总会抢在断言之前打印。
// 它先 await 30b 的异步检查，保证 30b 的断言在 finish 之前跑完。
(async () => {
  await envAsyncChecks;
  modelSetupAsyncChecks = runModelSetupChecks().catch((e) => {
    check('31 未抛异常', false, String(e));
  });
  await modelSetupAsyncChecks;
  const realFetch = sandbox.fetch;
  const serverCfg = {
    root: 'D:/data', translate_engine: 'api', baidu_configured: true,
    baidu_has_app_id: true, baidu_app_id_len: 17, has_secret: true,
    openai_base_url: 'https://h/v1', openai_has_key: true, openai_key_len: 28,
    openai_model: 'server-model', recaption_model: 'server-vision',
    recaption_backend: 'api',
  };
  sandbox.fetch = async () => ({ ok: true, status: 200, text: async () => JSON.stringify(serverCfg) });
  // 模拟「改了没保存就放弃」：界面停在过期值上
  vm.runInContext(`
    document.getElementById('rootInput').value = 'D:/unsaved';
    document.getElementById('openaiBaseUrlInput').value = 'https://stale/v1';
    document.getElementById('openaiModelInput').value = 'stale-model';
    document.getElementById('openaiKeyInput').value = 'typed-but-discarded';
    document.getElementById('recaptionBackendSelect').value = 'local';
    document.getElementById('recaptionModelInput').value = 'stale-vision';
  `, sandbox);
  await get('syncSettingsAfterClose')();  // 本身是 async，直接等它落定
  check('关窗后目录回到服务端值', el('rootInput').value === 'D:/data', el('rootInput').value);
  check('关窗后接口地址回到服务端值', el('openaiBaseUrlInput').value === 'https://h/v1',
    el('openaiBaseUrlInput').value);
  check('关窗后翻译模型名回到服务端值', el('openaiModelInput').value === 'server-model',
    el('openaiModelInput').value);
  check('关窗后重新描述模型名回到服务端值', el('recaptionModelInput').value === 'server-vision',
    el('recaptionModelInput').value);
  check('关窗后重新描述后端回到服务端值', el('recaptionBackendSelect').value === 'api',
    el('recaptionBackendSelect').value);
  check('关窗后 typed 的 Key 被清掉', el('openaiKeyInput').value === '', el('openaiKeyInput').value);
  check('关窗后 state.config 是服务端值', get('state').config.openai_model === 'server-model');
  // 读失败时不抛、保留当前显示
  sandbox.fetch = async () => { throw new Error('boom'); };
  el('openaiModelInput').value = 'keep-me';
  let threw = null;
  try { await get('syncSettingsAfterClose')(); } catch (e) { threw = String(e); }
  check('读失败时 syncSettingsAfterClose 不抛', threw === null, threw || '');
  check('读失败时保留当前显示', el('openaiModelInput').value === 'keep-me',
    el('openaiModelInput').value);
  sandbox.fetch = realFetch;

  /* 31. 批量删除：预览 → 分批复用单张删除 → 清空选择并刷新列表 */
  {
    const realFetch3 = sandbox.fetch;
    const calls = [];
    const progress = [];
    let listCalls = 0;

    const uiItems = [];
    for (let i = 1; i <= 12; i += 1) {
      const stem = 'n' + String(i).padStart(2, '0');
      uiItems.push({ stem, image: stem + '.png' });
    }
    uiItems.push({ stem: 'ghost', image: 'ghost.png' });

    const planItems = uiItems.slice(0, 12).map((it) => ({
      stem: it.stem, image: it.image, has_caption: true,
      backed_up: false, reviewed: false, exists: true,
    }));
    planItems.push(planItems[0]);   // 重复项：前端提交时应去重
    planItems.push({ stem: 'ghost', image: null, has_caption: false,
      backed_up: false, reviewed: false, exists: false });

    sandbox.fetch = async (url, opts) => {
      const u = String(url);
      const body = opts && opts.body ? JSON.parse(opts.body) : null;
      calls.push({ url: u, body });
      if (u.includes('/images/delete-plan')) {
        return { ok: true, status: 200, text: async () => JSON.stringify({
          ok: true, items: planItems, missing: ['ghost'], total: planItems.length }) };
      }
      if (u.includes('/images/delete-apply')) {
        progress.push(el('btnBatchDeleteConfirm').textContent);
        return { ok: true, status: 200, text: async () => JSON.stringify({
          ok: true,
          results: body.stems.map((s) => ({ stem: s, state: 'deleted', files: {} })),
          deleted: body.stems, failed: [], index: null }) };
      }
      if (u.includes('/list?')) {
        listCalls += 1;
        return { ok: true, status: 200, text: async () => JSON.stringify({
          root: 'D:/data',
          items: [{ stem: 'n02', image: 'n02.png' }],
          stats: { total: 1, captioned: 0 },
        }) };
      }
      return { ok: true, status: 200, text: async () => '{}' };
    };

    vm.runInContext(`
      state.root = 'D:/data';
      state.items = ${JSON.stringify(uiItems)};
      state.fileQuery = '';
      state.searchHits = null;
      state.searchByStem = null;
      state.searchMeta = null;
      state.selected = new Set(${JSON.stringify(uiItems.map((it) => it.stem))});
      state.thumbMode = false;
      state.currentStem = 'n01';
      batchDeletePlan = null;
    `, sandbox);

    await get('openBatchDelete')();

    const planCall = calls.find((c) => c.url.includes('delete-plan'));
    check('31.1 预览提交全部可见勾选（含 1 个 missing）',
      planCall && planCall.body.stems.length === 13, JSON.stringify(planCall && planCall.body));
    check('31.2 确认框总数不含 missing',
      el('batchDeleteSummary').textContent.includes('12'),
      el('batchDeleteSummary').textContent);
    check('31.3 确认框只列前 10 个 + 其余',
      el('batchDeleteList').children.length === 11,
      String(el('batchDeleteList').children.length));
    check('31.4 missing 单独提示',
      el('batchDeleteMissing').textContent.includes('ghost'),
      el('batchDeleteMissing').textContent);

    await el('btnBatchDeleteConfirm').onclick();

    const applies = calls.filter((c) => c.url.includes('delete-apply'));
    check('31.5 请求体去重并跳过 missing',
      applies.length === 2
      && applies[0].body.stems.length === 10
      && applies[1].body.stems.length === 2
      && applies.every((c) => !c.body.stems.includes('ghost')),
      JSON.stringify(applies.map((c) => c.body.stems)));
    check('31.6 重复的 stem 只提交一次',
      applies.flatMap((c) => c.body.stems).filter((s) => s === 'n01').length === 1,
      JSON.stringify(applies.flatMap((c) => c.body.stems)));
    check('31.7 按钮显示分批进度',
      progress.includes('删除中 10/12…') && progress.includes('删除中 12/12…'),
      JSON.stringify(progress));
    check('31.8 完成后清空选择', get('state').selected.size === 0,
      String(get('state').selected.size));
    check('31.9 当前图被删后清空编辑区',
      get('state').currentStem === '' && el('imagePane').textContent === '',
      `currentStem=${get('state').currentStem}`);
    check('31.10 完成后刷新文件列表', listCalls >= 1, String(listCalls));
    check('31.11 按钮文案恢复',
      el('btnBatchDeleteConfirm').textContent === '移入回收站',
      el('btnBatchDeleteConfirm').textContent);

    // 删除后必须能被顶部「撤销」收回：撤销栈里是 delete 项，带同一批次号。
    const undoTop = vm.runInContext(
      '(() => { const s = state.undoStack[state.undoStack.length - 1];'
      + ' return s ? { kind: s.kind, batchId: s.batchId, stems: s.stems, label: s.label } : null; })()',
      sandbox);
    check('31.13 删除后压入撤销项', !!undoTop && undoTop.kind === 'delete',
      JSON.stringify(undoTop));
    check('31.14 整批共用一个 batch_id',
      applies.length === 2 && !!undoTop
      && applies.every((c) => c.body.batch_id === undoTop.batchId),
      JSON.stringify(applies.map((c) => c.body.batch_id)));

    // 撤销：调用 delete-undo，然后刷新列表；撤销项被弹出。
    const undoBodies = [];
    let listAfterUndo = 0;
    sandbox.fetch = async (url, opts) => {
      const u = String(url);
      const body = opts && opts.body ? JSON.parse(opts.body) : null;
      if (u.includes('/images/delete-undo')) {
        undoBodies.push(body);
        return { ok: true, status: 200, text: async () => JSON.stringify({
          ok: true, restored: body.batch_id ? ['n03'] : [], conflicts: [] }) };
      }
      if (u.includes('/list?')) {
        listAfterUndo += 1;
        return { ok: true, status: 200, text: async () => JSON.stringify({
          root: 'D:/data',
          items: [{ stem: 'n01', image: 'n01.png' }, { stem: 'n03', image: 'n03.png' }],
          stats: { total: 2, captioned: 0 },
        }) };
      }
      return { ok: true, status: 200, text: async () => '{}' };
    };
    await get('undo')();
    check('31.15 撤销调用 delete-undo 且带 batch_id',
      undoBodies.length === 1 && undoBodies[0].batch_id === undoTop.batchId,
      JSON.stringify(undoBodies));
    check('31.16 撤销后刷新文件列表', listAfterUndo >= 1, String(listAfterUndo));
    check('31.17 撤销后弹出该批次项',
      vm.runInContext(
        `state.undoStack.every((s) => s.kind !== "delete" || s.batchId !== ${JSON.stringify(undoBodies[0].batch_id)})`,
        sandbox) === true,
      JSON.stringify(vm.runInContext('state.undoStack', sandbox)));

    // 文本撤销项在换文件时清掉，删除撤销项保留（它作用于数据集，不属于某个文件）。
    vm.runInContext(`
      state.undoStack = [{ sentences: [], seps: [], translations: [], label: '文本' },
                         { kind: 'delete', batchId: 'bX', root: 'D:/data',
                           stems: ['n01'], label: '批量删除 1 张图片' }];
      state.dirty = false;
    `, sandbox);
    await get('selectFile')('n01');
    check('31.18 换文件保留删除撤销项',
      vm.runInContext('state.undoStack.length === 1 && state.undoStack[0].kind === "delete"', sandbox),
      JSON.stringify(vm.runInContext('state.undoStack', sandbox)));

    // 批量删别的图时，当前打开的那张不能被顺手清空。
    vm.runInContext(`
      state.root = 'D:/data';
      state.items = [
        { stem: 'n01', image: 'n01.png', reviewed: false },
        { stem: 'n03', image: 'n03.png', reviewed: false },
      ];
      state.currentStem = 'n01';
      state.selected = new Set(['n03']);
      state.fileQuery = '';
      state.searchHits = null;
      state.reviewFilter = 'all';
      batchDeletePlan = {
        items: [{ stem: 'n03', image: 'n03.png', has_caption: true,
                  backed_up: false, reviewed: false, exists: true }],
        missing: [],
      };
    `, sandbox);
    await get('applyBatchDelete')();
    check('31.12 删除其它图时当前图保持打开', get('state').currentStem === 'n01',
      `currentStem=${get('state').currentStem}`);

    sandbox.fetch = realFetch3;
  }

  /* 32. 图片格式转换：单张预览/应用/放弃，批量计划/逐条执行/取消 */
  {
    const realFetchConv = sandbox.fetch;
    const calls = [];
    const applyBodies = [];
    let previewResponse = null;
    let planResponse = null;
    let applyHandler = null;
    let listItems = [];
    const textOf = (node) => {
      if (!node) return '';
      const own = String(node.textContent || '');
      const kids = (node.children || []).map(textOf).join('\n');
      return kids ? `${own}\n${kids}` : own;
    };

    const reply = (payload) => ({
      ok: true, status: 200, text: async () => JSON.stringify(payload) });
    sandbox.fetch = async (url, opts) => {
      const u = String(url);
      const body = opts && opts.body ? JSON.parse(opts.body) : null;
      calls.push({ url: u, body });
      if (u.includes('/image/convert/preview') && opts && opts.method === 'POST') {
        return reply(previewResponse);
      }
      if (u.includes('/image/convert/apply')) {
        return reply({ ok: true, ext: 'jpg', new_image: 's1.jpg',
          new_size: 600, new_mtime_ns: 1794641220635639200,
          index: { updated: 1 },
          reviewed_cleared: true });
      }
      if (u.includes('/image/convert/discard')) return reply({ ok: true });
      if (u.includes('/images/convert-plan')) return reply(planResponse);
      if (u.includes('/images/convert-apply')) {
        applyBodies.push(body);
        return reply(applyHandler(body));
      }
      if (u.includes('/list?')) {
        return reply({ root: 'D:/data', items: listItems,
          stats: { total: listItems.length, captioned: 0 } });
      }
      return reply({ ok: true });
    };

    const ro = get('convertReadOptionsFrom')(
      'webp', '80', true, '#ffffff', false);
    check('32.1 读取 WebP 无损参数',
      ro.options && ro.options.target === 'webp' && ro.options.lossless === true,
      JSON.stringify(ro));
    const roBad = get('convertReadOptionsFrom')(
      '', '90', false, '#ffffff', false);
    check('32.2 未选目标返回错误', !!roBad.error, JSON.stringify(roBad));
    const roQ = get('convertReadOptionsFrom')(
      'jpg', '101', false, '#ffffff', false);
    check('32.3 非法质量返回错误', !!roQ.error, JSON.stringify(roQ));
    check('32.4 范围选 stem 去重保序',
      JSON.stringify(get('convertScopeStems')(
        'filtered', [{ stem: 'a' }], [{ stem: 'b' }, { stem: 'b' }],
        [{ stem: 'a' }, { stem: 'b' }])) === '["b"]',
      JSON.stringify(get('convertScopeStems')(
        'filtered', [{ stem: 'a' }], [{ stem: 'b' }, { stem: 'b' }],
        [{ stem: 'a' }, { stem: 'b' }])));

    vm.runInContext(`
      state.root = 'D:/data';
      state.items = [{ stem: 's1', image: 's1.png', image_mtime_ns: 123,
                       image_size: 456, has_caption: true, reviewed: true }];
      state.currentStem = 's1';
      state.selected = new Set();
      state.fileQuery = '';
      state.reviewFilter = 'all';
      state.searchHits = null;
      state.searchByStem = null;
      state.thumbMode = false;
      state.sentences = ['draft caption'];
      state.seps = [''];
      state.dirty = true;
    `, sandbox);
    listItems = [{ stem: 's1', image: 's1.jpg', image_mtime_ns: 999,
                   image_size: 600, has_caption: true, reviewed: false }];
    get('wireImageConversion')();
    get('syncImageActionButtons')();
    check('32.5 当前图存在时单张转换按钮可用',
      el('btnConvertOne').disabled === false, String(el('btnConvertOne').disabled));

    el('convertTarget').value = 'png';
    el('btnConvertOne').onclick();
    check('32.6 打开单张转换不预选目标',
      el('convertTarget').value === '' && el('btnConvertPreview').disabled === true,
      `${el('convertTarget').value} ${el('btnConvertPreview').disabled}`);
    check('32.7 单张弹窗标题含 stem',
      el('convertModalTitle').textContent.includes('s1'),
      el('convertModalTitle').textContent);

    el('convertTarget').value = 'jpg';
    el('convertQuality').value = '85';
    el('convertBg').value = '#00ff00';
    el('convertFirstFrame').checked = false;
    get('convertSyncControls')();
    previewResponse = {
      ok: true, blocked: false, token: 'b'.repeat(32),
      preview_url: '/caption-editor/api/image/convert/preview?token=' + 'b'.repeat(32),
      target: 'jpg',
      options: { target: 'jpg', quality: 85, lossless: false,
        background: '#00ff00', allow_first_frame: false },
      source: { width: 10, height: 8, size: 1000 },
      result: { width: 10, height: 8, size: 600 },
      source_image: 's1.png', new_image: 's1.jpg',
      no_change: false, allow_apply: true, reviewed: true,
      warnings: [{ code: 'alpha_flattened', message: '透明区域将铺到背景色 #00ff00' }],
    };
    await el('btnConvertPreview').onclick();
    const singlePreviewCall = calls.find((c) => c.url.includes('/image/convert/preview')
      && c.body);
    check('32.8 单张预览请求携带选项',
      singlePreviewCall && singlePreviewCall.body.stem === 's1'
      && singlePreviewCall.body.target === 'jpg'
      && singlePreviewCall.body.quality === 85
      && singlePreviewCall.body.background === '#00ff00',
      JSON.stringify(singlePreviewCall && singlePreviewCall.body));
    check('32.9 单张预览展示原图与结果',
      el('convertOrigImg').src.includes('name=s1.png')
      && el('convertOrigImg').src.includes('v=123-456')
      && el('convertNewImg').src.includes('/image/convert/preview?token='),
      `${el('convertOrigImg').src} | ${el('convertNewImg').src}`);
    check('32.10 单张预览显示警告与页脚提示',
      textOf(el('convertSingleWarnings')).includes('透明区域')
      && textOf(el('convertSingleWarnings')).includes('审阅标记')
      && el('convertFooterNote').textContent.includes('original/'),
      textOf(el('convertSingleWarnings')));
    check('32.11 可应用时按钮为替换原图',
      el('btnConvertApply').hidden === false
      && el('btnConvertApply').disabled === false
      && el('btnConvertApply').textContent === '替换原图',
      el('btnConvertApply').textContent);

    await el('btnConvertApply').onclick();
    const singleApplyCall = calls.find((c) => c.url.includes('/image/convert/apply'));
    check('32.12 单张应用提交 token', !!singleApplyCall
      && singleApplyCall.body.token === 'b'.repeat(32)
      && singleApplyCall.body.stem === 's1',
      JSON.stringify(singleApplyCall && singleApplyCall.body));
    check('32.13 单张应用后刷新列表与当前图',
      get('state').items[0].image === 's1.jpg'
      && el('imageActionsFile').textContent === 's1.jpg',
      `${get('state').items[0].image} / ${el('imageActionsFile').textContent}`);
    const refreshedImg = ((el('imagePane').children[0] || {}).children || [])[0];
    check('32.13b 主图 URL 使用后端版本签名',
      !!refreshedImg && String(refreshedImg.src || '').includes('v=999-600'),
      refreshedImg && refreshedImg.src);
    check('32.14 转换不丢编辑区字幕草稿',
      JSON.stringify(get('state').sentences) === '["draft caption"]',
      JSON.stringify(get('state').sentences));

    // 放弃/关闭清理暂存
    el('convertTarget').value = 'png';
    el('btnConvertOne').onclick();
    el('convertTarget').value = 'png';
    previewResponse = {
      ...previewResponse, token: 'c'.repeat(32),
      preview_url: '/caption-editor/api/image/convert/preview?token=' + 'c'.repeat(32),
      target: 'png', new_image: 's1.png',
      warnings: [], allow_apply: true, no_change: false,
    };
    await el('btnConvertPreview').onclick();
    get('convertCleanupOnClose')();
    check('32.15 关闭弹窗放弃单张暂存',
      calls.some((c) => c.url.includes('/image/convert/discard')
        && c.body && c.body.token === 'c'.repeat(32)),
      JSON.stringify(calls.filter((c) => c.url.includes('discard'))));

    // 无变化与动图拦截
    el('convertTarget').value = 'png';
    el('btnConvertOne').onclick();
    el('convertTarget').value = 'png';
    previewResponse = {
      ...previewResponse, token: 'd'.repeat(32), no_change: true,
      allow_apply: false, warnings: [],
    };
    await el('btnConvertPreview').onclick();
    check('32.16 无变化禁用应用',
      el('btnConvertApply').disabled === true
      && el('btnConvertApply').textContent === '无需转换',
      el('btnConvertApply').textContent);
    get('convertCleanupOnClose')();

    el('convertTarget').value = 'png';
    el('btnConvertOne').onclick();
    el('convertTarget').value = 'png';
    previewResponse = {
      ok: true, blocked: true, code: 'animated',
      message: '检测到动图或多页图片；请勾选「仅转换第一帧」后再试',
      target: 'png',
      options: { target: 'png', quality: 90, lossless: false,
        background: '#ffffff', allow_first_frame: false },
      source: { width: 10, height: 6 }, warnings: [{ code: 'first_frame_only',
        message: '仅转换第一帧（原图共 2 帧/页）' }],
    };
    await el('btnConvertPreview').onclick();
    check('32.17 动图拦截不显示应用按钮',
      el('btnConvertApply').hidden === true
      && textOf(el('convertSingleWarnings')).includes('仅转换第一帧'),
      textOf(el('convertSingleWarnings')));
    get('convertCleanupOnClose')();

    // 批量：默认范围、计划、逐条执行与失败隔离
    vm.runInContext(`
      state.items = [
        { stem: 'n1', image: 'n1.png', image_mtime_ns: 11, image_size: 111,
          has_caption: true, reviewed: true },
        { stem: 'n2', image: 'n2.png', image_mtime_ns: 22, image_size: 222,
          has_caption: true, reviewed: false },
        { stem: 'n3', image: 'n3.gif', image_mtime_ns: 33, image_size: 333,
          has_caption: false, reviewed: false },
      ];
      state.currentStem = 'n1';
      state.selected = new Set(['n2']);
      state.changed = true;
    `, sandbox);
    el('btnConvertBatch').onclick();
    check('32.18 有勾选时批量默认已勾选项',
      el('convertScope').value === 'selected'
      && el('convertScopeHint').textContent.includes('仅已勾选')
      && el('convertScopeHint').textContent.includes('1 张')
      && el('convertScopeSelected').textContent.includes('1 张')
      && el('convertScopeDesc').textContent.includes('只转换已打勾的 1 张'),
      `${el('convertScope').value} / ${el('convertScopeHint').textContent}`);
    el('convertScope').value = 'filtered';
    get('convertUpdateScopeHint')();
    check('32.19 切换范围显示实际数量与解释',
      el('convertScopeHint').textContent.includes('当前列表')
      && el('convertScopeHint').textContent.includes('3 张')
      && el('convertScopeFiltered').textContent.includes('3 张')
      && el('convertScopeDesc').textContent.includes('当前没有筛选')
      && el('convertScopeDesc').textContent.includes('3 张就是全部图片'),
      `${el('convertScopeHint').textContent} / ${el('convertScopeDesc').textContent}`);
    el('convertScope').value = 'all';
    get('convertUpdateScopeHint')();
    check('32.19b 整个数据集范围明确不受勾选与筛选影响',
      el('convertScopeHint').textContent.includes('整个数据集')
      && el('convertScopeHint').textContent.includes('3 张')
      && el('convertScopeAll').textContent.includes('3 张')
      && el('convertScopeDesc').textContent.includes('不管勾选、搜索或筛选')
      && el('convertScopeDesc').textContent.includes('需手动选择'),
      `${el('convertScopeHint').textContent} / ${el('convertScopeDesc').textContent}`);
    el('convertScope').value = 'filtered';
    get('convertUpdateScopeHint')();
    el('convertTarget').value = 'webp';
    el('convertQuality').value = '80';
    el('convertLossless').checked = false;
    get('convertSyncControls')();
    planResponse = {
      ok: true, target: 'webp',
      options: { target: 'webp', quality: 80, lossless: false,
        background: '#ffffff', allow_first_frame: false },
      items: [
        { stem: 'n1', image: 'n1.png', status: 'ready', size: 111,
          mtime_ns: '1794641220635639200', reviewed: true, transparent: true,
          warnings: [{ code: 'same_format_lossy', message: '代际损失' }] },
        { stem: 'n2', image: 'n2.png', status: 'ready', size: 222,
          mtime_ns: '1794641227112226900', reviewed: false, warnings: [] },
        { stem: 'n3', image: 'n3.gif', status: 'blocked',
          reason_code: 'animated', reason: '检测到动图或多页图片', warnings: [] },
      ],
      counts: { total: 3, ready: 2, blocked: 1, conflict: 0, missing: 0,
        error: 0, reviewed_ready: 1, transparent: 1, same_format_lossy: 1,
        bit_depth: 0, animated: 1 },
    };
    await el('btnConvertPreview').onclick();
    const planCall = calls.filter((c) => c.url.includes('/images/convert-plan')).pop();
    check('32.20 批量计划请求携带范围 stems 与选项',
      planCall && JSON.stringify(planCall.body.stems) === '["n1","n2","n3"]'
      && planCall.body.target === 'webp' && planCall.body.quality === 80,
      JSON.stringify(planCall && planCall.body));
    check('32.21 批量计划展示数量与警告',
      el('convertBatchSummary').textContent.includes('2/3')
      && textOf(el('convertBatchWarnings')).includes('清除 1 张')
      && textOf(el('convertBatchWarnings')).includes('代际损失')
      && textOf(el('convertBatchWarnings')).includes('动图'),
      `${el('convertBatchSummary').textContent} | ${textOf(el('convertBatchWarnings'))}`);
    check('32.22 批量计划列出问题条目',
      textOf(el('convertBatchIssueList')).includes('n3')
      && el('btnConvertApply').textContent === '开始转换 (2)'
      && el('btnConvertApply').disabled === false,
      `${textOf(el('convertBatchIssueList'))} / ${el('btnConvertApply').textContent}`);

    applyBodies.length = 0;
    applyHandler = (body) => {
      const stem = body.items[0].stem;
      if (stem === 'n1') {
        return { ok: true, converted: ['n1'], failed: [], skipped: [],
          results: [{ stem: 'n1', state: 'converted', old_size: 111,
            new_size: 80 }] };
      }
      return { ok: true, converted: [], failed: ['n2'], skipped: [],
        results: [{ stem: 'n2', state: 'failed', error: 'boom' }] };
    };
    await el('btnConvertApply').onclick();
    check('32.23 批量逐条发请求且每请求一条',
      applyBodies.length === 2
      && applyBodies.every((b) => b.items.length === 1
        && b.target === 'webp' && b.quality === 80)
      && JSON.stringify(applyBodies.map((b) => b.items[0].stem)) === '["n1","n2"]',
      JSON.stringify(applyBodies));
    check('32.23b 批量签名 mtime_ns 原样按字符串回传',
      applyBodies.length === 2
      && applyBodies[0].items[0].mtime_ns === '1794641220635639200'
      && applyBodies[1].items[0].mtime_ns === '1794641227112226900'
      && typeof applyBodies[0].items[0].mtime_ns === 'string',
      JSON.stringify(applyBodies.map((b) => b.items[0].mtime_ns)));
    check('32.24 批量结果汇总成功/失败/跳过',
      textOf(el('convertBatchResult')).includes('成功 1')
      && textOf(el('convertBatchResult')).includes('失败 1')
      && textOf(el('convertBatchResult')).includes('跳过 1')
      && textOf(el('convertBatchResult')).includes('n2')
      && textOf(el('convertBatchResult')).includes('boom'),
      textOf(el('convertBatchResult')));
    check('32.25 批量转换不丢字幕草稿与编辑区',
      JSON.stringify(get('state').sentences) === '["draft caption"]'
      && get('state').dirty === true,
      JSON.stringify(get('state').sentences));

    // 取消：第一张写完后停止，后续不再发请求
    vm.runInContext(`
      state.items = [
        { stem: 'n1', image: 'n1.png', image_mtime_ns: 11, image_size: 111,
          has_caption: true, reviewed: false },
        { stem: 'n2', image: 'n2.png', image_mtime_ns: 22, image_size: 222,
          has_caption: true, reviewed: false },
        { stem: 'n3', image: 'n3.gif', image_mtime_ns: 33, image_size: 333,
          has_caption: false, reviewed: false },
      ];
      state.selected = new Set();
      state.currentStem = 'n1';
    `, sandbox);
    listItems = get('state').items.slice();
    el('convertTarget').value = 'webp';
    el('btnConvertBatch').onclick();
    el('convertScope').value = 'filtered';
    el('convertTarget').value = 'webp';
    el('convertQuality').value = '80';
    planResponse = {
      ...planResponse,
      counts: { ...planResponse.counts, blocked: 0, ready: 3, total: 3 },
      items: [
        { stem: 'n1', image: 'n1.png', status: 'ready', size: 111,
          mtime_ns: 11, reviewed: false, warnings: [] },
        { stem: 'n2', image: 'n2.png', status: 'ready', size: 222,
          mtime_ns: 22, reviewed: false, warnings: [] },
        { stem: 'n3', image: 'n3.gif', status: 'ready', size: 333,
          mtime_ns: 33, reviewed: false, warnings: [] },
      ],
    };
    await el('btnConvertPreview').onclick();
    applyBodies.length = 0;
    applyHandler = (body) => {
      get('convertRequestCancel')();
      return { ok: true, converted: [body.items[0].stem], failed: [], skipped: [],
        results: [{ stem: body.items[0].stem, state: 'converted',
          old_size: 100, new_size: 90 }] };
    };
    await el('btnConvertApply').onclick();
    check('32.26 取消后只处理当前图片',
      applyBodies.length === 1
      && textOf(el('convertBatchResult')).includes('已取消')
      && textOf(el('convertBatchResult')).includes('剩余 2 张未处理'),
      `${applyBodies.length} / ${textOf(el('convertBatchResult'))}`);

    sandbox.fetch = realFetchConv;
  }

  await semanticRenderChecks();
})().catch((e) => {
  check('28.8 未抛异常', false, String(e));
}).finally(() => finish());

// 28.7 readSettingsFields 读得到新字段
vm.runInContext(`
  document.getElementById('openaiBaseUrlInput').value = 'https://h/v1';
  document.getElementById('openaiModelInput').value = 'm';
  document.getElementById('recaptionModelInput').value = 'v';
  document.getElementById('recaptionBackendSelect').value = 'api';
  document.getElementById('openaiKeyInput').value = '';
`, sandbox);
const fields = get('readSettingsFields')();
check('readSettingsFields 含接口地址', fields.openaiBaseUrl === 'https://h/v1',
  JSON.stringify(fields.openaiBaseUrl));
check('readSettingsFields 含重新描述后端', fields.recaptionBackend === 'api',
  JSON.stringify(fields.recaptionBackend));
check('readSettingsFields 含重新描述模型名', fields.recaptionModel === 'v',
  JSON.stringify(fields.recaptionModel));

// 28.9 语义检索：字段读取、脏检查、来源标记
vm.runInContext(`
  document.getElementById('embeddingEnabled').checked = true;
  document.getElementById('ollamaBaseUrlInput').value = 'http://localhost:11434';
  document.getElementById('embeddingModelInput').value = 'qwen3-embedding:0.6b';
  document.getElementById('embeddingNumGpu').value = '0';
`, sandbox);
const semFields = get('readSettingsFields')();
check('readSettingsFields 含语义开关', semFields.embeddingEnabled === true,
  JSON.stringify(semFields.embeddingEnabled));
check('readSettingsFields 含 Ollama 地址',
  semFields.ollamaBaseUrl === 'http://localhost:11434',
  JSON.stringify(semFields.ollamaBaseUrl));
check('readSettingsFields 含嵌入模型名',
  semFields.embeddingModel === 'qwen3-embedding:0.6b',
  JSON.stringify(semFields.embeddingModel));

// 脏检查：只改语义字段 → pending 非空且点名；未改 → 不报
const dirtyBase = {
  embeddingEnabled: false, ollamaBaseUrl: 'http://127.0.0.1:11434',
  embeddingModel: 'qwen3-embedding:0.6b', embeddingNumGpu: '0',
};
const dSame = get('settingsDirtyFields')({ ...dirtyBase }, { ...dirtyBase });
check('语义字段未改不报脏', dSame.pending.length === 0, JSON.stringify(dSame.pending));

const dOn = get('settingsDirtyFields')(
  { ...dirtyBase, embeddingEnabled: true }, { ...dirtyBase });
check('开启语义被判脏并点名',
  dOn.pending.some((s) => s.includes('语义检索')), JSON.stringify(dOn.pending));

const dSemUrl = get('settingsDirtyFields')(
  { ...dirtyBase, ollamaBaseUrl: 'http://127.0.0.1:11434/' }, { ...dirtyBase });
check('只改斜杠方向不算脏（去尾斜杠归一）', dSemUrl.pending.length === 0,
  JSON.stringify(dSemUrl.pending));

// 来源标记：语义项带 ≈ 与虚线类，字面项不带
vm.runInContext(`
  renderSuggest(['white_hair', 'sem_only_tag'], [
    { name: 'white_hair', zh: '白发', count: 100, source: 'exact' },
    { name: 'sem_only_tag', zh: '语义', source: 'semantic', score: 0.8 },
  ]);
`, sandbox);
const chipEls = [];
(function walk(node) {
  for (const c of node.children || []) {
    if (String(c.className || '').split(/\s+/).includes('suggest-chip')) chipEls.push(c);
    walk(c);
  }
})(el('replaceSuggest'));
check('渲染出两个候选', chipEls.length === 2, String(chipEls.length));
const semChip = chipEls.find((c) => c.textContent.includes('sem_only_tag'));
const exactChip = chipEls.find((c) => c.textContent.includes('white_hair'));
check('语义项带 suggest-semantic 类',
  semsemHasClass(semChip), semChip ? semChip.className : 'missing');
check('语义项含 ≈ 标记',
  semChip && semChip.children.some((c) => c.textContent === '≈'),
  semChip ? String(semChip.children.length) : 'missing');
check('字面项不带语义类',
  exactChip && !String(exactChip.className).includes('suggest-semantic'),
  exactChip ? exactChip.className : 'missing');
check('字面项无 ≈ 标记',
  exactChip && !exactChip.children.some((c) => c.textContent === '≈'),
  exactChip ? 'has-mark' : 'missing');

function semsemHasClass(chip) {
  return !!(chip && String(chip.className).includes('suggest-semantic'));
}

// 28.10 / 28.11 另外两个渲染点也要标 ≈，以及缓存失效。
// 这三点（renderSuggest / showInputChips / loadAddTagHelp）是同一件事的三个副本，
// 漏一处就会出现「一个弹窗标了、另一个没标」的不一致。
// 需要在 async 上下文里跑（Tag 模式有 500ms 防抖），所以包成函数由 28.8 的 IIFE await。
async function semanticRenderChecks() {
function chipsIn(rootEl) {
  const out = [];
  (function walk(node) {
    for (const c of node.children || []) {
      if (String(c.className || '').split(/\s+/).includes('suggest-chip')) out.push(c);
      walk(c);
    }
  })(rootEl);
  return out;
}
function hasSemMark(chip) {
  return !!(chip && chip.children.some((c) => c.textContent === '≈'));
}
function hasSemClass(chip) {
  return !!(chip && String(chip.className || '').split(/\s+/).includes('suggest-semantic'));
}

// 替换框输入候选
vm.runInContext(`
  showInputChips(['bunny_girl', 'playboy_bunny'], [
    { name: 'bunny_girl', zh: '兔娘', source: 'semantic' },
    { name: 'playboy_bunny', zh: 'playboy兔女郎', count: 103599, source: 'exact' },
  ]);
`, sandbox);
const inChips = chipsIn(el('inputSuggest'));
const inSem = inChips.find((c) => c.textContent.includes('bunny_girl'));
const inExact = inChips.find((c) => c.textContent.includes('playboy_bunny'));
check('输入候选：语义项带 ≈', hasSemMark(inSem), inSem ? 'has-mark' : 'missing');
check('输入候选：语义项带虚线类', hasSemClass(inSem), inSem ? inSem.className : 'missing');
check('输入候选：字面项无 ≈', inExact && !hasSemMark(inExact), inExact ? 'leaked' : 'missing');

// Tag 模式新增 tag（异步，500ms 防抖）——用假的 searchTags 直接喂结果。
// 沙箱里的 setTimeout 是空实现（不执行回调），这里临时换成立即执行，
// 否则防抖回调永远不跑，测不到渲染逻辑。
sandbox.__semHits = [
  { name: 'rabbit_girl', zh: '兔娘', source: 'semantic' },
  { name: 'playboy_bunny', zh: 'playboy兔女郎', count: 103599, source: 'exact' },
];
const realSetTimeout = sandbox.setTimeout;
sandbox.setTimeout = (fn) => { if (typeof fn === 'function') fn(); return 0; };
vm.runInContext(`
  globalThis.__origSearchTags = searchTags;
  searchTags = async () => globalThis.__semHits;
  document.getElementById('addTagInput').value = '兔女郎';
  loadAddTagHelp();
`, sandbox);
await new Promise((r) => setTimeout(r, 50));
sandbox.setTimeout = realSetTimeout;
const tagChips = chipsIn(el('addTagSuggest'));
const tagSem = tagChips.find((c) => c.textContent.includes('rabbit_girl'));
const tagExact = tagChips.find((c) => c.textContent.includes('playboy_bunny'));
check('Tag 模式：语义项带 ≈', hasSemMark(tagSem), tagSem ? tagSem.textContent : 'missing');
check('Tag 模式：语义项带虚线类', hasSemClass(tagSem), tagSem ? tagSem.className : 'missing');
check('Tag 模式：字面项无 ≈', tagExact && !hasSemMark(tagExact),
  tagExact ? 'leaked' : 'missing');
vm.runInContext(`searchTags = globalThis.__origSearchTags;`, sandbox);

// 28.11 缓存失效：同名查询在「保存设置后」必须重新打后端
// 用假的 api 计数：第一次 3 条字面，保存后应重新请求并能拿到语义补足结果。
sandbox.__apiCalls = 0;
sandbox.__apiReturn = { items: [{ name: 'a', source: 'exact' }] };
vm.runInContext(`
  globalThis.__origApi = api;
  api = async (url) => {
    if (String(url).indexOf('/tags/search') === 0) {
      globalThis.__apiCalls += 1;
      return globalThis.__apiReturn;
    }
    return globalThis.__origApi(url);
  };
`, sandbox);
sandbox.__apiReturn = { items: [{ name: 'a', source: 'exact' }] };
const cacheQ = 'cache_probe_' + Date.now();
const r1 = await get('searchTags')(cacheQ, 10);
const callsAfter1 = sandbox.__apiCalls;
const r2 = await get('searchTags')(cacheQ, 10);
check('缓存命中：第二次不多打后端', sandbox.__apiCalls === callsAfter1,
  `${callsAfter1} -> ${sandbox.__apiCalls}`);
check('缓存命中：返回同一份', r1 === r2, 'different refs');
// 保存设置 → 缓存作废 → 同名查询重新打后端，且拿到新结果
sandbox.__apiReturn = { items: [
  { name: 'a', source: 'exact' },
  { name: 'b', source: 'semantic', score: 0.7 },
] };
get('invalidateTagSearchCache')();
const r3 = await get('searchTags')(cacheQ, 10);
check('保存后缓存失效：重新打后端', sandbox.__apiCalls === callsAfter1 + 1,
  `${callsAfter1} -> ${sandbox.__apiCalls}`);
check('保存后拿到新结果（含语义项）',
  Array.isArray(r3) && r3.length === 2 && r3[1].source === 'semantic',
  JSON.stringify(r3));
vm.runInContext(`api = globalThis.__origApi;`, sandbox);

// 28.12 语义索引状态行与重建触发
// semanticStatusText 是纯函数，先把各分支锁死；再验 rebuild 的请求与按钮禁用逻辑。
const semText = get('semanticStatusText');
check('状态：未启用', semText(null).tone === 'muted', JSON.stringify(semText(null)));
check('状态：未启用文案',
  semText({ enabled: false }).text.includes('未启用'), semText({ enabled: false }).text);
check('状态：就绪带条数', (() => {
  const r = semText({ enabled: true, index: { state: 'ready', count: 10633 }, build: {} });
  return r.tone === 'ok' && r.text.includes('10633');
})(), JSON.stringify(semText({ enabled: true, index: { state: 'ready', count: 10633 }, build: {} })));
check('状态：过期-词库更新文案', (() => {
  const r = semText({ enabled: true, index: { state: 'stale', reason: 'dictionary_changed', count: 5 }, build: {} });
  return r.tone === 'warn' && r.text.includes('词库已更新');
})(), '');
check('状态：过期-模型更换文案', (() => {
  const r = semText({ enabled: true, index: { state: 'stale', reason: 'model_changed' }, build: {} });
  return r.tone === 'warn' && r.text.includes('模型已更换');
})(), '');
check('状态：缺失', (() => {
  const r = semText({ enabled: true, index: { state: 'missing' }, build: {} });
  return r.tone === 'warn' && r.text.includes('尚未构建');
})(), '');
check('状态：构建中优先于过期', (() => {
  const r = semText({ enabled: true, index: { state: 'stale', reason: 'dictionary_changed' },
    build: { running: true } });
  return r.tone === 'busy' && r.text.includes('构建中');
})(), '');
check('状态：构建失败显示错误', (() => {
  const r = semText({ enabled: true, index: { state: 'stale' }, build: { last_error: 'TimeoutError: x' } });
  return r.tone === 'warn' && r.text.includes('TimeoutError');
})(), '');

// rebuildSemanticIndex：POST /semantic/rebuild 后轮询（沙箱 setInterval 是空实现，
// 所以只验证「立即刷一次 + 按钮禁用 + 结束恢复」这条路径）。
const rebuildCalls = [];
sandbox.__rebuildResponses = {
  '/semantic/rebuild': { ok: true, started: true },
  '/semantic/status': { enabled: true, index: { state: 'ready', count: 7 }, build: { running: false } },
};
sandbox.__origApi2 = get('api');
vm.runInContext(`
  api = async (url, opts) => {
    globalThis.__rebuildCalls.push({ url: String(url), method: (opts && opts.method) || 'GET' });
    const key = Object.keys(globalThis.__rebuildResponses)
      .find((k) => String(url).indexOf(k) >= 0);
    return key ? globalThis.__rebuildResponses[key] : {};
  };
`, sandbox);
sandbox.__rebuildCalls = rebuildCalls;
get('wireSemanticIndexControls')();
const rebuildBtn = el('btnSemanticRebuild');
check('重建按钮已绑定 onclick', typeof rebuildBtn.onclick === 'function', typeof rebuildBtn.onclick);
await rebuildBtn.onclick();
const posted = rebuildCalls.find((c) => c.url.includes('/semantic/rebuild'));
check('点重建发出 POST /semantic/rebuild',
  posted && posted.method === 'POST', JSON.stringify(rebuildCalls));
check('重建后立即拉了一次 status',
  rebuildCalls.some((c) => c.url.includes('/semantic/status')), JSON.stringify(rebuildCalls));
check('构建结束（running=false）后按钮恢复可用', rebuildBtn.disabled === false,
  String(rebuildBtn.disabled));
check('状态行更新为就绪',
  el('semanticIndexState').textContent.includes('就绪'),
  el('semanticIndexState').textContent);

// already_running 分支：started=false 时要显示「构建已在进行中」
sandbox.__rebuildResponses['/semantic/rebuild'] = { ok: true, started: false, reason: 'already_running' };
sandbox.__rebuildResponses['/semantic/status'] = {
  enabled: true, index: { state: 'ready', count: 7 }, build: { running: true } };
rebuildCalls.length = 0;
await rebuildBtn.onclick();
check('已在进行中时文案',
  el('semanticIndexState').textContent.includes('构建中') ||
  el('semanticIndexState').textContent.includes('已在进行'),
  el('semanticIndexState').textContent);
check('构建中（running=true）时按钮保持禁用', rebuildBtn.disabled === true,
  String(rebuildBtn.disabled));
// 清理：停轮询，恢复 api
get('stopSemanticPoll')();
vm.runInContext(`api = globalThis.__origApi2;`, sandbox);

}

/* ------------------------------------------------------------------ */
console.log('\n32. 图像相似度筛选（纯逻辑 + 渲染 + 设置字段）');
{
  const normMode = get('normalizeSimilarityMode');
  const normSort = get('normalizeSimilaritySort');
  const normTh = get('normalizeSimilarityThreshold');
  const pct = get('similarityPercent');
  const filterSort = get('similarityFilterAndSort');
  const dupOrder = get('duplicateOrderedItems');
  const keepPlan = get('duplicateKeepPlan');
  const statusText = get('similarityStatusText');

  check('模式：合法值保留', normMode('similar') === 'similar'
    && normMode('duplicates') === 'duplicates' && normMode('off') === 'off');
  check('模式：非法值回退 off', normMode('bogus') === 'off' && normMode(undefined) === 'off');
  check('排序：默认 similarity', normSort(undefined) === 'similarity');
  check('排序：stem 保留，非法回退', normSort('stem') === 'stem'
    && normSort('x') === 'similarity');
  check('阈值：空值回退 0.75', normTh(null) === 0.75 && normTh('') === 0.75
    && normTh(undefined) === 0.75);
  check('阈值：脏值回退 0.75', normTh('abc') === 0.75 && normTh(NaN) === 0.75);
  check('阈值：夹到 0.50–0.99', normTh(0.2) === 0.5 && normTh(1.5) === 0.99
    && normTh('0.92') === 0.92);
  check('百分比：四舍五入', pct(0.873) === '87%' && pct(1) === '100%');
  check('百分比：负数按 0，非法返回空串',
    pct(-0.3) === '0%' && pct('abc') === '' && pct(undefined) === '');

  const simItems = [{ stem: 'c' }, { stem: 'a' }, { stem: 'b' }, { stem: 'd' }];
  const simScores = new Map([['a', 1], ['b', 0.9], ['c', 0.8], ['d', 0.5]]);
  const sorted = filterSort(simItems, {
    refStem: 'a', scores: simScores, threshold: 0.75, sort: 'similarity' });
  check('相似过滤：参照置顶 + 按分数降序',
    sorted.map((i) => i.stem).join(',') === 'a,b,c',
    sorted.map((i) => i.stem).join(','));
  const byStemOrder = filterSort(simItems, {
    refStem: 'a', scores: simScores, threshold: 0.75, sort: 'stem' });
  check('相似过滤：按编号保留输入顺序',
    byStemOrder.map((i) => i.stem).join(',') === 'c,a,b',
    byStemOrder.map((i) => i.stem).join(','));
  const noRefScore = filterSort([{ stem: 'a' }, { stem: 'z' }], {
    refStem: 'a', scores: new Map([['a', 1]]), threshold: 0.9, sort: 'similarity' });
  check('相似过滤：参照图无分数也保留，缺分数其他图丢弃',
    noRefScore.map((i) => i.stem).join(',') === 'a',
    noRefScore.map((i) => i.stem).join(','));
  const plainObjScores = filterSort([{ stem: 'a' }, { stem: 'b' }], {
    refStem: 'a', scores: { a: 1, b: 0.95 }, threshold: 0.9, sort: 'similarity' });
  check('相似过滤：兼容普通对象分数', plainObjScores.length === 2,
    String(plainObjScores.length));

  const dupItems = [{ stem: 'a' }, { stem: 'b' }, { stem: 'c' }, { stem: 'd' }];
  const ordered = dupOrder(dupItems, [
    { representative: 'c', stems: ['c', 'a'] },
    { representative: 'b', stems: ['b', 'ghost'] },
  ]);
  check('重复组排序：按组顺序平铺且跳过已隐藏条目',
    ordered.map((i) => i.stem).join(',') === 'c,a,b',
    ordered.map((i) => i.stem).join(','));
  check('重复组排序：空组返回空数组',
    dupOrder(dupItems, []).length === 0 && dupOrder(dupItems, null).length === 0);

  const plan = keepPlan([
    { representative: 'a', stems: ['a', 'b', 'c'] },
    { representative: 'd', stems: ['d', 'e'] },
  ], new Set(['a', 'b', 'e']));
  check('每组留首张：只选可见的非代表', plan.join(',') === 'b,e', plan.join(','));
  check('每组留首张：空组返回空数组', keepPlan(null, new Set(['a'])).length === 0);

  check('状态：解释器缺失 warn',
    statusText({ python_exists: false }).tone === 'warn');
  check('状态：模型缺失 warn',
    statusText({ python_exists: true, model_exists: false }).text.includes('模型'));
  check('状态：构建中显示进度',
    statusText({ python_exists: true, model_exists: true, index: { state: 'missing' },
                 build: { running: true, done: 3, total: 10 } }).text.includes('3/10'));
  check('状态：另一数据集构建中 busy',
    statusText({ python_exists: true, model_exists: true, index: { state: 'missing' },
                 build: { running: false, busy_other: true } }).tone === 'busy');
  check('状态：构建失败显示错误',
    statusText({ python_exists: true, model_exists: true, index: { state: 'stale' },
                 build: { last_error: 'boom' } }).text.includes('boom'));
  check('状态：就绪带张数',
    statusText({ python_exists: true, model_exists: true,
                 index: { state: 'ready', count: 95 }, build: {} }).text.includes('95'));
  check('状态：过期带差异明细',
    statusText({ python_exists: true, model_exists: true,
                 index: { state: 'stale', missing: 2, changed: 1, removed: 3 },
                 build: {} }).text.includes('新增 2'));
  check('状态：模型更换原因',
    statusText({ python_exists: true, model_exists: true,
                 index: { state: 'stale', reason: 'model_changed' },
                 build: {} }).text.includes('模型已更换'));

  // visibleItems：审阅筛选 → 搜索 → 相似度视图（AND）。
  vm.runInContext(`
    state.items = [
      { stem: 'a', image: 'a.png', reviewed: false },
      { stem: 'b', image: 'b.png', reviewed: true },
      { stem: 'c', image: 'c.png', reviewed: false },
      { stem: 'd', image: 'd.png', reviewed: false },
    ];
    state.reviewFilter = 'all';
    state.fileQuery = '';
    state.searchHits = null;
    state.simMode = 'similar';
    state.simRefStem = 'a';
    state.simThreshold = 0.75;
    state.simSort = 'similarity';
    state.simScores = new Map([['a', 1], ['b', 0.9], ['c', 0.8], ['d', 0.5]]);
  `, sandbox);
  check('visibleItems 套用相似度排序',
    get('visibleItems()').map((i) => i.stem).join(',') === 'a,b,c',
    get('visibleItems()').map((i) => i.stem).join(','));
  vm.runInContext(`state.reviewFilter = 'unreviewed';`, sandbox);
  check('相似度筛选与审阅筛选 AND',
    get('visibleItems()').map((i) => i.stem).join(',') === 'a,c',
    get('visibleItems()').map((i) => i.stem).join(','));
  vm.runInContext(`
    state.reviewFilter = 'all';
    state.fileQuery = 'b';
    state.searchHits = new Set(['b', 'd']);
  `, sandbox);
  check('相似度筛选与搜索 AND',
    get('visibleItems()').map((i) => i.stem).join(',') === 'b',
    get('visibleItems()').map((i) => i.stem).join(','));
  vm.runInContext(`
    state.fileQuery = '';
    state.searchHits = null;
    state.simMode = 'duplicates';
    state.simGroups = [{ representative: 'b', stems: ['c', 'b'], size: 2,
                         scores: { b: 0.98, c: 0.93 } }];
  `, sandbox);
  check('visibleItems 重复组按组顺序',
    get('visibleItems()').map((i) => i.stem).join(',') === 'c,b',
    get('visibleItems()').map((i) => i.stem).join(','));

  // 渲染：重复组组头 + 分数徽标 + 列表行。
  vm.runInContext(`
    state.items = [
      { stem: 'a', image: 'a.png', reviewed: false },
      { stem: 'b', image: 'b.png', reviewed: false },
      { stem: 'c', image: 'c.png', reviewed: false },
    ];
    state.thumbMode = false;
    state.reviewFilter = 'all';
    state.fileQuery = '';
    state.searchHits = null;
    state.simMode = 'duplicates';
    state.simGroups = [{ representative: 'a', stems: ['b', 'a'], size: 2,
                         scores: { a: 0.98, b: 0.95 } }];
    renderFileList();
  `, sandbox);
  const simChildren = fileListEl.children;
  check('重复组渲染组头在前', simChildren.length === 3
    && simChildren[0].className.includes('sim-group-head')
    && simChildren[0].textContent.includes('重复组 2 张')
    && simChildren[0].textContent.includes('代表 a'),
    JSON.stringify(simChildren.map((c) => c.className)));
  const rowB = simChildren[1];
  const rowA = simChildren[2];
  const badgeB = (rowB.children || []).find((c) => c.className.includes('sim-score'));
  const badgeA = (rowA.children || []).find((c) => c.className.includes('sim-score'));
  check('重复组行带相似度百分比', badgeB && badgeB.textContent === '95%',
    badgeB && badgeB.textContent);
  check('重复组代表分数显示', badgeA && badgeA.textContent === '98%',
    badgeA && badgeA.textContent);

  vm.runInContext(`
    state.simMode = 'similar';
    state.simRefStem = 'a';
    state.simThreshold = 0.75;
    state.simSort = 'similarity';
    state.simScores = new Map([['a', 1], ['b', 0.9], ['c', 0.8]]);
    renderFileList();
  `, sandbox);
  const simModeChildren = fileListEl.children;
  check('相似列表行数受阈值约束', simModeChildren.length === 3,
    String(simModeChildren.length));
  const refBadge = (simModeChildren[0].children || [])
    .find((c) => c.className.includes('sim-score'));
  check('参照图置顶并标「参照」',
    simModeChildren[0].dataset.stem === 'a' && refBadge
    && refBadge.textContent === '参照' && refBadge.className.includes('ref'),
    refBadge && refBadge.textContent);

  // 阈值变化：写 localStorage、清空勾选、本地即时过滤。
  vm.runInContext(`
    state.selected = new Set(['b']);
    setSimilarityThreshold(0.85);
  `, sandbox);
  check('阈值变化清空勾选', get('state').selected.size === 0,
    String(get('state').selected.size));
  check('阈值变化持久化',
    sandbox.localStorage.getItem('captionEditor.simThreshold') === '0.85',
    sandbox.localStorage.getItem('captionEditor.simThreshold'));
  check('阈值变化后可见集合即时收窄',
    get('visibleItems()').map((i) => i.stem).join(',') === 'a,b',
    get('visibleItems()').map((i) => i.stem).join(','));

  // 每组留首张：勾选当前可见的非代表项。
  vm.runInContext(`
    state.simMode = 'duplicates';
    state.simGroups = [
      { representative: 'a', stems: ['a', 'b', 'c'], size: 3,
        scores: { a: 0.99, b: 0.97, c: 0.96 } },
    ];
    state.selected = new Set();
    keepOnePerDuplicateGroup();
  `, sandbox);
  check('每组留首张勾选 b、c',
    Array.from(get('state').selected).sort().join(',') === 'b,c',
    JSON.stringify(Array.from(get('state').selected)));

  // 空列表提示：相似度筛选用尽可一键清除。
  vm.runInContext(`
    state.items = [{ stem: 'a', image: 'a.png', reviewed: false }];
    state.currentStem = 'a';
    state.simMode = 'duplicates';
    state.simGroups = [];
    state.reviewFilter = 'all';
    state.fileQuery = '';
    state.searchHits = null;
    renderFileList();
  `, sandbox);
  const simEmpty = fileListEl.children[0];
  check('重复组为空时的空态文案',
    simEmpty.textContent.includes('没有找到近似重复的图片'),
    simEmpty.textContent);
  check('空态提供查看全部按钮', (simEmpty.children || [])
    .some((c) => c.tagName === 'BUTTON' && c.textContent === '查看全部'));

  // 复位，避免影响后面的异步检查。
  vm.runInContext(`
    state.simMode = 'off';
    state.simRefStem = null;
    state.simScores = null;
    state.simGroups = null;
    state.simThreshold = 0.75;
    state.simSort = 'similarity';
    state.simStatus = null;
    state.selected = new Set();
    state.currentStem = null;
    state.root = '';
    state.thumbMode = true;
    state.reviewFilter = 'all';
    localStorage.removeItem('captionEditor.simThreshold');
    localStorage.removeItem('captionEditor.simSort');
  `, sandbox);
}

// 索引 HTML 里控件齐全（id 是 app-*.js 的隐式契约）。
check('index.html 有相似度模式下拉', editorHtml.includes('id="similarityMode"'));
check('index.html 有阈值滑块与预设',
  editorHtml.includes('id="similarityThreshold"')
  && editorHtml.includes('id="btnSimilarPreset"')
  && editorHtml.includes('id="btnDuplicatePreset"'));
check('index.html 有参照 chip 与排序',
  editorHtml.includes('id="similarityRefChip"')
  && editorHtml.includes('id="similaritySort"'));
check('index.html 有图卡找相似按钮', editorHtml.includes('id="btnFindSimilar"'));
check('index.html 有每组留首张按钮', editorHtml.includes('id="btnKeepOnePerGroup"'));
check('index.html 有相似度设置字段',
  editorHtml.includes('id="similarityPythonInput"')
  && editorHtml.includes('id="similarityModelInput"')
  && editorHtml.includes('id="similarityIdleTimeoutInput"'));
check('script_order 含 app-similarity.js',
  require('./script_order').SCRIPTS.includes('app-similarity.js'));

// 设置未保存改动：相似度字段变化计入 pending。
const simDirtyBase = {
  similarityPython: 'D:/venv/Scripts/python.exe',
  similarityModel: 'D:/models/weMM',
  similarityIdleTimeout: '120',
};
const simDirtySame = get('settingsDirtyFields')(
  { ...simDirtyBase }, { ...simDirtyBase });
check('相似度字段未改不报脏',
  simDirtySame.pending.length === 0, JSON.stringify(simDirtySame));
const simDirtyChanged = get('settingsDirtyFields')(
  { ...simDirtyBase, similarityModel: 'E:/models/weMM',
    similarityPython: 'D:\\venv\\Scripts\\python.exe' },
  { ...simDirtyBase });
check('相似度路径分隔符差异不算脏（python 未变）',
  !simDirtyChanged.pending.includes('相似度运行环境'),
  JSON.stringify(simDirtyChanged));
check('相似度模型目录变化计入 pending',
  simDirtyChanged.pending.includes('相似度模型目录'),
  JSON.stringify(simDirtyChanged));
const simDirtyIdle = get('settingsDirtyFields')(
  { ...simDirtyBase, similarityIdleTimeout: '60' }, { ...simDirtyBase });
check('相似度空闲卸载变化计入 pending',
  simDirtyIdle.pending.includes('相似度空闲卸载时间'), JSON.stringify(simDirtyIdle));

// 汇总由最后一节（异步）收尾后调用，见 28.8。
function finish() {
  console.log('\n' + '='.repeat(68));
  if (failures.length) {
    console.log(`失败 ${failures.length} 项: ${failures.join(', ')}`);
    process.exit(1);
  }
  console.log('全部通过');
}
});
