/* 散文字幕编辑器 —— 纯逻辑（TypeScript 源文件）
 *
 * 这里是唯一源文件；editor/core.js 由 `npm run build` 生成，不要手改产物。
 *
 * 这里只放**不碰 DOM、不读 state** 的函数：给定入参就返回结果，同样的入参
 * 永远同样的返回。它们守的是最容易出事故的地方——分隔符保真、词区间定位、
 * 替换时的空白处理——所以抽出来单独成文件，改动时一眼就能看到边界。
 *
 * 加载顺序：core.js 必须排在 app.js 之前（见 index.html）。两者都是普通
 * <script>，函数声明落在共享的全局词法环境里，所以 app.js 直接调用即可。
 * 测试用 vm 把两个文件依次灌进同一个沙箱，也是同样的道理。
 *
 * 不要往这个文件里加：DOM 操作、fetch、读 state 的选择器、任何异步。
 * 那些放进 app.js 对应的小节。
 */

/* ------------------------------------------------------------------ */
/* 文本归一                                                            */
/* ------------------------------------------------------------------ */

function wordStem(w: string): string {
  let s = w.toLowerCase().replace(/[^a-z'-]/g, '');
  s = s.replace(/['''`]s?$/, '');       // breast's / breasts' → breast
  if (s.length > 4 && s.endsWith('ies')) s = s.slice(0, -3) + 'y';      // bodies → body
  // -es 只在词干以 s/x/z/ch/sh 结尾时才是复数（dresses → dress、boxes → box），
  // 否则 eye→es 会变成 ey / toe→es 变成 to，是错的
  if (s.length > 4 && /(s|x|z|ch|sh)es$/.test(s)) s = s.slice(0, -2);
  // 剩下的单一 -s：eyes → eye、tails → tail。排除 ss 结尾（glass/class 不是复数）
  if (s.length > 3 && s.endsWith('s') && !s.endsWith('ss')) s = s.slice(0, -1);
  return s;
}

function dedupe(list: readonly string[]): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const w of list) {
    const k = w.trim().toLowerCase();
    if (!k || seen.has(k)) continue;
    seen.add(k);
    out.push(w.trim());
  }
  return out;
}

// 有没有中日韩字符，就判断是不是中文输入
function looksChinese(s: string): boolean {
  return /[\u4e00-\u9fff]/.test(s);
}

/* ------------------------------------------------------------------ */
/* 句子数组 ↔ 原文                                                     */
/*                                                                     */
/* 英文在界面上是逐句的，但磁盘上是一整段文本。拼回去必须沿用每句原本的    */
/* 分隔符：数据集里多段落 caption 用空行分段，一律用空格拼会把段落结构压平， */
/* 而这种损坏在逐句视图里看不出来。                                     */
/* ------------------------------------------------------------------ */

/**
 * 按原始分隔符拼回整段英文。最后一句后面不再追加分隔符（结尾空白最终会 trim 掉）。
 *
 * 没有默认参数：默认值会读 state，那样这个文件就和 app.js 的状态耦上了。
 * 调用方显式传 state.sentences / state.seps。
 */
function joinSentences(sentences: readonly string[] | null | undefined,
                       seps: readonly string[] | null | undefined): string {
  const list = sentences || [];
  const gaps = seps || [];
  const last = list.length - 1;
  let out = '';
  for (let i = 0; i <= last; i += 1) {
    out += list[i]!;
    if (i === last) break;
    // 中间那句的分隔符缺失或为空时退回一个空格。宁可多一个空格，
    // 也不能把相邻两句粘成一个词——那种损坏比丢一个空行更难发现。
    out += gaps[i] || ' ';
  }
  return out.trim();
}

/** 从整段文本推出句子和分隔符。用于「整段重写」后重新切句。 */
function splitSentencesClientWithSeps(text: string): SentenceSplit {
  const trimmed = text.trim();
  if (!trimmed) return { sentences: [], seps: [] };
  // 和 translate.py 的 _SEP_SPLIT 同构：切在标点之后，并把空白一起捕获
  const parts = trimmed.split(/(?<=[.!?])(\s+)/);
  const sentences: string[] = [];
  const seps: string[] = [];
  for (let k = 0; k < parts.length; k += 2) {
    const piece = (parts[k] || '').trim();
    const sep = parts[k + 1] || '';
    if (!piece) continue;
    sentences.push(piece);
    seps.push(sep);
  }
  return { sentences, seps };
}

/* ------------------------------------------------------------------ */
/* 选词区间与替换                                                      */
/* ------------------------------------------------------------------ */

/**
 * 每个词在原句里的精确区间。
 *
 * 不能用 join(' ') 重建短语：原文里的逗号、括号和连续空格会丢。
 * 逐词从上一个词的末尾往后找，能正确处理同一句里重复出现的词。
 */
function wordOffsets(original: string, words: readonly string[]): WordOffset[] {
  let cursor = 0;
  return words.map((word) => {
    const at = original.indexOf(word, cursor);
    const start = at >= 0 ? at : cursor;
    const end = start + word.length;
    cursor = end;
    return { start, end };
  });
}

/** 搜索命中判定：英文按词首匹配，和路由那边同一套语义。 */
function wordHasHit(lowerWord: string, hits: WordHitTokens | null | undefined): boolean {
  return !!hits && hits.tokens.some((t) => lowerWord.startsWith(t));
}

function replaceAtRange(original: string, start: number, end: number,
                        replacement: string | null | undefined): string {
  const clean = String(replacement || '').trim();
  let updated = original.slice(0, start) + clean + original.slice(end);
  // 删除片段时两侧空格可能撞在一起；替换非空文本时不能压缩，
  // 否则收藏短语里的连续空格会被静默改掉。
  if (!clean) updated = updated.replace(/\s{2,}/g, ' ');
  return updated.trim();
}

/* ------------------------------------------------------------------ */
/* 当前文件内查找替换                                                  */
/*                                                                     */
/* 只作用于当前文件（跨句），不改数据层：返回「哪句的哪个区间命中」，   */
/* app.js 拿到后统一走 pushHistory + 原地改 state.sentences。          */
/* 用**子串**匹配而不是词首匹配：用户明确输入一段要替换的文字时，      */
/* 连 "hair" 里的一部分都想换，按词首反而换不到。                      */
/* ------------------------------------------------------------------ */

/**
 * 在句子数组里找所有命中。q 为空返回空数组。
 *
 * 返回 [{ index, start, end, text }]，按句子顺序、句内从左到右。
 * 每个命中独立成条（不合并重叠），因为替换时逐条替换最简单可靠。
 */
function findMatches(sentences: readonly (string | null | undefined)[] | null | undefined,
                     q: string | null | undefined,
                     caseSensitive = false): FindMatch[] {
  const query = String(q || '');
  if (!query) return [];
  const needle = caseSensitive ? query : query.toLowerCase();
  const out: FindMatch[] = [];
  (sentences || []).forEach((sentence, index) => {
    const text = String(sentence || '');
    const hayText = caseSensitive ? text : text.toLowerCase();
    let from = 0;
    while (from <= hayText.length - needle.length) {
      const at = hayText.indexOf(needle, from);
      if (at < 0) break;
      out.push({ index, start: at, end: at + needle.length,
                 text: text.slice(at, at + needle.length) });
      from = at + needle.length;   // 不重叠，避免 "aa" 在 "aaa" 里算出两个叠在一起的
    }
  });
  return out;
}

/**
 * 按命中列表替换。matches 必须来自 findMatches（顺序无关，这里按句内从右到左替换，
 * 避免前面的替换把后面的 offset 挤偏）。
 *
 * 返回新的句子数组；没命中的句子原样保留。
 */
function replaceAllMatches(sentences: readonly (string | null | undefined)[] | null | undefined,
                           matches: readonly FindMatch[] | null | undefined,
                           replacement: string | null | undefined): string[] {
  const next = (sentences || []).map((s) => String(s || ''));
  const byIndex = new Map<number, FindMatch[]>();
  for (const m of matches || []) {
    if (!byIndex.has(m.index)) byIndex.set(m.index, []);
    byIndex.get(m.index)!.push(m);
  }
  for (const [index, list] of byIndex) {
    // 从右往左替换，leftmost 的 offset 不受影响
    list.sort((a, b) => b.start - a.start);
    let text = next[index]!;
    for (const m of list) {
      text = text.slice(0, m.start) + String(replacement ?? '') + text.slice(m.end);
    }
    next[index] = text;
  }
  return next;
}

/* ------------------------------------------------------------------ */
/* Tag 堆砌（Danbooru 风格）                                           */
/*                                                                     */
/* 这类数据集是 "tag_a, tag_b, ..." 一整行逗号分隔的 tag，没有句号可切，     */
/* 整行会被当成一句话。这些函数把它拆成块来渲染和编辑，                     */
/* 改完再拼回去——state.sentences 始终存整行文本，存储格式零改动。          */
/*                                                                     */
/* 实测 177 张字幕：分隔符 5682 次全是 ", "，没有权重 :1.2，                */
/* 没有 [] / {} 嵌套，但有 39 张含转义括号（如 `word \(note\)`）。           */
/* 所以这里是**纯逗号切**，不解析括号——按括号解析会把转义 tag 拆坏。        */
/* ------------------------------------------------------------------ */

/** 整行 tags → 块数组。空块丢弃，两侧空白去掉。 */
function splitTags(text: string | null | undefined): string[] {
  return String(text || '')
    .split(',')
    .map((t) => t.trim())
    .filter(Boolean);
}

/** 块数组 → 整行。统一用 ", " 连接 —— tags 格式本身就要求这个形态。 */
function joinTags(tags: readonly (string | null | undefined)[] | null | undefined): string {
  return (tags || []).filter((t) => String(t || '').trim()).join(', ');
}

/**
 * 这行文本像不像 tag 堆砌。
 *
 * 判据是「逗号块的平均长度」而不是「有没有句号」：tags 里常有 `?`、`^ ^^`、
 * `@ @` 这类表情 tag，数句号会把它们误判成句子结尾（实测 3/177 误判）。
 * tag 块几乎总是 ≤4 个词（"color of eyes" 这类是 3 词），散文块普遍更长。
 *
 * 实测 177 张：105 张 tags、71 张散文，本规则全对。
 */
function looksLikeTags(text: string | null | undefined): boolean {
  const blocks = splitTags(text);
  // 太短的（"tag_a, tag_b"）不像 tag 堆砌，也无所谓要不要分块
  if (blocks.length < 5) return false;
  const short = blocks.filter((b) => b.split(/\s+/).length <= 4).length;
  return short / blocks.length >= 0.8;
}

/**
 * 把第 from 个 tag 移到第 to 个位置。返回新数组，不改入参。
 *
 * 移动和交换是两件事：交换两个相邻位置看不出来，但「置顶」要的是插入。
 * 越界时原样返回，调用方不必自己判。
 *
 * 实现委托给 moveInArray：整句重排也要同一套插入语义，两处各写一份迟早分叉。
 */
function moveTag<T>(tags: readonly T[] | null | undefined, from: number, to: number): T[] {
  return moveInArray(tags, from, to);
}

/**
 * 把第 from 个元素移到第 to 个位置。返回新数组，不改入参。
 *
 * 与 moveTag 同一套插入语义（抽出再插入，不是交换）。tag 与整句重排共用它，
 * 免得两处各写一份，其中一处漏判越界就变成静默吞掉一次拖动。
 * 越界、同位、非整数索引时原样返回。
 */
function moveInArray<T>(list: readonly T[] | null | undefined, from: number, to: number): T[] {
  const arr = (list || []).slice();
  if (!Number.isInteger(from) || !Number.isInteger(to)) return arr;
  if (from < 0 || from >= arr.length) return arr;
  if (to < 0 || to >= arr.length) return arr;
  if (from === to) return arr;
  const [moved] = arr.splice(from, 1);
  arr.splice(to, 0, moved!);
  return arr;
}

/**
 * 整句重排：句子换位，分隔符**留在原位**。
 *
 * `seps[i]` 在存储上是「第 i 句之后」的那个槽，含义本身就是位置。重排时句子
 * 换位、分隔槽不动：`A⏎⏎B C` 把 C 拖到最前 → `C⏎⏎A B`（原本 1↔2 之间的空行
 * 仍落在 1↔2 之间）。
 *
 * 另一种做法是「分隔符跟着句子块搬」，让段落末句始终是段落末句
 * （`A⏎⏎B C` → `C A⏎⏎B`）。否决它的理由是它有条退化路径：原末句的 sep 是
 * 空串，一旦被拖到中间就必须凭空补一个空格，那是在改用户没让改的东西；
 * 而位置属性没有这种退化，且本项目实测 177 张字幕 **0 张**含空行
 * （见 AGENTS.md §5.1），纯理论场景按「最少意外」选简单的那个。
 *
 * 两个必须做的规整（不做就会拼坏）：
 *   - 中间槽若原为空串（异常数据 / 老文件 sep 缺失），退回一个空格，
 *     与 joinSentences 的降级规则一致，避免两句粘成一个词；
 *   - 新的最后一句后面不跟分隔符，无论原槽是什么都置空。
 *
 * 返回 `{sentences, seps}`，两者等长。
 */
function reorderSentences(sentences: readonly string[] | null | undefined,
                          seps: readonly string[] | null | undefined,
                          from: number, to: number): SentenceSplit {
  const list = (sentences || []).slice();
  const next = moveInArray(list, from, to);
  const n = next.length;
  const out: string[] = [];
  for (let i = 0; i < n; i += 1) {
    if (i === n - 1) { out.push(''); continue; }
    const s = seps && seps[i];
    out.push((typeof s === 'string' && s) ? s : ' ');
  }
  return { sentences: next, seps: out };
}

/**
 * tag 在词库里的候选键。
 *
 * 词库的键是**小写下划线**（long_hair），而字幕里是**空格**且可能带大写
 * （Long Hair）。直接拿原文查几乎全部落空——实测 5859 个 tag 实例
 * 里，只查原文命中 0%，试了这几种写法才到 84%。
 *
 * 返回值按"最可能命中"排序，调用方依次试到第一个有结果的。
 */
function tagLookupKeys(tag: string | null | undefined): string[] {
  const raw = String(tag || '').trim();
  if (!raw) return [];
  const lower = raw.toLowerCase();
  const keys = new Set([
    raw,
    lower,
    raw.replace(/\s+/g, '_'),
    lower.replace(/\s+/g, '_'),
  ]);
  // 转义括号是 tags 里的写法（`word \(note\)`），词库里是不带反斜杠的
  const unescaped = raw.replace(/\\([()])/g, '$1');
  if (unescaped !== raw) {
    keys.add(unescaped);
    keys.add(unescaped.toLowerCase());
    keys.add(unescaped.toLowerCase().replace(/\s+/g, '_'));
  }
  return [...keys].filter(Boolean);
}

/**
 * 词库中文里 `|` 分隔多个同义译名（spread legs → 张开腿|M字张腿|桃色蹲姿|V字张腿）。
 *
 * tag 模式下每行几十个 chip，全部展开会把卡面撑散，读起来也乱。
 * 只留第一个 —— 完整列表由调用方放进 tooltip。
 */
function firstSynonym(zh: string | null | undefined): string {
  const s = String(zh || '');
  const at = s.indexOf('|');
  return (at < 0 ? s : s.slice(0, at)).trim();
}

/* ------------------------------------------------------------------ */
/* 路径显示                                                            */
/* ------------------------------------------------------------------ */

/**
 * 把长路径压成能区分开的样子。
 *
 * 原来固定取末 40 个字符，结果不同父级下的同名目录都显示成 `…\same_name`：
 *   <drive>:\<user>\<path>\train\same_name
 *   <drive>:\<user>\<path>\other\same_name
 * 末段相同、只有中间不同，所以保留"末段 + 倒数第二段的父级"，让区别露出来。
 */
function shortPath(p: string): string {
  const MAX = 40;
  if (p.length <= MAX) return p;
  const parts = p.split(/[\\/]/).filter(Boolean);
  if (parts.length >= 2) {
    // 末两段：other\same_name、train\same_name —— 足以区分同名的兄弟目录
    const tail = '…\\' + parts.slice(-2).join('\\');
    if (tail.length <= MAX) return tail;
    return '…\\' + parts[parts.length - 1]!;
  }
  return '…' + p.slice(-(MAX - 1));
}

/* ------------------------------------------------------------------ */
/* 百度凭据                                                                  */
/* ------------------------------------------------------------------ */

/**
 * 百度凭据「明显异常」检查。
 *
 * 用途只有一个：抓住粘贴时明显漏掉一大段的情况（比如只贴了 7 位）。
 *
 * 重要教训：不要假设固定长度。我一开始按"16 位 / 32 位"写校验，
 * 结果用户一个完全可用的凭据是 17 + 20 位，界面反而误报「格式异常」，
 * 而那时翻译其实是通的。百度并不承诺固定长度，长度的权威判据只有真正
 * 调一次接口（失败时报 52003）。所以这里只做下限判断，且只是警告。
 *
 * app.js 显示「已保存的 APP ID 只有 N 位」时也读这个常量。
 */
const BAIDU_MIN_LEN = 8;

function checkBaiduCredentials(appId: string | null | undefined,
                               secret: string | null | undefined): string[] {
  const problems: string[] = [];
  // 密钥框留空表示"不修改"，不参与校验（界面上写了「留空 = 不改」）
  if (appId && appId.length < BAIDU_MIN_LEN) {
    problems.push(`APP ID 只有 ${appId.length} 位，看起来像是没贴全`);
  }
  if (secret && secret.length < BAIDU_MIN_LEN) {
    problems.push(`密钥只有 ${secret.length} 位，看起来像是没贴全`);
  }
  return problems;
}

/* ------------------------------------------------------------------ */
/* 状态徽标                                                            */
/* ------------------------------------------------------------------ */

/** 无字幕条目的可见徽标；有字幕时返回 null。文案只在这里定义。 */
function captionBadge(item: Captionable | null | undefined): CaptionBadge | null {
  if (item && item.has_caption) return null;
  return { text: '无字幕', title: '还没有字幕' };
}

/* ------------------------------------------------------------------ */
/* 收藏键                                                              */
/* ------------------------------------------------------------------ */

// 和后端 favorites.key() 保持同一套规则：大小写与连续空格归一，标点保留。
function favoriteKey(text: string | null | undefined): string {
  const s = String(text || '').trim();
  return s ? s.split(/\s+/).join(' ').toLowerCase() : '';
}

// 替换目标是英文字幕；中文只用于查词，不直接收藏。
function favoriteLooksEnglish(text: string | null | undefined): boolean {
  const s = String(text || '').trim();
  return !!favoriteKey(s) && /[A-Za-z0-9]/.test(s) && !/[\u4e00-\u9fff]/.test(s);
}

/**
 * 时间戳 → 「刚刚 / 5 分钟前 / 3 小时前 / 2 天前 / 具体日期」。
 *
 * 改动总览要回答的是「最近改的是哪个」，相对时间比 "2026-11-26 17:27" 更快读懂。
 *
 * 单位约定（别混）：`ts` 是**秒**（历史记录里的 `t` 就是 Unix 秒），
 * `now` 是**毫秒**（直接传 Date.now()）。两个单位不同是有意的——前者跟数据格式走，
 * 后者跟浏览器 API 走——但正因为不同，函数里必须只有一处换算。
 *
 * `now` 显式传入是为了让它是纯函数，测试可以固定时间而不随真实时钟漂移。
 */
function shortAgo(ts: unknown, now?: unknown): string {
  const t = Number(ts) || 0;
  if (!t) return '未知时间';
  const nowMs = Number.isFinite(Number(now)) && Number(now) > 0
    ? Number(now)
    : Date.now();
  const diff = Math.floor(nowMs / 1000) - t;   // 唯一的秒/毫秒换算点
  if (diff < 0) return '刚刚';           // 时钟偏差，不当成未来时间吓人
  if (diff < 60) return '刚刚';
  if (diff < 3600) return `${Math.floor(diff / 60)} 分钟前`;
  if (diff < 86400) return `${Math.floor(diff / 3600)} 小时前`;
  if (diff < 86400 * 30) return `${Math.floor(diff / 86400)} 天前`;
  const d = new Date(t * 1000);
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

/**
 * 字节数 → 人类可读（B / KB / MB / GB）。
 *
 * 缩略图缓存占用要显示给人看，`537254` 不如 `525 KB` 直观。
 * 用 1024 进制（Windows 资源管理器也是这个口径），保留一位小数。
 * 负数或非数字一律回退成 `0 B`，不显示 NaN。
 */
function fmtBytes(n: unknown): string {
  const v = Number(n);
  if (!Number.isFinite(v) || v <= 0) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let i = 0;
  let x = v;
  while (x >= 1024 && i < units.length - 1) {
    x /= 1024;
    i += 1;
  }
  // 字节不需要小数；更大的单位保留一位
  return (i === 0 ? String(Math.round(x)) : x.toFixed(1)) + ' ' + units[i]!;
}

/* ------------------------------------------------------------------ */
/* 译文条目                                                            */
/* ------------------------------------------------------------------ */

/**
 * 这条译文记录算不算"已经有中文了"。
 *
 * `state.translations[i]` 有三种取值：`null`（没翻过）、`{text}`（有译文）、
 * `{error}`（翻失败）。**第三种绝不能被当成已翻译**。
 *
 * 踩过的坑：判断原来写的是 `!state.translations[i]`，而 `{error}` 是非空对象。
 * 于是引擎选本地却显存不足时，每句都写下 `{error: "显存不足…"}`；用户切回百度
 * 再点「翻译本图」，这些句子被判成"已经有译文了"全部跳过，红字原样留在屏幕上，
 * 只弹一句「这些句子已经翻译过了」。点「重翻这句」（force=true 绕过过滤器）
 * 却能好——差异正来自这里。
 *
 * 空字符串也算没翻：本地引擎偶尔返回空串，不该让别人以为这句已经好了。
 */
function hasTranslation(entry: TranslationLike | null | undefined): boolean {
  return !!(entry && typeof entry.text === 'string' && entry.text.trim());
}

/* ------------------------------------------------------------------ */
/* 人工审阅筛选                                                        */
/* ------------------------------------------------------------------ */

/**
 * 审阅筛选取值归一。只认识三种状态，其它值（含 localStorage 里的脏数据）
 * 一律回退「全部」——筛选是辅助视图，不该因为一个坏字符串把列表清空。
 */
function normalizeReviewFilter(mode: unknown): ReviewFilter {
  return mode === 'unreviewed' || mode === 'reviewed' ? mode : 'all';
}

/**
 * 某条目是否落在当前审阅筛选内。
 *
 * `unreviewed` 用 `!== true` 而不是 `=== false`：旧数据/测试桩里没有
 * `reviewed` 字段时，应视为未审，而不是让它从两个筛选里同时消失。
 * item 为空返回 false——列表里不该有空洞，但调用方传错时也不要静默放行。
 */
function reviewMatches(item: Reviewable | null | undefined, mode: unknown): boolean {
  if (!item) return false;
  const m = normalizeReviewFilter(mode);
  if (m === 'all') return true;
  return m === 'reviewed' ? item.reviewed === true : item.reviewed !== true;
}

/* ------------------------------------------------------------------ */
/* 图像相似度筛选（纯逻辑）                                             */
/* ------------------------------------------------------------------ */

const SIMILARITY_MODES = ['off', 'similar', 'duplicates'] as const;
const SIMILARITY_SORTS = ['similarity', 'stem'] as const;
// 预设阈值：两个起点，实际默认值上线前按真实数据集样本校准。
const SIMILARITY_PRESETS = { similar: 0.75, duplicate: 0.92 };
const SIMILARITY_MIN = 0.50;
const SIMILARITY_MAX = 0.99;

function normalizeSimilarityMode(mode: unknown): SimilarityMode {
  return SIMILARITY_MODES.indexOf(mode as SimilarityMode) >= 0
    ? (mode as SimilarityMode) : 'off';
}

function normalizeSimilaritySort(sort: unknown): SimilaritySort {
  return SIMILARITY_SORTS.indexOf(sort as SimilaritySort) >= 0
    ? (sort as SimilaritySort) : 'similarity';
}

/** 阈值归一：空值/脏值回退「相似」预设，超界夹到 0.50–0.99。 */
function normalizeSimilarityThreshold(value: unknown): number {
  if (value === null || value === undefined || value === '') {
    return SIMILARITY_PRESETS.similar;
  }
  const n = Number(value);
  if (!Number.isFinite(n)) return SIMILARITY_PRESETS.similar;
  return Math.min(SIMILARITY_MAX, Math.max(SIMILARITY_MIN, n));
}

/** 余弦相似度 -> 界面百分比（负值按 0 显示）。 */
function similarityPercent(score: unknown): string {
  const n = Number(score);
  if (!Number.isFinite(n)) return '';
  return Math.round(Math.min(1, Math.max(0, n)) * 100) + '%';
}

/** 取某张图的分数；兼容 Map（跨 realm 也认）与普通对象。没有该图返回 null。 */
function similarityScoreOf(scores: SimilarityScores | null | undefined,
                           stem: string): number | null {
  if (!scores) return null;
  const mapLike = scores as { get?: (key: string) => unknown };
  if (typeof mapLike.get === 'function') {
    const v = mapLike.get(stem);
    return typeof v === 'number' ? v : null;
  }
  const v = (scores as Readonly<Record<string, unknown>>)[stem];
  return typeof v === 'number' ? v : null;
}

/**
 * 「与当前图相似」模式的过滤 + 排序。
 *
 * 参照图始终保留并置顶（它自己永远是 100%）；其余按 score >= threshold 过滤。
 * sort=stem 时保持传入顺序（即编号顺序）；默认按相似度降序。
 */
function similarityFilterAndSort<T extends StemItem>(
  items: readonly (T | null | undefined)[] | null | undefined,
  { refStem, scores, threshold, sort }: SimilarityFilterOptions = {},
): T[] {
  const list: readonly (T | null | undefined)[] = Array.isArray(items) ? items : [];
  if (!scores) return list.slice() as T[];
  const th = normalizeSimilarityThreshold(threshold);
  const kept = list.filter((it): it is T => {
    if (!it) return false;
    if (it.stem === refStem) return true;
    const s = similarityScoreOf(scores, it.stem);
    return s !== null && s >= th;
  });
  if (normalizeSimilaritySort(sort) === 'stem') return kept;
  const score = (stem: string): number => {
    const s = similarityScoreOf(scores, stem);
    return s === null ? -Infinity : s;
  };
  return kept.slice().sort((a, b) => {
    if (a.stem === refStem) return -1;
    if (b.stem === refStem) return 1;
    return score(b.stem) - score(a.stem);
  });
}

/** 重复组模式：按组顺序平铺仍要显示的条目（已过审阅/搜索过滤）。 */
function duplicateOrderedItems<T extends StemItem>(
  items: readonly T[] | null | undefined,
  groups: readonly (SimilarityGroup | null | undefined)[] | null | undefined,
): T[] {
  const list: readonly T[] = Array.isArray(items) ? items : [];
  if (!Array.isArray(groups) || !groups.length) return [];
  const byStem = new Map<string, T>(list.map((it): [string, T] => [it.stem, it]));
  const out: T[] = [];
  groups.forEach((g) => {
    const stems: readonly string[] = (g && g.stems) || [];
    stems.forEach((stem) => {
      const it = byStem.get(stem);
      if (it) out.push(it);
    });
  });
  return out;
}

/** 每组留首张：返回应勾选的 stem（每组除代表外的可见成员）。 */
function duplicateKeepPlan(
  groups: readonly (SimilarityGroup | null | undefined)[] | null | undefined,
  visibleStems: ReadonlySet<string> | readonly string[] | null | undefined,
): string[] {
  const visible: ReadonlySet<string> = (visibleStems && typeof (visibleStems as { has?: unknown }).has === 'function')
    ? (visibleStems as ReadonlySet<string>)
    : new Set<string>((visibleStems as readonly string[] | null | undefined) || []);
  const out: string[] = [];
  (groups || []).forEach((g) => {
    const rep = g && g.representative;
    const stems = (g && g.stems) || [];
    stems.forEach((stem) => {
      if (stem !== rep && visible.has(stem)) out.push(stem);
    });
  });
  return out;
}

/** 相似度状态行的文案（纯函数，与后端 /similarity/status 字段对应）。 */
function similarityStatusText(st: SimilarityStatus | null | undefined): StatusText {
  if (!st) return { text: '状态未知', tone: 'muted' };
  if (st.python_exists === false) {
    return { text: '运行环境未安装：先运行 scripts/setup_similarity_env.ps1',
             tone: 'warn' };
  }
  if (st.model_exists === false) {
    return { text: '相似度模型未就绪：请把模型权重下载到模型目录', tone: 'warn' };
  }
  const idx: SimilarityIndexStatus = st.index || {};
  const build: SimilarityBuildStatus = st.build || {};
  const count = Number(idx.count) || 0;
  if (build.running) {
    const total = Number(build.total) || 0;
    const done = Number(build.done) || 0;
    return { text: total ? `构建索引中… ${done}/${total}` : '构建索引中…',
             tone: 'busy' };
  }
  if (build.busy_other) {
    return { text: '另一个数据集正在构建索引…', tone: 'busy' };
  }
  if (build.last_error) {
    return { text: `上次构建失败：${build.last_error}`, tone: 'warn' };
  }
  switch (idx.state) {
    case 'ready':
      return { text: `索引就绪 · ${count} 张`, tone: 'ok' };
    case 'missing':
      return { text: '索引尚未构建', tone: 'warn' };
    case 'stale': {
      const parts: string[] = [];
      if (idx.missing) parts.push(`新增 ${idx.missing}`);
      if (idx.changed) parts.push(`改动 ${idx.changed}`);
      if (idx.removed) parts.push(`删除 ${idx.removed}`);
      if (idx.reason === 'model_changed') parts.push('模型已更换');
      else if (idx.reason === 'preprocess_changed') parts.push('预处理已变化');
      return {
        text: `索引需要更新${parts.length ? `（${parts.join('，')}）` : ''}`,
        tone: 'warn',
      };
    }
    default:
      return { text: '状态未知', tone: 'muted' };
  }
}

/* ------------------------------------------------------------------ */
/* 设置弹窗的未保存改动                                                  */
/* ------------------------------------------------------------------ */

/**
 * 设置弹窗里和打开时不一样的字段，分成两类。
 *
 * 用来在关闭设置弹窗（点 X / 点窗口外 / 按 ESC）时提示。这几个关闭路径走的是
 * 同一个 `hide.bs.modal` 事件，所以一处判断就能全覆盖。
 *
 * 返回 `{ pending, applied }`：
 *
 * - `pending`：**还没落盘、关窗就丢**的改动（目录、凭据、三个提示词）
 * - `applied`：改了、但**已经立刻生效**的（翻译引擎）
 *
 * 为什么要分成两类：翻译引擎在 onchange 时就已经写进配置了，关窗不会丢。
 * 但用户切了下拉框就想关窗时，如果什么提示都没有，他会以为改动没保存
 * （这是实际报上来的问题）。所以引擎也要提示，只是文案不能说"会丢失"——
 * 那是在说谎。两类分开，提示才能各说各的真话。
 *
 * 三条设计约束：
 *
 * 1. **凭据按"有没有填"判断，不按和旧值比较**。界面从来不知道已存的
 *    APP ID / 密钥是什么（后端只给长度），没法比。填了内容 = 有待保存的新值；
 *    留空 = 不改。所以"打了字又删掉"不会误报。
 *
 * 2. **路径比较要归一化**。用户可能把 `E:\data` 打成 `E:/data` 或带尾斜杠，
 *    那不叫改动。提示词比较先 trim，末尾多一个换行也不算。
 *
 * 3. **引擎只在值真的变了时才算**。打开时就记下当时的值，没动过就不报——
 *    否则每次打开设置什么都没改，关窗都弹一次。
 */
const TRANSLATE_ENGINES = ['baidu', 'local', 'api'] as const;
const RECAPTION_BACKENDS = ['local', 'api'] as const;

/** 引擎取值归一：认识的原样返回，否则回退默认。后端 VALID_ENGINES 兜底同一份集合。 */
function normalizeEngine(value: unknown): TranslateEngine {
  return TRANSLATE_ENGINES.indexOf(value as TranslateEngine) >= 0
    ? (value as TranslateEngine) : 'baidu';
}

function normalizeRecaptionBackend(value: unknown): RecaptionBackend {
  return RECAPTION_BACKENDS.indexOf(value as RecaptionBackend) >= 0
    ? (value as RecaptionBackend) : 'local';
}

/**
 * 翻译就绪徽标。按当前引擎看各自的必要条件：
 * 百度看凭据；本地不看（模型随时能加载）；API 看接口地址 / Key / 模型名齐不齐。
 * 这里只判断"配没配齐"，不判断配得对不对——对不对只有真调一次才知道。
 */
function translateReadiness(cfg: ReadinessConfig | null | undefined): ReadinessBadge {
  const c: ReadinessConfig = cfg || {};
  const engine = normalizeEngine(c.translate_engine);
  if (engine === 'local') {
    return { ready: true, label: '翻译已就绪', title: '使用本地翻译模型' };
  }
  if (engine === 'api') {
    const ok = !!(c.openai_base_url && c.openai_has_key && c.openai_model);
    return {
      ready: ok,
      label: ok ? '翻译已就绪' : 'API 未配置',
      title: ok ? 'API 引擎已配置' : 'API 引擎缺少接口地址 / API Key / 模型名，请到设置里填写',
    };
  }
  const ok = !!c.baidu_configured;
  return {
    ready: ok,
    label: ok ? '翻译已就绪' : '翻译未配置',
    title: ok ? '百度翻译凭据已配置' : '百度翻译凭据未配置，请到设置里填写',
  };
}

function settingsDirtyFields(
  current: SettingsFieldsInput | null | undefined,
  saved: SettingsFieldsInput | null | undefined,
): SettingsDirty {
  const cur: SettingsFieldsInput = current || {};
  const old: SettingsFieldsInput = saved || {};
  const text = (v: SettingsValue): string => String(v == null ? '' : v).trim();

  // Windows 路径：统一分隔符、去尾斜杠、忽略大小写
  const path = (v: SettingsValue): string => text(v).replace(/\//g, '\\').replace(/\\+$/, '').toLowerCase();

  const pending: string[] = [];
  if (path(cur.root) !== path(old.root)) pending.push('数据集目录');
  if (text(cur.appId)) pending.push('百度 APP ID');
  if (text(cur.secret)) pending.push('百度密钥');
  if (text(cur.system) !== text(old.system)) pending.push('系统提示词');
  if (text(cur.character) !== text(old.character)) pending.push('人物版提示词');
  if (text(cur.style) !== text(old.style)) pending.push('画风版提示词');
  // API 连接与重新描述后端：随「保存设置」走，关窗会丢，全部算 pending。
  // API Key 按"有没有填"判断，不和旧值比——界面从来拿不到已存的 Key。
  if (text(cur.openaiBaseUrl) !== text(old.openaiBaseUrl)) pending.push('API 接口地址');
  if (text(cur.openaiKey)) pending.push('API Key');
  if (text(cur.openaiModel) !== text(old.openaiModel)) pending.push('API 翻译模型名');
  if (text(cur.recaptionBackend) !== text(old.recaptionBackend)) pending.push('重新描述后端');
  if (text(cur.recaptionModel) !== text(old.recaptionModel)) pending.push('重新描述模型名');
  // 工作流加工：工作流选择（含内置与自定义）随保存走，关窗会丢。
  // 模板路径要归一化（E:\x、E:/x、大小写都是同一个），否则用户换个斜杠方向
  // 就被判成"有改动"。空串模板路径与 undefined 视为同一件事。
  if (text(cur.comfyWashWorkflow) !== text(old.comfyWashWorkflow)) pending.push('加工工作流');
  if (path(cur.comfyWashTemplate) !== path(old.comfyWashTemplate)) pending.push('工作流模板');
  // 地址只去尾斜杠：http://h:8188 与 http://h:8188/ 是同一个，但大小写有意义的部分不管。
  const noSlash = (v: SettingsValue): string => text(v).replace(/\/+$/, '');
  if (noSlash(cur.comfyBaseUrl) !== noSlash(old.comfyBaseUrl)) pending.push('ComfyUI 地址');
  // 语义检索：开关按布尔比、地址去尾斜杠、模型名 trim、设备按整数比。
  // 都随「保存设置」走，关窗会丢，归 pending。
  const asBool = (v: SettingsValue): boolean => (v === true || v === 'true' || v === 'on' || v === 1);
  if (asBool(cur.embeddingEnabled) !== asBool(old.embeddingEnabled)) pending.push('语义检索开关');
  if (noSlash(cur.ollamaBaseUrl) !== noSlash(old.ollamaBaseUrl)) pending.push('Ollama 地址');
  if (text(cur.embeddingModel) !== text(old.embeddingModel)) pending.push('嵌入模型名');
  if (text(cur.embeddingNumGpu) !== text(old.embeddingNumGpu)) pending.push('语义检索设备');
  // 图像相似度：路径归一化后比较，空闲秒数按文本比（与后端 >=10 的校验无关，
  // 这里只判断“界面上的值变没变”）。
  if (path(cur.similarityPython) !== path(old.similarityPython)) pending.push('相似度运行环境');
  if (path(cur.similarityModel) !== path(old.similarityModel)) pending.push('相似度模型目录');
  if (text(cur.similarityIdleTimeout) !== text(old.similarityIdleTimeout)) {
    pending.push('相似度空闲卸载时间');
  }

  const applied: string[] = [];
  if (text(cur.translate_engine) && text(cur.translate_engine) !== text(old.translate_engine)) {
    applied.push('翻译引擎');
  }

  return { pending, applied };
}

/**
 * 把 `settingsDirtyFields` 的结果拼成给人看的提示，没有任何改动时返回空串。
 *
 * 两类分开说，因为它们的后果不同：pending 会丢、applied 不会。
 * 混在一句"改动会丢失"里会让用户为一件已经完成的事紧张。
 */
function settingsDiscardMessage(dirty: SettingsDirtyLike | null | undefined): string {
  const pending = (dirty && dirty.pending) || [];
  const applied = (dirty && dirty.applied) || [];
  if (!pending.length && !applied.length) return '';

  const lines = ['设置里有改动还没点「保存设置」：', ''];
  if (pending.length) lines.push('  会丢失：' + pending.join('、'));
  if (applied.length) lines.push('  已生效：' + applied.join('、'));
  lines.push('');
  if (pending.length && applied.length) {
    lines.push('「已生效」的那些不用管；上面的会丢失，确定关窗吗？');
  } else if (pending.length) {
    lines.push('关闭后这些改动会丢失。要放弃吗？');
    lines.push('（点「取消」回去点「保存设置」）');
  } else {
    lines.push('这些已经生效了，可以直接关窗。');
  }
  return lines.join('\n');
}
