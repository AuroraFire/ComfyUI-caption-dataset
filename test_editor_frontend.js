/* 散文字幕编辑器 —— 前端纯逻辑回归测试
 *
 * editor/app.js 是浏览器脚本，没有模块导出，但里面大部分逻辑（词干归一、
 * 搜索过滤、路径压缩、凭据校验）其实是纯函数，不需要真浏览器就能验证。
 *
 * 做法：用 node 的 vm 建一个沙箱，只把 document/window 打桩，然后把 app.js
 * 整个跑一遍。顶层只有两个 addEventListener（click / DOMContentLoaded），
 * 而测试从不派发事件，所以初始化流程不会真的启动、也不会发请求。
 *
 * 跑法（在插件根目录）：
 *     node test_editor_frontend.js
 *
 * 这里守的是"改坏了立刻能发现"，不是覆盖率。改动 app.js 后跑一遍即可。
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
    className: '',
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
        if (n && typeof n === 'object') this.children.push(n);
        else this._text += String(n);
      });
    },
    appendChild(n) { this.append(n); return n; },
    setAttribute(k, v) { this.attributes[k] = String(v); },
    getAttribute(k) { return this.attributes[k]; },
    removeAttribute(k) { delete this.attributes[k]; },
    addEventListener() {},
    removeEventListener() {},
    querySelector() { return null; },
    querySelectorAll() { return []; },
    closest() { return null; },
    focus() {},
    blur() {},
    click() {},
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
};

vm.createContext(sandbox);

const APP = path.join(__dirname, 'editor', 'app.js');
const src = fs.readFileSync(APP, 'utf8');

try {
  vm.runInContext(src, sandbox, { filename: 'editor/app.js' });
} catch (e) {
  console.error('app.js 加载失败：', e.message);
  process.exit(1);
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
const p1 = 'E:\\Kiel\\Desktop\\Comfy\\LoRA\\train\\kambo_v2';
const p2 = 'E:\\Kiel\\Desktop\\Comfy\\kambo\\kambo_v2';
check('短路径原样返回', shortPath('D:\\x') === 'D:\\x', shortPath('D:\\x'));
check('长路径保留末两段', shortPath(p1) === '…\\train\\kambo_v2', shortPath(p1));
check('同名兄弟目录可区分', shortPath(p1) !== shortPath(p2),
  `${shortPath(p1)} vs ${shortPath(p2)}`);
check('压缩结果不超过 40 字符', shortPath(p1).length <= 40, String(shortPath(p1).length));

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
setState(`items = [{ stem: 'kambo_01' }, { stem: 'kambo_02' }, { stem: 'dagasi_01' }];`);
setState(`fileQuery = '';`);
check('无搜索词返回全部', get('visibleItems()').length === 3, String(get('visibleItems()').length));
setState(`fileQuery = 'KAMBO';`);
check('搜索大小写不敏感', get('visibleItems()').length === 2, String(get('visibleItems()').length));
setState(`fileQuery = 'dagasi';`);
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

console.log('\n8. 回归：空列表提示不得解析 HTML');
// 曾经写成 innerHTML 插值，搜索词里的标签会被当 HTML 解析。见 app.js renderFileList。
const XSS = '<img src=x onerror=alert(1)>';
innerHTMLLog.length = 0;
// items 必须非空：空了会走「目录里没有图片」分支，测不到带搜索词的那条路径
setState(`items = [{ stem: 'kambo_01', image: 'kambo_01.png', has_caption: false }];`);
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

console.log('\n' + '='.repeat(68));
if (failures.length) {
  console.log(`失败 ${failures.length} 项: ${failures.join(', ')}`);
  process.exit(1);
}
console.log('全部通过');
