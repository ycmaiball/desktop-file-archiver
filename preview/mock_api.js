/* 浏览器预览用假后端：模拟 window.pywebview.api，仅用于无需桌面壳时查看界面。 */
(function () {
  const STATS = {
    total_files: 42, duplicate_files: 6, batch_total: 5, batch_applied: 4,
    folder_count: 2,
    categories: [
      { category: '文档资料', count: 18 },
      { category: '演示文稿', count: 7 },
      { category: '图片素材', count: 9 },
      { category: '表格数据', count: 5 },
      { category: '发票凭证', count: 3 },
    ],
    trend: [
      { date: '2026-11-25', count: 4 }, { date: '2026-11-26', count: 9 },
      { date: '2026-11-27', count: 2 }, { date: '2026-11-28', count: 12 },
      { date: '2026-11-29', count: 7 }, { date: '2026-11-30', count: 5 },
      { date: '2026-12-01', count: 3 },
    ],
  };
  const FILES = [
    ['《数据结构》第3章 树与二叉树.pdf', '.pdf', '1.2 MB', '第3章 树与二叉树：树的基本概念、二叉树的遍历…'],
    ['实验报告.docx', '.docx', '86 KB', '大学物理实验报告，探究单摆周期与摆长的关系…'],
    ['实验报告_终版(1).docx', '.docx', '91 KB', '大学物理实验报告（修改终版），补充了误差分析…'],
    ['项目结项汇报.pptx', '.pptx', '3.4 MB', '项目结项汇报：目标完成情况、成果展示与后续计划…'],
    ['会议纪要_20240315.txt', '.txt', '12 KB', '本周例会纪要：进度同步、风险项与下周排期…'],
    ['采购清单.md', '.md', '4 KB', '办公用品采购清单：打印纸、墨盒、文件夹…'],
    ['发票_2024年3月.png', '.png', '238 KB', ''],
    ['现场照片_扫描件.jpg', '.jpg', '1.8 MB', ''],
  ];
  const THUMB = 'data:image/svg+xml;utf8,' + encodeURIComponent(
    '<svg xmlns="http://www.w3.org/2000/svg" width="68" height="52"><rect width="68" height="52" fill="#e3eae4"/><rect x="8" y="10" width="52" height="32" fill="#f3eddf" stroke="#2f4c42"/><text x="34" y="32" font-size="10" text-anchor="middle" fill="#b5452d">IMG</text></svg>'
  );
  const scanFiles = FILES.map((f, i) => ({
    file_id: 'f' + (1000 + i),
    name: f[0], ext: f[1], size_text: f[2], mtime: '2026-11-30 1' + (i % 9) + ':2' + i,
    path: 'D:\\演示\\杂乱文件夹\\' + f[0], summary: f[3],
    vision: ['.png', '.jpg', '.jpeg', '.webp'].indexOf(f[1]) >= 0,
    thumb: ['.png', '.jpg', '.jpeg', '.webp'].indexOf(f[1]) >= 0 ? THUMB : '',
  }));
  const items = [
    { file_id: 'f1000', target_folder: '文档资料', new_filename: '数据结构_第3章_树与二叉树.pdf', is_duplicate: false, duplicate_group: '', reason: '教材讲义类文档，归入文档资料' },
    { file_id: 'f1001', target_folder: '文档资料', new_filename: '物理实验报告_单摆.docx', is_duplicate: true, duplicate_group: '实验报告', reason: '实验报告，识别为多版本' },
    { file_id: 'f1002', target_folder: '文档资料', new_filename: '物理实验报告_单摆_终版.docx', is_duplicate: true, duplicate_group: '实验报告', reason: '同一实验报告终版' },
    { file_id: 'f1003', target_folder: '演示文稿', new_filename: '项目结项汇报.pptx', is_duplicate: false, duplicate_group: '', reason: 'PPT 演示文稿' },
    { file_id: 'f1004', target_folder: '文档资料', new_filename: '例会纪要_20240315.txt', is_duplicate: false, duplicate_group: '', reason: '会议纪要文本' },
    { file_id: 'f1005', target_folder: '文档资料', new_filename: '办公用品采购清单.md', is_duplicate: false, duplicate_group: '', reason: '采购清单文档' },
    { file_id: 'f1006', target_folder: '发票凭证', new_filename: '发票_2024年3月.png', is_duplicate: false, duplicate_group: '', reason: '命中「发票」自定义规则' },
    { file_id: 'f1007', target_folder: '待人工确认', new_filename: '现场照片_扫描件.jpg', is_duplicate: false, duplicate_group: '', reason: '纯图片无摘要，需人工确认' },
  ];
  const batches = [
    { id: 5, created_at: '2026-12-01 10:22:31', folder_path: 'D:\\演示\\杂乱文件夹', folder_alias: '演示资料', total_files: 8, moved_count: 6, status: 'applied' },
    { id: 4, created_at: '2026-11-29 16:05:12', folder_path: 'C:\\Users\\Demo\\Downloads', folder_alias: '下载目录', total_files: 12, moved_count: 3, status: 'partially_rolled_back' },
    { id: 3, created_at: '2026-11-28 09:40:07', folder_path: 'D:\\课程资料', folder_alias: '课程资料', total_files: 6, moved_count: 0, status: 'rolled_back' },
  ];
  const makeOps = (batchId, statuses) => statuses.map((status, i) => ({
    id: batchId * 100 + i + 1,
    batch_id: batchId,
    original_path: scanFiles[i].path,
    new_path: 'D:\\演示\\杂乱文件夹\\' + items[i].target_folder + '\\' + items[i].new_filename,
    ai_category: items[i].target_folder,
    ai_reason: items[i].reason,
    op_status: status,
    error_msg: status === 'rollback_failed' ? '文件正在被其他程序占用，无法撤回' : '',
  }));
  const opsByBatch = {
    5: makeOps(5, ['moved', 'moved', 'moved', 'moved', 'moved', 'moved']),
    4: makeOps(4, ['rolled_back', 'rolled_back', 'rollback_failed', 'moved', 'moved', 'moved']),
    3: makeOps(3, ['rolled_back', 'rolled_back', 'rolled_back', 'rolled_back', 'rolled_back', 'rolled_back']),
  };
  const syncMockBatch = (batchId) => {
    const batch = batches.find((b) => b.id === Number(batchId));
    const ops = opsByBatch[batchId] || [];
    if (!batch) return;
    const moved = ops.filter((o) => o.op_status === 'moved').length;
    const failed = ops.filter((o) => o.op_status === 'rollback_failed').length;
    batch.moved_count = moved + failed;
    batch.retry_count = failed;
    if (moved === 0 && failed === 0) batch.status = 'rolled_back';
    else if (ops.some((o) => o.op_status === 'rolled_back') || failed) batch.status = 'partially_rolled_back';
    else batch.status = 'applied';
  };
  const ruleStore = [
    { id: 1, pattern: '发票', match_type: 'keyword', target_folder: '发票凭证', enabled: 1 },
  ];
  const folderStore = [
    { id: 3, path: 'D:\\演示\\杂乱文件夹', alias: '演示资料', last_scanned_at: '2026-12-01 10:22' },
    { id: 2, path: 'C:\\Users\\Demo\\Downloads', alias: '下载目录', last_scanned_at: '2026-11-29 16:05' },
    { id: 1, path: 'D:\\课程资料', alias: '课程资料', last_scanned_at: '2026-11-28 09:40' },
  ];
  const mockSettings = {
    api_base_url: 'http://127.0.0.1:11434/v1', has_api_key: false, model_name: 'demo-local',
    ignore_exts: '.tmp,.lnk,.ini', recursive: '0', skip_empty: '0', auto_rename: '1',
    vision_enabled: '1', vision_model: '',
  };
  const p = (v) => Promise.resolve(v);
  const baseName = (path) => String(path || '').split(/[\\/]/).pop();
  const normFolder = (s) => String(s || '').trim().replace(/\\/g, '/').replace(/^\/+|\/+$/g, '').toLowerCase();
  const ruleMatches = (file, rule) => {
    if (!rule || !rule.enabled) return false;
    const pattern = String(rule.pattern || '').trim();
    if (!pattern) return false;
    if (rule.match_type === 'ext') {
      const ptn = pattern.startsWith('.') ? pattern : '.' + pattern;
      return String(file.ext || '').toLowerCase() === ptn.toLowerCase();
    }
    return String(file.name || '').toLowerCase().indexOf(pattern.toLowerCase()) >= 0;
  };
  // 预览模式同样让用户规则优先，并标记“规则命中”
  const applyMockRules = (list) => list.map((it) => {
    if (it.action === 'ignore') return { ...it, matched_rule: false };
    const file = scanFiles.find((f) => f.file_id === it.file_id) || {};
    const rule = ruleStore.find((r) => ruleMatches(file, r));
    return rule
      ? { ...it, target_folder: rule.target_folder, reason: ('命中自定义规则：' + rule.pattern).slice(0, 25), matched_rule: true }
      : { ...it, matched_rule: false };
  });
  // 纯本地规则提取：模拟后端从文件名剥离噪音词，取中文词段或扩展名
  const ruleCandidate = (filename) => {
    const ext = (String(filename || '').match(/\.[^./\\]+$/) || [''])[0].toLowerCase();
    const stem = String(filename || '').replace(/\.[^./\\]+$/, '');
    const clean = stem
      .replace(/[（(]\s*\d+\s*[)）]/g, '')
      .replace(/(副本|终版|最终版|修订版|新版|旧版|_?v\d+(?:\.\d+)*)/gi, '')
      .replace(/[_\-]+/g, ' ')
      .trim();
    const cn = clean.match(/[\u4e00-\u9fa5]{2,12}/);
    if (cn) return { pattern: cn[0], match_type: 'keyword' };
    const en = clean.match(/[A-Za-z][A-Za-z0-9]{2,}/);
    if (en) return { pattern: en[0].toLowerCase(), match_type: 'keyword' };
    return ext ? { pattern: ext, match_type: 'ext' } : null;
  };
  const comparison = ['数据结构','高等数学','社团活动','数据结构','高等数学','待人工确认'].map((subject,i) => ({
    file_id:'c'+i, name:'附件_0'+(i+1)+'.txt', ext:'.txt', mtime:'2026-12-01 10:25',
    path:'D:\\演示\\同后缀对照\\附件_0'+(i+1)+'.txt', size_text:'200 B', subject,
  }));
  let folderPath, current = [], grants, choices = [], revision = 0;
  const local = () => applyMockRules(current.map(f => ({
    file_id:f.file_id, new_filename:f.name, action:'move', source:'local',
    target_folder:f.vision?'图片资料':'文档资料', reason:'按扩展名归类',
  }))).map(it=>({...it, local_folder:it.target_folder}));
  document.querySelector('.version span').textContent = '预览 · 全部为模拟数据';
  const demoRoot = 'D:\\演示\\寻档练习 · 校园资料';
  let demoSource = null;
  const demoFiles = [
    ['实验三 · 递归与迭代.docx','数据结构实验报告 · 二叉树遍历'],
    ['preorder.py','用栈实现二叉树的前序遍历'],
    ['二叉树遍历笔记.md','根、左、右'],
    ['附件_03.txt','请提交二叉树遍历源码和报告'],
    ['课堂分享 · 第四讲.pptx','人工智能 · 用二叉树表示简单判断'],
    ['摄影社活动海报.png','蓝色背景'],
    ['复习提纲.txt','定积分、换元积分和分部积分法'],
  ].map(([name,excerpt],i)=>({id:i+1, name, path:demoRoot+'\\'+name, excerpt,
    modified:'2026-12-01 10:25', ext:name.slice(name.lastIndexOf('.')), hits:[],
    reasons:['模拟线索'], size:'演示', openable:false}));
  const drafts = ['初稿','v2','终版'].map((label,i) => {
    const name='二叉树实验报告_'+label+'.md';
    return {id:i+1,seq:i+1,name,path:demoRoot+'\\'+name, sha:'演示内容 '+(i+1),
      size:100+i*60, modified:'2026-12-01 1'+i+':15',captured:'2026-12-01 15:00'};
  });
  let versionsMock=[],autoMock=false;
  const previewOnly=()=>p({ok:false,error:'浏览器预览不会操作磁盘，请在桌面版试用此功能'});
  window.pywebview = {
    api: {
      version_library: () => {
        const top=versionsMock[0];
        const active=top?{id:1,name:top.name,path:top.path,state:'saved',auto_save:autoMock,
          count:versionsMock.length,newest:top.id,final_seq:versionsMock.find(x=>x.final)?.seq}:null;
        return p({ok:true,active,documents:active?[active]:[],items:versionsMock,count:versionsMock.length,
          bytes:versionsMock.reduce((n,v)=>n+v.size,0)});
      },
      prepare_versions:mode=>p({ok:true,token:'preview',working:mode==='save'?0:2,files:mode==='save'?[drafts[2]]:drafts}),
      save_versions:(_,selected,index,note)=>{
        if(versionsMock.length) return p({ok:true,doc:1,added:0,skipped:1});
        versionsMock=drafts.filter((x,i)=>selected.includes(i)).map((x,i)=>({...x,note:i===index?note:''})).reverse();
        return p({ok:true,doc:1,added:versionsMock.length,skipped:0});
      },
      compare_versions:(a,b)=>p({ok:true,mode:'text',delta:(b-a)*60,counts:{changed:1,removed:0,added:0},
        rows:[{kind:'changed',old:2,new:2,left:'使用递归。',right:'使用递归与显式栈。'}]}),
      check_versions:()=>p({ok:true,added:0,paused:0}),
      version_auto:(_,enabled)=>{autoMock=enabled;return p({ok:true});},
      edit_version:(rev,note,final)=>{
        versionsMock.forEach(x=>{if(final)x.final=false;if(x.id===rev)Object.assign(x,{note,final});});
        return p({ok:true});
      },
      remove_version:(_,rev)=>{versionsMock=versionsMock.filter(x=>rev && x.id!==rev);return p({ok:true});},
      restore_version:previewOnly,locate_working_file:previewOnly,
      finder_status: () => p({ok:true, sources:demoSource?[demoSource]:[], fts:true}),
      choose_source: () => p({ok:true, root:demoRoot, token:'preview'}),
      index_folder: (_,recursive,content) => {
        demoSource = {id:1,root:demoRoot,recursive,content,count:7,enriched:content?7:0,updated:'模拟时间'};
        return p({ok:true,added:7,changed:0,unchanged:0,removed:0,skipped:0});
      },
      refresh_index: () => p({ok:true,added:0,changed:0,unchanged:7,removed:0,skipped:0}),
      index_progress: () => p({ok:true,busy:false}),
      remove_index: () => {demoSource=null;return p({ok:true});},
      find_files: (q,_,extra) => {
        const key = q.includes('上个月')?'实验报告':q.includes('上周')?'人工智能':q.includes('蓝色')?'蓝色':q;
        const words = [key, ...extra].filter(Boolean);
        const rows = demoFiles.map(f => ({...f,hits:words,excerpt:demoSource?.content?f.excerpt:''}))
          .filter(f => !words.length || words.some(w => (f.name+f.excerpt).includes(w)));
        return p({ok:true,items:rows,total:rows.length,terms:[key],extra,page:1,pages:1});
      },
      related_files: id => p({ok:true,items:demoFiles.filter(f=>f.id!==id && f.id<6 && id<6 && demoSource?.content)}),
      visit_result: () => p({ok:false,error:'浏览器预览使用虚构路径'}),
      expand_search: () => p({ok:true, words:['二叉树']}),
      get_bootstrap: () => p({
        ok: true,
        settings: { ...mockSettings },
        rules: ruleStore.slice(),
        stats: STATS,
        folders: folderStore.slice(),
        data_dir: 'C:\\Users\\Demo\\AppData\\Local\\DesktopFileArchiver\\data',
      }),
      choose_folder: () => p({ ok: true, path: 'D:\\演示\\杂乱文件夹' }),
      scan: (folder) => {
        folderPath = folder;
        current = folder.endsWith('同后缀对照') ? comparison : scanFiles;
        choices = local();
        return p({ok:true, folder, folder_id:3, files:current, items:choices, revision:++revision});
      },
      local_analyze: () => {
        choices = local();
        return p({ok:true,items:choices,revision:++revision});
      },
      prepare_analysis: (rev,ids,text,mode,vision) => {
        grants = current.filter(f=>ids.includes(f.file_id));
        return p({ok:true,token:'preview',address:'浏览器预览 · 不联网',model:'固定示例',
          names:grants.map(f=>f.name), count:grants.length, max_rounds:2, image_count:0});
      },
      analyze: () => {
        const rows = grants.map(f => {
          const previous = local().find(it=>it.file_id===f.file_id);
          const sample = items.find(it=>it.file_id===f.file_id) ||
            {target_folder:f.subject,new_filename:f.name,reason:'模拟课堂资料'};
          const action = f.subject==='社团活动' ? 'ignore' : sample.target_folder==='待人工确认' ? 'review' : 'move';
          return {...previous,...sample,action,source:'ai',model_folder:action==='move'?sample.target_folder:'',
            model_filename:sample.new_filename,model_reason:sample.reason};
        });
        choices = choices.map(it=>rows.find(r=>it.file_id===r.file_id)||it);
        return p({ok:true, items:rows, plan_summary:'浏览器示例，使用固定分类结果。', revision:++revision,
          steps:['模拟读取所选资料','生成固定预览'],usage:{rounds:2}});
      },
      preview_rules: (rules) => p({ok:true,impacts:rules.map(r=>{
        const files = current.filter(f=>ruleMatches(f,{...r,enabled:true}));
        return {count:files.length, total:current.length, conflicts:[], examples:files.slice(0,2).map(f=>f.name)};
      })}),
      get_stats: () => p({ ok: true, stats: STATS }),
      list_batches: () => p({ ok: true, batches: batches }),
      batch_detail: (id) => p({
        ok: true,
        batch: batches.find((b) => b.id === Number(id)) || { id: id, created_at: '2026-12-01 10:22:31' },
        operations: (opsByBatch[id] || []).map((o) => ({ ...o })),
      }),
      search_operations: (kw) => p({ ok: true, results: scanFiles.slice(0, 4).map((f) => ({ name: f.name, path: f.path, ai_category: '文档资料', new_path: f.path })) }),
      search: (kw, limit) => {
        const base = scanFiles.map((f, i) => ({
          original_path: f.path,
          new_path: 'D:\\演示\\杂乱文件夹\\' + items[i].target_folder + '\\' + items[i].new_filename,
          ai_category: items[i].target_folder,
          folder_path: 'D:\\演示\\杂乱文件夹',
          is_duplicate: items[i].is_duplicate ? 1 : 0,
        }));
        const k = (kw || '').trim();
        const rows = k
          ? base.filter((r) => (r.new_path + r.ai_category).toLowerCase().indexOf(k.toLowerCase()) >= 0)
          : base.slice(0, Number(limit) || 8);
        return p({ ok: true, results: rows, keyword: k });
      },
      open_data_dir: () => p({ ok: true, path: 'C:\\Users\\Demo\\AppData\\Local\\DesktopFileArchiver\\data' }),
      save_settings: (data) => {
        const {api_key, clear_key, ...visible} = data || {};
        Object.assign(mockSettings, visible);
        return p({ ok: true, settings: { ...mockSettings } });
      },
      test_connection: () => p({ ok: false, message: '预览模式：未配置真实 API Key' }),
      add_rule: (pattern, matchType, targetFolder) => {
        const id = Math.max(0, ...ruleStore.map((r) => r.id)) + 1;
        ruleStore.unshift({ id, pattern, match_type: matchType, target_folder: targetFolder, enabled: 1 });
        return p({ ok: true, id });
      },
      update_rule: (id, pattern, matchType, targetFolder) => {
        const rule = ruleStore.find((r) => r.id === Number(id));
        if (!rule) return p({ ok: false, error: '规则不存在或已被删除' });
        Object.assign(rule, { pattern, match_type: matchType, target_folder: targetFolder });
        return p({ ok: true, rule: { ...rule } });
      },
      toggle_rule: (id, enabled) => {
        const rule = ruleStore.find((r) => r.id === Number(id));
        if (rule) rule.enabled = enabled ? 1 : 0;
        return p({ ok: true });
      },
      delete_rule: (id) => {
        const idx = ruleStore.findIndex((r) => r.id === Number(id));
        if (idx >= 0) ruleStore.splice(idx, 1);
        return p({ ok: true });
      },
      save_learned_rules: (rules) => {
        let added = 0;
        let skipped = 0;
        (Array.isArray(rules) ? rules.slice(0, 200) : []).forEach((r) => {
          let pattern = String((r && r.pattern) || '').trim();
          const matchType = String((r && r.match_type) || 'keyword').trim().toLowerCase();
          const targetFolder = String((r && r.target_folder) || '').trim();
          if (!pattern || !targetFolder || ['keyword', 'ext'].indexOf(matchType) < 0) { skipped++; return; }
          if (matchType === 'ext') {
            pattern = pattern.toLowerCase();
            if (pattern.charAt(0) !== '.') pattern = '.' + pattern;
          }
          const dup = ruleStore.some((x) => String(x.pattern).toLowerCase() === pattern.toLowerCase()
            && String(x.match_type).toLowerCase() === matchType
            && String(x.target_folder).toLowerCase() === targetFolder.toLowerCase());
          if (dup) { skipped++; return; }
          const id = Math.max(0, ...ruleStore.map((x) => x.id)) + 1;
          ruleStore.unshift({ id, pattern, match_type: matchType, target_folder: targetFolder, enabled: 1 });
          added++;
        });
        return p({ ok: true, added, skipped, rules: ruleStore.slice() });
      },
      list_rules: () => p({ ok: true, rules: ruleStore.slice() }),
      list_folders: () => p({ ok: true, folders: folderStore.slice() }),
      update_folder: (id, alias) => {
        const folder = folderStore.find((f) => f.id === Number(id));
        if (!folder) return p({ ok: false, error: '目录记录不存在' });
        folder.alias = alias || folder.path;
        return p({ ok: true, folder: { ...folder } });
      },
      delete_folder: (id) => {
        const idx = folderStore.findIndex((f) => f.id === Number(id));
        if (idx < 0) return p({ ok: false, error: '目录记录不存在' });
        folderStore.splice(idx, 1);
        return p({ ok: true, deleted_batches: 0 });
      },
      generate_samples: (_, compare) => p({ok:true, folder:compare?'D:\\演示\\同后缀对照':'D:\\演示\\杂乱文件夹',
        created:(compare?comparison:scanFiles).map(f=>f.name),errors:[]}),
      execute_archive: (rev, selected) => {
        const list = selected.map(it => {
          const row = choices.find(x=>x.file_id===it.file_id);
          return {...it,path:current.find(f=>f.file_id===it.file_id).path,
            ai_reason:row.reason,ai_original_folder:row.target_folder};
        });
        const newId = Math.max(0, ...batches.map((b) => b.id)) + 1;
        const results = list.map((it) => {
          if (String(it.path || '').indexOf('现场照片') >= 0) {
            return { original_path: it.path, new_path: '', status: 'failed', error: '文件正在被其他程序占用或无权限，已跳过' };
          }
          return { original_path: it.path, new_path: folderPath + '\\' + it.target_folder + '\\' + it.new_filename, status: 'moved', error: '' };
        });
        const failed = results.filter((r) => r.status === 'failed').length;
        const moved = list.length - failed;
        opsByBatch[newId] = list.map((it, i) => ({
          id: newId * 100 + i + 1,
          batch_id: newId,
          original_path: it.path,
          new_path: results[i].new_path,
          ai_category: it.target_folder,
          ai_reason: it.ai_reason || '',
          ai_original_folder: it.ai_original_folder || '',
          op_status: results[i].status,
          error_msg: results[i].error || '',
        }));
        batches.unshift({
          id: newId, created_at: '2026-12-01 10:25:00', folder_path: folderPath,
          folder_alias: String(folderPath || '').split(/[\\/]/).pop(), total_files: list.length,
          moved_count: moved, status: 'applied',
        });
        // 只对 moved 且最终目录与 AI 原始目录不同的文件生成候选规则
        const suggestions = [];
        const seen = new Set(ruleStore.map((r) => [String(r.pattern).toLowerCase(), r.match_type, String(r.target_folder).toLowerCase()].join('|')));
        list.forEach((it, i) => {
          if (results[i].status !== 'moved') return;
          const finalFolder = String(it.target_folder || '待人工确认').trim();
          const original = String(it.ai_original_folder || finalFolder).trim();
          if (!original || normFolder(original) === normFolder(finalFolder) || finalFolder === '待人工确认') return;
          // 与后端一致：只从原文件名提取关键字，不读取目录名
          const cand = ruleCandidate(baseName(it.path));
          if (!cand) return;
          const key = [cand.pattern.toLowerCase(), cand.match_type, normFolder(finalFolder)].join('|');
          if (seen.has(key)) return;
          seen.add(key);
          suggestions.push({ ...cand, target_folder: finalFolder, sample_filename: baseName(it.path) });
        });
        const report = {scanned:current.length, moved, failed, unselected:current.length-list.length,
          manual:suggestions.length, duplicate_groups:0,hits:0};
        batches[0].report_json = JSON.stringify(report);
        return p({ok:true,batch_id:newId,moved,failed,report,revision:++revision,
          total:list.length,results,rule_suggestions:suggestions});
      },
      rollback: (id) => {
        const batch = batches.find((b) => b.id === Number(id));
        if (!batch) return p({ ok: false, error: '批次不存在' });
        if (batch.status === 'rolled_back') return p({ ok: false, error: '该批次已撤销，无需重复操作' });
        const results = [];
        (opsByBatch[id] || []).forEach((op) => {
          if (!['moved','rollback_failed'].includes(op.op_status)) return;
          op.op_status = 'rolled_back';
          results.push({
            op_id: op.id, status: 'rolled_back', original_path: op.original_path,
            restored_path: op.original_path, renamed: false, error: '',
          });
        });
        syncMockBatch(id);
        const restored = results.length;
        const failed = (opsByBatch[id] || []).filter((o) => o.op_status === 'rollback_failed').length;
        return p({
          ok: true, restored, failed, remaining: batch.moved_count, status: batch.status,
          results, cleaned_dirs: [], message: failed ? '已部分撤回' : '已成功还原 ' + restored + ' 个文件',
        });
      },
      rollback_single_operation: (opId) => {
        let target = null;
        Object.keys(opsByBatch).forEach((key) => {
          const op = opsByBatch[key].find((o) => o.id === Number(opId));
          if (op) target = op;
        });
        if (!target) return p({ ok: false, error: '该文件操作记录不存在' });
        if (target.op_status !== 'moved') return p({ ok: false, error: '该文件当前不是可撤回状态（可能已撤回或处理失败）' });
        target.op_status = 'rolled_back';
        syncMockBatch(target.batch_id);
        const batch = batches.find((b) => b.id === target.batch_id);
        return p({
          ok: true, restored: 1, failed: 0, remaining: batch.moved_count, status: batch.status,
          results: [{ op_id: target.id, status: 'rolled_back', original_path: target.original_path, restored_path: target.original_path, renamed: false, error: '' }],
          cleaned_dirs: [], message: '已成功还原 1 个文件',
        });
      },
      delete_batch: () => p({ ok: true }),
      open_file: () => p({ ok: true }),
      reveal_file: () => p({ ok: true }),
    },
  };
})();
