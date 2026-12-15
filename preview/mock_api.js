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
    { id: 5, created_at: '2026-12-01 10:22:31', folder_path: 'D:\\演示\\杂乱文件夹', folder_alias: '演示资料', total_files: 8, moved_count: 8, status: 'applied' },
    { id: 4, created_at: '2026-11-29 16:05:12', folder_path: 'C:\\Users\\ycm\\Downloads', folder_alias: '下载目录', total_files: 12, moved_count: 11, status: 'applied' },
    { id: 3, created_at: '2026-11-28 09:40:07', folder_path: 'D:\\课程资料', folder_alias: '课程资料', total_files: 6, moved_count: 6, status: 'rolled_back' },
  ];
  const p = (v) => Promise.resolve(v);
  window.pywebview = {
    api: {
      get_bootstrap: () => p({
        ok: true,
        settings: { api_base_url: 'https://api.openai.com/v1', api_key: 'sk-preview-demo', model_name: 'gpt-4o-mini', ignore_exts: '.tmp,.lnk,.ini', recursive: '0', skip_empty: '0', auto_rename: '1', vision_enabled: '1', vision_model: '' },
        rules: [{ id: 1, pattern: '发票', match_type: 'keyword', target_folder: '发票凭证', enabled: 1 }],
        stats: STATS,
        folders: [
          { id: 3, path: 'D:\\演示\\杂乱文件夹', alias: '演示资料', last_scanned_at: '2026-12-01 10:22' },
          { id: 2, path: 'C:\\Users\\ycm\\Downloads', alias: '下载目录', last_scanned_at: '2026-11-29 16:05' },
          { id: 1, path: 'D:\\课程资料', alias: '课程资料', last_scanned_at: '2026-11-28 09:40' },
        ],
        data_dir: 'C:\\Users\\ycm\\AppData\\Local\\DesktopFileArchiver\\data',
      }),
      choose_folder: () => p({ ok: true, path: 'D:\\演示\\杂乱文件夹' }),
      scan: () => p({ ok: true, folder: 'D:\\演示\\杂乱文件夹', folder_id: 1, files: scanFiles, skipped: { hidden: 2, ignored: 1 } }),
      local_analyze: () => p({ ok: true, items: items }),
      analyze: (folder, folderId, files, instruction) => {
        const hasInstr = !!(instruction && String(instruction).trim());
        const visionIds = { f1006: 1, f1007: 1 };
        let list = items.map((it) => ({
          ...it,
          action: 'move',
          vision: !!visionIds[it.file_id],
          vision_ok: !!visionIds[it.file_id],
        }));
        let summary = '';
        if (hasInstr) {
          summary = '仅保留最近 7 天的课件类文件，其余按指令跳过';
          list = list.map((it, i) => (i >= 6
            ? { ...it, action: 'ignore', reason: '不在“最近 7 天课件”范围内，按指令跳过' }
            : it));
        }
        return p({ ok: true, items: list, plan_summary: summary, vision_used: true, vision_failed: [] });
      },
      get_stats: () => p({ ok: true, stats: STATS }),
      list_batches: () => p({ ok: true, batches: batches }),
      batch_detail: (id) => p({ ok: true, batch: { id: id, created_at: '2026-12-01 10:22:31' }, operations: items.slice(0, 6).map((it, i) => ({ original_path: scanFiles[i].path, ai_category: it.target_folder, op_status: 'moved' })) }),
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
      open_data_dir: () => p({ ok: true, path: 'C:\\Users\\ycm\\AppData\\Local\\DesktopFileArchiver\\data' }),
      save_settings: () => p({ ok: true }),
      test_connection: () => p({ ok: false, error: '预览模式：未配置真实 API Key' }),
      add_rule: () => p({ ok: true, id: 2 }),
      toggle_rule: () => p({ ok: true }),
      delete_rule: () => p({ ok: true }),
      list_rules: () => p({ ok: true, rules: [] }),
      generate_samples: () => p({ ok: true, folder: 'C:\\Temp\\示例', created: FILES.map((f) => f[0]), errors: [] }),
      execute_archive: () => p({ ok: true, batch_id: 6, moved: 8, failed: 0, total: 8, results: [] }),
      rollback: () => p({ ok: true, restored: 8, failed: 0 }),
      delete_batch: () => p({ ok: true }),
      open_file: () => p({ ok: true }),
      reveal_file: () => p({ ok: true }),
    },
  };
})();
