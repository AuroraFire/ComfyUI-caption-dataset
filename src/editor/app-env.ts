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
