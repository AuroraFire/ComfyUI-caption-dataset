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

// 分层：
//   core.js            纯函数，无 DOM、不读 state（可单独测）
//   drag-reorder.js    pointer 拖拽内核（只碰 DOM、不读 state；三处拖拽共用）
//   splitter.js        三栏分隔条（只碰 DOM、不读 state）
//   app-tag.js         Tag 审阅模式
//   app-editor.js      逐句编辑：渲染 / 放大镜 / 选词 / 弹窗 / 翻译 / 保存 / 查找替换
//   app-fav.js         词汇收藏夹
//   app-history.js     版本历史 + 跨文件改动总览
//   app-images.js      图片管理 / 重新描述 / 资源管理器 / 目录浏览
//   app-convert.js     图片格式转换弹窗与单张/批量流程
//   app-local-edit.js  工作流加工「局部编辑」的绘制弹窗
//   app-similarity.js  图像相似度筛选（与当前图相似 / 重复组）
//   app-core.js        基础设施（API/state/toast/撤销/配置/文件列表）+ 事件绑定 + 启动
//
// app-core.js 放最后：它含 DOMContentLoaded 启动逻辑，必须等其他文件的
// 函数声明都落地。函数声明有 hoisting、跨文件也成立，但启动回调里调的是
// 各功能块的初始化，顺序明确一些更好排查。
const SCRIPTS = [
  'core.js',
  'drag-reorder.js',
  'splitter.js',
  'app-tag.js',
  'app-editor.js',
  'app-fav.js',
  'app-history.js',
  'app-images.js',
  'app-convert.js',
  'app-local-edit.js',
  'app-similarity.js',
  'app-env.js',
  'app-core.js',
];

module.exports = { SCRIPTS };
