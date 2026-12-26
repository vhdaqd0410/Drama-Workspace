// 只在本轮送审/修改时出现。看板只保留摘要，链接与人员明细按项目读取。
(function (WB) {
  'use strict';
  const esc = WB.escHtml;
  const endpoint = name => '/api/project/' + encodeURIComponent(name) + '/fm-review';
  const num = n => String(n).padStart(2, '0');
  const list = numbers => numbers.map(num).join('、');
  const pending = new Map();
  let cards = new Map(), current = null;

  function seed(data) {
    cards = new Map(Object.entries(data || {}));
    for (const [name, row] of cards) {
      if (row.busy && !pending.has(name)) observe(name);
    }
  }

  function compact(row) {
    const r = row.result;
    return { status:row.status, number:row.number, linked:!!row.link, bound:!!row.folder, scanned:!!r, checked:!!row.checked_at,
      busy:row.busy, error:!!(row.error || row.folder_error), ready:r?.ready, auto:row.auto,
      count:r?.received.length || 0, total:r?.total || 0, uncertain:!!(r?.uncertain.length || r?.outside.length) };
  }

  function card(p) {
    const d = cards.get(p.name);
    if (!d || p.custom_status !== '修改中') return '';
    const missing = d.total - d.count;
    let text = '修改', tone = '', action = '刷新批注';
    if (d.busy) { text = '正在核对批注…'; tone = 'is-busy'; }
    else if (d.error) { text = '核对未完成'; tone = 'is-warn'; }
    else if (!d.linked) { action = '补填审阅链接'; text = '尚未关联'; }
    else if (!d.scanned) text = '尚未读取批注';
    else if (!d.bound && d.total) { text = '选择本轮文件夹'; tone = 'is-warn'; }
    else if (d.uncertain) { text = '有批注待核对'; tone = 'is-warn'; }
    else if (!d.total) text = '没有未完成批注';
    else if (!d.checked) text = '等待检查文件夹';
    else {
      text = '修改 <b>' + d.count + '/' + d.total + '</b> <em>' +
        (d.ready ? '已收齐' : missing ? '缺 ' + missing + ' 集' : '待核对') + '</em>';
      tone = d.ready ? 'is-ready' : 'has-missing';
    }
    return `<div class="fmr-strip ${tone}" data-fmr-project="${esc(p.name)}">
      <button type="button" data-fmr="detail" title="查看第 ${d.number} 轮修改明细">第 ${d.number} 轮 · ${text}<span aria-hidden="true">›</span></button>
      <button type="button" data-fmr="${d.linked ? 'refresh' : 'link'}" ${d.busy ? 'disabled' : ''}>${d.linked ? '↻ ' : ''}${action}</button></div>`;
  }

  function linkButton(name, status) {
    const d = cards.get(name);
    if (!d || !(status === '审核中' || /^.审中$/.test(status))) return '';
    return `<button type="button" class="ep-detail-btn fmr-link" data-fmr-project="${esc(name)}" data-fmr="link"
      title="第 ${d.number} 轮制作部审阅链接">${d.linked ? '审阅链接' : '补填审阅链接'}</button>`;
  }

  function absent(r) {
    const onDisk = new Set([...(r.writing || []), ...(r.duplicates || [])]);
    return new Set(r.missing.filter(n => !onDisk.has(n)));
  }

  function compose(name, row, missingOnly) {
    const r = row.result;
    const selected = absent(r);
    const lines = r.groups.map(g => ({
      name: g.editor || '未分配', episodes: g.episodes.filter(n => !missingOnly || selected.has(n))
    })).filter(g => g.episodes.length).sort((a, b) => a.episodes[0] - b.episodes[0]);
    if (!lines.length) return '';
    const tag = row.folder || '第 ' + row.number + ' 轮修改';
    return [`《${name}》${tag} · ${missingOnly ? '尚未交回' : '需修改'}`,
      ...lines.map(g => g.name + '　' + list(g.episodes) + ' 集')].join('\n');
  }

  const act = (key, label, cls = '', disabled = false) =>
    `<button type="button" class="fmr-btn ${cls}" data-do="${key}" ${disabled ? 'disabled' : ''}>${label}</button>`;
  const when = ts => {
    if (!ts) return '';
    const d = new Date(ts * 1000);
    const day = d.toDateString() === new Date().toDateString() ? '' : (d.getMonth()+1) + '月' + d.getDate() + '日 ';
    return day + d.toLocaleTimeString('zh-CN', {hour12:false});
  };
  const request = (s, action, fields = {}) => api('POST', endpoint(s.name), {action, token:s.row.token, ...fields});

  function hint(s, text, warn = false) {
    const box = s.dialog.querySelector('.fmr-hint');
    if (!box) return;
    box.textContent = text;
    box.classList.toggle('is-warn', warn);
  }

  function updateCard(name, row) {
    applyCard(name, row && compact(row));
  }

  function applyCard(name, row) {
    if (row) cards.set(name, row);
    else cards.delete(name);
    document.querySelectorAll('.fmr-strip[data-fmr-project],.fmr-link[data-fmr-project]').forEach(node => {
      if (node.dataset.fmrProject !== name) return;
      const html = node.classList.contains('fmr-strip') ? card({name, custom_status:row?.status}) : linkButton(name, row?.status);
      if (html) node.outerHTML = html;
      else node.remove();
    });
  }

  function observe(name, delay = 1200) {
    clearTimeout(pending.get(name));
    const timer = setTimeout(async () => {
      const s = current;
      const detail = s?.name === name && s.mode === 'detail' && s.dialog.open && !s.acting;
      const before = cards.get(name);
      try {
        const data = await api('GET', endpoint(name) + (detail ? '' : '?summary=1'));
        if (pending.get(name) !== timer) return;
        if (cards.get(name) !== before) { observe(name, 200); return; }
        const review = data.review;
        const summary = detail ? review && compact(review) : data.card;
        applyCard(name, summary);
        if (summary?.busy) observe(name);
        if (!detail || s !== current || !s.dialog.open || s.acting || s.mode !== 'detail') return;
        if (!review || review.token !== s.row.token) {
          s.dialog.close();
          toast('项目状态已更新，请重新打开本轮明细', 'info');
          return;
        }
        const updating = s.row.busy && review.busy;
        s.row = review;
        if (updating) {
          const el = s.dialog.querySelector('[data-progress]');
          if (el) el.textContent = review.progress;
        } else {
          render(s);
        }
      } catch (e) {
        if (pending.get(name) !== timer) return;
        if (s && s === current && s.name === name) hint(s, '核对进度暂不可用，请检查连接', true);
        if (cards.get(name)?.busy) observe(name, 5000);
      } finally {
        if (pending.get(name) === timer) pending.delete(name);
      }
    }, delay);
    pending.set(name, timer);
  }

  function changed(event) {
    if (!event.project) return;
    observe(event.project, 120);
    if (event.ready) {
      if (!window.__IS_DESKTOP__) toast(event.project + ' · 本轮修改已收齐', 'success', 6500);
      if (typeof loadNotifications === 'function') loadNotifications();
    }
  }

  function head(s, title) {
    return `<header><div class="fmr-headline"><h2 id="fmr-title">${title}</h2>${s.row ?
      '<span class="fmr-round">第 ' + s.row.number + ' 轮</span>' : ''}</div>
      <div class="fmr-project" title="${esc(s.name)}">${esc(s.name)}</div>
      <button type="button" data-do="close" aria-label="关闭" class="fmr-close">×</button></header>`;
  }

  function linkForm(s) {
    const changing = !!s.row.link;
    return head(s, '分秒帧审阅链接') + `<section>
      <label for="fmr-input">粘贴发给制作部的分享文案或审阅链接</label>
      <textarea id="fmr-input" rows="4" maxlength="16384" spellcheck="false"
        placeholder="请点击链接，审阅本轮视频…&#10;https://mdl.ink/…">${esc(s.row.link)}</textarea>
      <div class="fmr-links" aria-live="polite"></div>
      <div class="fmr-sub">${changing && s.row.result ? '换链接后需要重新读取批注，修改目录和文件会保留。' :
        '支持 mdl.ink 短链和分秒帧 reviews 链接。上传用的项目页保持不变。'}</div>
      <div class="fmr-hint" role="status"></div></section>
      <footer>${act('back', changing ? '返回' : '稍后再填') + act('save', '保存本轮链接', 'primary', true)}</footer>`;
  }

  function parseText(s) {
    clearTimeout(s.parseTimer);
    const input = s.dialog.querySelector('textarea');
    const save = s.dialog.querySelector('[data-do="save"]');
    const box = s.dialog.querySelector('.fmr-links');
    const text = input.value.trim();
    const seq = ++s.seq;
    save.disabled = true;
    s.link = '';
    hint(s, '');
    box.textContent = '';
    if (!text) return;
    s.parseTimer = setTimeout(async () => {
      try {
        const {links} = await api('POST', '/api/fm-review/parse', {text});
        if (seq !== s.seq || s !== current || !box.isConnected) return;
        if (!links.length) {
          hint(s, '没有找到有效审阅链接。请检查是否粘贴了上传项目页或普通网址。', true);
        } else if (links.length === 1) {
          s.link = links[0];
          save.disabled = false;
          box.innerHTML = '<div class="fmr-found">✓ 已识别审阅链接</div><div>' + esc(s.link) + '</div>';
        } else {
          box.innerHTML = '<b>有多条审阅链接，请选择本轮使用的地址</b>' +
            links.map((u,i) => `<label><input type="radio" name="fmr-link" value="${i}">${esc(u)}</label>`).join('');
          box.onchange = e => {
            s.link = links[Number(e.target.value)];
            save.disabled = !s.link;
          };
        }
      } catch (e) { if (s === current && seq === s.seq) hint(s, e.message, true); }
    }, 140);
  }

  function rows(r) {
    const received = new Set(r.received);
    const waiting = new Set(r.writing);
    const duplicates = new Set(r.duplicates);
    return r.groups.map(g => {
      const missing = g.episodes.filter(n => !received.has(n)).length;
      return `<li><strong>${esc(g.editor || '未分配')}</strong><div class="fmr-episodes">${g.episodes.map(n => {
        const status = received.has(n) ? '已交回' : waiting.has(n) ? '写入中或待稳定' :
          duplicates.has(n) ? '重复文件' : '未交回';
        const cls = received.has(n) ? 'ok' : waiting.has(n) || duplicates.has(n) ? 'wait' : 'missing';
        return `<span class="${cls}" title="第 ${n} 集 · ${status}" aria-label="第 ${n} 集，${status}">${num(n)}</span>`;
      }).join('')}</div>
      <small class="${missing ? 'missing' : 'ok'}">${missing ? '缺 ' + missing + ' 集' : '已收齐'}</small></li>`;
    }).join('');
  }

  function issues(r) {
    const notes = [];
    if (r.outside.length) notes.push('超出应剪范围，未计入　' + list(r.outside));
    if (r.uncertain.length) notes.push(...r.uncertain.map(v => v.reason + '　' + v.file));
    if (r.unassigned.length) notes.push('分集表没有负责人　' + list(r.unassigned));
    if (r.writing.length) notes.push('写入中或尚未稳定　' + list(r.writing));
    if (r.duplicates.length) notes.push('同一集有多个文件，请核对　' + list(r.duplicates));
    if (r.extra.length) notes.push('目录内的其他集数未计入　' + list(r.extra));
    if (r.unrecognized.length) notes.push('目录内集号不明　' + r.unrecognized.join('、'));
    if (!notes.length) return '';
    return '<div class="fmr-notes">' + notes.map(x => '<div>' + esc(x) + '</div>').join('') + '</div>';
  }

  function results(d) {
    const r = d.result;
    if (d.busy) return `<div class="fmr-loading"><i></i><b data-progress>${esc(d.progress)}</b>
      <span>可以关闭窗口，核对会在后台继续。</span></div>`;
    if (d.error) return '<div class="fmr-notes">' + esc(d.error) +
      (d.read_at ? '。上次结果已暂停使用，不会发出收齐提醒。' : '') + '</div>';
    if (!r) return '<div class="fmr-empty">点击「刷新批注」，按现有分集找出本轮需要修改的剪辑师。</div>';
    const count = r.received.length;
    const blocked = r.uncertain.length || r.outside.length;
    const status = r.ready ? '已收齐，可上传' : blocked ? '有批注待核对' : !r.total ? '没有未完成批注' :
      !d.folder ? '请选择本轮文件夹' : !d.checked_at || d.folder_error ? '待检查文件夹' : '还缺 ' + r.missing.length + ' 集';
    const meta = `已核对 ${r.videos} 个视频 · ${r.done.length} 集批注已处理`;
    return `<div class="fmr-count"><div><b>${r.total ? count + '<small> / ' + r.total + ' 集</small>' : '本轮批注'}</b>
      <span class="${r.ready ? 'ok' : r.total || blocked ? 'wait' : ''}">${status}</span></div>
      <small>${meta}</small>
      ${r.total ? '<progress max="' + r.total + '" value="' + count + '"></progress>' : ''}</div>
      ${d.folder_error ? '<div class="fmr-notes">' + esc(d.folder_error) + '</div>' : ''}
      ${r.total ? '<ul class="fmr-people">' + rows(r) + '</ul>' : ''}
      ${issues(r)}
      ${r.total ? '<div class="fmr-copy"><span class="fmr-sub">绿色已交回 · 红色待交回</span>' +
        act('copy', '复制名单') + act('missing', '只复制缺件', '', !absent(r).size || !d.checked_at || !!d.folder_error) + '</div>' : ''}`;
  }

  function detail(s) {
    const d = s.row, r = d.result;
    const check = !!d.folder && !!r?.total && !d.busy && !d.error;
    const clear = r && !d.busy && !d.error && !r.total && !r.outside.length && !r.uncertain.length;
    const advance = r?.ready ? act('resubmit','已上传，复审') : clear ? act('pass','审核通过，准备交付','primary') : '';
    return head(s, '分秒帧批注') + `<section>
      <div class="fmr-line">
        ${act('link', d.link ? '更换审阅链接' : '补填审阅链接', 'quiet', d.busy)}
        <small>${d.read_at ? '批注更新于 ' + when(d.read_at) : '尚未读取'}</small>
        ${act('refresh', d.busy ? '核对中…' : '↻ 刷新批注', r ? '' : 'primary', d.busy || !d.link)}
      </div>
      <div class="fmr-result">${results(d)}</div>
      <div class="fmr-folder">
        <div class="fmr-line">
          <strong>${esc(d.folder || '未绑定修改文件夹')}</strong>
          ${act('folders', d.folder ? '切换目录' : '选择目录', 'quiet', d.busy)}
          ${!d.folder ? act('create','新建并绑定','',d.busy) : ''}
        </div>
        <div class="fmr-pick" hidden></div>
        <div class="fmr-line">
          <label><input type="checkbox" data-auto ${d.auto ? 'checked' : ''}> 每 30 秒检查文件夹</label>
          <small>${d.checked_at && !d.folder_error ? when(d.checked_at) : ''}</small>
          ${act('check', '检查文件夹', '', !check)}
        </div>
      </div>
      <div class="fmr-hint" role="status"></div>
    </section><footer>${act('open', '打开修改文件夹', '', !d.folder)}
      ${act('upload', '上传到分秒帧', r?.ready ? 'primary' : '', !d.folder)}${advance}</footer>`;
  }

  function render(s) {
    if (s !== current) return;
    const top = s.dialog.querySelector('section')?.scrollTop || 0;
    const focused = document.activeElement?.dataset?.do;
    s.dialog.innerHTML = s.mode === 'link' ? linkForm(s) : detail(s);
    if (s.mode === 'link') {
      const input = s.dialog.querySelector('textarea');
      input.oninput = () => parseText(s);
      input.focus();
      input.select();
      parseText(s);
    } else {
      s.dialog.querySelector('section').scrollTop = top;
      if (focused) s.dialog.querySelector('[data-do="' + CSS.escape(focused) + '"]')?.focus({preventScroll:true});
      if (s.row.busy) observe(s.name);
    }
  }

  async function pickFolder(s) {
    const {folders} = await request(s, 'folders');
    const box = s.dialog.querySelector('.fmr-pick');
    const choices = folders.filter(f => f !== s.row.folder);
    if (!choices.length) {
      hint(s, s.row.folder ? '没有其他修改目录，需要时可在修改预览中新建。' : '暂无其他目录，可以新建并绑定。');
      return;
    }
    box.innerHTML = '<select aria-label="本轮修改文件夹"><option value="">请选择本轮目录</option>' +
      choices.map(f => '<option>' + esc(f) + '</option>').join('') + '</select>' + act('bind','绑定目录') + act('dismiss','取消','quiet');
    box.hidden = false;
    box.querySelector('select').focus();
  }

  async function perform(s, action, button) {
    if (action === 'close') { s.dialog.close(); return; }
    if (s.acting || !s.row) return;
    if (action === 'back' || action === 'link') {
      if (action === 'back' && s.row.status !== '修改中') { s.dialog.close(); return; }
      s.mode = action === 'link' ? 'link' : 'detail';
      render(s);
      return;
    }
    if (action === 'dismiss') { s.dialog.querySelector('.fmr-pick').hidden = true; return; }
    const label = button?.textContent;
    s.acting = true;
    hint(s, '');
    if (button) {
      button.disabled = true;
      if (button.tagName === 'BUTTON') button.textContent = '处理中…';
    }
    try {
      if (action === 'resubmit' || action === 'pass') {
        s.dialog.close();
        if (action === 'resubmit') await submitRevision(s.name, s.row.token);
        else await finalReviewComplete(s.name, s.row.token);
        return;
      }
      if (action === 'copy' || action === 'missing') {
        const missing = action === 'missing';
        const {review} = missing ? await request(s, 'check') : await api('GET', endpoint(s.name));
        if (current !== s || !s.dialog.open) return;
        if (!review || review.token !== s.row.token) throw new Error('本轮审阅已变更，请重新打开批注明细');
        s.row = review;
        updateCard(s.name, review);
        render(s);
        if (!review.result || review.busy || review.error || (missing && (!review.checked_at || review.folder_error)))
          throw new Error('当前结果还未确认，请核对后再复制');
        const text = compose(s.name, review, missing);
        if (!text) { hint(s, '没有需要催交的缺件，写入中或重复的文件已排除'); return; }
        await WB.copyText(text, s.dialog);
        const skipped = review.result.writing.length || review.result.duplicates.length;
        hint(s, missing ? '已复制尚未交回的集数' + (skipped ? '，已排除写入中或重复的文件' : '') : '已复制本轮修改名单');
        return;
      }
      if (action === 'folders') { await pickFolder(s); return; }
      const fields = {};
      if (action === 'auto') fields.enabled = button.checked;
      if (action === 'save') {
        if (!s.link) throw new Error('请先选择一个有效审阅链接');
        fields.text = s.link;
      }
      if (action === 'bind') {
        fields.folder = s.dialog.querySelector('.fmr-pick select').value;
        if (!fields.folder) throw new Error('请选择本轮目录');
      }
      const reply = await request(s, action === 'save' ? 'link' : action, fields);
      if (action === 'upload' || action === 'open') { hint(s, reply.message); return; }
      if (!reply.review) { s.dialog.close(); return; }
      s.row = reply.review;
      updateCard(s.name, s.row);
      if (s.row.busy) observe(s.name);
      if (action === 'save' && s.row.status !== '修改中') {
        s.dialog.close();
        toast('已保存第 ' + s.row.number + ' 轮审阅链接', 'success');
        return;
      }
      if ((action === 'bind' || action === 'create') && s.row.result?.total && !s.row.error) {
        s.row = (await request(s, 'check')).review;
        updateCard(s.name, s.row);
      }
      s.mode = 'detail';
      render(s);
      if (action === 'save') {
        if (!s.row.folder) await pickFolder(s);
        hint(s, s.row.folder ? '已保存链接，点击「刷新批注」读取本轮意见。' :
          '请先选择本轮修改文件夹，或新建并绑定。');
      }
      if (action === 'check' && !s.row.folder_error) hint(s, '已重新检查本轮文件夹');
    } catch (e) {
      if (action === 'auto') button.checked = !button.checked;
      hint(s, e.message, true);
    } finally {
      s.acting = false;
      if (button?.isConnected) {
        button.disabled = false;
        if (button.tagName === 'BUTTON') button.textContent = label;
      }
    }
  }

  async function open(name, action = 'detail', expectedRound) {
    current?.dialog.close();
    const dialog = document.createElement('dialog');
    const s = {dialog, name, seq:0, mode:'loading'};
    current = s;
    dialog.id = 'fm-review';
    dialog.setAttribute('aria-labelledby', 'fmr-title');
    dialog.innerHTML = head(s,'本轮审核') + '<section><div class="fmr-loading"><i></i>正在读取本轮记录</div></section>';
    dialog.addEventListener('close', () => {
      clearTimeout(s.parseTimer);
      if (s === current) current = null;
      dialog.remove();
    });
    dialog.addEventListener('click', e => {
      const button = e.target.closest('[data-do]');
      if (button && !button.disabled) perform(s, button.dataset.do, button);
    });
    dialog.addEventListener('change', e => {
      if (e.target.matches('[data-auto]')) perform(s,'auto',e.target);
    });
    dialog.addEventListener('keydown', e => {
      if (e.key === 'Enter' && e.ctrlKey) dialog.querySelector('[data-do="save"]')?.click();
      e.stopPropagation();
    });
    document.body.append(dialog);
    dialog.showModal();
    try {
      const {review} = await api('GET', endpoint(name));
      if (current !== s || !dialog.open) return;
      if (!review) throw new Error('该项目当前不在审核或修改中');
      if (expectedRound && (review.number !== expectedRound || review.status !== '修改中'))
        throw new Error('这条提醒对应的修改轮次已结束');
      s.row = review;
      updateCard(name, review);
      s.mode = action === 'link' || !review.link || review.status !== '修改中' ? 'link' : 'detail';
      render(s);
      if (action === 'refresh' && s.mode === 'detail' && !review.busy) {
        await perform(s, 'refresh', dialog.querySelector('[data-do="refresh"]'));
      }
    } catch (e) {
      dialog.close();
      toast(e.message, 'error');
    }
  }

  document.addEventListener('click', event => {
    const button = event.target.closest?.('[data-fmr]');
    if (!button || button.disabled) return;
    const name = button.closest('[data-fmr-project]')?.dataset.fmrProject;
    if (name) { event.stopPropagation(); open(name, button.dataset.fmr, Number(button.dataset.fmrRound)); }
  });

  WB.fmReview = {seed, card, linkButton, compose, open, changed, has: name => cards.has(name), number: name => cards.get(name)?.number};
})(window.WB);
