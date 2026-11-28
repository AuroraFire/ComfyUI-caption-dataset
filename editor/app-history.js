/* app-history.js —— 从 editor/app.js 拆出（465 行）。

所有 editor/*.js 都是普通 <script>，共享全局作用域，按 tests/script_order.js
的顺序加载。**跨文件调用是隐式的**：函数声明挂在全局对象上，写错名字或漏搬
只有运行时才 undefined。改完跑 tests/run_all.py（含 check_globals.js）。

拆分只按功能块移动，代码一个字符没改。原文件的分块标题保留在下面。
*/

/* ------------------------------------------------------------------ */
/* 版本历史                                                            */
/*                                                                     */
/* 时间线在左边（最新在上），右边是选中版本与当前磁盘内容的双栏差异。    */
/* 差异由服务端 difftext.py 算，前端只负责渲染 —— 浏览器里再写一份 diff  */
/* 就会多出一处没有测试覆盖的实现。                                     */
/* ------------------------------------------------------------------ */

const historyState = {
  stem: null,
  items: [],        // 服务端返回的时间线，最旧在前
  current: '',      // 当前磁盘内容
  selected: null,   // 选中的 sha
};

/** 历史按钮：有保存记录或有 .bak 才出现（否则点进去只有「当前」一条，没有意义）。 */
function syncHistoryButton(hasHistory) {
  const btn = document.getElementById('btnHistory');
  if (!btn) return;
  btn.hidden = !hasHistory;
}


/* ------------------------------------------------------------------ */
/* 跨文件改动总览（只读）                                              */
/* ------------------------------------------------------------------ */
//
// 和上面那个单文件「版本历史」分工明确：
//   版本历史 = 一个文件的时间线 + 差异对比 + 回滚
//   改动记录 = 跨文件的清单，只回答「哪些文件改过、最近改的是哪个」
// 这里刻意不提供任何修改能力：回滚只有一处实现，多一处就多一处要维护的分叉。

/** 打开总览：拉后端清单，渲染，显示弹窗。 */
async function openHistoryOverview() {
  if (!state.root) { toast('先选择数据集目录', 'warning'); return; }
  const modal = bootstrap.Modal.getOrCreateInstance(
    document.getElementById('historyOverviewModal'));
  const listEl = document.getElementById('historyOverviewList');
  const statsEl = document.getElementById('historyOverviewStats');
  listEl.textContent = '';
  const loading = document.createElement('div');
  loading.className = 'p-3 text-muted small';
  loading.textContent = '加载中…';
  listEl.append(loading);
  if (statsEl) statsEl.textContent = '';
  modal.show();

  let data;
  try {
    // 用 GET 且不传 body：浏览器 fetch 规范禁止 GET/HEAD 带 body
    // （Request with GET/HEAD method cannot have body）。unsaved 是本地状态，
    // 渲染时自己合并，不绕服务器。
    data = await api('/history/overview?root=' + encodeURIComponent(state.root));
  } catch (e) {
    listEl.textContent = '';
    const err = document.createElement('div');
    err.className = 'p-3 text-danger small';
    err.textContent = `加载失败：${e.message}`;
    listEl.append(err);
    return;
  }

  renderHistoryOverview(data);
}

/** 渲染总览列表。磁盘内容（编号）一律 textContent。 */
function renderHistoryOverview(data) {
  const listEl = document.getElementById('historyOverviewList');
  const statsEl = document.getElementById('historyOverviewStats');
  const items = (data && data.items) || [];
  const files = (data && data.files) || 0;
  const total = (data && data.total) || 0;

  if (statsEl) {
    statsEl.textContent = files
      ? `${files} 个文件改过 · 共 ${total} 条记录`
      : '';
  }

  listEl.textContent = '';

  if (!items.length) {
    // 空态要说清楚「为什么空」，不然一片白看着像加载失败
    const empty = document.createElement('div');
    empty.className = 'p-3 text-muted small';
    empty.textContent = '这个数据集还没有任何保存记录。改动会在你点「保存」后出现在这里。';
    listEl.append(empty);
    return;
  }

  const now = Date.now();
  items.forEach((it0) => {
    // unsaved 是浏览器内存状态，后端不知道。在这里合并，
    // 而不是让前端把 state.unsaved 传给后端再传回来。
    const it = { ...it0, unsaved: state.unsaved.has(it0.stem) };

    // 一张卡片 = 一张图。缩略图是主体，信息叠在图上或紧贴下方——
    // 审数据集时认图比认编号快，所以图片占视觉重量。
    const card = document.createElement('button');
    card.type = 'button';
    card.className = 'ov-card';

    // -- 缩略图区 --
    const media = document.createElement('div');
    media.className = 'ov-card-media';
    if (it.missing) {
      const ph = document.createElement('div');
      ph.className = 'ov-card-missing';
      ph.textContent = '图已删除';
      media.append(ph);
    } else {
      const img = document.createElement('img');
      img.className = 'ov-card-img';
      img.loading = 'lazy';
      img.decoding = 'async';
      img.alt = it.stem;
      img.src = `${API}/thumb?root=${encodeURIComponent(state.root)}`
              + `&stem=${encodeURIComponent(it.stem)}&w=200`;
      img.onerror = () => { img.classList.add('ov-img-broken'); };
      media.append(img);
    }

    // 编号叠在图上（左下角），省一行的垂直空间
    const stemEl = document.createElement('span');
    stemEl.className = 'ov-card-stem';
    stemEl.textContent = it.stem;        // 来自文件名，不可信 → textContent
    media.append(stemEl);

    // 状态徽章叠在右上角。「未保存」比「已备份」更需要眼睛：
    // 前者是现在还没落盘，丢了就没了。
    if (it.unsaved || it.missing || it.backed_up) {
      const b = document.createElement('span');
      if (it.unsaved) {
        b.className = 'ov-badge ov-badge-warn';
        b.textContent = '未保存';
        b.title = '本次会话改过但还没保存';
      } else if (it.missing) {
        b.className = 'ov-badge ov-badge-danger';
        b.textContent = '已删除';
      } else {
        b.className = 'ov-badge ov-badge-muted';
        b.textContent = '已备份';
        b.title = '磁盘上有备份；这只说明历史上保存过，不代表现在有没有改动';
      }
      media.append(b);
    }

    card.append(media);

    // -- 底部一行：相对时间 + 条数 --
    const meta = document.createElement('div');
    meta.className = 'ov-card-meta';
    const t = document.createElement('span');
    t.textContent = shortAgo(it.last_t, now);
    t.title = formatWhen(it.last_t);
    meta.append(t);
    const c = document.createElement('span');
    c.className = 'ov-card-count';
    c.textContent = `${it.count} 条`;
    meta.append(c);
    card.append(meta);

    if (it.missing) {
      card.disabled = true;
      card.classList.add('ov-card-dead');
      card.title = '这张图已经不在数据集目录里了，只能看到记录';
    } else {
      card.title = `跳到 ${it.stem}`;
      card.onclick = () => {
        const modalEl = document.getElementById('historyOverviewModal');
        bootstrap.Modal.getInstance(modalEl)?.hide();
        // 走现有的切文件逻辑，不另写加载路径
        selectFile(it.stem);
      };
    }

    listEl.append(card);
  });
}

async function openHistory() {
  if (!state.currentStem) return;
  historyState.stem = state.currentStem;
  historyState.selected = null;

  const modal = bootstrap.Modal.getOrCreateInstance(
    document.getElementById('historyModal'));
  document.getElementById('historyStem').textContent = state.currentStem;
  document.getElementById('historyTimeline').textContent = '';
  document.getElementById('historyDiff').innerHTML =
    '<div class="text-muted small p-3">加载中…</div>';
  document.getElementById('historyStatus').textContent = '';
  document.getElementById('btnRollback').disabled = true;
  modal.show();

  try {
    const data = await api(`/history?root=${encodeURIComponent(state.root)}`
                         + `&stem=${encodeURIComponent(historyState.stem)}`);
    // 打开过程中切了文件就当这次没发生
    if (historyState.stem !== state.currentStem) return;
    historyState.items = data.items || [];
    historyState.current = data.current || '';
    renderTimeline(data);
  } catch (e) {
    document.getElementById('historyDiff').textContent = '';
    const err = document.createElement('div');
    err.className = 'p-3 text-danger small';
    err.textContent = '加载历史失败：' + e.message;
    document.getElementById('historyDiff').append(err);
  }
}

function renderTimeline(data) {
  const box = document.getElementById('historyTimeline');
  box.textContent = '';

  const items = historyState.items;
  // 当前磁盘内容也算一个节点，排最上；它代表「现在」，不可回滚
  const head = document.createElement('div');
  head.className = 'history-node current';
  head.innerHTML = '<span class="history-dot"></span>'
    + '<span class="history-body"><span class="history-when">现在</span>'
    + '<span class="history-sum"></span></span>';
  head.querySelector('.history-sum').textContent =
    `${countWords(historyState.current)} 词 · 磁盘上的内容`;
  box.append(head);

  if (!items.length) {
    const empty = document.createElement('div');
    empty.className = 'p-3 text-muted small';
    empty.textContent = '还没有保存记录。下次保存后这里会出现历史版本。';
    box.append(empty);
    return;
  }

  // 最新的历史版本排在上面，和 git log 一致。
  //
  // 选中键用 uid 而不是 sha：回滚会把旧内容原样再记一遍，同一个 sha 会在
  // 时间线上出现两次（原始那条 + 回滚那条）。用 sha 匹配会同时点亮两个节点，
  // 点「上面那个」实际选中的是另一条 —— 实测就这样回滚错了版本。
  [...items].reverse().forEach((row) => {
    const el = document.createElement('div');
    el.className = 'history-node';
    el.dataset.uid = row.uid;
    el.dataset.sha = row.sha;

    const dot = document.createElement('span');
    dot.className = 'history-dot';
    if (row.kind === 'bak') dot.classList.add('orig');

    const body = document.createElement('span');
    body.className = 'history-body';

    const when = document.createElement('span');
    when.className = 'history-when';
    when.textContent = formatWhen(row.t);
    if (row.kind === 'bak') {
      const tag = document.createElement('span');
      tag.className = 'history-tag';
      tag.textContent = '初始版本';
      when.append(' ', tag);
    }

    const sum = document.createElement('span');
    sum.className = 'history-sum';
    // 同内容出现两次时（回滚造成）标一下，免得看成重复渲染
    const dup = items.filter((r) => r.sha === row.sha).length > 1;
    sum.textContent = `${row.n} 词 · ${row.sha}`
      + (dup ? '（与另一条内容相同）' : '');

    body.append(when, sum);
    el.append(dot, body);
    el.onclick = () => selectVersion(row);
    box.append(el);
  });

  // 默认选中最早的一版 —— 通常就是想看「最初 vs 现在」。
  selectVersion(items[0]);
}

function countWords(text) {
  return (text || '').split(/\s+/).filter(Boolean).length;
}

function formatWhen(ts) {
  if (!ts) return '未知时间';
  const d = new Date(ts * 1000);
  const pad = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} `
       + `${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

/** 选中时间线上的一条。
 *
 * 用 `row.uid` 做键，不是 `row.sha`：回滚会把旧内容原样再记一遍，
 * 同一个 sha 在时间线上可以出现两次，只靠 sha 无法区分点的是哪一条，
 * 选中态会同时点亮两条，回滚也会打到错的那一条。
 */
async function selectVersion(row) {
  const sha = row.sha;
  historyState.selected = sha;
  historyState.selectedUid = row.uid;
  historyState.selectedRow = row;

  document.querySelectorAll('#historyTimeline .history-node').forEach((el) => {
    el.classList.toggle('active', el.dataset.uid === row.uid);
  });
  const btn = document.getElementById('btnRollback');
  btn.disabled = !sha;
  document.getElementById('historyDiff').innerHTML =
    '<div class="text-muted small p-3">对比中…</div>';

  try {
    const data = await api(`/history/diff?root=${encodeURIComponent(state.root)}`
                         + `&stem=${encodeURIComponent(historyState.stem)}`
                         + `&sha=${encodeURIComponent(sha)}`);
    if (historyState.selectedUid !== row.uid) return;   // 已经点了别的版本
    renderDiff(data);
  } catch (e) {
    const box = document.getElementById('historyDiff');
    box.textContent = '';
    const err = document.createElement('div');
    err.className = 'p-3 text-danger small';
    err.textContent = '对比失败：' + e.message;
    box.append(err);
  }
}

function renderDiff(data) {
  const box = document.getElementById('historyDiff');
  box.textContent = '';

  const s = data.stats || {};
  const status = document.getElementById('historyStatus');
  if (data.identical) {
    status.textContent = '这一版和当前内容完全相同';
  } else {
    status.textContent = `改动 ${s.changed || 0} 处 · 增加 ${s.added || 0} 行 · `
                       + `删除 ${s.removed || 0} 行`;
  }

  // 表头：左旧右新
  const head = document.createElement('div');
  head.className = 'diff-head';
  const hOld = document.createElement('div');
  hOld.className = 'diff-head-cell';
  hOld.textContent = '选中的历史版本';
  const hNew = document.createElement('div');
  hNew.className = 'diff-head-cell';
  hNew.textContent = '当前内容';
  head.append(hOld, hNew);
  box.append(head);

  const table = document.createElement('div');
  table.className = 'diff-rows';

  (data.rows || []).forEach((row) => {
    const line = document.createElement('div');
    line.className = 'diff-row ' + row.op;

    const left = document.createElement('div');
    left.className = 'diff-cell left';
    const right = document.createElement('div');
    right.className = 'diff-cell right';

    if (row.op === 'equal') {
      left.textContent = row.old;
      right.textContent = row.new;
    } else if (row.op === 'delete') {
      left.textContent = row.old;
      right.classList.add('void');
    } else if (row.op === 'insert') {
      left.classList.add('void');
      right.textContent = row.new;
    } else {
      // replace：有词级标注就按片段渲染，把真正变了的词重点标出来
      left.append(renderParts(row.old_parts, row.old));
      right.append(renderParts(row.new_parts, row.new));
    }

    line.append(left, right);
    table.append(line);
  });

  box.append(table);
}

/** 渲染词级片段。没有 old_parts/new_parts（老响应）时退回整段纯文本。 */
function renderParts(parts, fallback) {
  const frag = document.createDocumentFragment();
  if (!Array.isArray(parts) || !parts.length) {
    frag.append(document.createTextNode(fallback || ''));
    return frag;
  }
  parts.forEach((p) => {
    if (p.same) {
      frag.append(document.createTextNode(p.text));
    } else {
      const mark = document.createElement('span');
      mark.className = 'diff-word';
      // 片段来自磁盘上的字幕文本，属于不可信内容 —— 必须 textContent
      mark.textContent = p.text;
      frag.append(mark);
    }
  });
  return frag;
}

async function rollbackToSelected() {
  const sha = historyState.selected;
  const row = historyState.selectedRow;
  if (!sha || !historyState.stem) return;
  // 用选中的那条记录本身，而不是按 sha 回查：同一个 sha 可能出现两次，
  // 回查会拿到时间不对的那一条（确认框里显示的日期就会张冠李戴）。
  const when = row ? formatWhen(row.t) : '这一版';
  const ok = confirm(
    `把「${historyState.stem}」恢复到 ${when} 的内容？\n\n`
    + '当前内容会被覆盖。这次回滚本身也会记一条历史，'
    + '所以回滚之后仍然可以再撤回到刚才的状态。');
  if (!ok) return;

  try {
    const data = await api('/history/rollback', {
      method: 'POST',
      body: JSON.stringify({
        root: state.root,
        stem: historyState.stem,
        sha,
        // uid 才是「时间线上具体哪一条」。sha 只标识内容，回滚会让同一份内容
        // 出现两次，只传 sha 后端会取到较早那行，时间就和用户点的对不上。
        uid: row ? row.uid : '',
      }),
    });
    if (!data.ok) {
      toast(data.error || '回滚失败', 'warning');
      return;
    }
    // 磁盘内容变了，编辑器状态全部以返回值为准
    if (historyState.stem === state.currentStem) {
      state.sentences = data.sentences || [];
      state.seps = Array.isArray(data.seps) ? data.seps.slice() : [];
      syncSeps();
      const cached = Array.isArray(data.translations) ? data.translations : [];
      state.translations = state.sentences.map((_, i) =>
        (cached[i] && typeof cached[i].text === 'string' ? { text: cached[i].text } : null));
      state.savedText = (data.text || '').trim();
      state.dirty = false;
      state.unsaved.delete(state.currentStem);
      state.undoStack.length = 0;
      state.redoStack.length = 0;
      updateHistoryButtons();
      refreshDot(state.currentStem);
      renderEditor();
      setSaveState('已恢复到 ' + when, false);
    }
    bootstrap.Modal.getInstance(document.getElementById('historyModal')).hide();
    toast('已恢复', 'success');
    // 列表里的 .bak 状态可能变了，重新拉一遍
    await loadList();
    highlightCurrentFile();
  } catch (e) {
    toast('回滚失败：' + e.message, 'danger');
  }
}

