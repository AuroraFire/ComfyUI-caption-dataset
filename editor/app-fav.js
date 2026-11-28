/* app-fav.js —— 从 editor/app.js 拆出（440 行）。

所有 editor/*.js 都是普通 <script>，共享全局作用域，按 tests/script_order.js
的顺序加载。**跨文件调用是隐式的**：函数声明挂在全局对象上，写错名字或漏搬
只有运行时才 undefined。改完跑 tests/run_all.py（含 check_globals.js）。

拆分只按功能块移动，代码一个字符没改。原文件的分块标题保留在下面。
*/

/* ------------------------------------------------------------------ */
/* 词汇收藏夹                                                          */
/*                                                                     */
/* favoriteKey / favoriteLooksEnglish 在 core.js：两者都是纯字符串函数，   */
/* 后端 favorites.py 里有一模一样的规则，改一处要两边一起改。              */
/* ------------------------------------------------------------------ */

function sortFavorites() {
  state.favorites.sort((a, b) =>
    ((b.last_used || 0) - (a.last_used || 0))
    || ((b.created || 0) - (a.created || 0))
    || String(a.text || '').localeCompare(String(b.text || '')));
}

function syncFavoriteKeys() {
  state.favoriteKeys = new Set(
    state.favorites.map((item) => item.key || favoriteKey(item.text)).filter(Boolean));
}

function isFavorite(text) {
  const k = favoriteKey(text);
  return !!k && state.favoriteKeys.has(k);
}

let favoritesPromise = null;

/** Load the shared list once; concurrent callers share the same request. */
async function ensureFavorites(force = false) {
  if (!force && state.favoritesLoaded) return true;
  if (!force && favoritesPromise) return favoritesPromise;

  favoritesPromise = (async () => {
    try {
      const data = await api('/favorites');
      state.favorites = (Array.isArray(data.items) ? data.items : [])
        .filter((item) => item && favoriteKey(item.text));
      sortFavorites();
      syncFavoriteKeys();
      state.favoritesLoaded = true;
      renderFavorites();
      syncFavoritePickedButton();
      syncFavoriteInputButton();
      return true;
    } catch (e) {
      state.favoritesLoaded = false;
      throw e;
    }
  })();

  try {
    const ok = await favoritesPromise;
    // 老收藏只有英文（早于中文功能），加载完在后台补一次中文。
    // 不 await：补全要走词库/翻译，不能拦住弹窗打开。
    if (ok) fillMissingGlosses();
    return ok;
  } finally {
    favoritesPromise = null;
  }
}

// 后端每次最多补 8 条（见 routes.FAVORITE_GLOSS_BATCH），循环到补齐为止。
// 失败的条目后端会记下来跳过，所以这里靠 remaining 判断收工，
// 而不是「这一轮没补上就停」——没补上可能只是因为那一条查不到。
let glossBusy = false;

async function fillMissingGlosses() {
  if (glossBusy) return;
  if (!state.favorites.some((item) => !item.zh)) return;
  glossBusy = true;
  try {
    // 最多 3 轮 × 8 条：一次补 24 条足够覆盖正常收藏夹。
    // 还剩的就留给下次打开弹窗（openReplaceDialog 会再调一次），不在这儿死循环。
    for (let pass = 0; pass < 3; pass += 1) {
      const out = await api('/favorites/gloss', { method: 'POST', body: '{}' });
      const items = Array.isArray(out.items) ? out.items : [];
      if (items.length) upsertFavorites(items);
      if (!out.filled || !out.remaining) break;
    }
    renderFavorites();
  } catch {
    // 中文只是展示辅助，补不上不影响收藏和替换
  } finally {
    glossBusy = false;
  }
}

function upsertFavorite(item) {
  if (!item || !favoriteKey(item.text)) return;
  const k = item.key || favoriteKey(item.text);
  state.favorites = state.favorites.filter(
    (row) => (row.key || favoriteKey(row.text)) !== k);
  state.favorites.push({ ...item, key: k });
  sortFavorites();
  syncFavoriteKeys();
}

/** 批量合并（补中文时后端一次回整份列表） */
function upsertFavorites(items) {
  (items || []).forEach((item) => {
    if (!item || !favoriteKey(item.text)) return;
    const k = item.key || favoriteKey(item.text);
    state.favorites = state.favorites.filter(
      (row) => (row.key || favoriteKey(row.text)) !== k);
    state.favorites.push({ ...item, key: k });
  });
  sortFavorites();
  syncFavoriteKeys();
}

function updateFavoriteButton(btn, text) {
  if (!btn) return;
  const on = !!favoriteKey(text) && isFavorite(text);
  btn.textContent = on ? '★' : '☆';
  btn.title = on ? '取消收藏' : '收藏';
}

function syncFavoritePickedButton() {
  const btn = document.getElementById('btnFavoritePicked');
  if (!btn) return;
  const text = pendingReplace ? pendingReplace.picked : '';
  updateFavoriteButton(btn, text);
  const ok = favoriteLooksEnglish(text);
  btn.disabled = !ok;
  if (!ok) btn.title = '没有可收藏的英文片段';
}

function syncFavoriteInputButton() {
  const btn = document.getElementById('btnFavoriteInput');
  if (!btn) return;
  const input = document.getElementById('replaceInput');
  const text = input ? input.value.trim() : '';
  updateFavoriteButton(btn, text);
  const ok = favoriteLooksEnglish(text);
  btn.disabled = !ok;
  if (!ok) {
    btn.title = text ? '收藏夹只收英文词或短语' : '先输入英文再收藏';
  }
}

async function toggleFavorite(text, btn = null, zh = '') {
  const clean = String(text || '').trim();
  if (!favoriteLooksEnglish(clean)) {
    toast('收藏夹只收英文词或短语', 'warning');
    return;
  }

  if (btn) btn.disabled = true;
  try {
    await ensureFavorites();
    if (isFavorite(clean)) {
      await api('/favorites/remove', {
        method: 'POST',
        body: JSON.stringify({ text: clean }),
      });
      const k = favoriteKey(clean);
      state.favorites = state.favorites.filter(
        (row) => (row.key || favoriteKey(row.text)) !== k);
      syncFavoriteKeys();
      toast('已取消收藏', 'info');
    } else {
      await addFavorite(clean, zh);
    }
    renderFavorites();
    syncFavoritePickedButton();
    syncFavoriteInputButton();
    if (btn) updateFavoriteButton(btn, clean);
  } catch (e) {
    toast('收藏操作失败：' + e.message, 'danger');
  } finally {
    if (btn) btn.disabled = false;
  }
}

/** Right-click uses add-only semantics: it should never remove an existing favorite. */
async function addFavorite(text, zh = '') {
  const clean = String(text || '').trim();
  if (!favoriteLooksEnglish(clean)) {
    toast('收藏夹只收英文词或短语', 'warning');
    return false;
  }
  await ensureFavorites();
  if (isFavorite(clean)) {
    toast('已在收藏夹', 'info');
    return false;
  }
  const out = await api('/favorites/add', {
    method: 'POST',
    // 已知中文就一起带上（候选词带词库释义），省后端一次词库/翻译查询
    body: JSON.stringify({ text: clean, zh: String(zh || '').trim() }),
  });
  if (out.item) upsertFavorite(out.item);
  renderFavorites();
  syncFavoritePickedButton();
  syncFavoriteInputButton();
  toast(out.created ? '已收藏' : '已在收藏夹', out.created ? 'success' : 'info');
  // 词库里查不到中文的新收藏（生僻词、短语）在后台补机翻。
  // 不 await：收藏本身已经成功，不该让用户等一次翻译往返。
  if (out.item && !out.item.zh) fillMissingGlosses();
  return true;
}

function bindFavoriteContextMenu(el, text, zh = '') {
  if (!el || !el.addEventListener) return;
  el.addEventListener('contextmenu', (ev) => {
    ev.preventDefault();
    ev.stopPropagation();
    addFavorite(text, zh).catch((e) => {
      toast('收藏操作失败：' + e.message, 'danger');
    });
  });
}

function markFavoriteUsed(text) {
  const k = favoriteKey(text);
  if (!k || !state.favoritesLoaded) return;
  const item = state.favorites.find((row) => (row.key || favoriteKey(row.text)) === k);
  if (!item) return;
  item.uses = (item.uses || 0) + 1;
  item.last_used = Math.floor(Date.now() / 1000);
  sortFavorites();
  renderFavorites();
  api('/favorites/use', {
    method: 'POST',
    body: JSON.stringify({ text: item.text }),
  }).then((out) => {
    if (out && out.item) {
      upsertFavorite(out.item);
      renderFavorites();
    }
  }).catch(() => {
    // 使用次数只是排序辅助，失败不影响替换
  });
}

/**
 * 收藏列表渲染。替换弹窗和工具栏的「单词收藏夹」共用一套。
 *
 * 两处的差别只有「点一下做什么」：弹窗里是填进替换框，独立面板里是复制英文。
 * 其余（中文副标题、搜索、删除按钮、数量、空提示、超量提示）必须一致——
 * 各写一份的话，下次改样式或加字段就会漏掉其中一处。
 *
 * 用户内容一律 textContent：收藏文本来自字幕文件，是不可信数据。
 */
const FAVORITE_LIST_LIMIT = 80;

function renderFavoriteList(opts, onUse) {
  const box = document.getElementById(opts.list);
  if (!box) return;

  const search = document.getElementById(opts.search);
  const q = favoriteKey(search ? search.value : '');
  const all = state.favorites;
  // 中文也能搜：用户多半记得「那个词是『头发』」而不是拼写
  const items = q
    ? all.filter((item) => favoriteKey(item.text).includes(q)
      || favoriteKey(item.zh).includes(q))
    : all;

  const count = document.getElementById(opts.count);
  if (count) count.textContent = all.length ? `${all.length} 个` : '';

  box.textContent = '';
  items.slice(0, FAVORITE_LIST_LIMIT).forEach((item) => {
    const row = document.createElement('div');
    row.className = 'favorite-row';

    const use = document.createElement('button');
    use.type = 'button';
    use.className = 'suggest-chip favorite-use';
    use.textContent = item.text;
    use.title = item.zh ? `${opts.useHint} · ${item.zh}` : opts.useHint;
    // 中文必须在英文后面单独成 span：拼进按钮文本的话，
    // item.text 才是要写进字幕的内容，中文会被一起带过去。
    if (item.zh) {
      const z = document.createElement('span');
      z.className = 'chip-zh';
      z.textContent = item.zh;
      use.append(z);
    }
    use.onclick = () => onUse(item);

    const del = document.createElement('button');
    del.type = 'button';
    del.className = 'favorite-remove';
    del.textContent = '×';
    del.title = '取消收藏';
    del.setAttribute('aria-label', '取消收藏');
    del.onclick = () => toggleFavorite(item.text, del);

    row.append(use, del);
    box.append(row);
  });

  const empty = document.getElementById(opts.empty);
  if (empty) {
    empty.hidden = items.length > 0;
    empty.textContent = all.length
      ? '没有匹配的收藏词'
      : '还没有收藏。编辑区选中词后点 ☆ 或右键即可收藏。';
  }

  const more = document.getElementById(opts.more);
  if (more) {
    more.hidden = items.length <= FAVORITE_LIST_LIMIT;
    more.textContent = items.length > FAVORITE_LIST_LIMIT
      ? `还有 ${items.length - FAVORITE_LIST_LIMIT} 个，输入搜索缩小范围`
      : '';
  }
}

function renderFavorites() {
  renderFavoriteList({
    list: 'favoriteList',
    search: 'favoriteSearch',
    count: 'favoriteCount',
    empty: 'favoriteEmpty',
    more: 'favoriteMore',
    useHint: '填入替换框',
  }, (item) => {
    fillReplaceInput(item.text);
    markFavoriteUsed(item.text);
  });

  // 独立收藏夹面板也一起刷新：删除/新增后它可能正开着
  renderFavoritesModalList();
}

/** 独立面板：没有替换上下文，点词只能复制英文。 */
function renderFavoritesModalList() {
  const modalList = document.getElementById('favoritesModalList');
  if (!modalList) return;
  renderFavoriteList({
    list: 'favoritesModalList',
    search: 'favoritesModalSearch',
    count: 'favoritesModalCount',
    empty: 'favoritesModalEmpty',
    more: 'favoritesModalMore',
    useHint: '复制英文',
  }, (item) => {
    copyText(item.text).then(
      () => {
        markFavoriteUsed(item.text);
        toast(`已复制 ${item.text}`, 'success');
      },
      () => toast('复制失败，请手动选择', 'warning'),
    );
  });
}

/** 工具栏入口：打开独立的收藏夹面板（没有替换上下文）。 */
function openFavoritesModal() {
  const search = document.getElementById('favoritesModalSearch');
  if (search) search.value = '';
  renderFavoritesModalList();
  ensureFavorites().catch((e) => {
    toast('收藏夹加载失败：' + e.message, 'warning');
  });
  // 和替换弹窗同一个理由：ensureFavorites 命中缓存时不会触发补全，
  // 上一轮没跑完的中文靠这里兜一次（fillMissingGlosses 自己有 busy 短路）。
  fillMissingGlosses();
  bootstrap.Modal.getOrCreateInstance(
    document.getElementById('favoritesModal')).show();
}

/** 通用候选渲染：点一下填入输入框 */
function renderChips(box, words, onClick) {
  box.textContent = '';
  words.forEach((w) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'suggest-chip';
    b.textContent = w;
    b.title = '填入替换框';
    b.onclick = () => onClick(w);
    box.append(b);
  });
}

function applyReplaceDialog() {
  if (!pendingReplace) return;
  const { index, picked, start, end } = pendingReplace;
  const replacement = document.getElementById('replaceInput').value;

  bootstrap.Modal.getInstance(document.getElementById('replaceModal'))?.hide();
  pendingReplace = null;

  applyEnglishEdit(index, picked, replacement,
    replacement ? `替换「${picked.slice(0, 20)}」` : `删除「${picked.slice(0, 20)}」`,
    start, end);
}

function showResultDialog(title, source, translated) {
  document.getElementById('resultTitle').textContent = title;
  document.getElementById('resultSource').textContent = source;
  const ta = document.getElementById('resultText');
  ta.value = translated;
  bootstrap.Modal.getOrCreateInstance(document.getElementById('resultModal')).show();
}

// replaceAtRange 在 core.js：切片段与空白处理是纯字符串逻辑，单独有测试。

function applyEnglishEdit(index, picked, replacement, label, start, end) {
  const original = state.sentences[index];
  const at = Number.isInteger(start) ? start : original.indexOf(picked);
  const stop = Number.isInteger(end) ? end : at + picked.length;
  if (at < 0 || stop < at || original.slice(at, stop) !== picked) {
    toast('没找到选中的片段，可能已被修改', 'warning');
    removeSelectionBar();
    return;
  }
  const updated = replaceAtRange(original, at, stop, replacement);

  // 先压栈再改，保证撤销能回到改动前
  pushHistory(label || '编辑英文');

  state.sentences[index] = updated;

  // 英文变了，旧译文就不可信了 —— 标成待重翻而不是留着一个错的中文
  state.translations[index] = null;

  markDirty();
  removeSelectionBar();
  window.getSelection()?.removeAllRanges();
  renderEditor();
  toast('已替换，建议重翻这句（可撤销）', 'success');
}

// 点到别处就收起选词条。用 click 而不是 mousedown：click 顺序在词的 click 之后，
// 否则刚点中的词会立刻被这里清掉。
document.addEventListener('click', (ev) => {
  if (!selectionBar) return;
  if (selectionBar.contains(ev.target)) return;
  if (ev.target.closest && ev.target.closest('.word')) return;
  if (ev.target.closest && ev.target.closest('.en-text')) return;
  // tag chip 的点击由 selectTag 自己管（它会先 clearWordSelection 再选中新 chip），
  // 这里必须放过，否则刚选中的 chip 会被立刻清掉。
  if (ev.target.closest && ev.target.closest('.tag-chip')) return;
  clearWordSelection();
});

