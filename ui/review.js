'use strict';

/* 本机扫描 → 明确授权 → 可修改的计划。AI 和归档分别确认。 */
function held(f) { return (f.action === 'ignore' || f.action === 'review') && !f.confirmed_review; }
function missingFolder(f) {
  const value = String(f.target_folder || '').trim();
  return !value || value === '待人工确认';
}
function movable(f) { return !held(f) && !missingFolder(f) && !f.failed; }
function dirty(f) {
  return f.target_folder !== f.suggested_folder || f.new_filename !== f.suggested_name;
}
function applyItems(items, mode) {
  const map = new Map(items.map(it => [it.file_id, it]));
  state.files.forEach((f) => {
    const it = map.get(f.file_id);
    if (!it) return;
    const previous = f.selected;
    f.action = it.action || 'review';
    f.confirmed_review = false;
    f.ignored = f.action === 'ignore';
    f.time_excluded = !!it.time_excluded;
    f.target_folder = it.target_folder || '待人工确认';
    f.new_filename = it.new_filename || f.name;
    f.suggested_folder = f.target_folder;
    f.suggested_name = f.new_filename;
    f.local_folder = it.local_folder || f.local_folder || f.target_folder;
    f.reason = it.reason || '';
    f.mode = it.source || mode;
    f.model_folder = it.model_folder || '';
    f.model_filename = it.model_filename || '';
    f.model_reason = it.model_reason || '';
    f.rule_folder = it.rule_folder || '';
    f.rule_conflict = !!it.rule_conflict;
    f.matched_rule = !!it.matched_rule;
    f.rule_pattern = it.rule_pattern || '';
    f.is_duplicate = !!it.is_duplicate;
    f.duplicate_group = it.duplicate_group || '';
    f.vision_ok = !!it.vision_ok;
    f.exact_copy = !!it.exact_copy;
    f.selected = previous && movable(f);
  });
}

function updateSelection() {
  const eligible = state.files.filter(movable);
  const n = eligible.filter(f => f.selected).length;
  const pending = state.files.filter(f => held(f) || missingFolder(f)).length;
  $('#selCount').textContent = n;
  $('#heldCount').textContent = pending ? ` · ${pending} 份保留原位` : '';
  $('#btnExecute').disabled = !n || !!state.needsFallback;
  $('#btnAnalyze').disabled = !eligible.some(f => f.selected && f.action !== 'ignore');
  $('#chkAll').disabled = !eligible.length;
  $('#chkAll').checked = n > 0 && n === eligible.length;
  $('#chkAll').indeterminate = n > 0 && n < eligible.length;
  $('#btnCompare').disabled = !state.files.some(f => f.mode === 'ai');
  $('#agentScope').textContent = state.mode === 'ai' ? (state.plan?.usage?.rounds ? 'AI 预览 · 待你确认' : '本机筛选 · 未发送')
    : state.aiRequested ? '本机规则预览' : '本机预览 · 尚未发送';
}

function reviewOne(idx) {
  const f = state.files[idx];
  if (!f) return;
  const reason = f.rule_conflict ? '本地规则与 AI 选择了不同的目录。请确认这份文件放在哪里。'
    : f.ignored ? '此文件原计划留在原地。仅在确认需要处理时重新纳入。'
      : '请核对文件后指定目录。未确认时这份文件留在原处。';
  const hint = f.model_folder ? `<p class="muted">模型建议「${esc(f.model_folder)}」 · ${esc(f.model_reason)}</p>` : '';
  const buttons = [{text:'留在原处', cls:'ghost', onClick:closeModal}];
  function confirm(folder) {
    if (missingFolder({target_folder:folder})) { toast('请填写目标目录', 'warn'); return; }
    f.confirmed_review = true;
    f.ignored = false;
    f.target_folder = folder.trim();
    f.selected = true;
    closeModal(); renderFiles(); updateSelection();
  }
  if (f.rule_conflict) {
    buttons.push({text:'采用 AI 目录', cls:'outline', onClick:()=>confirm(f.model_folder)});
  }
  buttons.push({text:'确认并勾选', cls:'primary', onClick:()=>confirm($('#resolveFolder').value)});
  openModal('单独核对文件', `<div class="review-file">${esc(f.name)}</div><p>${reason}</p>${hint}
    <div class="field"><label for="resolveFolder">归入目录${f.rule_conflict ? '（已填入命中的规则）' : ''}</label>
    <input id="resolveFolder" maxlength="180" value="${esc(missingFolder(f) ? '' : f.target_folder)}" placeholder="输入要归入的目录"></div>`, buttons);
  $('#resolveFolder').focus();
}

function comparePlan() {
  const rows = state.files.filter(f => f.mode === 'ai');
  const filtered = rows.filter(f => f.time_excluded).length;
  const changed = rows.filter(f => f.model_folder && f.model_folder !== f.local_folder).length;
  const body = rows.map(f => `<tr><td>${esc(f.name)}</td><td>${esc(f.local_folder)}</td>
    <td><b>${esc(f.model_folder || (f.action === 'ignore' ? '跳过' : '待核对'))}</b>
      <div class="fmeta">${esc(f.model_reason || f.reason)}</div></td>
    <td>${f.selected && movable(f) ? esc(f.target_folder) + '<div class="fmeta">' + esc(f.new_filename) + '</div>' : '留在原处'}
      ${dirty(f) ? '<span class="flag edit">已修改</span>' : ''}</td></tr>`).join('');
  openModal('本地规则与 AI 对比', `<p>本次对照 ${rows.length} 份${filtered?'，其中本机排除 '+filtered+' 份':''}，${changed} 份的 AI 目录与本地规则不同。最终以你的勾选和修改为准。</p>
    <table class="detail-table compare-table"><thead><tr><th>原文件</th><th>本地规则</th><th>AI 建议与依据</th><th>本次选择</th></tr></thead>
      <tbody>${body}</tbody></table>`, [{text:'回到预览',cls:'primary',onClick:closeModal}]);
}

function showSteps() {
  const plan = state.plan || {};
  const usage = plan.usage || {};
  openModal('本次分析步骤', `<p>规划 ${usage.rounds || 0} 轮 · 正文 ${usage.summaries || 0} 份 · 图片 ${usage.images || 0} 张 · 本地比对 ${usage.compared || 0} 份</p>
    <ol class="step-list">${(plan.steps || []).map(t => `<li>${esc(t)}</li>`).join('')}</ol>`,
    [{text:'关闭',cls:'primary',onClick:closeModal}]);
}

function hidePlan() { $('#planCard').classList.add('hidden'); state.plan = null; }
function renderPlan(plan) {
  state.plan = plan;
  const skipped = plan.items.filter(it => it.action === 'ignore').length;
  const pending = plan.items.filter(it => it.action === 'review').length;
  $('#planSummary').textContent = plan.plan_summary || '请核对归档计划，再确认移动。';
  $('#planCount').textContent = `${plan.items.length} 份 · 跳过 ${skipped} · 待核对 ${pending}`;
  $('#planSkipped').textContent = plan.date_window || '';
  $('#planCard').classList.remove('hidden');
}

async function doLocal() {
  if (!state.files.length) return;
  showLoading('正在生成本地建议…');
  try {
    const r = await call('local_analyze', state.revision);
    if (!r.ok) throw Error(r.error);
    state.revision = r.revision;
    state.mode = 'local'; state.needsFallback = false;
    hidePlan();
    applyItems(r.items, 'local');
    renderFiles(); updateSelection();
    if ($('#agentInput').value.trim()) showBanner('本地规则无法理解自然语言指令。已保留排除项，请逐一核对。', false);
    else hideBanner();
    toast('已更新本地建议', 'success');
  } catch (e) { toast(e.message, 'error'); }
  finally { hideLoading(); }
}

async function runAnalyze() {
  if (!$('#modal').classList.contains('hidden') || loadingCount) return;
  const s = state.settings;
  const local = isLocalUrl(s.api_base_url);
  if (!s.api_base_url || (!s.has_api_key && !local)) {
    openModal('先连接一个模型', '<p>本机预览已经可用。你可以配置远程接口或本机模型，再比较两种整理结果。</p>', [
      {text:'保留本地建议',cls:'ghost',onClick:closeModal},
      {text:'前往设置',cls:'primary',onClick:()=>{closeModal();showPage('settings');$('#setBaseUrl').focus();}},
    ]);
    return;
  }
  const selected = state.files.filter(f => f.selected && movable(f) && f.action !== 'ignore');
  if (!selected.length) { toast('请先选择需要分析的文件', 'warn'); return; }
  const ids = selected.map(f => f.file_id);
  const text = $('#agentInput').value.trim();
  const vision = s.vision_enabled === '1' && selected.some(f => f.vision || /\.(png|jpe?g|webp|bmp)$/i.test(f.name));
  let request = 0;
  let grant = null;
  const body = `<p class="scope-note">仅分析当前勾选的文件，归档前还需你确认。完整路径和规则库留在本机。</p>
    <fieldset class="mode-options"><legend>允许模型使用的资料</legend>
      <label><input type="radio" name="scope" value="names">仅文件名</label>
      <label><input type="radio" name="scope" value="summary" ${local?'':'checked'}>按需读取摘要</label>
      <label title="使用设置中指定的本机模型"><input type="radio" name="scope" value="local" ${local?'checked':'disabled'}>仅本机模型</label>
    </fieldset>
    <label id="visionOption" class="vision-permit ${vision?'':'hidden'}"><input id="permitVision" type="checkbox">允许发送压缩后的图片（最多 6 张）</label>
    <div id="scopeDetail" aria-live="polite"></div>
    ${selected.some(dirty)?'<p class="err-text">重新分析将替换所选行的手动修改。</p>':''}`;
  openModal('确认分析范围', body, [
    {text:'取消', cls:'ghost', onClick:closeModal},
    {text:'确认分析', cls:'primary', onClick:()=>{ if(grant){closeModal(); startAnalysis(grant,text);} }},
  ]);
  const box = $('#scopeDetail');
  const submit = $('#modalFoot .primary');
  const refresh = async () => {
    const seq = ++request;
    grant = null; submit.disabled = true;
    const mode = $('#modalBody [name="scope"]:checked').value;
    $('#visionOption').classList.toggle('hidden', !vision || mode === 'names');
    const allow = vision && mode !== 'names' && $('#permitVision').checked;
    box.textContent = '正在本机核对文件范围…';
    try {
      const info = await call('prepare_analysis', state.revision, ids, text, mode, allow);
      if (seq !== request || !box.isConnected) return;
      if (!info.ok) throw Error(info.error);
      const source = mode === 'names' ? '仅文件名、临时编号和本次指令' :
        '文件名、临时编号、大小、修改时间、本次指令，按需提供每份正文前 500 字和文件比对结果';
      box.innerHTML = `<div class="scope-summary">
        <div><span>接收服务</span><b>${esc(info.address)}</b></div>
        <div><span>模型</span><b>${esc(info.model)}${info.image_count ? ' ／ '+esc(info.vision_model) : ''}</b></div>
        <div><span>资料</span><b>${source}${info.image_count ? '，最多 '+info.image_count+' 张压缩图' : '，不含图片内容'}</b></div>
        ${info.window ? '<div><span>本机筛选</span><b>'+esc(info.window)+'，排除 '+info.outside+' 份</b></div>' : ''}
        <div><span>请求上限</span><b>${info.max_rounds} 轮规划${info.image_count?'，另有最多 '+info.image_count+' 次图片识别':''}</b></div>
        </div><details class="scope-names"><summary>核对 ${info.count} 份文件名</summary>
        <p>${info.names.map(esc).join('、') || '全部位于时间范围之外，本次不发送。'}</p></details>`;
      grant = info.token;
      submit.textContent = info.count ? '确认分析' : '应用本机筛选';
      submit.disabled = false;
    } catch (e) {
      if (seq === request) box.textContent = e.message;
    }
  };
  $$('#modalBody input').forEach(el => el.addEventListener('change', refresh));
  await refresh();
}

async function startAnalysis(token, instruction) {
  state.aiRequested = true;
  const stop = $('#stopAnalysis');
  stop.disabled = false;
  stop.classList.remove('hidden');
  stop.onclick = async () => {
    stop.disabled = true;
    $('#loadingText').textContent = '本轮请求结束后将停止…';
    await call('cancel_analysis', token);
  };
  showLoading('正在准备分析…');
  let running = true;
  let timer;
  const poll = async () => {
    if (!running) return;
    try {
      const p = await call('analysis_progress', token);
      if (running && !stop.disabled && p.ok && p.steps.length) {
        $('#loadingText').textContent = p.steps[p.steps.length - 1];
      }
    } catch (_) { /* 进度刷新不改变分析结果 */ }
    if (running) timer = setTimeout(poll, 350);
  };
  timer = setTimeout(poll, 200);
  try {
    const res = await call('analyze', token);
    if (res.cancelled) { toast(res.error, 'info'); return; }
    if (!res.ok) throw Error(res.error || '分析失败');
    state.revision = res.revision;
    state.mode = 'ai'; state.needsFallback = false;
    state.appliedText = instruction;
    applyItems(res.items, 'ai');
    renderPlan(res);
    renderFiles(); updateSelection();
    hideBanner();
    if (res.warning) showBanner(res.warning, !!res.can_fallback);
    toast(res.usage?.rounds ? '分析完成，请核对文件去向' : '范围内没有文件，本次未发送', res.warning ? 'warn' : 'success');
  } catch (e) {
    state.needsFallback = true;
    updateSelection();
    showBanner(e.message + '。已保留预览，可重试或改用本地规则。', true);
  } finally {
    running = false; clearTimeout(timer); stop.classList.add('hidden');
    stop.onclick = null;
    hideLoading();
  }
}

function executeArchive() {
  if (state.needsFallback) return;
  const selected = state.files.filter(f => f.selected && movable(f));
  if (!selected.length) { toast('请先勾选可归档文件', 'warn'); return; }
  const remaining = state.files.length - selected.length;
  const text = $('#agentInput').value.trim();
  const stale = state.mode === 'ai' ? text !== state.appliedText : !!text;
  const unresolved = selected.filter(f => f.confirmed_review).length;
  const html = `<p>已选 <b>${selected.length}</b> 份，另有 ${remaining} 份保留在原处。${unresolved ? '其中 '+unresolved+' 份由你单独确认。':''}</p>
      ${stale ? '<p class="err-text">当前指令尚未应用，将按表格中的预览执行。</p>' : ''}
      <div class="scope-summary destinations">${selected.slice(0,8).map(f=>`<div><span>${esc(f.name)}</span><b>${esc(f.target_folder)} / ${esc(f.new_filename || f.name)}</b></div>`).join('')}
      ${selected.length>8 ? '<p>其余 '+(selected.length-8)+' 份见预览。</p>' : ''}</div>
      <p class="muted">移动前会核对文件。已就位的文件不改名，失败项会保留在列表里。</p>`;
  openModal('确认归档', html, [
    {text:'取消',cls:'ghost',onClick:closeModal},
    {text:'确认归档',cls:'primary',onClick:()=>{closeModal();doExecute(selected);}},
  ]);
}

function reportHtml(r) {
  if (!r || r.scanned == null) return '';
  const access = r.considered ? `${Math.round(100*r.accepted/r.considered)}%（${r.accepted}/${r.considered}）` : '无可比较建议';
  return `<section class="batch-report">
    <div class="report-title"><b>归档报告</b><span>本批预览 ${r.scanned} 份</span></div>
    <div class="report-cells">${[
      ['成功移动',r.moved],['操作失败',r.failed],['已在原位',r.in_place],['指令跳过',r.ignored],
      ['待核对',r.pending],['未勾选',r.unselected],
    ].map(([label,num])=>`<div><b>${num || 0}</b><span>${label}</span></div>`).join('')}</div>
    <p class="summary-line">疑似重复 ${r.duplicate_groups} 组　规则命中 ${r.hits} 份　人工修改 ${r.manual} 份</p>
    <details><summary>AI 建议采纳率　${access}</summary>
    <p>以成功移动且有完整模型建议的文件为基数，目录和文件名都采用原建议才计入采纳。自动避让重名不会影响结果。撤回后保留本次记录。</p>
    ${r.date_window ? '<p>'+esc(r.date_window)+'</p>' : ''}</details></section>`;
}

function parseRecord(value) {
  if (typeof value === 'object') return value || {};
  try { return JSON.parse(value || '{}'); } catch (_) { return {}; }
}

function describeImpact(info) {
  if (info.conflicts.length) return '与已有规则冲突，已指向「' + info.conflicts.join('、') + '」';
  if (info.duplicate) return '已有相同的启用规则';
  if (!info.total) return '扫描后可预览匹配的文件。';
  let text = `匹配本次扫描的 ${info.count} / ${info.total} 份`;
  if (info.examples.length) text += '，包括 ' + info.examples.join('、');
  if (info.overlap) text += `。其中 ${info.overlap} 份也符合其他目录的规则，请核对。`;
  return text;
}

async function impactForForm() {
  const el = $('#rulePreview');
  const pattern = $('#rulePattern').value.trim();
  const target = $('#ruleTarget').value.trim();
  const entry = {pattern, match_type:$('#ruleType').value, target_folder:target};
  const key = JSON.stringify([entry, state.editingRuleId]);
  el.dataset.key = key;
  el.classList.toggle('hidden', !pattern || !target);
  if (!pattern || !target) return;
  try {
    const res = await call('preview_rules', [entry], state.editingRuleId);
    if (el.dataset.key !== key) return;
    el.textContent = res.ok ? describeImpact(res.impacts[0]) : res.error;
    el.classList.toggle('err-text', !res.ok || !!res.impacts[0].conflicts.length);
  } catch (e) { el.textContent = e.message; }
}

async function impactForCard() {
  const card = $('#learnCard');
  if (!card) return;
  const rows = $$('.learn-list .learn-row', card);
  const candidates = rows.map(row => ({
    pattern:$('.learn-pattern',row).value.trim(),
    match_type:$('.learn-type',row).value,
    target_folder:$('.learn-target',row).textContent,
  }));
  const seq = String(Number(card.dataset.seq || 0) + 1);
  card.dataset.seq = seq;
  const save = $('[data-learn="save"]',card);
  save.disabled = true;
  try {
    // 分别预览，不让未勾选的候选阻塞其他项。提交时后端再作交叉校验。
    await Promise.all(rows.map(async (row,i) => {
      const out = $('.impact',row), check = $('.learn-check',row);
      const res = await call('preview_rules', [candidates[i]]);
      if (card.dataset.seq !== seq || !row.isConnected) return;
      const info = res.ok && res.impacts[0];
      const bad = !info || !!info.conflicts.length || info.duplicate;
      out.textContent = info ? describeImpact(info) : res.error;
      out.classList.toggle('err-text', bad);
      check.disabled = bad;
      if (bad || (!row.dataset.ready && info.overlap)) check.checked = false;
      row.dataset.ready = '1';
    }));
  } catch (e) {
    toast('预览匹配范围失败，请重新核对规则', 'error');
    return;
  }
  if (card.dataset.seq === seq) save.disabled = false;
}

function bindReviewEvents() {
  $('#btnCompare').addEventListener('click', comparePlan);
  $('#btnSteps').addEventListener('click', showSteps);
  $('#fileTbody').addEventListener('click', e => {
    const b = e.target.closest('[data-review]');
    if (b) reviewOne(Number(b.dataset.review));
  });
  $('#ruleForm').addEventListener('input', debounce(impactForForm, 180));
  const recalc = debounce(impactForCard, 200);
  $('#modalBody').addEventListener('input', e => {
    const row = e.target.closest('.learn-row');
    if (!row || e.target.classList.contains('learn-check')) return;
    $('.learn-check',row).checked = false;
    $('[data-learn="save"]').disabled = true;
    recalc();
  });
}
