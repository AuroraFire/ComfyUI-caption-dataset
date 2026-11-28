/* editor/ 下脚本的加载顺序 —— 单一真相源。
 *
 * 拆成多个普通 <script> 之后（AGENTS.md §6.1 不允许 ES module），加载顺序
 * 决定了一切：core.js 必须先落地，app-core.js 含启动最末。这套顺序原本抄在
 * index.html、test_editor_frontend.js、check_globals.js 三处，改文件名时
 * 漏改任何一处都会让检查失真。
 *
 * 现在这里定义，两个测试脚本 require 它，index.html 由 check_globals.js
 * 顺带核对（见 check_globals 的 verifyHtmlOrder）。
 */

'use strict';

// core.js 放纯函数在最前；app-core.js 含 DOMContentLoaded 启动，放最后。
const SCRIPTS = [
  'core.js',
  'app.js',
];

module.exports = { SCRIPTS };
