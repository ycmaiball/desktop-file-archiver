'use strict';

/* 页面只持有条目编号、元数据和可见的差异，文件内容由本机版本库管理。 */
const versions = {
  data: null, active: 0, tab: 'history', request: 0, comparison: 0,
  left: null, right: null, checking: false,
};
const vSeq = n => 'V' + String(n).padStart(2,'0');
const vSize = n => n < 1024 ? n+' B' : n < 1048576 ? (n/1024).toFixed(1)+' KB' : (n/1048576).toFixed(1)+' MB';
const vStatus = {saved:'已保存', changed:'有新修改', missing:'原件不可用'};
const vBtn = (text, cls, onClick) => ({text, cls, onClick});
const vCancel = () => vBtn('取消', 'ghost', closeModal);

async function vCall(name, ...args) {
  const res = await call(name, ...args);
  if (!res || !res.ok) throw Error(res?.error || '版本操作未完成');
  return res;
}

async function vDo(fn, label) {
  if (label) showLoading(label);
  try { return await fn(); }
  catch (e) { toast(e.message, 'error', 5200); }
  finally { if (label) hideLoading(); }
}

function vDemo() {
  openModal('用四份实验报告练习', '选择保存位置后，会在独立文件夹里生成初稿、修订稿、修订稿副本和终版。下一步可以核对工作文件，再决定是否加入版本库。', [
    vCancel(), vBtn('选择保存位置','primary',() => { closeModal(); prepareVersionFiles('demo'); }),
  ]);
}

function prepareVersionFiles(mode, ident = 0) {
  return vDo(async () => {
    const r = await vCall('prepare_versions', mode, ident);
    if (r.cancelled) return;
    const multi = r.files.length > 1;
    const advice = {
      pick: '可同时选中同一文件的多份旧稿。请去掉无关的文件。',
      demo: '4 份练习稿中有一份内容完全相同的副本，连续相同的版本会自动跳过。',
      finder: multi ? '还找到了名称相近的已索引文件。请勾选其中属于同一份作品的旧稿。' : '请确认要在本机保存这份文件的完整副本。',
      save: '将工作文件当前已写入磁盘的内容保存为新版本。内容未变时不会增加版本。',
      relink: '将来从新位置保存版本。旧记录会保留，路径变化后需重新开启自动保存。',
    };
    const rows = r.files.map((file, i) => `<div class="v-source">
      <input type="checkbox" data-v-include="${i}" aria-label="收录 ${esc(file.name)}" ${i === r.working || mode !== 'finder' ? 'checked' : ''}>
      <div><b>${esc(file.name)}</b><span>${esc(file.modified)}　·　${vSize(file.size)}</span><small>${esc(file.path)}</small></div>
      <label><input type="radio" name="vWork" value="${i}" ${i === r.working?'checked':''}>工作文件</label>
    </div>`).join('');
    const title = mode === 'save' ? '保存新版本' : mode === 'relink' ? '重新关联工作文件' : '加入版本管理';
    openModal(title, `<div class="v-confirm"><p>${advice[mode]}</p>
      ${multi ? '<p class="muted">旧稿按修改时间由早到晚排列，工作文件最后保存。只有工作文件用于后续保存。</p>' : ''}
      <div class="v-sources">${rows}</div>
      <label class="v-note">工作文件备注（选填）<input id="vNote" maxlength="120" placeholder="例如　补充边界测试，准备提交"></label>
      <p class="find-notice">版本库在本机以明文保存完整内容，不会上传。请避开敏感文件。单份上限 200 MB。</p></div>`, [
      vCancel(), vBtn(mode === 'save' ? '确认保存' : '确认收录','primary',() => {
        const selected = $$('[data-v-include]:checked').map(el => +el.dataset.vInclude);
        const working = +$('input[name=vWork]:checked').value;
        if (!selected.includes(working)) { toast('请勾选工作文件', 'warn'); return; }
        const note = $('#vNote').value;
        closeModal();
        vDo(async () => {
          const res = await vCall('save_versions', r.token, selected, working, note);
          versions.active = res.doc;
          versions.tab = 'history';
          $('#vQuery').value = '';
          if ($('#page-versions').classList.contains('active')) await loadVersions();
          else showPage('versions');
          toast(res.added ? `已保存 ${res.added} 个版本${res.skipped ? '，跳过 '+res.skipped+' 份重复内容' : ''}` : '内容没有变化，已保留现有版本', 'info', 3600);
        }, '正在核对文件并保存版本…');
      }),
    ]);
    const update = () => {
      const idx = +$('input[name=vWork]:checked').value;
      $$('[data-v-include]').forEach(b => {
        b.disabled = +b.dataset.vInclude === idx;
        if (b.disabled) b.checked = true;
        b.closest('.v-source').classList.toggle('working',b.disabled);
      });
    };
    $$('input[name=vWork]').forEach(radio => radio.onchange = update);
    update();
  });
}

function loadVersions(doc = versions.active) {
  return vDo(async () => {
    const seq = ++versions.request;
    const data = await vCall('version_library', doc);
    if (seq !== versions.request) return;
    const changed = versions.data?.active?.id !== data.active?.id;
    const advanced = versions.data?.active?.newest !== data.active?.newest;
    versions.data = data;
    versions.active = data.active?.id || 0;
    versions.comparison++;
    $('#vIntro').hidden = !!data.active;
    $('#vDesk').hidden = !data.active;
    if (!data.active) {
      $('#vView').replaceChildren();
      $('#vWorking').replaceChildren();
      $('#vFiles').replaceChildren();
      return;
    }
    if (changed || data.items.length < 2) versions.tab = 'history';
    if (changed || advanced || !data.items.some(i=>i.id===versions.left) || !data.items.some(i=>i.id===versions.right)) {
      versions.left = data.items[1]?.id;
      versions.right = data.items[0]?.id;
    }
    $('#vCount').textContent = data.documents.length;
    $('#vUsage').textContent = `共 ${data.count} 个版本　·　${vSize(data.bytes)}`;
    $('#vUsage').title = '按内容去重后的文件大小，不含数据库管理空间';
    vRenderList();
    const d = data.active;
    $('#vWorking').innerHTML = `<div class="v-workhead"><div>
      <div class="v-eyebrow">工作文件 <span class="v-status ${d.state}">${vStatus[d.state]}</span></div>
      <h2 title="${esc(d.name)}">${esc(d.name)}</h2>
      <p class="v-path" title="${esc(d.path)}">${esc(d.path)}</p></div>
      <button class="btn primary" id="vSave" ${d.state==='missing'?'disabled':''}><svg><use href="#i-plus"/></svg>保存新版本</button></div>
      <div class="v-controls">
        <button id="vLocate" ${d.state==='missing'?'disabled':''}>定位原件</button>
        <button id="vLink">重新关联</button><button id="vForget">移除记录</button>
        <label title="应用运行时约每分钟检查一次"><input id="vAuto" type="checkbox" ${d.auto_save?'checked':''}>自动保存</label>
      </div>
      ${d.notice || d.state==='missing' ? `<p class="find-notice">${esc(d.notice || '原件不可用。仍可取回旧版，也可以重新关联移动后的文件。')}</p>` : ''}`;
    $('#vSave').onclick = () => prepareVersionFiles('save', d.id);
    $('#vLocate').onclick = () => vDo(() => vCall('locate_working_file', d.id));
    $('#vLink').onclick = () => prepareVersionFiles('relink', d.id);
    $('#vForget').onclick = () => vRemove(d);
    $('#vAuto').onchange = e => {
      e.target.checked = !!d.auto_save;
      const toggle = enabled => vDo(async () => {
        closeModal();
        await vCall('version_auto', d.id, enabled);
        await loadVersions(d.id);
        toast(enabled ? '已开启此文件的自动保存' : '已关闭自动保存');
      });
      if (d.auto_save) { toggle(false); return; }
      openModal('为这个文件开启自动保存？', `<div class="find-path">${esc(d.path)}</div>
        <p>开启后随应用启动生效，运行时约每分钟检查一次此路径。磁盘内容有变化且修改已超过 5 秒时，保存完整的本机副本。同一路径换成其他文件也会被保存。</p>
        <p>自动版本满 20 份或路径不可用时暂停，不会删除旧版。手动保存仍可使用。</p>`, [
        vCancel(), vBtn('开启自动保存','primary',() => toggle(true)),
      ]);
    };
    vRenderTab();
  });
}

function vRenderList() {
  const q = $('#vQuery').value.toLowerCase().trim();
  const list = versions.data?.documents || [];
  $('#vFiles').innerHTML = list.filter(d=>d.path.toLowerCase().includes(q)).map(d =>
    `<button class="v-file" data-doc="${d.id}" aria-pressed="${d.id===versions.active}" title="${esc(d.path)}">
      <b>${esc(d.name)}</b><span>${d.count} 个版本${d.final_seq?'　·　'+vSeq(d.final_seq)+' 定稿':''}</span>
      <small>${esc(d.path)}</small>
      ${d.state!=='saved' ? `<small class="v-attention">${vStatus[d.state]}</small>` : ''}
    </button>`).join('') || '<p class="muted">没有匹配的文件</p>';
}

function vRenderTab() {
  const {items,active} = versions.data;
  const history = versions.tab === 'history';
  $('#vHistory').setAttribute('aria-pressed', String(history));
  $('#vCompare').setAttribute('aria-pressed', String(!history));
  $('#vCompare').disabled = items.length < 2;
  $('#vTabNote').textContent = active.final_seq ? vSeq(active.final_seq)+' 已定稿' :
    items.length === 1 ? '再保存一版即可对比' : '共 '+items.length+' 个版本';
  versions.comparison++;
  if (!history) { vDiff(); return; }
  $('#vView').innerHTML = items.map((it,i) => `<article class="v-row" data-rev="${it.id}">
    <div class="v-number">${vSeq(it.seq)}</div>
    <div class="v-summary">
      <div class="v-date"><b>${esc(it.modified.slice(0,16))}</b>
        ${!i ? '<span>最新</span>' : ''}${it.final ? '<span class="v-final">定稿</span>' : ''}
        ${it.automatic ? '<span>自动</span>' : ''}</div>
      <p title="${esc(it.name)}">${esc(!it.note || it.note === '导入旧稿' ? it.name : it.note)}</p>
      <small title="SHA-256　${esc(it.sha)}">${vSize(it.size)}　·　${esc(it.sha.slice(0,10))}　·　留存于 ${esc(it.captured.slice(5,16))}</small>
    </div>
    <div class="v-row-actions">
      ${items.length>1?'<button data-rev-action="diff">对比</button>':''}
      <button data-rev-action="edit">备注与定稿</button>
      <button data-rev-action="restore" class="btn ghost sm">恢复副本</button>
    </div></article>`).join('');
  $('#vView').scrollTop = 0;
}

function vEdit(it) {
  const doc = versions.data.active;
  const buttons = [];
  if (!it.final && doc.count>1) buttons.push(vBtn('删除此版本','danger',()=>vRemove(doc,it)));
  buttons.push(vCancel(), vBtn('保存更改','primary',()=>vDo(async () => {
    await vCall('edit_version', it.id, $('#vEditNote').value, $('#vIsFinal').checked);
    closeModal();
    await loadVersions(doc.id);
  })));
  openModal(vSeq(it.seq)+' · 备注与定稿', `<div class="v-confirm">
    <strong>${esc(it.name)}</strong><p>文件修改时间　${esc(it.modified)}<br>保存版本时间　${esc(it.captured)}</p>
    <p class="v-digest">SHA-256　${esc(it.sha)}</p>
    <label class="v-note">版本备注<input id="vEditNote" maxlength="120" value="${esc(it.note)}" placeholder="记录本次修改"></label>
    <label><input id="vIsFinal" type="checkbox" ${it.final?'checked':''}> 将此版本标为定稿</label>
    <p class="muted">每个文件可标记一份定稿。保存新定稿时会取消旧标记，所有版本内容均保留。</p></div>`, buttons);
}

function vRemove(doc, it) {
  openModal(it?'删除这个版本？':'移除整组版本记录？', `<div class="find-path">${esc(doc.name)}</div>
    <p>${it ? '将永久删除 '+vSeq(it.seq)+' 的快照与备注。' :
      '将停止跟踪并永久删除这组文件的全部 '+doc.count+' 个版本和备注，包括定稿。'}</p>
    <p class="find-notice">此操作无法撤回。原文件和已经恢复的副本会保留。请先取回还需要的版本。</p>`, [
    vCancel(),vBtn(it?'确认删除':'确认移除整组','danger',()=>vDo(async()=>{
      closeModal();
      await vCall('remove_version',doc.id,it?.id || 0,doc.newest);
      await loadVersions();
      toast('版本记录已移除，原文件未改动');
    }, '正在清理版本记录…')),
  ]);
}

function vRestore(it) {
  openModal('恢复为新副本', `<p>${vSeq(it.seq)}　·　${esc(it.name)}　·　${vSize(it.size)}</p>
    <p>选择保存位置后将校验完整内容，使用带版本号的新文件名。同名时自动追加序号，工作文件保持原样。</p>`, [
    vCancel(), vBtn('选择保存位置','primary',()=> {
      closeModal();
      vDo(async () => {
        const r = await vCall('restore_version',it.id);
        if (r.cancelled) return;
        openModal('已恢复副本', `<p>完整内容校验通过，副本已保存。</p><div class="find-path">${esc(r.path)}</div>`, [
          vBtn('关闭','ghost',closeModal),
          vBtn('定位副本','primary',()=>{ closeModal(); vDo(()=>vCall('reveal_file',r.path)); }),
        ]);
      }, '正在校验并恢复副本…');
    }),
  ]);
}

function vDiff() {
  const items = versions.data.items;
  const options = id => items.map(it =>
    `<option value="${it.id}" ${it.id===id?'selected':''}>${vSeq(it.seq)}　${esc(it.modified.slice(0,16))}${it.final?'　定稿':''}</option>`).join('');
  $('#vView').innerHTML = `<div class="v-compare">
    <div class="v-pair">
      <select id="vLeft" aria-label="较早版本">${options(versions.left)}</select>
      <span>→</span><select id="vRight" aria-label="较新版本">${options(versions.right)}</select>
    </div><div id="vResult" aria-live="polite"></div></div>`;
  $('#vView').scrollTop = 0;
  const previous = items.find(x=>x.id===versions.left);
  const current = items.find(x=>x.id===versions.right);
  const seq = ++versions.comparison;
  for (const side of ['left','right']) {
    $(side==='left'?'#vLeft':'#vRight').onchange = e => {
      const id = +e.target.value, other = side==='left'?'right':'left';
      if (id === versions[other]) versions[other] = versions[side];
      versions[side] = id;
      if (versions.left>versions.right) [versions.left,versions.right]=[versions.right,versions.left];
      vDiff();
    };
  }
  $('#vResult').textContent = '正在本机比较…';
  vDo(async () => {
    const res = await vCall('compare_versions', previous.id, current.id);
    if (seq!==versions.comparison || !$('#vResult')) return;
    const header = it => `<div><b>${vSeq(it.seq)}　${esc(it.name)}</b>
      <small title="SHA-256　${esc(it.sha)}">${vSize(it.size)}　·　${esc(it.sha.slice(0,10))}</small></div>`;
    let content;
    const size = (res.delta>0?'+':res.delta<0?'−':'')+vSize(Math.abs(res.delta));
    if (res.same) {
      content = '<p class="v-hint">两个版本的文件内容完全相同。</p>';
    } else if (res.mode === 'images') {
      content = `<p class="v-hint">图像内容或文件信息有变化　·　大小变化 ${size}</p>
        <div class="v-images"><img src="${esc(res.left)}" alt="较早版本"><img src="${esc(res.right)}" alt="较新版本"></div>`;
    } else if (res.mode === 'text') {
      const c = res.counts;
      const cell = (num,line) => `<div><small>${num || ''}</small><span>${esc(line)}</span></div>`;
      content = `<div class="v-stats"><b>＋ 新增 ${c.added}</b><b>− 删除 ${c.removed}</b><b>修改 ${c.changed}</b><span>大小变化 ${size}</span></div>
        ${res.rows.length ? `<div class="v-diff">${res.rows.map(x=>`<div class="${esc(x.kind)}">${cell(x.old,x.left)}${cell(x.new,x.right)}</div>`).join('')}</div>` :
          '<p class="v-hint">文件字节有变化，可提取的文字中未发现差异。格式、图片或其他内容可能不同。</p>'}
        <p class="muted">只列出有变化的行或段落，长行显示变动附近的片段。${res.partial?'内容较长，仅比较前段文字。':''}${res.omitted?'另有 '+res.omitted+' 行未展示。':''}${/\.pdf$/i.test(current.name)?'PDF 至多读取前 40 页。':''}</p>`;
    } else {
      content = `<p class="v-hint">两个文件的内容不同，大小变化 ${size}。此格式或大小无法提供文字对比，可以恢复两份副本，在原应用中查看。</p>`;
    }
    $('#vResult').innerHTML = `<div class="v-diff-head">${header(previous)}${header(current)}</div>${content}
      <div class="v-restore-pair"><button class="btn outline sm" data-recover="${previous.id}">取回 ${vSeq(previous.seq)} 副本</button>
      <button class="btn outline sm" data-recover="${current.id}">取回 ${vSeq(current.seq)} 副本</button></div>`;
  });
}

function bindVersionEvents() {
  $$('[data-v-pick]').forEach(b => b.onclick = () => prepareVersionFiles('pick'));
  $$('[data-v-demo]').forEach(b => b.onclick = vDemo);
  $('#vRefresh').onclick = () => loadVersions();
  $('#vQuery').oninput = vRenderList;
  $('#vFiles').onclick = e => {
    const b = e.target.closest('[data-doc]');
    if (b) loadVersions(+b.dataset.doc);
  };
  $('#vHistory').onclick = () => { versions.tab = 'history'; vRenderTab(); };
  $('#vCompare').onclick = () => { versions.tab = 'compare'; vRenderTab(); };
  $('#vView').onclick = e => {
    const row = e.target.closest('[data-rev-action],[data-recover]');
    if (!row) return;
    const items = versions.data.items;
    const index = items.findIndex(x => x.id === +(row.dataset.recover || row.closest('[data-rev]').dataset.rev));
    const it = items[index];
    if (!it) return;
    if (row.dataset.revAction === 'edit') vEdit(it);
    else if (row.dataset.revAction === 'diff') {
      const newer = Math.min(index, items.length-2);
      versions.left = items[newer+1].id;
      versions.right = items[newer].id;
      versions.tab = 'compare';
      vRenderTab();
    } else vRestore(it);
  };
  // 自动检查在当前窗口存活时运行，不注册系统后台任务。
  setInterval(async () => {
    if (!booted || loadingCount || versions.checking || !$('#modal').classList.contains('hidden')) return;
    versions.checking = true;
    try {
      const r = await vCall('check_versions');
      if (r.paused) toast('有文件暂停自动保存，请在版本管理中检查', 'warn', 5000);
      else if (r.added) toast('自动保存了 '+r.added+' 个版本');
      if ((r.added || r.paused) && $('#page-versions').classList.contains('active')) await loadVersions();
    } catch (e) { toast('自动保存检查失败，'+e.message, 'warn'); }
    finally { versions.checking = false; }
  },60000);
}
