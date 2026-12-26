'use strict';

/* ===================================================================
   桌面文件智能归档管家 · 前端逻辑（原生 JS，无任何外网依赖）
   通过 window.pywebview.api 与 Python 后端通信。
   =================================================================== */

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

const state = {
  settings: {},
  rules: [],
  stats: null,
  folders: [],
  files: [],
  folder: '',
  folderId: null,
  mode: '', // 'ai' | 'local' | ''
  batches: [],
  editingRuleId: null,
  lastSkipped: {},
  lastBatchId: null,     // 最近一次归档批次，用于归档页的即时撤回条
  lastBatchMoved: 0,
  rollbackBusy: false,   // 撤回归档期间防止重复提交
  learnSuggestions: [],  // 本次归档产生的“偏好自学习”候选规则
};

/* ---------------- 基础工具 ---------------- */
function esc(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g, (c) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
  ));
}
function apiReady() { return window.pywebview && window.pywebview.api; }
function call(name, ...args) {
  return new Promise((resolve, reject) => {
    const api = apiReady();
    if (!api || typeof api[name] !== 'function') {
      reject(new Error('后端尚未就绪，请稍候再试'));
      return;
    }
    try {
      Promise.resolve(api[name](...args)).then(resolve).catch(reject);
    } catch (e) { reject(e); }
  });
}
function baseName(p) { return String(p || '').split(/[\\/]/).pop(); }
function isLocalUrl(u) { return /localhost|127\.0\.0\.1|0\.0\.0\.0/i.test(u || ''); }

/* ---------------- Toast ---------------- */
function toast(msg, type = 'success', ms = 2800) {
  const icons = { success: 'i-check', error: 'i-close', warn: 'i-alert', info: 'i-info' };
  const el = document.createElement('div');
  el.className = 'toast ' + type;
  el.innerHTML = `<svg><use href="#${icons[type] || 'i-check'}"></use></svg><span></span>`;
  el.querySelector('span').textContent = msg;
  $('#toast').appendChild(el);
  setTimeout(() => {
    el.classList.add('out');
    setTimeout(() => el.remove(), 260);
  }, ms);
}

/* ---------------- 未捕获异常兜底 ---------------- */
window.addEventListener('error', (event) => {
  const msg = event && event.message ? event.message : '未知脚本错误';
  try { toast('界面发生异常：' + msg, 'error', 5000); } catch (_) { /* 忽略 */ }
});
window.addEventListener('unhandledrejection', (event) => {
  const reason = event && event.reason;
  const msg = reason && reason.message ? reason.message : String(reason || '未知错误');
  try { toast('异步操作失败：' + msg, 'error', 5000); } catch (_) { /* 忽略 */ }
});

/* ---------------- Loading ---------------- */
let loadingCount = 0;
function showLoading(text) {
  loadingCount++;
  $('#loadingText').textContent = text || '处理中…';
  $('#loading').classList.remove('hidden');
}
function hideLoading() {
  loadingCount = Math.max(0, loadingCount - 1);
  if (loadingCount === 0) $('#loading').classList.add('hidden');
}

/* ---------------- 模态框 ---------------- */
function openModal(title, html, buttons) {
  $('#modalTitle').textContent = title;
  $('#modalBody').innerHTML = html;
  const foot = $('#modalFoot');
  foot.innerHTML = '';
  (buttons || []).forEach((b) => {
    const btn = document.createElement('button');
    btn.className = 'btn ' + (b.cls || 'ghost');
    btn.textContent = b.text;
    btn.addEventListener('click', b.onClick);
    foot.appendChild(btn);
  });
  $('#modal').classList.remove('hidden');
}
function closeModal() {
  $('#modal').classList.add('hidden');
  state.learnSuggestions = [];
}

/* ---------------- 页面切换 ---------------- */
const PAGE_META = {
  archive: ['智能归档', '扫描文件夹，AI 帮你把文件归置得井井有条'],
  history: ['历史与统计', '查看归档批次、分类分布与已归档文件'],
  settings: ['规则与设置', '配置自定义规则与 AI 接口'],
};
function showPage(name) {
  $$('.nav-item').forEach((b) => b.classList.toggle('active', b.dataset.page === name));
  $$('.page').forEach((p) => p.classList.toggle('active', p.id === 'page-' + name));
  const m = PAGE_META[name] || PAGE_META.archive;
  $('#pageTitle').textContent = m[0];
  $('#pageSub').textContent = m[1];
  if (name === 'history') loadHistory();
  if (name === 'settings') renderSettings();
}

/* ---------------- 初始化 ---------------- */
let booted = false;
let booting = false;
let eventsBound = false;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
function debounce(fn, wait) {
  let timer = null;
  return (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), wait);
  };
}

function applyBootstrap(res) {
  state.settings = res.settings || {};
  state.rules = res.rules || [];
  state.stats = res.stats || null;
  state.folders = res.folders || [];
  renderAiStatus();
  renderSettings();
  renderRecentDirs();
  if (res.data_dir) {
    const dirHint = $('#dataDirHint');
    dirHint.textContent = '数据库位置：' + res.data_dir;
    dirHint.title = res.data_dir;
  }
}

/* pywebview 注入 window.pywebview 的时机不确定（尤其打包后首帧更慢），
   因此这里做「等待 + 重试」，避免只尝试一次就把状态锁死在「检测中…」。 */
async function init() {
  if (booted || booting) return;
  booting = true;
  if (!eventsBound) { bindEvents(); eventsBound = true; }
  let lastErr = null;
  try {
    for (let i = 0; i < 60; i++) {
      if (apiReady() && window.pywebview.api.get_bootstrap) {
        try {
          const res = await call('get_bootstrap');
          if (res && res.ok) {
            applyBootstrap(res);
            booted = true;
            return;
          }
          lastErr = new Error((res && res.error) || '后端返回异常');
        } catch (e) {
          lastErr = e;
        }
      } else {
        lastErr = new Error('等待后端连接…');
      }
      await sleep(250);
    }
    const txt = document.querySelector('#aiStatus .txt');
    if (txt) txt.textContent = '后端连接失败';
    document.querySelector('#aiStatus').classList.remove('ok');
    document.querySelector('#aiStatus').classList.add('warn');
    toast('初始化失败：' + (lastErr ? lastErr.message : '未知错误') +
      '（请把 data/app.log 发给开发者）', 'error', 8000);
  } finally {
    booting = false;
  }
}

/* ---------------- 事件绑定 ---------------- */
function bindEvents() {
  $$('.nav-item').forEach((btn) => btn.addEventListener('click', () => showPage(btn.dataset.page)));

  // 归档页
  $('#btnPickStart').addEventListener('click', pickFolder);
  $('#btnPickOther').addEventListener('click', pickFolder);
  $('#btnSampleStart').addEventListener('click', genSample);
  $('#btnGenSample').addEventListener('click', genSample);
  $('#btnOpenDataDir').addEventListener('click', openDataDir);
  $('#recentList').addEventListener('click', (e) => {
    const chip = e.target.closest('[data-path]');
    if (!chip) return;
    $('#chkRecursive').checked = false;
    loadFolder(chip.dataset.path);
  });
  $('#btnRescan').addEventListener('click', () => state.folder && loadFolder(state.folder));
  $('#btnAnalyze').addEventListener('click', () => runAnalyze());
  $('#btnFallback').addEventListener('click', () => doLocal());
  $('#btnLocal').addEventListener('click', () => doLocal());
  $('#btnExecute').addEventListener('click', executeArchive);
  $('#btnUndoLast').addEventListener('click', onUndoLastClick);
  $('#chkRecursive').addEventListener('change', () => state.folder && loadFolder(state.folder));
  $('#chkAll').addEventListener('change', (e) => {
    state.files.forEach((f) => { f.selected = e.target.checked; });
    renderFiles();
  });

  // 自然语言指令：快捷指令胶囊一键填入 / 再点一次取消
  $('#agentChips').addEventListener('click', (e) => {
    const chip = e.target.closest('[data-cmd]');
    if (!chip) return;
    const input = $('#agentInput');
    const cmd = chip.dataset.cmd || '';
    input.value = input.value.trim() === cmd ? '' : cmd;
    input.focus();
  });
  // Ctrl + Enter 直接触发一次 AI 分析
  $('#agentInput').addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); runAnalyze(); }
  });

  // 文件表格事件委托
  $('#fileTbody').addEventListener('change', (e) => {
    if (e.target.classList.contains('row-check')) {
      const idx = Number(e.target.dataset.idx);
      state.files[idx].selected = e.target.checked;
      updateSelection();
    }
  });
  $('#fileTbody').addEventListener('input', (e) => {
    if (e.target.classList.contains('cell-input')) {
      const idx = Number(e.target.dataset.idx);
      state.files[idx][e.target.dataset.field] = e.target.value;
      updateRowFlag(idx);
    }
  });

  // 历史页
  $('#btnRefreshHistory').addEventListener('click', loadHistory);
  $('#btnSearch').addEventListener('click', () => doSearch(false));
  $('#searchInput').addEventListener('keydown', (e) => { if (e.key === 'Enter') doSearch(false); });
  $('#searchInput').addEventListener('input', debounce(() => doSearch(true), 260));
  $('#chartCats').addEventListener('click', onCatClick);
  $('#batchTbody').addEventListener('click', onBatchAction);
  $('#searchResults').addEventListener('click', onSearchAction);

  // 设置页
  $('#ruleForm').addEventListener('submit', submitRule);
  $('#btnRuleCancel').addEventListener('click', cancelRuleEdit);
  $('#ruleList').addEventListener('change', onRuleToggle);
  $('#ruleList').addEventListener('click', onRuleListClick);
  $('#folderList').addEventListener('click', onFolderAction);
  $('#btnSaveAI').addEventListener('click', saveAI);
  $('#btnTest').addEventListener('click', testConnection);
  $('#btnSaveGeneral').addEventListener('click', saveGeneral);
  $('#chkSkipEmpty').addEventListener('change', saveGeneral);
  $('#chkAutoRename').addEventListener('change', saveGeneral);
  $('#chkVision').addEventListener('change', toggleVisionInput);
  $('#btnToggleKey').addEventListener('click', () => {
    const input = $('#setApiKey');
    input.type = input.type === 'password' ? 'text' : 'password';
    $('#btnToggleKey').textContent = input.type === 'password' ? '显示' : '隐藏';
  });

  // 模态框
  $('#modalClose').addEventListener('click', closeModal);
  $('#modalBody').addEventListener('click', onDetailAction);
  $('#modalBody').addEventListener('click', onLearnAction);
  $('#modal').addEventListener('click', (e) => { if (e.target.id === 'modal') closeModal(); });
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeModal(); });
}

/* ===================================================================
   归档页
   =================================================================== */
async function pickFolder() {
  showLoading('请在系统对话框中选择文件夹…');
  try {
    const res = await call('choose_folder');
    if (res && res.ok && res.path) await loadFolder(res.path);
  } catch (e) {
    toast('选择文件夹失败：' + e.message, 'error');
  } finally {
    hideLoading();
  }
}

async function loadFolder(path) {
  if (!path) return;
  showLoading('正在扫描目录…');
  try {
    const recursive = $('#chkRecursive').checked;
    const res = await call('scan', path, recursive);
    if (!res.ok) { toast(res.error || '扫描失败', 'error'); return; }

    state.folder = res.folder;
    state.folderId = res.folder_id;
    state.mode = '';
    state.lastSkipped = res.skipped || {};
    hidePlan();
    hideBanner();
    state.files = (res.files || []).map((f) => ({
      ...f,
      selected: true,
      target_folder: '',
      new_filename: f.name,
      reason: '',
      is_duplicate: false,
      duplicate_group: '',
      ignored: false,
      action: 'move',
      vision: !!f.vision,
      vision_ok: false,
      thumb: f.thumb || '',
      ai_original_folder: '',  // AI 最初建议的目录，用于检测人工纠偏
      matched_rule: false,     // 是否命中自定义规则
    }));

    showWorkspace();
    renderFolderMeta(state.lastSkipped);
    await refreshFoldersQuiet();
    if (state.files.length === 0) {
      showScanEmpty();
      toast('该目录没有需要整理的文件', 'info');
    } else {
      $('#scanEmpty').classList.add('hidden');
      $('#fileTableWrap').classList.remove('hidden');
      renderFiles();
      updateSelection();
      toast(`扫描完成：发现 ${state.files.length} 个待整理文件`, 'success');
      await runAnalyze();
    }
  } catch (e) {
    toast('扫描失败：' + e.message, 'error');
  } finally {
    hideLoading();
  }
}

function showWorkspace() {
  $('#archiveEmpty').classList.add('hidden');
  $('#archiveWorkspace').classList.remove('hidden');
  $('#folderPath').textContent = state.folder;
  $('#folderPath').title = state.folder;
}
function renderFolderMeta(skipped) {
  const parts = [`${state.files.length} 个待整理文件`];
  if (skipped.hidden) parts.push(`隐藏 ${skipped.hidden}`);
  if (skipped.ignored) parts.push(`忽略后缀 ${skipped.ignored}`);
  if (skipped.too_large) parts.push(`超大跳过 ${skipped.too_large}`);
  if (skipped.unreadable) parts.push(`无法读取 ${skipped.unreadable}`);
  const time = new Date().toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' });
  $('#folderMeta').textContent = parts.join(' · ') + ` · 扫描于 ${time}`;
  $('#scanInfo').textContent = '';
}
function showScanEmpty() {
  $('#fileTableWrap').classList.add('hidden');
  $('#scanEmpty').classList.remove('hidden');
}

function renderFiles() {
  const tbody = $('#fileTbody');
  tbody.innerHTML = state.files.map((f, i) => {
    const thumb = f.thumb ? `<img class="row-thumb" src="${f.thumb}" alt="" />` : '';
    return `<tr data-idx="${i}" class="${f.failed ? 'row-failed ' : ''}${f.ignored ? 'ignored' : ''}">
      <td class="col-check"><input type="checkbox" class="row-check" data-idx="${i}" ${f.selected ? 'checked' : ''}></td>
      <td class="col-name"><div class="fname-wrap">${thumb}<div class="fname">${esc(f.name)}</div></div><div class="fmeta">${esc(f.size_text)} · ${esc(f.mtime)}</div></td>
      <td><input class="cell-input" data-idx="${i}" data-field="target_folder" value="${esc(f.target_folder || '')}" placeholder="${f.ignored ? '—' : '待人工确认'}"></td>
      <td><input class="cell-input" data-idx="${i}" data-field="new_filename" value="${esc(f.new_filename || f.name)}"></td>
      <td class="col-reason">${f.failed ? `<div class="fail-reason">${esc(f.failed_msg || '移动失败')}</div>` : ''}${esc(f.reason || '—')}</td>
      <td class="col-flag">${rowFlags(f)}</td>
    </tr>`;
  }).join('');
  $('#totalCount').textContent = state.files.length;
}

/* 生成一行内的所有标记（重复 / 视觉识别 / 指令跳过 / 分类状态） */
function rowFlags(f) {
  const ruleHit = f.matched_rule ? '<span class="flag rulehit" title="命中你的自定义规则">规则命中</span>' : '';
  const dup = f.is_duplicate ? `<span class="flag dup" title="${esc(f.duplicate_group || '')}">重复/多版本</span>` : '';
  const vision = f.vision_ok ? '<span class="flag vision">视觉识别</span>' : '';
  const ignored = f.ignored ? '<span class="flag ignore">指令跳过</span>' : '';
  const failed = f.failed ? `<span class="flag fail" title="${esc(f.failed_msg || '')}">移动失败</span>` : '';
  const todo = !f.target_folder || f.target_folder === '待人工确认';
  const stateFlag = (ignored || f.failed) ? '' : (todo ? '<span class="flag todo">待确认</span>' : '<span class="flag ok">已分类</span>');
  return ruleHit + dup + vision + ignored + failed + stateFlag;
}

function updateRowFlag(idx) {
  const f = state.files[idx];
  const row = $(`#fileTbody tr[data-idx="${idx}"]`);
  if (!row) return;
  row.querySelector('.col-flag').innerHTML = rowFlags(f);
}

function updateSelection() {
  const n = state.files.filter((f) => f.selected).length;
  $('#selCount').textContent = n;
  $('#btnExecute').disabled = n === 0;
  $('#chkAll').checked = state.files.length > 0 && n === state.files.length;
  $('#chkAll').indeterminate = n > 0 && n < state.files.length;
}

async function runAnalyze() {
  if (!state.files.length) return;
  const s = state.settings;
  const instruction = ($('#agentInput') && $('#agentInput').value.trim()) || '';
  hidePlan();
  const configured = s.api_base_url && (s.api_key || isLocalUrl(s.api_base_url));
  if (!configured) {
    await doLocal(instruction
      ? '未检测到 AI 接口配置，已忽略自定义指令并改用本地规则生成建议。'
      : '未检测到 AI 接口配置，已自动使用本地规则生成建议。');
    return;
  }
  showLoading(instruction ? 'AI 正在理解指令并分析文件…' : 'AI 正在分析文件内容…');
  try {
    const payload = state.files.map((f) => ({
      file_id: f.file_id, name: f.name, ext: f.ext,
      size_text: f.size_text, mtime: f.mtime, summary: f.summary || '',
      // 图片视觉识别需要真实路径，由后端按需读取并压缩
      path: f.path,
    }));
    const res = await call('analyze', state.folder, state.folderId, payload, instruction);
    if (res && res.ok) {
      applyItems(res.items || [], 'ai');
      state.mode = 'ai';
      renderPlan(res, instruction);
      renderFiles();
      updateSelection();
      hideBanner();
      if (res.warning) showBanner(res.warning, !!res.can_fallback);
      const visionCount = (res.items || []).filter((i) => i.vision).length;
      let msg = `AI 已生成 ${(res.items || []).length} 条归档建议`;
      if (res.vision_used) msg += `（含 ${visionCount} 张图片视觉识别）`;
      const failed = (res.vision_failed || []).length;
      if (failed) msg += `，${failed} 张图片识别失败已标记待人工确认`;
      toast(msg, failed ? 'warn' : 'success', failed ? 4000 : 2800);
    } else {
      state.mode = 'none';
      showBanner((res && res.error) || 'AI 分析失败', true);
      toast(instruction
        ? '自定义指令解析失败，已保留扫描列表，可点击横幅降级为本地规则整理'
        : 'AI 分析失败，可点击横幅按钮降级为本地规则整理', 'error', 3800);
    }
  } catch (e) {
    state.mode = 'none';
    showBanner('AI 服务连接失败：' + e.message, true);
    toast('AI 服务连接失败，已保留扫描列表', 'error');
  } finally {
    hideLoading();
  }
}

/* ---------------- AI 执行计划卡片 ---------------- */
function hidePlan() {
  const card = $('#planCard');
  if (card) card.classList.add('hidden');
}

function renderPlan(res, instruction) {
  const card = $('#planCard');
  if (!card) return;
  if (!instruction) { card.classList.add('hidden'); return; }  // 未填写指令不显示计划卡

  const items = res.items || [];
  const skipped = items.filter((i) => i.action === 'ignore');
  const summary = (res.plan_summary || '').trim() || '（模型未返回策略摘要，请结合下方理由人工核对）';

  $('#planSummary').innerHTML = `<span class="plan-label">策略摘要</span>${esc(summary)}`;
  $('#planCount').textContent = `本次指令排除 ${skipped.length} 个文件`;

  if (skipped.length) {
    const rows = skipped.map((it) => {
      const f = state.files.find((x) => x.file_id === it.file_id) || {};
      return `<li><b>${esc(f.name || it.file_id)}</b><span>${esc(it.reason || '按指令本次跳过')}</span></li>`;
    }).join('');
    $('#planSkipped').innerHTML =
      `<details><summary>展开查看被跳过的文件与原因（${skipped.length}）</summary><ul>${rows}</ul></details>`;
  } else {
    $('#planSkipped').innerHTML = '<div class="plan-empty">没有文件被指令排除，全部进入归档建议。</div>';
  }
  card.classList.remove('hidden');
}

async function doLocal(reasonText) {
  if (!state.files.length) return;
  showLoading('正在按本地规则生成建议…');
  try {
    hidePlan();  // 本地规则不产生 Agent 计划
    const payload = state.files.map((f) => ({ file_id: f.file_id, name: f.name, ext: f.ext }));
    const res = await call('local_analyze', payload, state.folder);
    if (res && res.ok) {
      applyItems(res.items || [], 'local');
      state.mode = 'local';
      renderFiles();
      updateSelection();
      if (reasonText) showBanner(reasonText, false); else hideBanner();
      toast('已按本地规则生成归档建议', 'success');
    } else {
      toast((res && res.error) || '本地规则生成失败', 'error');
    }
  } catch (e) {
    toast('本地规则生成失败：' + e.message, 'error');
  } finally {
    hideLoading();
  }
}

function applyItems(items, mode) {
  const map = {};
  (items || []).forEach((it) => { map[it.file_id] = it; });
  state.files.forEach((f) => {
    const it = map[f.file_id];
    if (it) {
      f.action = it.action || 'move';
      f.ignored = it.action === 'ignore';
      f.target_folder = it.target_folder || '待人工确认';
      f.new_filename = it.new_filename || f.name;
      f.reason = it.reason || '';
      f.ai_original_folder = it.target_folder || '待人工确认';
      f.matched_rule = !!it.matched_rule;
      f.is_duplicate = !!it.is_duplicate;
      f.duplicate_group = it.duplicate_group || '';
      f.vision_ok = !!it.vision_ok;
      if (it.vision) f.vision = true;
      f.selected = !f.ignored;  // 被指令跳过的文件默认不勾选
    } else if (mode === 'ai') {
      f.target_folder = '待人工确认';
      f.ai_original_folder = '待人工确认';
      f.matched_rule = false;
      f.reason = 'AI 未返回该文件建议';
      f.is_duplicate = false;
    } else {
      f.ignored = false;
      f.action = 'move';
      f.matched_rule = false;
    }
  });
}

function showBanner(msg, canFallback) {
  $('#aiBannerText').textContent = msg;
  $('#aiBanner').classList.remove('hidden');
  $('#btnFallback').classList.toggle('hidden', !canFallback);
}
function hideBanner() { $('#aiBanner').classList.add('hidden'); }

/* 归档成功后的即时撤回条：记录最近批次，用户无需切到历史页 */
function showUndoBanner(batchId, count) {
  const n = Number(count || 0);
  if (!batchId || n <= 0) { hideUndoBanner(); return; }
  state.lastBatchId = Number(batchId);
  state.lastBatchMoved = n;
  $('#undoBannerText').innerHTML =
    `本次归档批次 <b>#${Number(batchId)}</b> 已移动 <b>${n}</b> 个文件，可直接撤回并恢复原位置。`;
  $('#undoBanner').classList.remove('hidden');
  $('#btnUndoLast').disabled = !!state.rollbackBusy;
}
function hideUndoBanner() { $('#undoBanner').classList.add('hidden'); }

/* 撤回执行期间禁用所有可见入口，避免连点导致重复移动 */
function setRollbackBusy(busy) {
  state.rollbackBusy = !!busy;
  const main = $('#btnUndoLast');
  if (main) main.disabled = !!busy;
  $$('#batchTbody [data-act="rollback"]').forEach((b) => { b.disabled = !!busy; });
  $$('#modalBody [data-op-rollback]').forEach((b) => { b.disabled = !!busy; });
}

function executeArchive() {
  const selected = state.files.filter((f) => f.selected);
  if (!selected.length) { toast('请至少勾选一个文件', 'warn'); return; }
  const pending = selected.filter((f) => !f.target_folder || f.target_folder === '待人工确认').length;
  let html = `<p>即将把 <b>${selected.length}</b> 个文件移动到建议目录，并在数据库中记录本次批次，支持一键撤销。</p>`;
  if (pending) html += `<p class="err-text">其中 ${pending} 个文件目标目录为「待人工确认」，它们会被放入该文件夹。</p>`;
  html += `<p class="muted">移动过程中若遇到文件被占用或无权限，会自动跳过并标红，不会中断整批任务。</p>`;
  openModal('确认归档', html, [
    { text: '取消', cls: 'ghost', onClick: closeModal },
    { text: '确认归档', cls: 'primary', onClick: () => { closeModal(); doExecute(selected); } },
  ]);
}

async function doExecute(selected) {
  showLoading('正在安全移动文件…');
  try {
    const items = selected.map((f) => ({
      path: f.path,
      target_folder: f.target_folder || '待人工确认',
      new_filename: f.new_filename || f.name,
      ai_category: f.target_folder || '待人工确认',
      ai_reason: f.reason || '',
      ai_original_folder: f.ai_original_folder || f.target_folder || '待人工确认',
      is_duplicate: f.is_duplicate ? 1 : 0,
      duplicate_group: f.duplicate_group || '',
    }));
    const res = await call('execute_archive', state.folderId, state.folder, items);
    if (res && res.ok) {
      applyExecuteResults(res);
      await refreshStatsQuiet();
      if (Number(res.moved || 0) > 0) {
        showUndoBanner(res.batch_id, res.moved);
      } else {
        state.lastBatchId = res.batch_id ? Number(res.batch_id) : null;
        state.lastBatchMoved = 0;
        hideUndoBanner();
      }
      showResultModal(res);
      const failedCount = Number(res.failed || 0);
      toast(failedCount
        ? `归档完成：成功 ${res.moved} 个，失败 ${failedCount} 个`
        : `归档完成：成功移动 ${res.moved} 个文件`,
        failedCount ? 'warn' : 'success', 3600);
    } else {
      toast((res && res.error) || '归档失败', 'error');
    }
  } catch (e) {
    toast('归档失败：' + e.message, 'error');
  } finally {
    hideLoading();
  }
}

/* 执行结果回填：成功的文件从待整理列表移除；失败的文件保留并标红 */
function applyExecuteResults(res) {
  const resultMap = {};
  (res.results || []).forEach((r) => { resultMap[r.original_path] = r; });
  state.files = state.files.filter((f) => {
    const r = resultMap[f.path];
    return !(r && r.status === 'moved');
  });
  state.files.forEach((f) => {
    const r = resultMap[f.path];
    if (r && r.status !== 'moved') {
      f.failed = true;
      f.failed_msg = r.error || '移动失败';
      f.selected = false;
    }
  });
  renderFiles();
  renderFolderMeta(state.lastSkipped || {});
  updateSelection();
  if (!state.files.length) {
    showScanEmpty();
  } else {
    $('#scanEmpty').classList.add('hidden');
    $('#fileTableWrap').classList.remove('hidden');
  }
}

function showResultModal(res) {
  const failed = (res.results || []).filter((r) => r.status !== 'moved');
  state.learnSuggestions = Array.isArray(res.rule_suggestions) ? res.rule_suggestions : [];
  let html = `<div class="summary-grid">
    <div class="summary-box"><div class="n" style="color:var(--ok)">${res.moved}</div><div class="l">成功移动</div></div>
    <div class="summary-box"><div class="n" style="color:var(--bad)">${res.failed}</div><div class="l">失败 / 跳过</div></div>
    <div class="summary-box"><div class="n">${res.total}</div><div class="l">总处理</div></div>
  </div>`;
  if (failed.length) {
    html += `<p class="err-text">以下文件未能移动：</p><ul style="padding-left:18px;margin:6px 0;">`;
    failed.forEach((r) => {
      html += `<li class="err-text">${esc(baseName(r.original_path))} — ${esc(r.error || '未知错误')}</li>`;
    });
    html += `</ul>`;
  }
  if (state.learnSuggestions.length) html += renderLearnCard(state.learnSuggestions);
  html += `<p class="muted">本次批次已记录，可立即撤销本次归档，也可在「历史与统计」中查看明细或按批次撤销。</p>`;
  const buttons = [
    { text: '查看历史', cls: 'outline', onClick: () => { closeModal(); showPage('history'); } },
  ];
  if (Number(res.moved || 0) > 0) {
    buttons.push({
      text: '撤销本次归档', cls: 'danger',
      onClick: () => { closeModal(); confirmRollback(res.batch_id, res.moved); },
    });
  }
  buttons.push({ text: '完成', cls: 'primary', onClick: closeModal });
  openModal('归档完成', html, buttons);
}

/* 偏好自学习卡片：AI 原始目录与用户最终目录不同时，由归档结果带回候选规则 */
function renderLearnCard(suggestions) {
  const rows = suggestions.map((s) => {
    const type = s.match_type === 'ext' ? 'ext' : 'keyword';
    return `<div class="learn-row">
      <input type="checkbox" class="learn-check" checked aria-label="选择该偏好规则">
      <select class="learn-type" aria-label="匹配方式">
        <option value="keyword" ${type === 'keyword' ? 'selected' : ''}>关键字</option>
        <option value="ext" ${type === 'ext' ? 'selected' : ''}>扩展名</option>
      </select>
      <input type="text" class="learn-pattern" value="${esc(s.pattern)}" aria-label="规则关键字" placeholder="关键字">
      <span class="learn-arrow">→</span>
      <div class="learn-target">${esc(s.target_folder)}</div>
      <div class="learn-sample" title="${esc(s.sample_filename)}">${esc(s.sample_filename)}</div>
    </div>`;
  }).join('');
  return `<div class="learn-card" id="learnCard">
    <div class="learn-title">
      <span class="learn-stamp">偏好</span>
      <b>检测到 ${suggestions.length} 处手动分类调整，是否记住你的偏好？</b>
    </div>
    <p class="learn-desc">只根据文件名在本地提取规则，不调用 AI。下次扫描命中后会在文件行显示“规则命中”。</p>
    <div class="learn-row learn-head">
      <span></span><span>匹配方式</span><span>关键字 / 扩展名</span><span></span><span>目标目录</span><span>来源示例</span>
    </div>
    <div class="learn-list">${rows}</div>
    <div class="learn-actions">
      <button class="btn ghost sm" type="button" data-learn="skip">这次不用</button>
      <button class="btn primary sm" type="button" data-learn="save">记住选中规则</button>
    </div>
  </div>`;
}

/* 处理学习卡片：保存选中规则 / 这次不用；保存前由用户可改关键字和匹配方式 */
function onLearnAction(e) {
  const btn = e.target.closest('[data-learn]');
  if (!btn) return;
  const card = btn.closest('#learnCard');
  if (!card) return;
  if (btn.dataset.learn === 'skip') {
    card.remove();
    state.learnSuggestions = [];
    toast('这次不记住这些偏好', 'info');
    return;
  }
  const rules = [];
  $$('.learn-row', card).forEach((row) => {
    const check = row.querySelector('.learn-check');
    const input = row.querySelector('.learn-pattern');
    if (!check || !input || !check.checked) return;
    const pattern = input.value.trim();
    if (!pattern) return;  // 空关键字跳过，由后端再做一次校验
    rules.push({
      pattern,
      match_type: row.querySelector('.learn-type').value,
      target_folder: row.querySelector('.learn-target').textContent.trim(),
    });
  });
  if (!rules.length) { toast('请至少勾选一条有效规则', 'warn'); return; }
  saveLearnedRules(rules, btn);
}

async function saveLearnedRules(rules, btn) {
  if (btn.disabled) return;
  btn.disabled = true;
  showLoading('正在保存偏好规则…');
  try {
    const res = await call('save_learned_rules', rules);
    if (res && res.ok) {
      if (res.rules) { state.rules = res.rules; renderRules(); } else { await reloadRules(); }
      const added = Number(res.added || 0);
      const skipped = Number(res.skipped || 0);
      if (added > 0) {
        toast(`已新增 ${added} 条自定义规则，下次扫描优先命中`, 'success', 4200);
      } else {
        toast(skipped ? '未新增规则：存在空关键字或重复规则' : '这些偏好已经存在，未重复新增', 'info', 3600);
      }
      const card = btn.closest('#learnCard');
      if (card) card.remove();
      state.learnSuggestions = [];
    } else {
      toast((res && res.error) || '保存规则失败', 'error');
      btn.disabled = false;
    }
  } catch (err) {
    toast('保存规则失败：' + err.message, 'error');
    btn.disabled = false;
  } finally {
    hideLoading();
  }
}

async function refreshStatsQuiet() {
  try {
    const res = await call('get_stats');
    if (res && res.ok) { state.stats = res.stats; renderStats(); }
  } catch (e) { /* 忽略静默失败 */ }
}

/* ===================================================================
   历史与统计
   =================================================================== */
async function loadHistory() {
  showLoading('加载历史记录…');
  try {
    const [b, s] = await Promise.all([call('list_batches'), call('get_stats')]);
    if (b && b.ok) { state.batches = b.batches || []; renderBatches(); }
    if (s && s.ok) { state.stats = s.stats; renderStats(); renderCharts(); }
    await loadRecentFiles();
  } catch (e) {
    toast('加载历史失败：' + e.message, 'error');
  } finally {
    hideLoading();
  }
}

async function loadRecentFiles() {
  if ($('#searchInput').value.trim()) return;
  try {
    const res = await call('search', '', 8);
    if (res && res.ok && !$('#searchInput').value.trim()) renderSearch(res.results || [], '');
  } catch (e) { /* 静默失败，不打断历史页加载 */ }
}

function renderStats() {
  const st = state.stats || {};
  $('#statTotal').textContent = st.total_files || 0;
  $('#statBatches').textContent = st.batch_total || 0;
  $('#statDup').textContent = st.duplicate_files || 0;
  $('#statFolders').textContent = st.folder_count || 0;
}

function renderCharts() {
  const st = state.stats || {};
  const cats = st.categories || [];
  const catBox = $('#chartCats');
  if (!cats.length) {
    catBox.innerHTML = '<div class="chart-empty">暂无分类数据，完成一次归档后即可看到分布。</div>';
  } else {
    const max = Math.max(...cats.map((c) => c.count), 1);
    catBox.innerHTML = cats.map((c) => `
      <div class="cat-row clickable" data-cat="${esc(c.category)}" title="点击查看「${esc(c.category)}」下的文件">
        <div class="cat-label" title="${esc(c.category)}">${esc(c.category)}</div>
        <div class="cat-track"><div class="cat-fill" style="width:${Math.max(6, (c.count / max) * 100)}%"></div></div>
        <div class="cat-value">${c.count}</div>
      </div>`).join('');
  }

  const trend = st.trend || [];
  const trendBox = $('#chartTrend');
  const maxT = Math.max(...trend.map((t) => t.count), 1);
  if (!trend.length) {
    trendBox.innerHTML = '<div class="chart-empty">暂无趋势数据</div>';
  } else {
    trendBox.innerHTML = trend.map((t) => {
      const h = t.count ? Math.max(6, (t.count / maxT) * 96) : 4;
      const d = t.date ? t.date.slice(5) : '';
      return `<div class="trend-col">
        <div class="trend-val">${t.count}</div>
        <div class="trend-bar ${t.count ? '' : 'zero'}" style="height:${h}px"></div>
        <div class="trend-date">${d}</div>
      </div>`;
    }).join('');
  }
}

function renderBatches() {
  const list = state.batches || [];
  const tbody = $('#batchTbody');
  const tableScroll = tbody.closest('.table-scroll');
  if (!list.length) {
    tbody.innerHTML = '';
    tableScroll.classList.add('hidden');
    $('#batchEmpty').classList.remove('hidden');
    return;
  }
  tableScroll.classList.remove('hidden');
  $('#batchEmpty').classList.add('hidden');
  const statusMap = { applied: '已归档', rolled_back: '已撤销', partially_rolled_back: '部分撤销', rollback_failed: '撤回失败', failed: '归档失败', skipped: '已就位' };
  tbody.innerHTML = list.map((b) => {
    const statusText = statusMap[b.status] || b.status;
    const canRollback = ['applied', 'partially_rolled_back', 'rollback_failed'].includes(b.status)
      && Number(b.moved_count || 0) > 0;
    return `<tr>
      <td>${esc(b.created_at || '')}</td>
      <td><div class="fname" style="font-size:12.5px">${esc(b.folder_alias || baseName(b.folder_path))}</div>
        <div class="fmeta" title="${esc(b.folder_path || '')}">${esc(b.folder_path || '')}</div></td>
      <td><b>${b.moved_count || 0}</b> / ${b.total_files || 0}</td>
      <td><span class="status-badge ${b.status}">${statusText}</span></td>
      <td><div class="row-actions">
        <button class="mini-btn" data-act="detail" data-id="${b.id}">明细</button>
        ${canRollback ? `<button class="mini-btn" data-act="rollback" data-id="${b.id}">${b.retry_count ? '重试撤回' : '一键撤销'}</button>` : ''}
        <button class="mini-btn danger" data-act="delete" data-id="${b.id}">删除</button>
      </div></td>
    </tr>`;
  }).join('');
}

async function onBatchAction(e) {
  const btn = e.target.closest('[data-act]');
  if (!btn) return;
  const id = Number(btn.dataset.id);
  const act = btn.dataset.act;
  if (act === 'detail') return showBatchDetail(id);
  if (act === 'rollback') return confirmRollback(id);
  if (act === 'delete') return confirmDelete(id);
}

async function showBatchDetail(id) {
  showLoading('加载批次明细…');
  try {
    const res = await call('batch_detail', id);
    if (!res.ok) { toast(res.error || '加载失败', 'error'); return; }
    const ops = res.operations || [];
    const batchStatusMap = { applied: '已归档', rolled_back: '已撤销', partially_rolled_back: '部分撤销', rollback_failed: '撤回失败', failed: '归档失败', skipped: '已就位' };
    const batchStatusText = batchStatusMap[res.batch.status] || res.batch.status || '';
    let html = `<p class="muted">批次 #${id} · ${esc(res.batch.created_at || '')} · 共 ${ops.length} 条操作
      <span class="status-badge ${esc(res.batch.status || '')}">${esc(batchStatusText)}</span></p>`;
    html += `<table class="detail-table"><thead><tr><th>文件</th><th>目标分类</th><th>状态</th><th>操作</th></tr></thead><tbody>`;
    ops.forEach((o) => {
      const stMap = {
        moved: '已移动', rolled_back: '已撤销', rollback_failed: '撤回失败',
        failed: '失败', skipped: '跳过',
      };
      const isError = o.op_status === 'failed' || o.op_status === 'rollback_failed';
      const cls = isError ? 'err-text' : (o.op_status === 'moved' ? 'ok-text' : 'muted');
      const name = baseName(o.original_path);
      const err = o.error_msg
        ? `<div class="${isError ? 'err-text' : 'muted'}" style="font-size:11px;font-weight:500">${esc(o.error_msg)}</div>`
        : '';
      const action = ['moved', 'rollback_failed'].includes(o.op_status)
        ? `<button class="mini-btn" data-op-rollback="${o.id}" data-batch-id="${id}">${o.op_status === 'rollback_failed' ? '重试撤回' : '撤回此文件'}</button>`
        : '<span class="muted">—</span>';
      html += `<tr><td>${esc(name)}${err}</td><td>${esc(o.ai_category || '')}</td>
        <td><span class="${cls}">${stMap[o.op_status] || esc(o.op_status)}</span></td><td>${action}</td></tr>`;
    });
    html += `</tbody></table>`;
    openModal('批次明细', html, [{ text: '关闭', cls: 'primary', onClick: closeModal }]);
  } catch (e) {
    toast('加载明细失败：' + e.message, 'error');
  } finally {
    hideLoading();
  }
}

function confirmRollback(id, movedCount) {
  const batch = (state.batches || []).find((b) => Number(b.id) === Number(id));
  const count = Number(movedCount == null ? (batch ? batch.moved_count : 0) : movedCount) || 0;
  const countHtml = count > 0
    ? `将还原 <b>${count}</b> 个文件`
    : '将按记录还原该批次中仍可撤回的文件';
  openModal('确认撤销该批次？', `<p>${countHtml}，并在还原后自动清理本次归档产生的空目录。</p>
    <p class="muted">原位置已有同名文件时会自动加「_还原_1」后缀，不会覆盖；文件被占用时会跳过并记录原因。此操作不会删除文件内容。</p>`,
    [
      { text: '取消', cls: 'ghost', onClick: closeModal },
      { text: '确认撤销', cls: 'danger', onClick: () => { closeModal(); doRollback(id); } },
    ]);
}

function onUndoLastClick() {
  if (!state.lastBatchId) return;
  confirmRollback(state.lastBatchId, state.lastBatchMoved);
}

async function doRollback(id) {
  if (state.rollbackBusy) return;
  setRollbackBusy(true);
  showLoading('正在撤销归档…');
  let result = null;
  let errorText = '';
  try {
    const res = await call('rollback', id);
    if (res && res.ok) {
      result = res;
      const hasFailed = Number(res.failed || 0) > 0;
      toast(res.message || (hasFailed ? '归档已部分撤回' : '撤销完成'),
        hasFailed ? 'warn' : 'success', 3600);
      await refreshAfterRollback(id, res.remaining);
    } else {
      errorText = (res && res.error) || '撤销失败';
    }
  } catch (e) {
    errorText = '撤销失败：' + e.message;
  } finally {
    hideLoading();
    setRollbackBusy(false);
  }
  if (errorText) toast(errorText, 'error');
  if (result) showRollbackOutcome(result);
}

/* 撤回后静默刷新批次、统计、分类分布与历史检索结果 */
async function refreshAfterRollback(batchId, remaining) {
  try {
    const [b, s] = await Promise.all([call('list_batches'), call('get_stats')]);
    if (b && b.ok) { state.batches = b.batches || []; renderBatches(); }
    if (s && s.ok) { state.stats = s.stats; renderStats(); renderCharts(); }
  } catch (e) { /* 刷新失败不影响撤回结果 */ }
  if ($('#page-history').classList.contains('active')) {
    if ($('#searchInput').value.trim()) await doSearch(true);
    else await loadRecentFiles();
  }
  if (Number(state.lastBatchId) === Number(batchId)) {
    const left = Number(remaining || 0);
    if (left > 0) showUndoBanner(batchId, left);
    else hideUndoBanner();
  }
}

/* 批次撤回有失败或发生重名改名时，用弹窗列出具体文件与原因 */
function showRollbackOutcome(res) {
  const results = res.results || [];
  const failed = results.filter((r) => r.status === 'rollback_failed');
  const renamed = results.filter((r) => r.status === 'rolled_back' && r.renamed);
  if (!failed.length && !renamed.length) return;

  let html = '';
  if (failed.length) {
    html += `<div class="summary-grid">
      <div class="summary-box"><div class="n" style="color:var(--ok)">${Number(res.restored || 0)}</div><div class="l">已还原</div></div>
      <div class="summary-box"><div class="n" style="color:var(--bad)">${failed.length}</div><div class="l">未能撤回</div></div>
      <div class="summary-box"><div class="n">${Number(res.remaining || 0)}</div><div class="l">待核对或重试</div></div>
    </div>`;
    html += `<p class="err-text">以下文件未能撤回：</p><ul style="padding-left:18px;margin:6px 0;">`;
    failed.forEach((r) => {
      html += `<li class="err-text">${esc(baseName(r.original_path) || '未知文件')} — ${esc(r.error || '未知原因')}</li>`;
    });
    html += '</ul>';
    if (Number(res.remaining || 0) > 0) {
      html += `<p class="muted">解除占用后可在「历史与统计」重试。文件已改名、修改或丢失时请先人工核对。</p>`;
    }
  }
  if (renamed.length) {
    html += `<p class="muted">以下文件的原位置已有同名文件，已自动加「_还原_N」后缀保存：</p><ul style="padding-left:18px;margin:6px 0;">`;
    renamed.forEach((r) => {
      html += `<li>${esc(baseName(r.original_path))} → ${esc(baseName(r.restored_path))}</li>`;
    });
    html += '</ul>';
  }
  openModal(failed.length ? '撤回结果' : '撤回完成', html, [
    { text: '知道了', cls: 'primary', onClick: closeModal },
  ]);
}

function onDetailAction(e) {
  const btn = e.target.closest('[data-op-rollback]');
  if (!btn || state.rollbackBusy) return;
  doRollbackSingle(Number(btn.dataset.opRollback), Number(btn.dataset.batchId), btn);
}

/* 明细中的单文件撤回：成功后重新读取明细，实时显示已撤销 / 撤回失败 */
async function doRollbackSingle(opId, batchId, btn) {
  if (state.rollbackBusy) return;
  setRollbackBusy(true);
  btn.disabled = true;
  btn.textContent = '撤回中…';
  showLoading('正在撤回该文件…');
  let message = '';
  let type = 'success';
  try {
    const res = await call('rollback_single_operation', opId);
    if (res && res.ok) {
      const item = (res.results || [])[0] || {};
      const name = baseName(item.original_path || '');
      if (Number(res.restored || 0) > 0) {
        message = `已成功还原 1 个文件${name ? '：' + name : ''}`;
        if (item.renamed) {
          message += `（原位置有同名文件，已保存为「${baseName(item.restored_path)}」）`;
        }
      } else {
        type = 'error';
        message = `未能撤回${name ? '「' + name + '」' : '该文件'}：${item.error || res.message || '未知原因'}`;
      }
      await refreshAfterRollback(batchId, res.remaining);
    } else {
      type = 'error';
      message = (res && res.error) || '撤回失败';
    }
  } catch (e) {
    type = 'error';
    message = '撤回失败：' + e.message;
  } finally {
    hideLoading();
    setRollbackBusy(false);
  }
  toast(message, type, type === 'error' ? 6000 : 4000);
  await showBatchDetail(batchId);
}

function confirmDelete(id) {
  openModal('删除历史记录？', `<p>将删除批次 #${id} 的历史记录与操作明细。</p>
    <p class="err-text">注意：仅删除数据库记录，已归档到磁盘的文件不会移动或删除。</p>`,
    [
      { text: '取消', cls: 'ghost', onClick: closeModal },
      { text: '删除记录', cls: 'danger', onClick: () => { closeModal(); doDeleteBatch(id); } },
    ]);
}

async function doDeleteBatch(id) {
  showLoading('删除中…');
  try {
    const res = await call('delete_batch', id);
    if (res && res.ok) {
      toast('历史记录已删除', 'success');
      if (Number(state.lastBatchId) === Number(id)) {
        state.lastBatchId = null;
        state.lastBatchMoved = 0;
        hideUndoBanner();
      }
      await loadHistory();
    }
    else toast((res && res.error) || '删除失败', 'error');
  } catch (e) {
    toast('删除失败：' + e.message, 'error');
  } finally {
    hideLoading();
  }
}

let searchSeq = 0;
async function doSearch(silent) {
  const kw = $('#searchInput').value.trim();
  const seq = ++searchSeq;
  if (!silent) showLoading(kw ? '搜索中…' : '加载最近归档…');
  try {
    const res = await call('search', kw, 8);
    if (seq !== searchSeq) return; // 丢弃过期的并发响应
    if (res && res.ok) renderSearch(res.results || [], kw);
  } catch (e) {
    if (!silent) toast('搜索失败：' + e.message, 'error');
  } finally {
    if (!silent) hideLoading();
  }
}

function renderSearch(results, kw) {
  const box = $('#searchResults');
  const empty = $('#searchEmpty');
  if (!results.length) {
    box.innerHTML = '';
    empty.classList.remove('hidden');
    const h3 = empty.querySelector('h3');
    const p = empty.querySelector('p');
    if (h3) h3.textContent = kw ? '未找到匹配文件，请尝试其他关键词' : '还没有归档记录';
    if (p) p.textContent = kw ? '换一个更简短的关键词，或先确认文件已被归档。' : '完成一次归档后，最近归档的文件会显示在这里。';
    return;
  }
  empty.classList.add('hidden');
  box.innerHTML = results.map((r) => {
    const dir = r.folder_path || (r.original_path ? r.original_path.replace(/[\\/][^\\/]*$/, '') : '');
    return `
    <div class="result-row">
      <div class="result-icon"><svg><use href="#i-folder"></use></svg></div>
      <div class="result-main">
        <div class="result-name" title="${esc(r.new_path)}">${esc(baseName(r.new_path) || baseName(r.original_path))}</div>
        <div class="result-sub" title="${esc(r.new_path)}">${esc(r.new_path)}</div>
        <div class="result-dir" title="${esc(dir)}">原目录：${esc(dir || '—')}</div>
      </div>
      <span class="result-cat">${esc(r.ai_category || '未分类')}</span>
      <button class="mini-btn" data-act="open" data-path="${esc(r.new_path)}">打开文件</button>
      <button class="mini-btn" data-act="reveal" data-path="${esc(r.new_path)}">定位目录</button>
    </div>`;
  }).join('');
}

async function onSearchAction(e) {
  const btn = e.target.closest('[data-act]');
  if (!btn) return;
  const path = btn.dataset.path;
  try {
    const res = btn.dataset.act === 'open'
      ? await call('open_file', path)
      : await call('reveal_file', path);
    if (res && !res.ok) toast(res.error || '操作失败', 'error');
  } catch (err) {
    toast('操作失败：' + err.message, 'error');
  }
}

/* 点击分类条形图 → 回填检索框并定位结果 */
function onCatClick(e) {
  const row = e.target.closest('.cat-row[data-cat]');
  if (!row) return;
  $('#searchInput').value = row.dataset.cat || '';
  doSearch(true);
  const box = $('#searchResults');
  if (box) box.scrollIntoView({ behavior: 'smooth', block: 'center' });
}

/* 打开数据目录（设置页） */
async function openDataDir() {
  try {
    const res = await call('open_data_dir');
    if (res && !res.ok) toast(res.error || '打开目录失败', 'error');
  } catch (e) {
    toast('打开目录失败：' + e.message, 'error');
  }
}

/* 首页最近 3 个目录快捷入口 */
function renderRecentDirs() {
  const box = $('#recentDirs');
  const list = $('#recentList');
  if (!box || !list) return;
  const folders = (state.folders || []).filter((f) => f && f.path).slice(0, 3);
  if (!folders.length) { box.classList.add('hidden'); return; }
  list.innerHTML = folders.map((f) => `
    <button class="recent-chip" data-path="${esc(f.path)}" title="${esc(f.path)}">
      <svg><use href="#i-clock"></use></svg>
      <span>${esc(f.alias || baseName(f.path) || f.path)}</span>
    </button>`).join('');
  box.classList.remove('hidden');
}

/* ===================================================================
   规则与设置
   =================================================================== */
function renderSettings() {
  $('#setBaseUrl').value = state.settings.api_base_url || '';
  $('#setApiKey').value = state.settings.api_key || '';
  $('#setModel').value = state.settings.model_name || '';
  $('#setIgnoreExts').value = state.settings.ignore_exts || '';
  $('#chkSkipEmpty').checked = String(state.settings.skip_empty || '0') === '1';
  $('#chkAutoRename').checked = String(state.settings.auto_rename || '1') === '1';
  $('#chkVision').checked = String(state.settings.vision_enabled || '0') === '1';
  $('#setVisionModel').value = state.settings.vision_model || '';
  toggleVisionInput();
  renderRules();
  renderFolders();
}

/* 关闭视觉开关时禁用视觉模型输入框，避免误以为已生效 */
function toggleVisionInput() {
  const on = $('#chkVision').checked;
  const inp = $('#setVisionModel');
  inp.disabled = !on;
  inp.style.opacity = on ? '1' : '.55';
}

function renderRules() {
  const box = $('#ruleList');
  const rules = state.rules || [];
  if (!rules.length) {
    box.innerHTML = '<div class="rule-empty">还没有自定义规则，添加一条试试（例如：文件名包含「发票」→ 归入「发票凭证」）</div>';
    return;
  }
  box.innerHTML = rules.map((r) => {
    const tag = r.match_type === 'ext' ? '扩展名' : '关键字';
    return `<div class="rule-item ${r.enabled ? '' : 'disabled'}">
      <span class="rule-tag ${r.match_type}">${tag}</span>
      <div class="rule-main">
        <div class="rule-pattern">${esc(r.pattern)}</div>
        <div class="rule-target"><span class="rule-arrow">→</span> ${esc(r.target_folder)}</div>
      </div>
      <label class="switch">
        <input type="checkbox" data-act="toggle" data-id="${r.id}" ${r.enabled ? 'checked' : ''}>
        <span></span>
      </label>
      <button class="mini-btn" data-act="edit" data-id="${r.id}">编辑</button>
      <button class="mini-btn danger" data-act="del" data-id="${r.id}">删除</button>
    </div>`;
  }).join('');
}

/* 切换规则表单的「新增 / 编辑」状态 */
function setRuleFormMode(rule) {
  state.editingRuleId = rule ? rule.id : null;
  const btn = $('#btnRuleSubmit');
  const icon = btn ? btn.querySelector('use') : null;
  const text = $('#ruleSubmitText');
  const cancel = $('#btnRuleCancel');
  if (rule) {
    $('#ruleType').value = rule.match_type === 'ext' ? 'ext' : 'keyword';
    $('#rulePattern').value = rule.pattern || '';
    $('#ruleTarget').value = rule.target_folder || '';
    if (text) text.textContent = '保存修改';
    if (icon) icon.setAttribute('href', '#i-check');
    if (cancel) cancel.hidden = false;
    const pat = $('#rulePattern');
    if (pat) pat.focus();
  } else {
    $('#ruleForm').reset();
    if (text) text.textContent = '添加';
    if (icon) icon.setAttribute('href', '#i-plus');
    if (cancel) cancel.hidden = true;
  }
}

function cancelRuleEdit() {
  setRuleFormMode(null);
}

async function submitRule(e) {
  e.preventDefault();
  if (!$('#loading').classList.contains('hidden')) return;
  const pattern = $('#rulePattern').value.trim();
  const matchType = $('#ruleType').value;
  const target = $('#ruleTarget').value.trim();
  if (!pattern || !target) { toast('请填写关键字与目标目录', 'warn'); return; }
  const editingId = state.editingRuleId;
  showLoading(editingId ? '正在更新规则…' : '正在添加规则…');
  try {
    const res = editingId
      ? await call('update_rule', editingId, pattern, matchType, target)
      : await call('add_rule', pattern, matchType, target);
    if (res && res.ok) {
      setRuleFormMode(null);
      await reloadRules();
      toast(editingId ? '规则已更新' : '规则已添加', 'success');
    } else {
      toast((res && res.error) || (editingId ? '更新失败' : '添加失败'), 'error');
    }
  } catch (err) {
    toast((editingId ? '更新失败：' : '添加失败：') + err.message, 'error');
  } finally {
    hideLoading();
  }
}

async function reloadRules() {
  const res = await call('list_rules');
  if (res && res.ok) {
    state.rules = res.rules || [];
    renderRules();
  } else {
    toast((res && res.error) || '刷新规则失败', 'error');
  }
}

async function onRuleToggle(e) {
  const inp = e.target.closest('[data-act="toggle"]');
  if (!inp) return;
  const id = Number(inp.dataset.id);
  const checked = inp.checked;
  showLoading(checked ? '正在启用规则…' : '正在停用规则…');
  try {
    const res = await call('toggle_rule', id, checked);
    if (res && res.ok) {
      state.rules = state.rules.map((r) => r.id === id ? { ...r, enabled: checked ? 1 : 0 } : r);
      renderRules();
      toast(checked ? '规则已启用' : '规则已停用', 'info');
    } else {
      inp.checked = !checked;
      toast((res && res.error) || '操作失败', 'error');
    }
  } catch (err) {
    inp.checked = !checked;
    toast('操作失败：' + err.message, 'error');
  } finally {
    hideLoading();
  }
}

function onRuleListClick(e) {
  const btn = e.target.closest('[data-act="edit"], [data-act="del"]');
  if (!btn) return;
  const id = Number(btn.dataset.id);
  if (btn.dataset.act === 'edit') {
    const rule = (state.rules || []).find((r) => r.id === id);
    if (rule) setRuleFormMode(rule);
    return;
  }
  confirmRuleDelete(id);
}

function confirmRuleDelete(id) {
  const rule = (state.rules || []).find((r) => r.id === id);
  const label = rule ? `「${esc(rule.pattern)}」→「${esc(rule.target_folder)}」` : `规则 #${id}`;
  openModal('删除规则？', `<p>将删除自定义规则 ${label}。</p>
    <p class="muted">删除后，该规则不再参与本地规则整理与 AI 提示；已归档的文件不受影响。</p>`,
    [
      { text: '取消', cls: 'ghost', onClick: closeModal },
      { text: '删除', cls: 'danger', onClick: () => { closeModal(); doDeleteRule(id); } },
    ]);
}

async function doDeleteRule(id) {
  showLoading('正在删除规则…');
  try {
    const res = await call('delete_rule', id);
    if (res && res.ok) {
      if (state.editingRuleId === id) setRuleFormMode(null);
      await reloadRules();
      toast('规则已删除', 'success');
    } else {
      toast((res && res.error) || '删除失败', 'error');
    }
  } catch (err) {
    toast('删除失败：' + err.message, 'error');
  } finally {
    hideLoading();
  }
}

/* ---------------- 已管理目录 CRUD ---------------- */
function renderFolders() {
  const box = $('#folderList');
  if (!box) return;
  const folders = state.folders || [];
  if (!folders.length) {
    box.innerHTML = '<div class="rule-empty">还没有管理目录。到「智能归档」选择并扫描一个文件夹后，它会自动记录在这里。</div>';
    return;
  }
  box.innerHTML = folders.map((f) => {
    const alias = f.alias || baseName(f.path) || f.path;
    return `<div class="folder-item">
      <div class="folder-icon"><svg><use href="#i-folder"></use></svg></div>
      <div class="folder-info">
        <div class="folder-name">${esc(alias)}</div>
        <div class="folder-fullpath" title="${esc(f.path || '')}">${esc(f.path || '')}</div>
        <div class="folder-meta-text">${f.last_scanned_at ? '最近扫描：' + esc(f.last_scanned_at) : '尚未扫描'}</div>
      </div>
      <div class="folder-actions">
        <button class="mini-btn" data-act="rename-folder" data-id="${f.id}">重命名</button>
        <button class="mini-btn danger" data-act="delete-folder" data-id="${f.id}">删除</button>
      </div>
    </div>`;
  }).join('');
}

async function refreshFoldersQuiet() {
  try {
    const res = await call('list_folders');
    if (res && res.ok) {
      state.folders = res.folders || [];
      renderRecentDirs();
      renderFolders();
    }
  } catch (e) { /* 静默刷新，不打断主流程 */ }
}

function onFolderAction(e) {
  const btn = e.target.closest('[data-act]');
  if (!btn) return;
  const id = Number(btn.dataset.id);
  if (btn.dataset.act === 'rename-folder') return promptRenameFolder(id);
  if (btn.dataset.act === 'delete-folder') return confirmDeleteFolder(id);
}

function promptRenameFolder(id) {
  const folder = (state.folders || []).find((f) => f.id === id);
  if (!folder) { toast('目录记录不存在，请刷新后重试', 'error'); return; }
  openModal('重命名目录', `<p class="muted">别名只影响界面显示，不会改变磁盘上的真实路径。</p>
    <div class="field"><label>目录别名</label><input type="text" id="folderAliasInput" maxlength="60" value="${esc(folder.alias || '')}" placeholder="${esc(baseName(folder.path) || '目录别名')}" /></div>`,
    [
      { text: '取消', cls: 'ghost', onClick: closeModal },
      { text: '保存', cls: 'primary', onClick: () => saveFolderAlias(id) },
    ]);
  setTimeout(() => {
    const inp = $('#folderAliasInput');
    if (inp) { inp.focus(); inp.select(); }
  }, 60);
}

async function saveFolderAlias(id) {
  const input = $('#folderAliasInput');
  const alias = input ? input.value.trim() : '';
  showLoading('正在保存目录别名…');
  try {
    const res = await call('update_folder', id, alias);
    if (res && res.ok) {
      closeModal();
      await refreshFoldersQuiet();
      toast('目录别名已更新', 'success');
    } else {
      toast((res && res.error) || '保存失败', 'error');
    }
  } catch (e) {
    toast('保存失败：' + e.message, 'error');
  } finally {
    hideLoading();
  }
}

function confirmDeleteFolder(id) {
  const folder = (state.folders || []).find((f) => f.id === id);
  const name = folder ? (folder.alias || baseName(folder.path) || folder.path) : `目录 #${id}`;
  openModal('删除目录记录？', `<p>将删除管理记录 <b>${esc(name)}</b> 及其在本机数据库中的归档批次与明细。</p>
    <p class="err-text">这只是删除本软件的记录，不会移动或删除磁盘上的任何文件，也无法再通过本软件撤销这些批次。</p>`,
    [
      { text: '取消', cls: 'ghost', onClick: closeModal },
      { text: '删除记录', cls: 'danger', onClick: () => { closeModal(); doDeleteFolder(id); } },
    ]);
}

async function doDeleteFolder(id) {
  showLoading('正在删除目录记录…');
  try {
    const res = await call('delete_folder', id);
    if (res && res.ok) {
      if (state.folderId === id) {
        state.folder = ''; state.folderId = null; state.files = []; state.mode = '';
        hidePlan(); hideBanner();
        $('#archiveWorkspace').classList.add('hidden');
        $('#archiveEmpty').classList.remove('hidden');
      }
      await refreshFoldersQuiet();
      await refreshStatsQuiet();
      toast(res.deleted_batches ? `目录记录已删除（同时移除 ${res.deleted_batches} 个批次历史）` : '目录记录已删除', 'success', 3600);
    } else {
      toast((res && res.error) || '删除失败', 'error');
    }
  } catch (e) {
    toast('删除失败：' + e.message, 'error');
  } finally {
    hideLoading();
  }
}

async function saveAI() {
  const data = {
    api_base_url: $('#setBaseUrl').value.trim(),
    api_key: $('#setApiKey').value.trim(),
    model_name: $('#setModel').value.trim(),
    vision_enabled: $('#chkVision').checked ? '1' : '0',
    vision_model: $('#setVisionModel').value.trim(),
  };
  showLoading('保存中…');
  try {
    const res = await call('save_settings', data);
    if (res && res.ok) {
      state.settings = res.settings;
      renderAiStatus();
      toast('AI 接口设置已保存', 'success');
    } else toast((res && res.error) || '保存失败', 'error');
  } catch (e) {
    toast('保存失败：' + e.message, 'error');
  } finally {
    hideLoading();
  }
}

async function testConnection() {
  const data = {
    api_base_url: $('#setBaseUrl').value.trim(),
    api_key: $('#setApiKey').value.trim(),
    model_name: $('#setModel').value.trim(),
    vision_enabled: $('#chkVision').checked ? '1' : '0',
    vision_model: $('#setVisionModel').value.trim(),
  };
  const box = $('#aiTestResult');
  box.classList.remove('hidden', 'ok', 'err');
  box.textContent = '正在测试连接…';
  showLoading('正在测试 AI 连接…');
  try {
    const res = await call('test_connection', data);
    if (res && res.ok) {
      box.classList.add('ok');
      box.textContent = '✓ ' + (res.message || '连接成功');
      toast('AI 连接正常', 'success');
    } else {
      box.classList.add('err');
      box.textContent = '✗ ' + ((res && res.message) || '连接失败');
      toast('AI 连接失败', 'error');
    }
  } catch (e) {
    box.classList.add('err');
    box.textContent = '✗ ' + e.message;
    toast('AI 连接失败：' + e.message, 'error');
  } finally {
    hideLoading();
  }
}

async function saveGeneral() {
  showLoading('保存中…');
  try {
    const res = await call('save_settings', {
      ignore_exts: $('#setIgnoreExts').value.trim(),
      skip_empty: $('#chkSkipEmpty').checked ? '1' : '0',
      auto_rename: $('#chkAutoRename').checked ? '1' : '0',
    });
    if (res && res.ok) {
      state.settings = res.settings;
      renderAiStatus();
      toast('扫描设置已保存', 'success');
    } else toast((res && res.error) || '保存失败', 'error');
  } catch (e) {
    toast('保存失败：' + e.message, 'error');
  } finally {
    hideLoading();
  }
}

function renderAiStatus() {
  const s = state.settings || {};
  const el = $('#aiStatus');
  const local = !!s.api_base_url && isLocalUrl(s.api_base_url);
  const ok = s.api_base_url && (s.api_key || local);
  el.classList.toggle('ok', !!ok);
  el.classList.toggle('warn', !ok);
  el.querySelector('.txt').textContent = local
    ? '本地模型已配置'
    : (ok ? 'AI 已配置' : '未配置 AI（可用本地规则）');
}

/* ===================================================================
   示例文件
   =================================================================== */
async function genSample() {
  showLoading('正在生成示例杂乱文件夹…');
  try {
    const res = await call('generate_samples', null);
    if (res && res.ok) {
      state.settings.last_folder = res.folder;
      const chips = (res.created || []).map((n) => `<span class="file-chip">${esc(n)}</span>`).join('');
      let html = `<p>已在以下目录生成 <b>${res.created.length}</b> 个示例文件：</p>
        <p class="muted" style="word-break:break-all">${esc(res.folder)}</p><div>${chips}</div>`;
      if (res.errors && res.errors.length) {
        html += `<p class="err-text" style="margin-top:10px">部分文件生成失败：</p><ul style="padding-left:18px">` +
          res.errors.map((x) => `<li>${esc(x)}</li>`).join('') + `</ul>`;
      }
      openModal('示例文件夹已生成', html, [
        { text: '关闭', cls: 'ghost', onClick: closeModal },
        { text: '立即扫描该目录', cls: 'primary', onClick: () => { closeModal(); $('#chkRecursive').checked = false; loadFolder(res.folder); } },
      ]);
      toast(`已生成 ${res.created.length} 个示例文件`, 'success');
    } else if (res && res.error && res.error !== '已取消') {
      toast(res.error, 'error');
    }
  } catch (e) {
    toast('生成示例失败：' + e.message, 'error');
  } finally {
    hideLoading();
  }
}

/* ---------------- 启动 ---------------- */
window.addEventListener('pywebviewready', () => { init(); });
document.addEventListener('DOMContentLoaded', () => { init(); });
if (document.readyState !== 'loading') init();
// 兜底：如果 6 秒后仍未连上后端，主动提醒（正常情况下 init 内部会重试到 15 秒）
window.addEventListener('load', () => setTimeout(() => {
  if (!booted) {
    const txt = document.querySelector('#aiStatus .txt');
    if (txt && txt.textContent.indexOf('检测') >= 0) txt.textContent = '正在连接后端…';
  }
}, 6000));
