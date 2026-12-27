// 在 Windows 运行 node tests/ui.cjs。需要 playwright、Edge 和已装依赖的 Python。
'use strict';
const {chromium} = require('playwright');
const {spawn} = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');
const readline = require('node:readline');
const {pathToFileURL} = require('node:url');
const assert = require('node:assert/strict');

async function run() {
  const bridge = spawn(process.env.PYTHON_EXE || 'python', [path.join(__dirname, 'browser_bridge.py')],
    {windowsHide:true, stdio:['pipe', 'pipe', 'inherit']});
  const requests = new Map(), errors = [];
  let seq = 0;
  readline.createInterface({input:bridge.stdout}).on('line', line => {
    const {id, result, error} = JSON.parse(line);
    const {resolve, reject} = requests.get(id);
    requests.delete(id);
    if (error) { errors.push(error); reject(Error(error)); }
    else resolve(result);
  });
  function dispatch(method, args) {
    return new Promise((resolve, reject) => {
      const id = ++seq;
      requests.set(id, {resolve, reject});
      bridge.stdin.write(JSON.stringify({id,method,args}) + '\n');
    });
  }
  let browser, page;
  const dir = process.env.SHOT_DIR;
  if (dir) fs.mkdirSync(dir, {recursive:true});
  const snap = async name => {
    if (!dir) return;
    await page.screenshot({path:path.join(dir, name+'.png'), animations:'disabled',
      style:'.toast, .toast-wrap { visibility:hidden!important; }'});
  };
  try {
    browser = await chromium.launch({executablePath: process.env.EDGE_EXE ||
      'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe', headless:true});
    page = await browser.newPage({locale:'zh-CN', viewport:{width:1220,height:820}});
    page.setDefaultTimeout(6200);
    page.on('pageerror', e => { errors.push(e.message); console.error(e); });
    await page.exposeFunction('dispatch', dispatch);
    await page.addInitScript(() => {
      window.pywebview = {api:new Proxy({}, {get:(_,p)=>(...args)=>window.dispatch(p,args)})};
    });
    await page.goto(pathToFileURL(path.join(__dirname, '../ui/index.html')).href);
    const click = sel => page.locator(sel).click();
    const wait = fn => page.waitForFunction(fn);
    const visible = sel => page.locator(sel).waitFor({state:'visible'});
    const ready = () => wait(() => document.querySelector('#loading').classList.contains('hidden'));
    const modal = label => page.locator('#modalFoot').getByRole('button',{name:label,exact:true}).click();
    const analyze = async () => {
      await click('#btnAnalyze');
      await visible('#scopeDetail details');
      await modal('确认分析');
    };
    await wait(() => booted);
    await snap('home');
    await click('#btnSampleStart');
    await modal('同后缀对照');
    await modal('立即扫描该目录');
    await wait(() => state.files.length === 6 && !loadingCount);
    assert.equal(await page.evaluate(() => new Set(state.files.map(f=>f.target_folder)).size), 1);
    await snap('scan');
    await click('#btnAnalyze');
    await visible('#scopeDetail details');
    await snap('consent');
    await page.check('input[value=names]');
    await wait(() => document.querySelector('#scopeDetail').innerText.includes('仅文件名'));
    await modal('取消');
    assert.equal(await page.evaluate(() => state.aiRequested), false);
    await analyze();
    await visible('#planCard');
    await ready();
    await wait(() => state.plan && state.plan.usage.summaries === 6);
    assert.equal(await page.locator('#selCount').innerText(), '4');
    await snap('plan');
    await click('#btnSteps');
    await snap('steps');
    await modal('关闭');
    await click('#btnCompare');
    await snap('comparison');
    await modal('回到预览');
    await page.setViewportSize({width:1000,height:660});
    await click('#chkAll');
    await click('#chkAll');
    assert.equal(await page.locator('.row-check:checked').count(),4);
    await snap('compact');
    await page.locator('.review-link').last().click();
    await visible('#resolveFolder');
    await modal('留在原处');
    await page.setViewportSize({width:1220,height:820});
    await page.locator('[data-field=target_folder]').first().fill('复习重点');
    await click('#btnExecute');
    await snap('execute');
    await modal('确认归档');
    await visible('.batch-report');
    await wait(() => document.querySelector('.impact')?.innerText.includes('/ 6'));
    await snap('report');
    assert.equal(await page.locator('.learn-type').inputValue(), 'ext');
    assert.equal(await page.locator('.learn-check').isChecked(), false);
    await page.selectOption('.learn-type', 'keyword');
    await page.fill('.learn-pattern','附件_01');
    await wait(() => document.querySelector('.impact')?.innerText.includes('1 / 6'));
    await page.check('.learn-check');
    await click('[data-learn=save]');
    await wait(() => state.rules.length === 1);
    await modal('查看历史');
    await visible('[data-act=detail]');
    await wait(() => document.querySelector('#statTotal').textContent === '4');
    await snap('history');
    await click('[data-act=detail]');
    await visible('#modal:not(.hidden) .batch-report');
    await snap('detail');
    await modal('关闭');
    await click('[data-act=rollback]');
    await modal('确认撤销');
    await wait(() => document.querySelector('#statTotal').textContent === '0');
    if (await page.locator('#modal').isVisible()) await click('#modalFoot .primary');
    await click('[data-page=settings]');
    await snap('settings');
    await click('[data-page=archive]');
    await click('#btnRescan');
    await wait(() => state.files.length === 6 && !loadingCount);
    assert.equal(await page.locator('.rulehit').count(),1);
    await page.fill('#agentInput','停止测试');
    await analyze();
    await click('#stopAnalysis');
    await ready();
    assert.equal(await page.evaluate(() => state.mode),'local');
    await page.fill('#agentInput','连接失败');
    await analyze();
    await visible('#btnFallback');
    assert.equal(await page.isDisabled('#btnExecute'), true);
    await snap('fallback');
    await click('#btnFallback');
    await ready();
    assert.equal(await page.isEnabled('#btnExecute'), true);
    await page.locator('[data-field=new_filename]').first().fill('不支持的改名.pdf');
    await click('#btnExecute');
    await modal('确认归档');
    await wait(() => document.querySelector('#toast').innerText.includes('扩展名'));
    assert.equal(await page.locator('.row-check:checked').count(), 6);
    const preview = await browser.newPage({viewport:{width:1100,height:740}});
    preview.on('pageerror', e => errors.push(e.message));
    preview.setDefaultTimeout(5500);
    await preview.goto(pathToFileURL(path.join(__dirname, '../ui/index.html')).href + '?preview');
    await preview.waitForFunction(() => booted);
    await preview.click('#btnSampleStart');
    await preview.click('#modalFoot .primary');
    await preview.click('#modalFoot .primary');
    await preview.click('#btnAnalyze');
    await preview.click('#modalFoot .primary');
    await preview.waitForFunction(() => state.plan && state.files.length === 6);
    await preview.click('#btnExecute');
    await preview.click('#modalFoot .primary');
    await preview.locator('.batch-report').waitFor();
    await preview.close();
    assert.deepEqual(errors, []);
    console.log('PASS UI: 6 files, consent, 2 rounds, 4 moves, compare, impact, rule, history, rollback, cancel, fallback, invalid extension and browser preview.');
  } catch (e) {
    if (page) {
      await snap('failure');
      console.error((await page.locator('body').innerText()).slice(-750), errors);
    }
    throw e;
  } finally {
    bridge.stdin.end();
    if (browser) await browser.close();
  }
}
run().catch(err => { console.error(err); process.exitCode=1; });
