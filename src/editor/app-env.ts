/* 环境检查面板（TypeScript 源文件）
 *
 * 这里是唯一源文件；editor/app-env.js 由 `npm run build` 生成，不要手改产物。
 *
 * 环境检查面板：文件检测、配置启用、运行状态三行分开呈现。
 * 这个文件只管画。文件判定在服务端 envcheck.py；这里不推断配置是否启用，
 * 也不把「按需运行」当错误。每次进入面板取一次新快照，不做轮询。
 * 磁盘内容（路径、错误文案）一律 textContent。
 */

interface EnvStatusSummary {
  warn?: number;
  fail?: number;
  healthy?: boolean;
  total?: number;
  disabled?: number;
}

interface EnvReport {
  groups?: {
    id?: string;
    name?: string;
    items?: EnvItem[];
  }[];
  summary?: EnvStatusSummary;
}

interface EnvItemRuntime {
  state?: string;
  label?: string;
}

interface EnvItem {
  id?: string;
  name?: string;
  status?: string;
  detail?: string;
  enabled?: boolean;
  path?: string;
  fix?: string;
  runtime?: EnvItemRuntime;
}

const ENV_STATUS_LABEL: Record<string, string> = { ok: '文件正常', warn: '文件注意', fail: '文件失败' };
const ENV_STATUS_MARK: Record<string, string> = { ok: '✓', warn: '!', fail: '✕' };

let envChecking: boolean = false;

function renderEnvReport(data: EnvReport | null | undefined): void {
  const groupsEl = document.getElementById('envGroups');
  const summaryEl = document.getElementById('envSummaryText');
  const dot = document.getElementById('navDotEnv');
  if (!groupsEl) return;

  const groups = (data && data.groups) || [];
  const summary = (data && data.summary) || {};

  groupsEl.textContent = '';
  groups.forEach((group) => {
    const box = document.createElement('div');
    box.className = 'env-group';

    const head = document.createElement('div');
    head.className = 'env-group-head';
    head.textContent = group.name || group.id || '';
    box.append(head);

    ((group.items) || []).forEach((item) => {
      box.append(renderEnvItem(item, group.id === 'models' ? '检查时快照' : ''));
    });
    groupsEl.append(box);
  });

  const problems = (summary.warn || 0) + (summary.fail || 0);
  if (summaryEl) {
    if (summary.healthy) {
      summaryEl.textContent = `当前配置正常 · 检查了 ${summary.total || 0} 项`
        + (summary.disabled ? `（其中 ${summary.disabled} 项未启用）` : '');
      summaryEl.className = 'env-summary-text text-success';
    } else {
      summaryEl.textContent = `${problems} 项需要注意 · 检查了 ${summary.total || 0} 项`;
      summaryEl.className = 'env-summary-text text-warning';
    }
  }
  if (dot) dot.hidden = !!summary.healthy;
}

function renderEnvItem(item: EnvItem, runtimeNote = ''): HTMLDivElement {
  const status = item.status || 'fail';
  const row = document.createElement('div');
  row.className = `env-item env-${status}`;
  row.dataset.envId = item.id || '';

  const mark = document.createElement('span');
  mark.className = 'env-mark';
  mark.textContent = ENV_STATUS_MARK[status] || '?';
  row.append(mark);

  const main = document.createElement('div');
  main.className = 'env-item-main';

  const title = document.createElement('div');
  title.className = 'env-item-title';
  const name = document.createElement('span');
  name.textContent = item.name || item.id || '';
  title.append(name);
  const badge = document.createElement('span');
  badge.className = 'env-badge';
  badge.textContent = ENV_STATUS_LABEL[status] || status;
  title.append(badge);
  main.append(title);

  const detail = document.createElement('div');
  detail.className = 'env-item-detail';
  detail.textContent = item.detail || '';
  main.append(detail);

  const config = document.createElement('div');
  config.className = `env-item-config${item.enabled ? '' : ' env-config-off'}`;
  config.textContent = item.enabled ? '当前配置已启用' : '当前配置未启用';
  main.append(config);

  const runtime = item.runtime || {};
  const runtimeRow = document.createElement('div');
  runtimeRow.className = `env-item-runtime env-runtime-${runtime.state || 'on_demand'}`;
  const runtimeText = document.createElement('span');
  runtimeText.textContent = runtime.label || '按需运行';
  runtimeRow.append(runtimeText);
  if (runtimeNote) {
    const note = document.createElement('span');
    note.className = 'env-runtime-note';
    note.textContent = runtimeNote;
    runtimeRow.append(note);
  }

  if (item.path) {
    const path = document.createElement('div');
    path.className = 'env-item-path mono';
    path.textContent = item.path;
    path.title = item.path;
    main.append(path);

    const reveal = document.createElement('button');
    reveal.type = 'button';
    reveal.className = 'btn btn-sm btn-outline-secondary env-reveal';
    reveal.textContent = '打开所在目录';
    reveal.addEventListener('click', () => revealEnvPath(item.id, reveal, runtimeRow));
    runtimeRow.append(reveal);
  }
  main.append(runtimeRow);

  if (item.fix) {
    const fix = document.createElement('div');
    fix.className = 'env-item-fix';
    fix.textContent = item.fix;
    main.append(fix);
  }

  row.append(main);
  return row;
}

async function revealEnvPath(itemId: string | null | undefined, button: HTMLButtonElement, row: HTMLElement | null): Promise<void> {
  if (!itemId || button.disabled) return;
  const original = button.textContent;
  let error = row && row.querySelector('.env-reveal-error');
  if (error) error.remove();
  button.disabled = true;
  button.textContent = '正在打开…';
  try {
    await api('/env/reveal', { method: 'POST', body: JSON.stringify({ id: itemId }) });
  } catch (e) {
    if (row) {
      error = document.createElement('span');
      error.className = 'env-reveal-error text-danger';
      error.textContent = `打开失败：${(e as Error).message || String(e)}`;
      row.append(error);
    }
  } finally {
    button.disabled = false;
    button.textContent = original;
  }
}

function renderEnvError(message: string): void {
  const groupsEl = document.getElementById('envGroups');
  if (groupsEl) groupsEl.textContent = '';
  const summaryEl = document.getElementById('envSummaryText');
  if (summaryEl) {
    summaryEl.textContent = '检查失败：' + message;
    summaryEl.className = 'env-summary-text text-danger';
  }
  toast('环境检查失败：' + message, 'danger');
}

/** 只读检查：不启动模型，也不改变任何运行状态。 */
async function refreshEnvCheck(): Promise<void> {
  if (envChecking) return;
  const btn = document.getElementById('btnEnvRecheck') as HTMLButtonElement | null;
  const summaryEl = document.getElementById('envSummaryText');
  envChecking = true;
  if (btn) btn.disabled = true;
  if (summaryEl) {
    summaryEl.textContent = '检查中…';
    summaryEl.className = 'env-summary-text';
  }
  const groupsEl = document.getElementById('envGroups');
  if (groupsEl) groupsEl.textContent = '';
  try {
    const data = await api<EnvReport>('/env/check');
    renderEnvReport(data);
  } catch (e) {
    renderEnvError((e as Error).message || String(e));
  } finally {
    envChecking = false;
    if (btn) btn.disabled = false;
  }
}

function wireEnvPanel(): void {
  const btn = document.getElementById('btnEnvRecheck') as HTMLButtonElement | null;
  if (btn) btn.onclick = () => refreshEnvCheck();

  const nav = document.getElementById('settingsNav');
  if (!nav) return;
  const item = nav.querySelector('.settings-nav-item[data-tab="env"]');
  if (item) {
    // 每次进入都取新快照：用户可能刚用完本地模型，或已过了空闲卸载时间。
    // 不做轮询；停留面板期间仍是点「重新检查」时才刷新。
    item.addEventListener('click', refreshEnvCheck);
  }
}

/* ==================================================================
 * 模型准备面板（多档预设下载 + 自定义 GGUF + 环境引导）
 * 所有文本一律 textContent；模型配置通过各自的「保存」按钮立即落盘，
 * 不走底部 settingsDirtyFields（避免改变保存设置/关窗拦截既有语义）。
 * ================================================================== */

interface SetupPresetItem {
  id: string;
  group: string;
  name: string;
  tagline: string;
  recommended?: boolean;
  note?: string;
  license?: string;
  license_url?: string;
  total_bytes: number;
  min_free_vram_gb?: number | null;
  installed: boolean;
  partial?: boolean;
  paths: string[];
}

interface SetupTaskInfo {
  state: string;
  item?: string | null;
  current_file?: string;
  done_files?: number;
  total_files?: number;
  downloaded_bytes?: number;
  total_bytes?: number;
  percent?: number;
  error?: string;
}

interface SetupStatusData {
  items?: SetupPresetItem[];
  task?: SetupTaskInfo;
  similarity_env?: { running?: boolean; exit_code?: number | null; log_tail?: string };
  download_source?: string;
  runtime?: {
    llama_cpp_available?: boolean;
    python_version?: string;
  };
}

let setupTimer: ReturnType<typeof setTimeout> | null = null;
let setupLastData: SetupStatusData | null = null;

function fmtSetupBytes(bytes: number | undefined): string {
  const n = Number(bytes || 0);
  if (!n) return '0 MB';
  return n >= (1 << 30)
    ? (n / (1 << 30)).toFixed(2) + ' GB'
    : Math.round(n / (1 << 20)) + ' MB';
}

function openModelSetupTab(): void {
  selectSettingsTab('setup');
}

async function refreshModelSetupStatus(): Promise<void> {
  try {
    const data = await api<SetupStatusData>('/setup/status');
    setupLastData = data;
    renderModelSetupStatus(data);
    const active = !!data.task && (data.task.state === 'downloading' || data.task.state === 'verifying');
    const simRunning = !!(data.similarity_env && data.similarity_env.running);
    const panel = document.querySelector('.settings-panel[data-panel="setup"]') as HTMLElement | null;
    const visible = !!panel && !panel.hidden;
    if (setupTimer) {
      clearTimeout(setupTimer);
      setupTimer = null;
    }
    if ((active || simRunning) && visible) {
      setupTimer = setTimeout(() => { void refreshModelSetupStatus(); }, 1500);
    }
  } catch (e) {
    const msg = document.getElementById('setupSourceMsg');
    if (msg) msg.textContent = '读取模型准备状态失败：' + ((e as Error).message || String(e));
  }
}

function renderModelSetupStatus(data: SetupStatusData): void {
  const sel = document.getElementById('setupSourceSelect') as HTMLSelectElement | null;
  if (sel && data.download_source) sel.value = data.download_source;

  const task = data.task || { state: 'idle' };
  const busy = task.state === 'downloading' || task.state === 'verifying';
  const activeRow = document.getElementById('setupActiveTaskRow');
  if (activeRow) activeRow.hidden = !busy;
  if (busy) {
    const title = document.getElementById('setupActiveTaskTitle');
    const bar = document.getElementById('setupActiveProgressBar') as HTMLElement | null;
    const detail = document.getElementById('setupActiveTaskDetail');
    if (title) title.textContent = task.state === 'verifying' ? '校验模型文件中…' : '正在下载模型…';
    if (bar) bar.style.width = String(task.percent || 0) + '%';
    if (detail) {
      detail.textContent = `${task.current_file || ''} · ${task.done_files || 0}/${task.total_files || 0} 个文件 · `
        + `${fmtSetupBytes(task.downloaded_bytes)} / ${fmtSetupBytes(task.total_bytes)}（${task.percent || 0}%）`;
    }
  }

  const llamaEl = document.getElementById('setupLlamaStatus');
  const pyVer = (data.runtime && data.runtime.python_version) || '';
  if (llamaEl) {
    if (data.runtime && data.runtime.llama_cpp_available) {
      llamaEl.textContent = `已安装 llama-cpp-python（Python ${pyVer}）· 本地翻译/本地重描述可运行`;
      llamaEl.className = 'settings-row-desc text-success';
    } else {
      llamaEl.textContent = `未安装 llama-cpp-python（Python ${pyVer}）· 请按下方命令安装后再用本地模型`;
      llamaEl.className = 'settings-row-desc text-warning';
    }
  }

  const sim = data.similarity_env || {};
  const simBtn = document.getElementById('btnSetupSimilarityEnv') as HTMLButtonElement | null;
  const simLog = document.getElementById('setupSimEnvLog');
  if (simBtn) {
    simBtn.disabled = !!sim.running;
    simBtn.textContent = sim.running ? '正在配置相似度环境…' : '一键配置相似度独立环境';
  }
  if (simLog) {
    simLog.hidden = !sim.log_tail;
    simLog.textContent = (sim.log_tail || '')
      + (!sim.running && sim.exit_code !== null && sim.exit_code !== undefined
         ? `\n[退出码 ${sim.exit_code}]` : '');
  }

  // 同步自定义路径输入框（仅当用户未在编辑时才覆盖，避免打字被轮询冲掉）
  const syncInput = (id: string, val: string): void => {
    const el = document.getElementById(id) as HTMLInputElement | null;
    if (el && document.activeElement !== el) el.value = val;
  };
  const cfg = (state as { config?: Record<string, unknown> }).config || {};
  syncInput('setupLocalmtModelInput', String(cfg.localmt_model || ''));
  syncInput('setupLocalmtVramInput', cfg.localmt_min_free_vram_gb === undefined || cfg.localmt_min_free_vram_gb === null
    ? '' : String(cfg.localmt_min_free_vram_gb));
  syncInput('setupRecaptionModelInput', String(cfg.recaption_model_path || ''));
  syncInput('setupRecaptionMmprojInput', String(cfg.recaption_mmproj_path || ''));
  const hSel = document.getElementById('setupRecaptionHandlerSelect') as HTMLSelectElement | null;
  if (hSel && document.activeElement !== hSel) {
    hSel.value = String(cfg.recaption_chat_handler || 'qwen35');
  }

  const box = document.getElementById('setupPresetGroups');
  if (!box) return;
  box.textContent = '';
  const groups: Array<{ key: string; title: string; desc: string }> = [
    { key: 'localmt', title: '本地翻译预设', desc: '1.8B 适合 4–6 GB 空闲显存机器（低显存推荐）；7B 翻译质量更好但占显存高。' },
    { key: 'recaption', title: '本地重描述预设', desc: 'ToriiGate 本地看图写散文草稿，Q4 比 Q5 省约 0.6 GB 显存。' },
    { key: 'similarity', title: '图像相似度预设', desc: '相似度为可选功能，还需要上方的相似度独立 Python 环境。' },
  ];
  for (const g of groups) {
    const head = document.createElement('div');
    head.className = 'settings-group-head';
    head.style.marginTop = '14px';
    const h = document.createElement('h6');
    h.textContent = g.title;
    const p = document.createElement('p');
    p.textContent = g.desc;
    head.append(h, p);
    box.append(head);
    for (const item of (data.items || []).filter((it) => it.group === g.key)) {
      box.append(renderSetupPresetCard(item, task));
    }
  }
}

function renderSetupPresetCard(item: SetupPresetItem, task: SetupTaskInfo): HTMLDivElement {
  const card = document.createElement('div');
  card.className = 'settings-row setup-preset-card';
  card.dataset.setupItem = item.id;

  const main = document.createElement('div');
  main.className = 'settings-row-main';
  const title = document.createElement('p');
  title.className = 'settings-row-title';
  title.textContent = item.name + (item.recommended ? ' ★' : '');
  const tagline = document.createElement('p');
  tagline.className = 'settings-row-desc';
  tagline.textContent = item.tagline;
  const statusEl = document.createElement('p');
  statusEl.className = 'settings-row-desc ' + (item.installed ? 'text-success' : '');
  statusEl.textContent = item.installed ? `✓ 已就位 · ${fmtSetupBytes(item.total_bytes)}`
    : (item.partial ? '部分文件已下载，可断点续传' : '尚未下载');
  main.append(title, tagline, statusEl);

  if (item.paths.length) {
    const pEl = document.createElement('div');
    pEl.className = 'settings-row-desc mono';
    pEl.style.fontSize = '11px';
    pEl.style.wordBreak = 'break-all';
    pEl.textContent = item.paths.join(' ；');
    main.append(pEl);
  }
  if (item.note) {
    const n = document.createElement('p');
    n.className = 'settings-row-desc';
    n.textContent = item.note;
    main.append(n);
  }
  if (task.state === 'error' && task.item === item.id && task.error) {
    const err = document.createElement('p');
    err.className = 'settings-row-desc text-danger';
    err.textContent = '上次失败：' + task.error;
    main.append(err);
  }

  const ctl = document.createElement('div');
  ctl.className = 'settings-row-ctl';
  ctl.style.display = 'flex';
  ctl.style.flexDirection = 'column';
  ctl.style.gap = '6px';
  const isCurrentBusy = (task.state === 'downloading' || task.state === 'verifying') && task.item === item.id;
  const dlBtn = document.createElement('button');
  dlBtn.type = 'button';
  dlBtn.className = 'btn btn-sm btn-primary';
  dlBtn.textContent = item.installed ? '重新校验下载' : (item.partial ? '继续下载' : '下载');
  dlBtn.disabled = isCurrentBusy || item.installed;
  dlBtn.addEventListener('click', () => { void startPresetDownload(item.id); });
  ctl.append(dlBtn);

  if (!item.installed) {
    const owLabel = document.createElement('label');
    owLabel.className = 'settings-row-desc';
    owLabel.style.fontSize = '11px';
    const cb = document.createElement('input');
    cb.type = 'checkbox';
    cb.dataset.overwriteFor = item.id;
    cb.style.marginRight = '4px';
    owLabel.append(cb, document.createTextNode('覆盖同名不符文件'));
    ctl.append(owLabel);
  }

  if (item.installed && item.group !== 'similarity') {
    const useBtn = document.createElement('button');
    useBtn.type = 'button';
    useBtn.className = 'btn btn-sm btn-outline-success';
    useBtn.textContent = item.group === 'localmt' ? '设为当前翻译模型' : '设为当前重描述模型';
    useBtn.addEventListener('click', () => { void applyPresetPaths(item); });
    ctl.append(useBtn);
  }

  card.append(main, ctl);
  return card;
}

async function startPresetDownload(itemId: string): Promise<void> {
  const cb = document.querySelector(`input[data-overwrite-for="${itemId}"]`) as HTMLInputElement | null;
  const overwrite = !!(cb && cb.checked);
  try {
    await api('/setup/download', {
      method: 'POST',
      body: JSON.stringify({ item: itemId, overwrite }),
    });
    toast('已开始后台下载模型', 'success');
    await refreshModelSetupStatus();
  } catch (e) {
    toast('启动下载失败：' + ((e as Error).message || String(e)), 'danger');
    await refreshModelSetupStatus();
  }
}

async function applyPresetPaths(item: SetupPresetItem): Promise<void> {
  try {
    let body: Record<string, unknown>;
    if (item.group === 'localmt') {
      body = { localmt_model: item.paths[0], translate_engine: 'local' };
    } else if (item.group === 'recaption') {
      body = { recaption_model_path: item.paths[0] || '',
               recaption_mmproj_path: item.paths[1] || '',
               recaption_chat_handler: 'qwen35',
               recaption_backend: 'local' };
    } else {
      return;
    }
    const out = await api<{ config?: Record<string, unknown> }>('/config', {
      method: 'POST', body: JSON.stringify(body),
    });
    if (out.config) {
      const st = state as { config?: Record<string, unknown> };
      st.config = Object.assign({}, st.config || {}, out.config);
    }
    if (item.group === 'localmt') {
      toast('已设为当前本地翻译模型（本地引擎已启用）', 'success');
      if (out.config) applyEngineFields(out.config);
    } else {
      toast('已设为当前本地重描述模型', 'success');
    }
    if (typeof refreshEnvCheck === 'function') await refreshEnvCheck();
  } catch (e) {
    toast('切换模型失败：' + ((e as Error).message || String(e)), 'danger');
  }
}

async function copyTextFromInput(id: string, btn: HTMLButtonElement): Promise<void> {
  const el = document.getElementById(id) as HTMLInputElement | null;
  if (!el) return;
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(el.value);
    } else {
      el.select();
      document.execCommand('copy');
    }
    const orig = btn.textContent;
    btn.textContent = '已复制';
    setTimeout(() => { btn.textContent = orig; }, 1500);
  } catch {
    toast('复制失败，请手动选中命令复制', 'warning');
  }
}

function wireModelSetupPanel(): void {
  if (!document.getElementById('setupPresetGroups')) return;
  const srcApply = document.getElementById('btnSetupApplySource') as HTMLButtonElement | null;
  if (srcApply) {
    srcApply.onclick = async () => {
      const sel = document.getElementById('setupSourceSelect') as HTMLSelectElement | null;
      if (!sel) return;
      try {
        await api('/config', { method: 'POST', body: JSON.stringify({ download_source: sel.value }) });
        toast('下载源已保存', 'success');
      } catch (e) {
        toast('保存下载源失败：' + ((e as Error).message || String(e)), 'danger');
      }
    };
  }
  const probeBtn = document.getElementById('btnSetupProbeSource') as HTMLButtonElement | null;
  if (probeBtn) {
    probeBtn.onclick = async () => {
      const msg = document.getElementById('setupSourceMsg');
      const sel = document.getElementById('setupSourceSelect') as HTMLSelectElement | null;
      probeBtn.disabled = true;
      if (msg) msg.textContent = '正在测试下载源连通性…';
      try {
        const out = await api<{ reachable?: boolean; latency_ms?: number; error?: string }>(
          '/setup/probe-source',
          { method: 'POST', body: JSON.stringify({ item: 'localmt_1_8b_q4', source: sel ? sel.value : '' }) });
        if (msg) {
          msg.textContent = out.reachable
            ? `✓ 连通正常（约 ${out.latency_ms} ms）`
            : `✕ 不可用：${out.error || '无法连接'}`;
          msg.className = 'settings-row-desc ' + (out.reachable ? 'text-success' : 'text-danger');
        }
      } catch (e) {
        if (msg) msg.textContent = '探测失败：' + ((e as Error).message || String(e));
      } finally {
        probeBtn.disabled = false;
      }
    };
  }

  const cancelBtn = document.getElementById('btnSetupCancelActive') as HTMLButtonElement | null;
  if (cancelBtn) {
    cancelBtn.onclick = async () => {
      const id = setupLastData && setupLastData.task && setupLastData.task.item;
      if (!id) return;
      await api('/setup/cancel', { method: 'POST', body: JSON.stringify({ item: id }) });
      toast('已请求取消，已下载的部分会保留以便下次续传', 'info');
      await refreshModelSetupStatus();
    };
  }

  const saveLocalmt = async (withEngine: boolean): Promise<void> => {
    const path = (document.getElementById('setupLocalmtModelInput') as HTMLInputElement).value.trim();
    const rawVram = (document.getElementById('setupLocalmtVramInput') as HTMLInputElement).value.trim();
    const body: Record<string, unknown> = { localmt_model: path };
    if (rawVram !== '') body.localmt_min_free_vram_gb = parseFloat(rawVram);
    if (withEngine) body.translate_engine = 'local';
    try {
      const out = await api<{ config?: Record<string, unknown> }>('/config', {
        method: 'POST', body: JSON.stringify(body),
      });
      if (out.config) {
        const st = state as { config?: Record<string, unknown> };
        st.config = Object.assign({}, st.config || {}, out.config);
        applyEngineFields(out.config);
      }
      toast('本地翻译模型设置已保存', 'success');
      await refreshModelSetupStatus();
    } catch (e) {
      toast('保存失败：' + ((e as Error).message || String(e)), 'danger');
    }
  };
  const b1 = document.getElementById('btnSetupApplyLocalmtCustom') as HTMLButtonElement | null;
  if (b1) b1.onclick = () => { void saveLocalmt(false); };
  const b2 = document.getElementById('btnSetupUseLocalmtCustomAndEngine') as HTMLButtonElement | null;
  if (b2) b2.onclick = () => { void saveLocalmt(true); };

  const bRecap = document.getElementById('btnSetupApplyRecaptionCustom') as HTMLButtonElement | null;
  if (bRecap) {
    bRecap.onclick = async () => {
      const body = {
        recaption_model_path: (document.getElementById('setupRecaptionModelInput') as HTMLInputElement).value.trim(),
        recaption_mmproj_path: (document.getElementById('setupRecaptionMmprojInput') as HTMLInputElement).value.trim(),
        recaption_chat_handler: (document.getElementById('setupRecaptionHandlerSelect') as HTMLSelectElement).value,
      };
      try {
        await api('/config', { method: 'POST', body: JSON.stringify(body) });
        const st = state as { config?: Record<string, unknown> };
        st.config = Object.assign({}, st.config || {}, body);
        toast('重描述模型设置已保存', 'success');
        await refreshModelSetupStatus();
      } catch (e) {
        toast('保存失败：' + ((e as Error).message || String(e)), 'danger');
      }
    };
  }

  const copyLlama = document.getElementById('btnCopyLlamaCmd') as HTMLButtonElement | null;
  if (copyLlama) copyLlama.onclick = () => { void copyTextFromInput('setupLlamaPipCmd', copyLlama); };
  const copyOllama = document.getElementById('btnCopyOllamaCmd') as HTMLButtonElement | null;
  if (copyOllama) copyOllama.onclick = () => { void copyTextFromInput('setupOllamaCmd', copyOllama); };

  const simEnvBtn = document.getElementById('btnSetupSimilarityEnv') as HTMLButtonElement | null;
  if (simEnvBtn) {
    simEnvBtn.onclick = async () => {
      try {
        await api('/setup/similarity-env', { method: 'POST', body: '{}' });
        toast('已开始配置相似度独立环境（不影响 ComfyUI 主环境）', 'info');
        await refreshModelSetupStatus();
      } catch (e) {
        toast('启动失败：' + ((e as Error).message || String(e)), 'danger');
      }
    };
  }

  const recheckEnvBtn = document.getElementById('btnSetupRecheckEnv') as HTMLButtonElement | null;
  if (recheckEnvBtn) {
    recheckEnvBtn.onclick = () => {
      selectSettingsTab('env');
      void refreshEnvCheck();
    };
  }

  const nav = document.getElementById('settingsNav');
  if (nav) {
    const item = nav.querySelector('.settings-nav-item[data-tab="setup"]');
    if (item) item.addEventListener('click', () => { void refreshModelSetupStatus(); });
  }
}
