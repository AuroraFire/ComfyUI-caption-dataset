/* app-tag.js —— 从 editor/app.js 拆出（607 行）。

所有 editor/*.js 都是普通 <script>，共享全局作用域，按 tests/script_order.js
的顺序加载。**跨文件调用是隐式的**：函数声明挂在全局对象上，写错名字或漏搬
只有运行时才 undefined。改完跑 tests/run_all.py（含 check_globals.js）。

拆分只按功能块移动，代码一个字符没改。原文件的分块标题保留在下面。
*/

/* ------------------------------------------------------------------ */
/* Tag 审阅模式                                                        */
/*                                                                     */
/* 这类数据集是整行逗号分隔的 tag（平均 51 个，最多 110 个），              */
/* 没有句号可切，散文视图会把它们当成一句话、译成一锅粥。                */
/*                                                                     */
/* 这里不引入新状态：state.sentences[i] 始终存整行原文，tag 数组是渲染时   */
/* 的临时视图。所以保存 / 撤销 / 版本历史 / seps 保真全部照旧，           */
/* 磁盘格式一个字符都不变。                                             */
/* ------------------------------------------------------------------ */

// tag → 中文释义。一处查过就记住：65 个 tag 的卡片反复重绘时不重复打后端。
// 值可能是 '' (词库确实没有这个 tag)，所以判断用 has() 不能用真值。
//
// 但**查询失败不能写成 ''**：'' 的含义是"查过了、确实没有"，缓存了就不会再查。
// 机翻失败（显存不足、没凭据）也写成 '' 的话，用户改用引擎后重试永远拿不到结果。
// 失败一律不写缓存，返回 null 让调用方知道"这次不算数"。
const tagGlossCache = new Map();

/** 在后台把这一行缺中文的 tag 都查一遍，查到一个就补进对应的 chip。 */
function hydrateTagGlosses(tags, index) {
  tags.forEach((tag, pos) => {
    const key = tag.toLowerCase();
    if (tagGlossCache.has(key)) {
      applyTagGloss(index, pos, tag, tagGlossCache.get(key));
      return;
    }
    resolveTagGloss(tag).then((zh) => {
      // null = 这次没查成（网络/引擎报错），不写缓存，下次重绘会再试
      if (zh !== null) tagGlossCache.set(key, zh);
      if (zh) applyTagGloss(index, pos, tag, zh);
    });
  });
}

/**
 * tag → 中文。词库优先；词库没有时，只有用户开了「机翻补全」才去查。
 *
 * 为什么不默认机翻：一行几十个 tag，全送百度是几十次请求、按字数计费，
 * 而且画师名和组合词翻出来没有意义。词库覆盖 84%，剩下 16% 基本是这类词。
 *
 * 返回值三态，调用方必须区分：
 *   '中文'  → 查到了
 *   ''      → 词库确实没有，且机翻没开（本次会话的确定结论，可以缓存）
 *   null    → 这次没查成（网络错、引擎报错、机翻返回空）。**不能缓存**，
 *             否则用户改用百度后重试也永远拿不到结果。
 */
async function resolveTagGloss(tag) {
  const keys = tagLookupKeys(tag);
  for (const k of keys) {
    const hit = await lookupTag(k).catch(() => null);
    if (hit && hit.zh) return hit.zh;
  }
  if (!state.tagGlossTranslate) return '';

  // 不走 translateOne：它把「调用失败」和「译文为空」都压成 ''，
  // 这里正需要分清这两件事，所以直接看结果里的 error 字段。
  let r;
  try {
    const out = await api('/translate', {
      method: 'POST',
      body: JSON.stringify({ sentences: [tag], from: 'en', to: 'zh' }),
    });
    r = (out.results || [])[0];
  } catch {
    return null;
  }
  if (!r) return null;
  if (r.error) return null;           // 引擎不可用：这次不算数，下次再试

  const mt = r.translated || '';
  // 机翻把专有名词原样吐回来（如 `word → word`）等于没翻。当成没查到，
  // 否则 chip 上会出现「word word」这种比没有更让人困惑的显示。
  if (isSameAsSource(mt, tag)) return '';
  return mt;
}

/** 机翻结果是否等于原文（忽略大小写、空白和尾部标点）。 */
function isSameAsSource(translated, source) {
  const norm = (s) => String(s || '').toLowerCase().replace(/\s+/g, ' ').replace(/[.\s]+$/, '').trim();
  const a = norm(translated);
  const b = norm(source);
  return !!a && a === b;
}

/**
 * 把中文挂到对应的 chip 上。定位靠 data-pos + 原文双重校验：
 * 后台查询回来时用户可能已经删/移过 tag，位置对不上就不能乱贴。
 */
function applyTagGloss(index, pos, tag, zh) {
  if (!zh) return;
  const pair = document.querySelector(`.tag-pair[data-index="${index}"]`);
  const chip = pair && pair.querySelector(`.tag-chip[data-pos="${pos}"]`);
  if (!chip) return;
  const label = chip.querySelector('.tag-chip-label');
  if (!label || label.textContent !== tag) return;   // 位置已被改动，放弃
  let zhEl = chip.querySelector('.tag-gloss');
  if (!zhEl) {
    zhEl = document.createElement('span');
    zhEl.className = 'tag-gloss';
    chip.insertBefore(zhEl, chip.querySelector('.tag-chip-del'));
  }
  // chip 上只放第一个同义词（每行几十个 chip，全展开会把卡面撑散），
  // tooltip 给完整列表，想细看时悬停即可。
  zhEl.textContent = firstSynonym(zh);
  zhEl.title = zh;
}

function renderTagMode(pane) {
  state.sentences.forEach((text, i) => {
    pane.append(buildTagPair(text, i));
  });
  // 中文在后台补，不挡渲染 —— 一屏 65 个 tag 不该等 65 次查询
  state.sentences.forEach((text, i) => {
    hydrateTagGlosses(splitTags(text), i);
  });
  wireTagDrag(pane);
}

/**
 * 给每行 tag 启用拖拽重排。
 *
 * 提交走 applyTagList —— 和浮条的 ← → 置顶 是同一条路径（整行重新拼接、
 * 压撤销栈、清旧译文）。各写一份的话，将来改「重排后要不要清译文」必漏一处。
 *
 * 只在 chip 流容器上按行各建一个内核：跨行拖动没有语义（每行是独立字幕），
 * 而一个横跨整页的容器会让「拖出这一行」变成「移到另一行」的假象。
 */
function wireTagDrag(pane) {
  pane.querySelectorAll('.tag-pair').forEach((pair) => {
    const index = Number(pair.dataset.index);
    const flow = pair.querySelector('.tag-flow');
    if (!flow || flow.querySelectorAll('.tag-chip').length < 2) return;
    enableDragReorder({
      container: flow,
      itemSelector: '.tag-chip',
      // × 按钮上按下不拖：用户点它是要删这个 tag
      ignoreSelector: '.tag-chip-del',
      orientation: 'flow',
      onCommit: ({ from, to }) => {
        // 下标必须按 chip 顺序取，不能复用上面闭包里可能过期的 splitTags 结果
        const tags = splitTags(state.sentences[index] || '');
        if (tags.length < 2) return;
        const moved = moveTag(tags, from, to);
        if (moved.join('\u0000') === tags.join('\u0000')) return;
        const label = to === 0 ? `置顶「${tags[from]}」` : `拖动「${tags[from]}」`;
        applyTagList(index, moved, label);
      },
    });
  });
}

/** 工具栏按钮的按下态。自动识别改了模式也要跟着更新，否则按钮和实际不符。 */
function syncTagModeButton() {
  const btn = document.getElementById('btnTagMode');
  if (btn) {
    btn.classList.toggle('active', !!state.tagMode);
    btn.setAttribute('aria-pressed', state.tagMode ? 'true' : 'false');
    btn.title = state.tagMode
      ? '当前按 tag 分块审阅（再点切回逐句对照）'
      : '把整行 tags 按逗号分块审阅';
  }
  // 「机翻补全」只在 tag 模式下有意义
  const gloss = document.getElementById('btnTagGloss');
  if (gloss) {
    gloss.hidden = !state.tagMode;
    gloss.classList.toggle('active', !!state.tagGlossTranslate);
    gloss.setAttribute('aria-pressed', state.tagGlossTranslate ? 'true' : 'false');
    gloss.title = state.tagGlossTranslate
      ? '词库查不到的 tag 会用机器翻译补上（再点关闭）'
      : '词库没收录的 tag 也用机器翻译补上（会消耗百度额度）';
  }
  // 「翻译本图 / 重翻」在两种模式下做的是不同的事，按钮文字要跟着走，
  // 否则点「重翻」却发现只是重查了中文，会以为功能出了问题。
  const tr = document.getElementById('btnTranslate');
  const retr = document.getElementById('btnRetranslate');
  if (tr) tr.textContent = state.tagMode ? '补中文' : '翻译本图';
  if (retr) {
    retr.textContent = state.tagMode ? '重查' : '重翻';
    retr.title = state.tagMode
      ? '清缓存，重新查所有 tag 的中文'
      : '忽略缓存重新翻译';
  }
}

/** 手动切换：一旦动过，就记住以手动为准，自动识别不再覆盖。 */
function toggleTagMode() {
  if (!state.sentences.length) {
    toast('先选一个文件', 'warning');
    return;
  }
  // 和整段编辑互斥：进 tag 模式就退出整段模式
  state.rawMode = false;
  syncRawModeButton();
  state.tagMode = !state.tagMode;
  state.tagManual = true;
  syncTagModeButton();
  clearWordSelection();
  renderEditor();
}

function buildTagPair(text, i) {
  const wrap = document.createElement('div');
  wrap.className = 'sent-pair tag-pair';
  wrap.dataset.index = String(i);

  const head = document.createElement('div');
  head.className = 'tag-head';

  const idx = document.createElement('span');
  idx.className = 'idx';
  idx.textContent = String(i + 1);

  const count = document.createElement('span');
  count.className = 'tag-count';
  const tags = splitTags(text);
  count.textContent = `${tags.length} 个 tag`;

  const addBtn = document.createElement('button');
  addBtn.type = 'button';
  addBtn.className = 'btn btn-sm btn-outline-primary ms-auto';
  addBtn.textContent = '+ 新增';
  addBtn.title = '在行尾追加一个 tag';
  addBtn.onclick = () => openAddTagDialog(i);

  head.append(idx, count, addBtn);

  const flow = document.createElement('div');
  flow.className = 'tag-flow';
  flow.append(buildTagChips(tags, i));

  wrap.append(head, flow);
  return wrap;
}

function buildTagChips(tags, index) {
  const frag = document.createDocumentFragment();
  tags.forEach((tag, k) => {
    frag.append(buildTagChip(tag, index, k, tags.length));
  });
  return frag;
}

function buildTagChip(tag, index, pos, total) {
  const chip = document.createElement('span');
  chip.className = 'tag-chip';
  chip.dataset.pos = String(pos);

  const label = document.createElement('button');
  label.type = 'button';
  label.className = 'tag-chip-label';
  // tag 原文来自字幕文件，是不可信数据 —— 必须 textContent
  label.textContent = tag;
  label.title = tag;
  label.onclick = (ev) => {
    ev.stopPropagation();
    selectTag(index, pos);
  };

  const del = document.createElement('button');
  del.type = 'button';
  del.className = 'tag-chip-del';
  del.textContent = '×';
  del.title = `删除 ${tag}`;
  del.setAttribute('aria-label', `删除 ${tag}`);
  del.onclick = (ev) => {
    ev.stopPropagation();
    removeTagAt(index, pos);
  };

  chip.append(label, del);
  return chip;
}

/** 选中一个 tag：高亮 + 弹出 tag 专用浮条（复用 selectionBar 的定位逻辑）。 */
function selectTag(index, pos) {  clearWordSelection();
  const pair = document.querySelector(`.tag-pair[data-index="${index}"]`);
  if (!pair) return;
  // 只清同一行里其它 chip 的选中态；跨行由 clearWordSelection 统一清
  const chips = [...pair.querySelectorAll('.tag-chip')];
  const chip = chips[pos];
  if (!chip) return;
  chip.classList.add('picked');

  const tags = splitTags(state.sentences[index] || '');
  const tag = tags[pos];
  if (!tag) return;

  const rect = chip.getBoundingClientRect();
  showTagBar(index, pos, tag, tags.length, rect);
}

function showTagBar(index, pos, tag, total, rect) {
  removeSelectionBar();

  const bar = document.createElement('div');
  bar.className = 'position-fixed d-flex gap-1 p-1 bg-dark rounded shadow';
  bar.style.zIndex = '1080';
  bar.style.top = '0px';
  bar.style.left = '-9999px';
  document.body.append(bar);
  selectionBar = bar;

  bar.addEventListener('mousedown', (ev) => ev.preventDefault());
  bar.addEventListener('click', (ev) => ev.stopPropagation());

  const mk = (label, cls, handler, disabled = false) => {
    const b = document.createElement('button');
    b.className = `btn btn-sm ${cls}`;
    b.textContent = label;
    b.onclick = handler;
    if (disabled) b.disabled = true;
    return b;
  };

  const favBtn = mk(isFavorite(tag) ? '★' : '☆', 'btn-outline-light',
    () => toggleFavorite(tag, favBtn));
  favBtn.title = isFavorite(tag) ? '取消收藏' : `收藏 ${tag}`;
  bar.append(favBtn);

  // 前移 / 后移 / 置顶：首尾置灰，避免点了没反应
  bar.append(mk('←', 'btn-outline-light', () => moveTagAt(index, pos, pos - 1), pos === 0));
  bar.append(mk('→', 'btn-outline-light', () => moveTagAt(index, pos, pos + 1), pos === total - 1));
  bar.append(mk('置顶', 'btn-outline-light', () => moveTagAt(index, pos, 0), pos === 0));

  bar.append(mk('替换为…', 'btn-light', () => {
    // 复用现有替换弹窗：把整行当作"原文"、tag 当作选中片段，
    // 这样 start/end 落到整行里的精确区间，applyEnglishEdit 的校验能通过。
    const line = state.sentences[index] || '';
    const start = tagStartOffset(line, tag, pos);
    openReplaceDialog(index, tag, start, start + tag.length);
  }));

  bar.append(mk('删除', 'btn-outline-light', () => removeTagAt(index, pos)));

  bar.append(mk('×', 'btn-outline-secondary', () => clearWordSelection()));

  // 量宽度后定位；上方空间不够就翻到下方（和散文浮条同一套规则）
  const bw = bar.offsetWidth || 320;
  let left = rect.left;
  left = Math.min(Math.max(8, left), Math.max(8, window.innerWidth - bw - 8));
  let top = rect.top - 42;
  if (top < 8) top = Math.min(rect.bottom + 8, window.innerHeight - 48);
  bar.style.top = `${top}px`;
  bar.style.left = `${left}px`;
}

/**
 * 第 pos 个 tag 在整行里的起始偏移。
 *
 * 不能用 indexOf(tag)：重复 tag（一行里两个 loli）会永远返回第一个，
 * 替换就会改错位置。按切分顺序逐块累加逗号，能定位到具体那一个。
 */
function tagStartOffset(line, tag, pos) {
  const blocks = splitTags(line);
  let cursor = 0;
  for (let k = 0; k < blocks.length; k += 1) {
    // 从 cursor 往后跳过分隔符（可能有一个逗号 + 空白）
    const at = line.indexOf(blocks[k], cursor);
    if (at < 0) break;
    if (k === pos) return at;
    cursor = at + blocks[k].length;
  }
  return Math.max(0, line.indexOf(tag));
}

/** 改整行 tag 列表的唯一入口：压栈 → 改 → 标脏 → 重绘。 */
function applyTagList(index, tags, label) {
  pushHistory(label);
  state.sentences[index] = joinTags(tags);
  // 整行变了，旧散文译文不可信
  state.translations[index] = null;
  markDirty();
  clearWordSelection();
  renderEditor();
}

function removeTagAt(index, pos) {
  const tags = splitTags(state.sentences[index] || '');
  const tag = tags[pos];
  if (tag === undefined) return;
  applyTagList(index, tags.filter((_, k) => k !== pos), `删除 tag「${tag}」`);
}

function moveTagAt(index, pos, to) {
  const tags = splitTags(state.sentences[index] || '');
  if (to < 0 || to >= tags.length) return;
  const moved = moveTag(tags, pos, to);
  if (moved.join('\u0000') === tags.join('\u0000')) return;
  const label = to === 0 ? `置顶「${tags[pos]}」` : `移动「${tags[pos]}」`;
  applyTagList(index, moved, label);
}

/** 行尾追加一个 tag。复用替换弹窗的输入辅助（打中文给英文候选）。 */
function openAddTagDialog(index) {
  pendingAddTag = { index };
  const input = document.getElementById('addTagInput');
  input.value = '';
  document.getElementById('addTagHelp').textContent = '';
  bootstrap.Modal.getOrCreateInstance(
    document.getElementById('addTagModal')).show();
  // 复用输入辅助：打中文出英文候选，和替换弹窗同一套
  loadAddTagHelp();
  setTimeout(() => input.focus(), 120);
}

let pendingAddTag = null;
let addTagTimer = null;

function loadAddTagHelp() {
  const input = document.getElementById('addTagInput');
  const help = document.getElementById('addTagHelp');
  const chips = document.getElementById('addTagSuggest');
  const text = input.value.trim();

  clearTimeout(addTagTimer);
  chips.textContent = '';
  help.textContent = '';

  if (!text) return;
  if (!looksChinese(text)) {
    help.textContent = '英文 tag，直接确认即可';
    return;
  }
  help.textContent = '查英文候选…';
  addTagTimer = setTimeout(async () => {
    const hits = await searchTags(text, 8);
    if (input.value.trim() !== text) return;
    if (!hits.length) {
      help.textContent = '词库没查到，可以直接输入英文';
      return;
    }
    help.textContent = '点一个填入';
    hits.slice(0, 8).forEach((h) => {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'suggest-chip';
      b.textContent = h.name;
      // 与替换弹窗一致：语义扩展项前置 ≈ 并标来源，让用户知道这条是「猜的」。
      // source 由后端给，缺省视为字面命中（exact）。
      const isSemantic = h.source === 'semantic';
      if (isSemantic) {
        b.classList.add('suggest-semantic');
        const mark = document.createElement('span');
        mark.className = 'chip-sem';
        mark.textContent = '≈';
        b.prepend(mark);
      }
      if (h.zh) {
        const z = document.createElement('span');
        z.className = 'chip-zh';
        z.textContent = h.zh;
        b.append(z);
      }
      b.title = [isSemantic ? '语义扩展' : '', h.zh || h.name]
        .filter(Boolean).join(' · ');
      b.onclick = () => {
        input.value = h.name;
        loadAddTagHelp();
        input.focus();
      };
      chips.append(b);
    });
  }, 500);
}

function applyAddTag() {
  if (!pendingAddTag) return;
  const { index } = pendingAddTag;
  const input = document.getElementById('addTagInput');
  const value = input.value.trim();
  if (!value) {
    toast('先输入要新增的 tag', 'warning');
    return;
  }
  const tags = splitTags(state.sentences[index] || '');
  // 已有就不重复加（tag 大小写不敏感，和词库/收藏一致）
  if (tags.some((t) => t.toLowerCase() === value.toLowerCase())) {
    toast('这个 tag 已经有了', 'info');
    return;
  }
  bootstrap.Modal.getInstance(document.getElementById('addTagModal'))?.hide();
  pendingAddTag = null;
  applyTagList(index, tags.concat([value]), `新增 tag「${value}」`);
  toast(`已添加 ${value}`, 'success');
}

function buildPair(en, i, hits = currentHits()) {
  const wrap = document.createElement('div');
  wrap.className = 'sent-pair';
  wrap.dataset.index = String(i);

  // --- 拖拽手柄 ---
  // 只有手柄能发起拖拽：句子正文几乎全是词，整块可拖会与「点词选中」
  // 和双击原生选字抢鼠标；阈值只能挡住手抖，挡不住「想选词结果拖了一句」。
  const grip = document.createElement('span');
  grip.className = 'sent-grip';
  grip.textContent = '⠿';
  grip.title = '拖动整句换位';
  grip.setAttribute('aria-label', '拖动整句换位');

  // --- 英文 ---
  const enBox = document.createElement('div');
  enBox.className = 'sent-en';

  const idx = document.createElement('span');
  idx.className = 'idx';
  idx.textContent = String(i + 1);

  const enText = document.createElement('span');
  enText.className = 'en-text';
  enText.append(buildWordSpans(en, hits));

  enBox.append(idx, enText);

  // 悬浮高亮 + 点击选词（替换原来的拖拽划词）。
  // 事件挂在容器上做委托，不逐个 span 绑 —— 一句话几十个词，重建时省掉一堆监听器。
  bindWordPicking(enText, i);

  // --- 中文 ---
  const zhBox = document.createElement('div');
  zhBox.className = 'sent-zh';

  const zh = state.translations[i];
  if (!zh) {
    const ph = document.createElement('span');
    ph.className = 'zh-placeholder';
    ph.textContent = '（未翻译）点右上角「翻译本图」';
    zhBox.append(ph);
  } else if (zh.error) {
    const er = document.createElement('span');
    er.className = 'zh-error';
    er.textContent = '翻译失败：' + zh.error;
    zhBox.append(er);
    wrap.classList.add('has-error');
  } else {
    const ta = document.createElement('textarea');
    ta.rows = 1;
    ta.value = zh.text;
    ta.spellcheck = false;

    // 中文命中：textarea 内部没法只给某几个字上色，
    // 所以退一步——整句加 .zh-hit 让边框和底色变橙，并把命中的词标在行首，
    // 用户顺着橙色句子就能看到中文里确实有那个词。
    if (hits && hits.zh && zh.text.includes(hits.zh)) {
      ta.classList.add('zh-hit');
      ta.title = `这句中文含「${hits.zh}」`;
    }

    // 连续打字算一次编辑：聚焦时记下原文，失焦且有变化才压栈，
    // 否则每敲一个字都会产生一条撤销记录。
    let before = null;
    ta.addEventListener('focus', () => {
      before = state.translations[i] ? state.translations[i].text : '';
    });
    ta.addEventListener('blur', () => {
      if (before === null) return;
      const now = state.translations[i] ? state.translations[i].text : '';
      if (now !== before) {
        // 注意：此时改动已经写进 state，所以快照要手动还原 before 再压栈
        const cur = state.translations[i] ? state.translations[i].text : '';
        state.translations[i] = { text: before };
        pushHistory(`修改第 ${i + 1} 句中文`);
        state.translations[i] = { text: cur };
      }
      before = null;
    });

    ta.addEventListener('input', () => {
      state.translations[i].text = ta.value;
      autoGrow(ta);
      markDirty();
    });
    zhBox.append(ta);
    requestAnimationFrame(() => autoGrow(ta));
  }

  // --- 操作条 ---
  const actions = document.createElement('div');
  actions.className = 'pair-actions';

  const btnRetrans = document.createElement('button');
  btnRetrans.className = 'btn btn-outline-secondary';
  btnRetrans.textContent = '重翻这句';
  btnRetrans.onclick = () => translateRange([i], true);

  const btnCopy = document.createElement('button');
  btnCopy.className = 'btn btn-outline-secondary';
  btnCopy.textContent = '复制中文';
  btnCopy.onclick = () => {
    const t = state.translations[i];
    navigator.clipboard.writeText(t ? t.text : '');
    toast('已复制', 'success');
  };

  // 只清中文：英文原句保留，下次可以重翻。
  // 单独拆出来是因为原来的「删这句」一键把英文和中文一起删了，
  // 而校对时更常见的是「这句中文翻得不对，我要重来」，英文本身是好的。
  const btnClearZh = document.createElement('button');
  btnClearZh.className = 'btn btn-outline-warning';
  btnClearZh.textContent = '清中文';
  btnClearZh.title = '只清除这句的中文译文，英文保留';
  btnClearZh.onclick = () => {
    if (!state.translations[i]) {
      toast('这句还没有中文', 'info');
      return;
    }
    pushHistory(`清除第 ${i + 1} 句中文`);
    const english = state.sentences[i];
    state.translations[i] = null;
    // 不标 dirty：中文从不写进 txt，清掉它不影响要保存的内容。
    // 标了会触发 beforeunload，用户想刷新或重新进入就被拦，
    // 而这里其实没有任何东西需要保存。
    renderEditor();
    toast('已清除中文，可重新翻译', 'info');

    // 同时让服务端缓存失效，否则切换文件再回来中文会从缓存复活
    api('/translations/forget', {
      method: 'POST',
      body: JSON.stringify({ sentences: [english] }),
    }).catch(() => {
      // 缓存清理失败不影响界面，下次重翻会覆盖它
    });
  };

  // 删整句：明确要连英文一起删，才走这里
  const btnDel = document.createElement('button');
  btnDel.className = 'btn btn-outline-danger';
  btnDel.textContent = '删整句';
  btnDel.title = '把英文和中文一起删掉';
  btnDel.onclick = () => {
    const preview = en.length > 40 ? en.slice(0, 40) + '…' : en;
    if (!confirm(`删除整句（英文 + 中文）？\n\n${preview}\n\n可以撤销。`)) return;
    pushHistory(`删除第 ${i + 1} 句`);
    state.sentences.splice(i, 1);
    state.translations.splice(i, 1);
    // 被删那句的分隔符要一起走。若只删句子不删分隔符，
    // 删掉段落末尾的句子后，前一句会凭空多吞一个空行。
    state.seps.splice(i, 1);
    markDirty();
    renderEditor();
    toast('已删除整句（可撤销）', 'info');
  };

  actions.append(btnRetrans, btnCopy, btnClearZh, btnDel);

  // has-grip 而不是 :has(> .sent-grip)：Electron 的 Chromium 版本随 ComfyUI 桌面版
  // 升级而变，:has() 的支持下限不值得赌一次布局错位。tag 行没有手柄，不受影响。
  wrap.classList.add('has-grip');
  wrap.append(grip, enBox, zhBox, actions);
  return wrap;
}

function autoGrow(ta) {
  ta.style.height = 'auto';
  ta.style.height = Math.min(ta.scrollHeight + 2, 420) + 'px';
}

function updateWordCount() {
  const words = state.sentences.join(' ').split(/\s+/).filter(Boolean).length;
  document.getElementById('wordCount').textContent =
    `${state.sentences.length} 句 · ${words} 词`;
}

