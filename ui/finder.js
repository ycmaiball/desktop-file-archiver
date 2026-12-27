'use strict';

const finder = {
  sources: [], extra: [], page: 1, sequence: 0, detail: 0, selected: null,
  items: [], related: [], busy: false, expandedFor: '',
};

async function findCall(method, ...args) {
  const result = await call(method, ...args);
  if (!result.ok) throw new Error(result.error || '寻档操作未完成');
  return result;
}

async function findAction(action) {
  try { await action(); }
  catch (e) { toast(e.message, 'error', 5000); }
}

function findOptions(first, list) {
  return `<option value="">${esc(first)}</option>` +
    list.map(v => `<option>${esc(v)}</option>`).join('');
}

async function loadFinder() {
  return findAction(async () => {
    const info = await findCall('finder_status');
    const entries = finder.sources = info.sources;
    $('#findIntro').hidden = !!entries.length;
    $('#findDesk').hidden = !entries.length;
    if (!entries.length) {
      finder.sequence++;
      finder.detail++;
      finder.items = finder.related = [];
      finder.selected = null;
      $('#findList').replaceChildren();
      $('#findDetail').replaceChildren();
      resetFinder();
      return;
    }
    const count = entries.reduce((n, s) => n + s.count, 0);
    const details = entries.reduce((n, s) => n + s.enriched, 0);
    $('#findStats').innerHTML = `<b>${count}</b> 份文件　·　${entries.length} 个目录　·　${details} 份有内容线索`;
    $('#findStats').title = info.fts ? '本机 SQLite 全文索引' : '本机 SQLite 子串匹配';
    const source = $('#findSource'), previous = source.value;
    source.innerHTML = findOptions('全部目录', []) + entries.map(s =>
      `<option value="${s.id}" title="${esc(s.root)}">${esc(baseName(s.root) || s.root)}</option>`).join('');
    if (entries.some(x => String(x.id) === previous)) source.value = previous;
    $('#findExamples').hidden = !entries.some(s => s.root.includes('寻档练习'));
    await runFinder();
    if ($('#page-finder').classList.contains('active')) $('#findQuery').focus();
  });
}

async function chooseFindSource(demo) {
  const ticket = await findCall('choose_source', demo);
  if (ticket.cancelled) return;
  openModal('确认本机索引范围', `<div class="find-consent">
    <p>${demo ? '已在独立目录生成 7 份练习材料。' : ''}以下目录将在确认后加入智能寻档。</p>
    <div class="find-path">${esc(ticket.root)}</div>
    <label><input type="checkbox" id="findDeep" ${demo ? 'checked' : ''}>包含子目录</label>
    <label><input type="checkbox" id="findBody" ${demo ? 'checked' : ''}>提取文档和代码正文，估算图片底色</label>
    <p class="muted">不勾选内容提取时，仅保存名称、路径、时间等文件信息。开启后，每份支持的文件最多保存 16,000 字，PDF 最多读取前 40 页。图片只记录边缘主色。</p>
    <p class="find-notice">索引以明文保存在本机数据目录。请避开敏感资料。建立索引不调用模型，不会移动或修改原文件。</p></div>`, [
    {text:'取消', onClick:closeModal},
    {text:'建立索引', cls:'primary', onClick:() => {
      const deep = $('#findDeep').checked, body = $('#findBody').checked;
      closeModal();
      resetFinder();
      if (demo && deep && body) $('#findQuery').value = '二叉树';
      findAction(() => updateFindSource('index_folder', ticket.token, deep, body));
    }},
  ]);
}

function offerFindDemo() {
  openModal('生成寻档练习', '选择一个保存位置。管家会新建独立目录，写入 7 份虚构的课程和社团资料，包括一份标为上个月修改的实验报告。生成后可以选择是否建立索引。', [
    {text:'取消', onClick:closeModal},
    {text:'选择保存位置', cls:'primary', onClick:() => {
      closeModal(); findAction(() => chooseFindSource(true));
    }},
  ]);
}

async function updateFindSource(method, ...args) {
  if (finder.busy) return;
  finder.busy = true;
  showLoading('正在扫描目录…');
  const stop = $('#findCancel');
  stop.classList.remove('hidden');
  stop.disabled = false;
  let pending = false;
  const timer = setInterval(async () => {
    if (pending) return;
    pending = true;
    try {
      const p = await findCall('index_progress');
      if (finder.busy && p.busy && p.total && !stop.disabled) {
        $('#loadingText').textContent = `正在更新索引　${p.done} / ${p.total}`;
      }
    } catch (_) { /* 最终状态由主请求返回 */ }
    finally { pending = false; }
  }, 320);
  try {
    const r = await findCall(method, ...args);
    if (r.cancelled) toast('已停止，本次变更未保存', 'info');
    else toast(`新增 ${r.added}　更新 ${r.changed}　复用 ${r.unchanged}　移除 ${r.removed}　跳过 ${r.skipped}`, 'success', 4500);
  } finally {
    clearInterval(timer);
    finder.busy = false;
    stop.classList.add('hidden');
    hideLoading();
    await loadFinder();
  }
}

function manageFinder() {
  openModal('管理本机索引', `<p>在软件外新增、修改或移动文件后，请刷新对应目录。移除只会清除该目录的索引。</p>
    <div class="find-sources">${finder.sources.map(s => `<article>
      <div><strong>${esc(s.root)}</strong>
        <p>${s.count} 份文件 · ${s.recursive ? '含子目录' : '仅本层'} · ${s.content ? '内容检索' : '仅文件信息'}</p>
        <small>上次更新　${esc(s.updated)}</small></div>
      <button class="btn ghost sm" data-refresh-source="${s.id}">刷新</button>
      <button class="btn danger sm" data-drop-source="${s.id}">移除</button>
    </article>`).join('')}</div>`, [
    {text:'生成寻档练习', cls:'outline', onClick:offerFindDemo},
    {text:'完成', cls:'primary', onClick:closeModal},
  ]);
  $$('.find-sources [data-refresh-source]').forEach(b => b.onclick = () => {
    closeModal();
    findAction(() => updateFindSource('refresh_index', +b.dataset.refreshSource));
  });
  $$('.find-sources [data-drop-source]').forEach(b => b.onclick = () => {
    const entry = finder.sources.find(s => s.id === +b.dataset.dropSource);
    openModal('移除索引', `<p>移除以下目录的 ${entry.count} 条本地索引记录？原文件和归档历史将保留。</p>
      <div class="find-path">${esc(entry.root)}</div>`, [
      {text:'取消', onClick:manageFinder},
      {text:'确认移除', cls:'danger', onClick:() => findAction(async () => {
        closeModal();
        await findCall('remove_index', entry.id);
        await loadFinder();
        toast('已移除索引，原文件保留在原处');
      })},
    ]);
  });
}

function resetFinder() {
  for (const sel of ['#findQuery','#findKind','#findSource','#findPeriod','#findOrder']) $(sel).value = '';
  finder.extra = [];
  finder.expandedFor = '';
}

function findHighlight(text, words) {
  if (!words.length || !text) return esc(text);
  const parts = [...words].sort((a,b) => b.length - a.length).map(s => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));
  return text.split(new RegExp('(' + parts.join('|') + ')', 'ig'))
    .map((s, i) => i % 2 ? `<mark>${esc(s)}</mark>` : esc(s)).join('');
}

function findIcon(item) {
  const suffix = item.ext.slice(1,6).toUpperCase() || 'FILE';
  const color = ({DOCX:'word', PDF:'pdf', PPTX:'pdf', PPT:'pdf', PY:'code', JS:'code', MD:'note', TXT:'note'})[suffix] || '';
  return `<span class="find-ext ${color}">${esc(suffix)}</span>`;
}

async function runFinder(page = 1) {
  const seq = ++finder.sequence;
  const q = $('#findQuery').value.trim();
  if (q !== finder.expandedFor) finder.extra = [];
  const filters = {kind:$('#findKind').value, period:$('#findPeriod').value,
    sort:$('#findOrder').value, source:$('#findSource').value};
  $('#findSummary').textContent = '正在本机查找…';
  try {
    const r = await findCall('find_files', q, filters, finder.extra, page);
    if (seq !== finder.sequence) return;
    finder.items = r.items;
    finder.page = r.page;
    const tags = [...r.terms, r.period ? '修改于' + r.period : '', r.kind].filter(Boolean);
    $('#findSummary').innerHTML = `<strong>${q || tags.length ? '找到' : '全部'} ${r.total} 份</strong>` +
      tags.map(t => `<span>${esc(t)}</span>`).join('') +
      (r.extra.length ? `<button class="find-link" id="findDropExtra">移除 AI 扩展 · ${esc(r.extra.join('、'))} ×</button>` : '');
    if ($('#findDropExtra')) $('#findDropExtra').onclick = () => { finder.extra = []; runFinder(); };
    const list = $('#findList');
    list.innerHTML = r.items.map((f,i) => `<button class="find-row" data-file-index="${i}" aria-pressed="false">
      ${findIcon(f)}<span class="find-row-text">
        <b title="${esc(f.path)}">${findHighlight(f.name, f.hits)}</b>
        <small>${esc(f.modified.slice(0,10))}　·　${esc(f.reasons.join(' / ') || f.size)}</small>
        <span>${findHighlight(f.excerpt || f.path, f.hits)}</span></span></button>`).join('');
    $('#findPane').classList.toggle('no-hits', !r.items.length);
    if (r.items.length) {
      selectFound(0);
    } else {
      finder.detail++;
      $('#findDetail').replaceChildren();
      list.innerHTML = `<div class="find-none"><b>没有找到匹配文件</b>
        <p>试试更短的关键词、重置筛选，或在管理索引中刷新目录。</p>
        <p>只收录文件信息的目录无法按正文查找。用双引号可保留原词。</p></div>`;
    }
    list.scrollTop = 0;
    const pager = $('#findPager');
    pager.hidden = r.pages <= 1;
    pager.innerHTML = `<button class="btn ghost sm" ${r.page === 1 ? 'disabled' : ''}>上一页</button>${r.page} / ${r.pages}
      <button class="btn ghost sm" ${r.page === r.pages ? 'disabled' : ''}>下一页</button>`;
    pager.firstElementChild.onclick = () => runFinder(r.page - 1);
    pager.lastElementChild.onclick = () => runFinder(r.page + 1);
  } catch (e) {
    if (seq === finder.sequence) {
      finder.detail++;
      $('#findDetail').replaceChildren();
      $('#findList').replaceChildren();
      $('#findPane').classList.add('no-hits');
      $('#findPager').hidden = true;
      $('#findSummary').textContent = e.message;
    }
  }
}

function selectFound(index) {
  finder.selected = finder.items[index];
  $$('.find-row').forEach((b,i) => b.setAttribute('aria-pressed',i === index ? 'true' : 'false'));
  showFound(finder.selected);
}

async function showFound(f) {
  if (!f) return;
  const seq = ++finder.detail;
  const back = finder.selected.id !== f.id;
  const pane = $('#findDetail');
  pane.innerHTML = `<div class="find-detail-head">
    ${back ? '<button class="find-link" id="findBack">← 返回所选文件</button>' : '<span>文件详情</span>'}
    <small>${esc(f.size)}</small></div>
    <h3>${findHighlight(f.name, f.hits)}</h3>
    <div class="find-fullpath" title="${esc(f.path)}">${esc(f.path)}</div>
    <small>修改于 ${esc(f.modified)}</small>
    ${f.stale ? '<p class="find-notice">文件已变化或离线，请刷新该目录的索引。</p>' : `
    <div class="find-actions">
      ${f.openable ? '<button class="btn primary sm" data-visit="open"><svg><use href="#i-open"/></svg>打开文件</button>' : ''}
      <button class="btn outline sm" data-visit="reveal"><svg><use href="#i-location"/></svg>定位文件</button>
      <button class="btn ghost sm" id="findVersion" title="管理这个文件的版本"><svg><use href="#i-versions"/></svg>版本管理</button>
    </div>
    ${f.excerpt ? `<p class="find-excerpt">${findHighlight(f.excerpt, f.hits)}</p>` : ''}
    <div class="find-rel">关联文件 <span id="findRelCount"></span></div>
    <div id="findRelated" aria-live="polite">正在查找关联…</div>`}`;
  pane.scrollTop = 0;
  if (back) $('#findBack').onclick = () => showFound(finder.selected);
  if (f.stale) return;
  $('#findVersion').onclick = () => prepareVersionFiles('finder', f.id);
  $$('[data-visit]',pane).forEach(btn => btn.onclick = () =>
    findAction(() => findCall('visit_result', f.id, btn.dataset.visit === 'reveal')));
  try {
    const res = await findCall('related_files', f.id);
    if (seq !== finder.detail) return;
    finder.related = res.items;
    $('#findRelCount').textContent = res.items.length;
    $('#findRelated').innerHTML = res.items.map((other,i) =>
      `<button class="find-other" data-related-index="${i}" title="${esc(other.path)}">
        ${findIcon(other)}<span><b>${esc(other.name)}</b><small>${esc(other.reasons.join(' · '))}</small></span>
        <i>›</i></button>`).join('') || '在已收录的文件中，暂未发现共同线索。';
  } catch (e) {
    if (seq === finder.detail) $('#findRelated').textContent = e.message;
  }
}

function confirmFindExpansion() {
  const q = $('#findQuery').value.trim();
  if (!q) { $('#findQuery').focus(); toast('先输入想查找的内容', 'warn'); return; }
  const {api_base_url: url, model_name: model} = state.settings;
  openModal('确认用 AI 扩展搜索词', `<p>本次将向以下接口发送搜索框中的文字，请检查是否含有隐私信息。</p>
    <div class="find-path">${esc(q)}</div>
    <p>${esc(model)}　·　${esc(url)}</p>
    <p class="muted">模型只负责提供相关词。管家不会附加索引、路径、文件内容或搜索结果，匹配仍在本机完成。</p>`, [
    {text:'取消', onClick:closeModal},
    {text:'发送搜索词',cls:'primary',onClick:() => findAction(async () => {
      closeModal();
      finder.extra = [];
      await runFinder();
      const seq = finder.sequence;
      const button = $('#findExpand');
      button.disabled = true;
      button.textContent = '扩展中…';
      try {
        const r = await findCall('expand_search', q, url, model);
        if (seq !== finder.sequence || q !== $('#findQuery').value.trim()) return;
        finder.expandedFor = q;
        finder.extra = r.words;
        await runFinder();
      } finally {
        button.disabled = false;
        button.textContent = 'AI 扩展词';
      }
    })},
  ]);
}

function bindFinderEvents() {
  $('#findKind').innerHTML = findOptions('全部类型', ['文档','课件','图片','代码','表格','视频','音频','压缩包','PDF','Word','PPT','文本']);
  $('#findPeriod').innerHTML = findOptions('不限时间', ['今天','昨天','本周','上周','本月','上个月','最近7天','最近30天','今年','去年']);
  $$('[data-find-add]').forEach(b => b.onclick = () => findAction(() => chooseFindSource(false)));
  $('#findDemo').onclick = offerFindDemo;
  $('#findManage').onclick = manageFinder;
  $('#findCancel').onclick = () => findAction(async () => {
    $('#findCancel').disabled = true;
    $('#loadingText').textContent = '正在停止，等待当前文件读取完成…';
    await findCall('index_progress', true);
  });
  $('#findReset').onclick = () => { resetFinder(); runFinder(); $('#findQuery').focus(); };
  $('#findForm').onsubmit = e => { e.preventDefault(); finder.extra = []; runFinder(); };
  $('#findExpand').onclick = confirmFindExpansion;
  $$('.find-filters select').forEach(s => s.onchange = () => runFinder());
  $$('#findExamples button').forEach(b => b.onclick = () => {
    resetFinder(); $('#findQuery').value = b.textContent; runFinder();
  });
  $('#findList').onclick = e => {
    const row = e.target.closest('[data-file-index]');
    if (row) selectFound(+row.dataset.fileIndex);
  };
  $('#findDetail').addEventListener('click', e => {
    const row = e.target.closest('[data-related-index]');
    if (row) showFound(finder.related[+row.dataset.relatedIndex]);
  });
}
