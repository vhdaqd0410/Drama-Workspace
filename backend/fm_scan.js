// Adapted from the local ReviewCounter 1.0.1. Publish only a complete pass.
(() => {
  'use strict';
  // Run in the share page. Only navigation and layout controls may be activated.
  const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
  const $ = selector => document.querySelector(selector);
  const button = label => $('button[aria-label="' + label + '"]');
  const table = () => $('.mt-table-layout');
  const folderId = () => new URL(location.href).searchParams.get('fileId') || '';
  const videoExt = /\.(?:mp4|mov|m4v|webm|avi|flv|mkv|mxf|mpg|mpeg|ts|wmv|3gp|mts|m2ts|rmvb|f4v|vob|m3u8)$/i;
  const results = [];
  const send = (kind, fields) => window.chrome.webview.postMessage({kind, ...fields});
  const progress = text => send('progress', {text});
  const tidy = s => (s || '').replace(/[\u200b\ufeff]/g, '').trim();
  const detail = () => !!$('button[aria-label="打开批注搜索"], button[aria-label="显示文件列表"], button[aria-label="隐藏文件列表"]') && !table();
  const visited = new Set();
  let skipped = 0;
  async function until(test, message, timeout = 18000) {
    const start = Date.now();
    for (;;) {
      const value = test();
      if (value) return value;
      if (Date.now() - start > timeout) throw new Error(message);
      await pause(100);
    }
  }

  async function ready() {
    let switched = false;
    return until(() => {
      if (detail()) return 'detail';
      const grid = button('平铺模式');
      if (grid && !switched && !table()) {
        switched = true;
        grid.click();
        return false;
      }
      if (table()?.querySelector('.item:not(.empty)') && /共\s*[\d,]+\s*项/.test(
          table().parentElement.previousElementSibling?.textContent || '')) return 'table';
      const hint = document.body.innerText.slice(0, 600);
      if (/请输入.{0,6}(密码|提取码)|提取密码|输入提取码/.test(hint) || $('input[type=password]'))
        throw new Error('此链接有密码保护。请使用无需提取码的审阅分享链接。');
      if (/分享已(过期|关闭|失效|取消)|链接已(过期|失效|关闭)|无权访问|没有访问权限|文件已被删除|分享不存在|登录后(才能|可)查看/.test(hint))
        throw new Error('分享已失效或没有查看权限，请核对链接。');
      if (/共\s*0\s*项/.test(hint) && /暂无文件|没有文件|文件夹为空/.test(hint)) return 'empty';
      return false;
    }, '未能载入审阅列表。请检查网络、链接有效期和访问权限。', 25000);
  }

  function itemCount(list) {
    const header = list.parentElement;
    const label = header.previousElementSibling?.textContent || '';
    const match = label.match(/共\s*([\d,]+)\s*项/);
    const headings = header.firstElementChild.innerText.split(/\s+/);
    if (!match || headings[2] !== '批注数' || headings[0] !== '文件名称')
      throw new Error('无法确认文件总数或批注列，页面布局可能已变化。');
    return Number(match[1].replaceAll(',', ''));
  }

  function parseRow(row) {
    const cols = Array.from(row.children).find(child => child.children.length === 5)?.children;
    if (!cols) return null;
    const folder = !!cols[0].querySelector('.folder');
    const image = cols[0].querySelector('img[alt]');
    const nameBox = cols[0].querySelector('.thumbnail')?.parentElement?.nextElementSibling;
    const name = tidy(image?.alt || nameBox?.textContent);
    const raw = tidy(cols[2].innerText).replaceAll(',', '');
    if (!name || (!folder && !/^\d+$/.test(raw))) return null;
    const video = !folder && (videoExt.test(name) || !!image?.classList.contains('video'));
    return {name, folder, video, count: folder ? 0 : Number(raw)};
  }

  function slots(list) {
    return Array.from(list.children).filter(el => el.classList.contains('item'));
  }

  // After returning from a detail page only the first batch is mounted. If a
  // bottom intersection was missed, setting scrollTop to the same value cannot
  // trigger it again. Leave the bottom briefly before re-entering it.
  function advance(list, rows, next, tracker) {
    const now = Date.now();
    if (tracker.size !== rows.length || tracker.index !== next) {
      tracker.size = rows.length;
      tracker.index = next;
      tracker.since = now;
    }
    if (now - tracker.since >= 1200) {
      tracker.since = now;
      const step = Math.max(160, Math.round(list.clientHeight / 2));
      list.scrollTop = list.scrollTop > 0 ? Math.max(0, list.scrollTop - step) : step;
      return;
    }
    if (rows[next]) {
      const y = rows[next].getBoundingClientRect().top - list.getBoundingClientRect().top;
      list.scrollTop += Math.round(y) - 12;
    } else {
      list.scrollTop = list.scrollHeight;
    }
  }

  // The page reuses empty row slots and loads the next batch when the bottom is visible.
  // Never accept a partial list, even when all visible rows currently show zero.
  async function collect() {
    const list = table();
    const total = itemCount(list);
    if (!total) throw new Error('未能确认文件数量，请重新统计。');
    const records = new Map();
    const tracker = {};
    let changed = Date.now();
    list.scrollTop = 0;
    while (records.size < total) {
      const rows = slots(list);
      if (!list.isConnected || itemCount(list) !== total || rows.length > total)
        throw new Error('统计期间目录发生变化，请重新统计。');
      for (const [i, el] of rows.entries()) {
        if (el.classList.contains('empty')) continue;
        const file = parseRow(el);
        if (!file) continue;
        const previous = records.get(i);
        if (previous && (previous.name !== file.name || previous.count !== file.count))
          throw new Error('文件或批注数发生变化，请重新统计。');
        if (!previous) {
          records.set(i, {...file, index: i});
          changed = Date.now();
        }
      }
      progress('读取目录  ' + records.size + ' / ' + total);
      if (records.size === total) break;
      if (Date.now() - changed > 16000)
        throw new Error('只读取到 ' + records.size + ' / ' + total + ' 项，已停止统计。请检查网络后重试。');
      let next = 0;
      while (records.has(next)) next++;
      advance(list, rows, next, tracker);
      await pause(145);
    }
    return [...records.values()].sort((a, b) => a.index - b.index);
  }

  async function openRow(file, total) {
    const list = table();
    const parent = folderId();
    const tracker = {};
    const row = await until(() => {
      if (!list?.isConnected || itemCount(list) !== total)
        throw new Error('目录数量发生变化，请重新统计。');
      const rows = slots(list);
      const el = rows[file.index];
      if (!el || el.classList.contains('empty')) {
        advance(list, rows, file.index, tracker);
        return false;
      }
      const live = parseRow(el);
      if (!live) {
        advance(list, rows, file.index, tracker);
        return false;
      }
      if (live.name !== file.name || live.folder !== file.folder || live.count !== file.count)
        throw new Error('文件顺序或批注数发生变化，请重新统计。');
      return el;
    }, '分秒帧未加载目标行，无法核对该文件。');
    const target = row.querySelector('.thumbnail') || row;
    target.dispatchEvent(new MouseEvent('dblclick', {bubbles: true, cancelable: true, view: window, detail: 2}));
    await until(() => !list.isConnected || folderId() !== parent, '无法打开审阅文件，请检查链接。');
    const mode = await ready();
    if ((mode === 'detail') !== !file.folder) throw new Error('未能打开对应的文件，已停止统计。');
    return mode;
  }

  async function backTo(parent) {
    const back = button('返回上一级');
    if (!back) throw new Error('未找到返回目录按钮。');
    back.click();
    await until(() => folderId() === parent && !detail(), '无法返回原目录，请重新统计。');
    if (await ready() !== 'table') throw new Error('原文件列表已变化，请重新统计。');
  }

  function titleName() {
    const head = button('返回上一级')?.parentElement?.parentElement;
    return tidy(Array.from(head?.children || []).find(e => e.tagName !== 'BUTTON' && videoExt.test(tidy(e.innerText)))?.innerText);
  }

  function flags() {
    const controls = [...document.querySelectorAll('button[aria-label*="完成"],button:has(svg.uncompleted),button:has(svg.completed)')];
    let pending = 0, done = 0;
    for (const b of controls) {
      const label = b.getAttribute('aria-label') || '';
      if (b.querySelector('svg.uncompleted')) pending++;
      else if (b.querySelector('svg.completed') || /取消.*完成|标记.*未完成/.test(label)) done++;
    }
    return {pending, done, panel: controls[0]?.closest('.scrollbar')};
  }

  // A single open marker proves the episode needs attention. Require evidence for
  // every marker before excluding an episode as fully completed.
  async function stateFor(file) {
    await until(() => titleName() === file.name, '视频文件名与列表不符，已停止统计。', 6500);
    const end = Date.now() + 7000;
    do {
      const {pending, done, panel} = flags();
      if (pending > 0) return 'pending';
      if (done > 0 && done === file.count) return 'done';
      if (panel && panel.scrollHeight > panel.clientHeight) panel.scrollTop = panel.scrollHeight;
      await pause(145);
    } while (Date.now() < end);
    return 'unknown';
  }

  async function walk(path, depth) {
    const parent = folderId();
    if (visited.has(parent) || depth > 30) throw new Error('目录重复或层级过深，已停止统计。');
    visited.add(parent);
    const items = await collect();
    const marked = items.filter(x => x.video && x.count > 0);
    for (const item of items) {
      if (item.folder) continue;
      if (!item.video) { skipped++; continue; }
      item.record = {path: path.join(' / '), name: item.name, state: item.count ? 'unknown' : 'none'};
      results.push(item.record);
    }
    let current = 0;
    for (const item of items) {
      if (item.folder) {
        progress('打开子目录');
        const mode = await openRow(item, items.length);
        if (mode === 'table') await walk(path.concat(item.name), depth + 1);
        await backTo(parent);
      } else if (item.video && item.count > 0) {
        progress('核对批注状态  ' + (++current) + ' / ' + marked.length);
        await openRow(item, items.length);
        item.record.state = await stateFor(item);
        await backTo(parent);
      }
    }
  }

  async function run() {
    const mode = await ready();
    if (mode === 'detail') {
      if (!button('返回上一级')) throw new Error('请粘贴包含文件列表的分享链接。');
      button('返回上一级').click();
      await until(() => !!table() || !!button('平铺模式'), '请粘贴包含文件列表的分享链接。');
      if (await ready() !== 'table') throw new Error('未找到分享目录。');
    }
    if (mode !== 'empty') await walk([], 0);
    if (!results.length) throw new Error('分享中未找到可统计的视频。');
    send('result', {files: results, skipped});
  }

  run().catch(e => send('error', {text: e instanceof Error && /[\u4e00-\u9fff]/.test(e.message)
    ? e.message : '无法读取审阅页面。请检查分享权限和网络，或更新工具。'}));
})();
