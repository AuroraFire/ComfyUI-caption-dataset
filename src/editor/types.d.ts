/* 编辑器前端的共享领域类型（global script，无 import/export，不产出 JS）。
 *
 * 这里的类型如实描述运行时契约：测试会故意给纯函数传 null / undefined /
 * 脏字符串 / 跨 realm 的 Map/Set，因此宽容输入要标成可空，不能借 strict
 * 之名改运行行为。
 */

type ReviewFilter = 'all' | 'unreviewed' | 'reviewed';
type TranslateEngine = 'baidu' | 'local' | 'api';
type RecaptionBackend = 'local' | 'api';
type SimilarityMode = 'off' | 'similar' | 'duplicates';
type SimilaritySort = 'similarity' | 'stem';
type StatusTone = 'ok' | 'warn' | 'busy' | 'muted';
type SettingsValue = string | number | boolean | null | undefined;

interface FileItem {
  stem: string; image: string; image_mtime_ns: number; image_size: number;
  has_caption: boolean; caption_mtime: number; caption_size: number;
  backed_up: boolean; reviewed: boolean;
}
interface Reviewable { reviewed?: boolean; }
interface Captionable { has_caption?: boolean; }
interface WordHitTokens { readonly tokens: readonly string[]; }
interface StemItem { stem: string; }

interface WordOffset { start: number; end: number; }
interface FindMatch { index: number; start: number; end: number; text: string; }
interface SentenceSplit { sentences: string[]; seps: string[]; }
interface CaptionBadge { text: string; title: string; }
interface ReadinessBadge { ready: boolean; label: string; title: string; }
interface StatusText { text: string; tone: StatusTone; }
interface SettingsDirty { pending: string[]; applied: string[]; }
interface SettingsDirtyLike {
  readonly pending?: readonly string[];
  readonly applied?: readonly string[];
}

// 存储态是三态；hasTranslation 的入参用宽容的 TranslationLike（索引签名接受任意附加字段）
type TranslationEntry = null | { text: string } | { error: string };
interface TranslationLike {
  readonly text?: unknown; readonly error?: unknown;
  readonly [key: string]: unknown;
}

interface SimilarityIndexStatus {
  state?: string; count?: number; reason?: string;
  missing?: number; changed?: number; removed?: number;
}
interface SimilarityBuildStatus {
  running?: boolean; busy_other?: boolean; done?: number; total?: number;
  last_error?: string; root?: string; started_at?: number;
}
interface SimilarityStatus {
  ok?: boolean; root?: string; python?: string; python_exists?: boolean;
  model?: string; model_exists?: boolean;
  index?: SimilarityIndexStatus; build?: SimilarityBuildStatus;
}
interface SimilarityGroup {
  representative: string; stems: readonly string[];
  size?: number; scores?: Readonly<Record<string, number>>;
}
type SimilarityScores =
  | ReadonlyMap<string, number>
  | Readonly<Record<string, unknown>>;
interface SimilarityFilterOptions {
  refStem?: string | null | undefined;
  scores?: SimilarityScores | null | undefined;
  threshold?: number | string | null | undefined;
  sort?: SimilaritySort | string | null | undefined;
}

interface ReadinessConfig {
  translate_engine?: string | null;
  baidu_configured?: boolean | null;
  openai_base_url?: string | null;
  openai_has_key?: boolean | null;
  openai_model?: string | null;
}
interface SettingsFieldsSnapshot {
  root: string; appId: string; secret: string;
  system: string; character: string; style: string;
  translate_engine: string;
  openaiBaseUrl: string; openaiKey: string; openaiModel: string;
  recaptionBackend: string; recaptionModel: string;
  comfyWashWorkflow: string; comfyWashTemplate: string; comfyBaseUrl: string;
  embeddingEnabled: boolean; ollamaBaseUrl: string;
  embeddingModel: string; embeddingNumGpu: string;
  similarityPython: string; similarityModel: string; similarityIdleTimeout: string;
}
type SettingsFieldsInput = Partial<Record<keyof SettingsFieldsSnapshot, SettingsValue>>;

/* ------------------------------------------------------------------ */
/* Phase 2：编辑器状态与跨文件共享形状                                  */
/* ------------------------------------------------------------------ */

interface SearchMeta {
  q?: string;
  mode?: string;
  en_query?: string;
  en_source?: string | null;
  stems?: string[];
  items?: unknown[];
}

interface SearchHits extends WordHitTokens {
  tokens: string[];
  zh: string;
}

interface TagItem {
  name?: string;
  zh?: string;
  count?: number;
  category?: string;
  aliases?: string[];
  source?: string;
  score?: number;
}

interface TagLookupItem {
  name?: string;
  zh?: string;
  count: number;
  category?: string;
  aliases?: string[];
}

interface FavoriteItem {
  text: string;
  zh?: string;
  key?: string;
  created?: number;
  last_used?: number;
  uses?: number;
}

interface UndoEntry {
  label: string;
  kind?: string;
  sentences?: string[];
  seps?: string[];
  translations?: TranslationEntry[];
  tagMode?: boolean;
  tagManual?: boolean;
  batchId?: string;
  root?: string;
  stems?: string[];
  [key: string]: unknown;
}

interface EditorState {
  root: string;
  items: FileItem[];
  currentStem: string | null;
  sentences: string[];
  seps: string[];
  translations: TranslationEntry[];
  dirty: boolean;
  rawMode: boolean;
  tagMode: boolean;
  tagManual: boolean;
  tagGlossTranslate: boolean;
  config: Record<string, unknown>;
  engine: string;
  localmt: unknown;
  undoStack: UndoEntry[];
  redoStack: UndoEntry[];
  unsaved: Set<string>;
  savedText: string;
  fileQuery: string;
  thumbMode: boolean;
  reviewFilter: ReviewFilter;
  simMode: SimilarityMode;
  simRefStem: string | null;
  simThreshold: number;
  simSort: SimilaritySort;
  simScores: SimilarityScores | null;
  simGroups: SimilarityGroup[] | null;
  simStatus: SimilarityStatus | null;
  simSeq: number;
  simRoot: string;
  selected: Set<string>;
  searchHits: Set<string> | null;
  searchByStem: Map<string, unknown> | null;
  searchMeta: SearchMeta | null;
  searchSeq: number;
  favorites: FavoriteItem[];
  favoriteKeys: Set<string>;
  favoritesLoaded: boolean;
  magOn: boolean;
  magZoom: number;
}

interface FindState {
  matches: FindMatch[];
  cursor: number;
  lastQuery: string;
  lastCase: boolean;
}

interface PendingReplace {
  index: number;
  picked: string;
  start: number;
  end: number;
  zh?: string;
}

interface MagApi {
  setOn(on: boolean): void;
  zoom(delta: number): void;
  syncZoomButtons(): void;
}

interface DragReorderOptions {
  container: HTMLElement;
  itemSelector: string;
  handleSelector?: string | null;
  ignoreSelector?: string | null;
  orientation?: 'vertical' | 'flow' | (() => 'vertical' | 'flow');
  lineClass?: string;
  canDrag?: (() => boolean) | null;
  onCommit: (move: { from: number; to: number }) => void;
}

/* 尚未迁移的 JS 文件暴露的全局符号（迁移对应文件时同步删掉这些 ambient）。 */

declare const state: EditorState;
declare const tagGlossCache: Map<string, string>;
declare const bootstrap: {
  Modal: {
    getOrCreateInstance(el: Element | null): { show(): void; hide(): void };
    getInstance(el: Element | null): { show(): void; hide(): void } | null;
  };
  Toast: new (el: Element, opts?: { delay?: number }) => { show(): void };
};

declare function api<T = any>(path: string, options?: RequestInit): Promise<T>;
declare function toast(message: string, kind?: string): void;
declare function selectSettingsTab(name: string): void;
declare function applyEngineFields(cfg: Record<string, unknown>): void;
declare function setSaveState(text: string, isDirty: boolean): void;
declare function markDirty(): void;
declare function bodyText(): string;
declare function pushHistory(label: string): void;
declare function loadList(): Promise<void>;
declare function highlightCurrentFile(): void;

declare function isFavorite(text: string): boolean;
declare function ensureFavorites(force?: boolean): Promise<boolean>;
declare function fillMissingGlosses(): Promise<void>;
declare function syncFavoritePickedButton(): void;
declare function syncFavoriteInputButton(): void;
declare function toggleFavorite(text: string, btn?: HTMLElement | null, zh?: string): Promise<void>;
declare function bindFavoriteContextMenu(el: HTMLElement, text: string, zh?: string): void;
declare function renderFavorites(): void;
declare function showResultDialog(title: string, source: string, translated: string): void;
declare function applyEnglishEdit(index: number, picked: string, replacement: string, label: string, start?: number, end?: number): void;

declare function syncHistoryButton(hasHistory: boolean): void;

declare function resolveTagGloss(tag: string): Promise<string | null>;
declare function renderTagMode(pane: HTMLElement): void;
declare function syncTagModeButton(): void;
declare function buildPair(en: string, i: number, hits?: WordHitTokens | null): HTMLElement;
declare function updateWordCount(): void;
