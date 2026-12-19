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
