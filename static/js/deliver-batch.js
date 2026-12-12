// 分集面板 + 粘贴分集
// === 分集面板展开/收起 ===
function toggleEpisodesPanel(projectName, btn){
  const id = 'ep-panel-' + projectName.replace(/[^a-zA-Z0-9_]/g,'_');
  const panel = document.getElementById(id);
  if (!panel) return;
  
  if (panel.classList.contains('open')) {
    panel.classList.remove('open');
    btn.textContent = '📺 分集';
    return;
  }
  
  panel.classList.add('open');
  btn.textContent = '📺 收起';
  
  // 面板里如果还没内容，拉取并渲染
  if (panel.innerHTML.trim().length < 20) {
    panel.innerHTML = '<div style="text-align:center;padding:20px;color:#86868b;font-size:12px">加载分集数据中...</div>';
    fetchEpisodeStatus(projectName).then(function(data){
      if (data && data.total > 0) {
        panel.innerHTML = renderEpisodesGrid(projectName, data);
      } else {
        panel.innerHTML = '<div style="text-align:center;padding:20px;color:#86868b;font-size:12px">暂无分集数据（未设置总集数）</div>';
      }
    }).catch(function(){
      panel.innerHTML = '<div style="text-align:center;padding:20px;color:#ff3b30;font-size:12px">加载失败</div>';
    });
  }
}

// === 刷新已展开的分集面板（替换分集后调用）===
function refreshEpisodesPanel(projectName){
  const id = 'ep-panel-' + projectName.replace(/[^a-zA-Z0-9_]/g,'_');
  const panel = document.getElementById(id);
  if (!panel || !panel.classList.contains('open')) return;
  panel.innerHTML = '<div style="text-align:center;padding:20px;color:#86868b;font-size:12px">加载分集数据中...</div>';
  fetchEpisodeStatus(projectName).then(function(data){
    if (data && data.total > 0) panel.innerHTML = renderEpisodesGrid(projectName, data);
    else panel.innerHTML = '<div style="text-align:center;padding:20px;color:#86868b;font-size:12px">暂无分集数据（未设置总集数）</div>';
  }).catch(function(){
    panel.innerHTML = '<div style="text-align:center;padding:20px;color:#ff3b30;font-size:12px">加载失败</div>';
  });
}

// === 渲染分集 grid（常驻展开用）===

// === 粘贴分集文本 → 解析为 assign ===
function parsePasteEpisodes(text){
  const assign = {};
  const lines = text.split(/\r?\n/);
  for (const rawLine of lines) {
    const line = rawLine.trim();
    if (!line) continue;
    // 匹配 "姓名：集数范围"  — 冒号支持中英文
    const m = line.match(/^([^\s:：,，\-]+(?:\s+[^\s:：,，\-]+)*)\s*[:：]\s*(.+)$/);
    if (!m) continue;
    const name = m[1].trim();
    const ranges = m[2];
    if (!name || !ranges) continue;

    // 解析集数部分：支持 "1-3, 68-70" 或 "1,3,5-7" 等
    const parts = ranges.split(/[,，;；\s]+/).map(s => s.trim()).filter(Boolean);
    for (const part of parts) {
      const range = part.match(/^(\d+)\s*[-~到]\s*(\d+)$/);
      if (range) {
        const a = parseInt(range[1], 10);
        const b = parseInt(range[2], 10);
        const lo = Math.min(a, b), hi = Math.max(a, b);
        for (let ep = lo; ep <= hi; ep++) assign[String(ep)] = name;
      } else {
        const single = part.match(/^(\d+)$/);
        if (single) assign[String(single[1])] = name;
      }
    }
  }
  return assign;
}

// === 打开粘贴分集 modal ===
function openPasteEpisodesModal(projectName, currentTotal){
  const modalId = 'pasteEpModal';
  const existing = document.getElementById(modalId);
  if (existing) existing.remove();

  const defaultText = `陈陆杰：1-3, 68-70
陈春阳：4-8, 66-67
张靖杰：9-15
袁绍杰：16-25
王傲雪：26-35
张淯升：36-45
李钊琦：46-55
陈浩博：56-65`;

  const modal = document.createElement('div');
  modal.id = modalId;
  modal.className = 'modal-overlay active';
  modal.innerHTML = `
    <div class="modal" style="min-width:520px;max-width:600px">
      <div class="modal-head">
        <h3>📋 粘贴分集数据</h3>
        <span class="modal-close" onclick="document.getElementById('${modalId}').remove()">×</span>
      </div>
      <div class="modal-body" style="padding:16px">
        <div style="font-size:12px;color:var(--text-sec);margin-bottom:8px">
          格式：<code>姓名：集数范围</code>，每行一个人。支持范围写法：<code>1-3</code>、<code>1,5</code>、<code>1-3, 6-8</code>
        </div>
        <textarea id="pasteEpInput" rows="10" style="width:100%;padding:10px;border:1px solid var(--border);border-radius:6px;font-family:monospace;font-size:13px;resize:vertical" placeholder="粘贴分集数据...">${defaultText}</textarea>
        <div id="pasteEpPreview" style="margin-top:10px;padding:10px;background:#f5f5f7;border-radius:6px;font-size:12px;color:#333;max-height:180px;overflow-y:auto"></div>
        <div style="margin-top:10px;display:flex;gap:8px;align-items:center">
          <label style="font-size:12px;color:var(--text-sec)">总集数:</label>
          <input type="number" id="pasteEpTotal" value="${currentTotal || ''}" style="width:80px;padding:5px 8px;border:1px solid var(--border);border-radius:4px;font-size:13px" placeholder="必填">
          <button class="btn btn-sm" onclick="pasteEpPreview()" style="margin-left:auto">👀 预览</button>
        </div>
      </div>
      <div class="modal-foot" style="padding:12px 16px;border-top:1px solid var(--border);display:flex;gap:8px;justify-content:flex-end">
        <button class="btn btn-sm" onclick="document.getElementById('${modalId}').remove()">取消</button>
        <button class="btn btn-sm btn-primary" onclick="pasteEpSave('${jsq(projectName)}', '${modalId}')">💾 保存并应用</button>
      </div>
    </div>
  `;
  document.body.appendChild(modal);

  // 实时预览
  const ta = modal.querySelector('#pasteEpInput');
  if (ta) ta.addEventListener('input', pasteEpPreview);
  pasteEpPreview();
}

function pasteEpPreview(){
  const el = document.getElementById('pasteEpInput');
  const pv = document.getElementById('pasteEpPreview');
  if (!el || !pv) return;
  const assign = parsePasteEpisodes(el.value);
  const total = Object.keys(assign).length;
  if (total === 0) {
    pv.innerHTML = '<span style="color:#86868b">⚠️ 暂未解析到有效分集</span>';
    return;
  }
  // 按人名分组展示
  const byName = {};
  for (const [ep, name] of Object.entries(assign)) {
    if (!byName[name]) byName[name] = [];
    byName[name].push(parseInt(ep, 10));
  }
  const lines = Object.entries(byName).map(([name, eps]) => {
    eps.sort((a, b) => a - b);
    // 合并连续集数
    const ranges = [];
    let start = eps[0], prev = eps[0];
    for (let i = 1; i < eps.length; i++) {
      if (eps[i] === prev + 1) prev = eps[i];
      else { ranges.push(start === prev ? `${start}` : `${start}-${prev}`); start = prev = eps[i]; }
    }
    ranges.push(start === prev ? `${start}` : `${start}-${prev}`);
    return `<div style="margin:2px 0"><b>${htm(name)}</b>：${ranges.join(', ')} <span style="color:#86868b">(${eps.length}集)</span></div>`;
  });
  pv.innerHTML = `<div style="margin-bottom:4px;color:#34c759">✅ 共解析 ${total} 集，分配给 ${Object.keys(byName).length} 人</div>` + lines.join('');
}

async function pasteEpSave(projectName, modalId){
  const el = document.getElementById('pasteEpInput');
  const totalEl = document.getElementById('pasteEpTotal');
  if (!el) return;
  const assign = parsePasteEpisodes(el.value);
  if (Object.keys(assign).length === 0) {
    toast('❌ 未解析到有效分集数据', 'error');
    return;
  }
  let total = parseInt((totalEl && totalEl.value) || '0', 10) || 0;
  if (!total) {
    total = Math.max(...Object.keys(assign).map(k => parseInt(k, 10)));
    if (confirm(`未填写总集数，自动设为 ${total}，是否继续？`)) {
      // ok
    } else { return; }
  }

  try {
    toast('⏳ 正在保存分集...', 'info');
    await api('POST', '/api/bulk/import_episodes', {
      project_name: projectName,
      total_episodes: total,
      assign: assign,
    });
    toast(`✅ 已保存 ${Object.keys(assign).length} 集分集数据`, 'success');
    document.getElementById(modalId).remove();
    // 刷新分集面板
    delete _episodeStatusCache[projectName];
    refreshProjectStatus(projectName, null);
  } catch(e) {
    toast('❌ 保存失败: ' + (e.message || e), 'error');
  }
}

function renderEpisodesGrid(projectName, data){
  const total = data.total || 0;
  const present = data.present || [];
  const missing = data.missing || [];
  const editorPlan = data.editor_plan || {};

  // 修改单状态（来自 /api/revisions/by_project，可能还没加载完，paintRevBadges 会补）
  let revSt = {};
  try{
    const m = (window._revSumCache && window._revSumCache.data) || null;
    if(m && m[projectName]) revSt = m[projectName].episodes || {};
  }catch(_){}

  const presentSet = new Set(present);

  // 每个剪辑师手上有哪些集要改（供格子里括号标注）
  const editorRevMap = {};
  try{
    for(const k in revSt){
      const s = revSt[k];
      if(s !== 'open' && s !== 'rework' && s !== 'submitted' && s !== 'verified') continue;
      var ed2 = editorPlan[String(k)] || editorPlan[k] || '';
      if(!ed2) continue;
      (editorRevMap[ed2] = editorRevMap[ed2] || { open: [], done: [] });
      if(s === 'open' || s === 'rework') editorRevMap[ed2].open.push(Number(k));
      else editorRevMap[ed2].done.push(Number(k));
    }
    for(const k in editorRevMap){
      editorRevMap[k].open.sort((a,b)=>a-b);
      editorRevMap[k].done.sort((a,b)=>a-b);
    }
  }catch(_){}

  const cells = [];

  for (let i = 1; i <= total; i++) {
    const isPresent = presentSet.has(i);
    const creator = editorPlan[String(i)] || editorPlan[i] || '';
    let cls = isPresent ? 'card-ep-cell present' : 'card-ep-cell missing';
    const rs = revSt[String(i)] || '';
    let revLabel = '';
    if(rs === 'open' || rs === 'rework'){ cls += ' rev-open'; revLabel = ' · 待改'; }
    else if(rs === 'submitted' || rs === 'verified'){ cls += ' rev-done'; revLabel = ' · 已修改'; }
    const title = (isPresent ? '已输出' : '未输出')
      + (creator ? ' · ' + creator : '') + revLabel
      + ' ｜ 单击勾选要改的集，双击打开文件';
    let revNote = '';
    if(creator && editorRevMap[creator]){
      const info = editorRevMap[creator];
      const fmt = arr => {
        const out = []; let st = arr[0], prev = arr[0];
        for(let m = 1; m < arr.length; m++){
          if(arr[m] === prev + 1){ prev = arr[m]; continue; }
          out.push(st === prev ? String(st) : (st + '-' + prev));
          st = prev = arr[m];
        }
        out.push(st === prev ? String(st) : (st + '-' + prev));
        return out.join(',');
      };
      if(info.open.length) revNote = `<span class="ep-rev-note open">(${fmt(info.open)})</span>`;
      else if(info.done.length) revNote = `<span class="ep-rev-note done">(${fmt(info.done)})</span>`;
    }
    const creatorHtml = creator
      ? `<div class="card-ep-creator" title="${htm(creator)}">${htm(creator)}${revNote}</div>`
      : '';
    cells.push(`
      <div class="${cls}" data-ep="${i}" data-proj="${htm(projectName)}" title="${htm(title)}"
           onclick="toggleCardEp(this, '${jsq(projectName)}', ${i})"
           ondblclick="openEpisodeFile('${jsq(projectName)}', ${i}, '${isPresent ? 'present' : 'missing'}')">
        ${i}${creatorHtml}
      </div>`);
  }

  const missingCount = missing.length;

  // 需要修改的集汇总（连续集号压成区间）
  let revBar = '';
  try{
    const openEps = [], doneEps = [];
    for(const k in revSt){
      const s = revSt[k];
      if(s === 'open' || s === 'rework') openEps.push(Number(k));
      else if(s === 'submitted' || s === 'verified') doneEps.push(Number(k));
    }
    openEps.sort((a,b)=>a-b); doneEps.sort((a,b)=>a-b);
    const range = arr => {
      if(!arr.length) return '';
      const out = []; let st = arr[0], prev = arr[0];
      for(let i=1;i<arr.length;i++){
        if(arr[i] === prev + 1){ prev = arr[i]; continue; }
        out.push(st === prev ? String(st) : (st + '-' + prev));
        st = prev = arr[i];
      }
      out.push(st === prev ? String(st) : (st + '-' + prev));
      return out.join(',');
    };
    if(openEps.length || doneEps.length){
      revBar = '<div class="card-rev-summary" style="font-size:11px;margin-bottom:6px;display:flex;gap:10px;flex-wrap:wrap;align-items:center">'
        + (openEps.length ? ('<span style="color:#c62828">🔧 待改 ' + openEps.length + ' 集：<b>' + range(openEps) + '</b></span>') : '')
        + (doneEps.length ? ('<span style="color:#e65100">✅ 已修改 ' + doneEps.length + ' 集：<b>' + range(doneEps) + '</b></span>') : '')
        + '</div>';
    }
  }catch(_){}

  const header = revBar + `<div style="font-size:11px;color:#86868b;margin-bottom:6px;display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">
    <span>📺 ${total} 集 · 已输出 <b style="color:#34c759">${present.length}</b> · 缺 <b style="color:#ff3b30">${missingCount}</b></span>
    <span style="display:flex;gap:6px;align-items:center">
      <span class="card-rev-picked" data-proj="${htm(projectName)}" style="display:none;color:#c62828;font-size:11px">已选 <b>0</b> 集</span>
      <button class="btn btn-sm card-rev-submit" data-proj="${htm(projectName)}" disabled
              style="padding:2px 8px;font-size:11px;background:#ffe5e5;border:1px solid #ffb3b3;color:#c62828;border-radius:4px;cursor:pointer"
              onclick="submitCardRevisions('${jsq(projectName)}')">✅ 登记为待改</button>
      <button class="btn btn-sm" style="padding:2px 8px;font-size:11px;background:#fff7e6;border:1px solid #d97706;color:#b45309;border-radius:4px;cursor:pointer" onclick="adjustEpisodesFromCard('${jsq(projectName)}')" title="进入分集页编辑该项目分集，完成后可替换并同步到工作台">✏️ 调整分集</button>
      <button class="btn btn-sm" style="padding:2px 8px;font-size:11px;background:#f0f7ff;border:1px solid #007aff;color:#007aff;border-radius:4px;cursor:pointer" onclick="openPasteEpisodesModal('${jsq(projectName)}', ${total})">📋 粘贴分集</button>
      <span style="cursor:pointer;color:#007aff" onclick="refreshProjectStatus('${jsq(projectName)}', null)">🔄 刷新进度</span>
    </span>
  </div>`;

  return header + '<div class="card-episodes-grid">' + cells.join('') + '</div>';
}

// ===== 卡片分集网格：勾选 / 登记 =====
window.__cardPick = {};

function toggleCardEp(node, projectName, ep){
  const st = window.__cardPick[projectName] = window.__cardPick[projectName] || {};
  if(st[ep]) delete st[ep];
  else st[ep] = true;
  node.classList.toggle('picked', !!st[ep]);
  const n = Object.keys(st).length;
  const grid = node.closest('.card-episodes-grid');
  const card = node.closest('.card');
  if(card){
    const cnt = card.querySelector('.card-rev-picked');
    if(cnt){ cnt.style.display = n ? '' : 'none'; const b = cnt.querySelector('b'); if(b) b.textContent = n; }
    const btn = card.querySelector('.card-rev-submit');
    if(btn) btn.disabled = !n;
  }
}

async function submitCardRevisions(projectName){
  const st = window.__cardPick[projectName] || {};
  const eps = Object.keys(st).map(Number);
  if(!eps.length){ toast('先点选要修改的集', 'warning'); return; }
  const card = document.querySelector('.card-episodes-grid [data-proj="' + projectName.replace(/"/g, '\\"') + '"]');
  try{
    const r = await api('POST', '/api/revisions/batch', {
      project: projectName, episodes: eps, editors: {}, issue: ''
    });
    if(r && r.ok){
      toast('已登记 ' + (r.created || 0) + ' 集为待改' + (r.skipped ? ('，跳过重复 ' + r.skipped + ' 集') : ''), 'success', 2600);
      window.__cardPick[projectName] = {};
      if(window.loadRevBadges) await window.loadRevBadges(true);
      if(typeof refreshProjectStatus === 'function') refreshProjectStatus(projectName, null);
    } else {
      toast((r && r.message) || '登记失败', 'error');
    }
  }catch(e){
    toast('登记失败：' + (e.message || e), 'error');
  }
}

// === 点击单集 → 打开文件或文件夹 ===
function openEpisodeFile(projectName, epNum, status){
  if (status === 'present') {
    // 已输出 → 打开制作部 dest 目录（那里应该有 01上映单集版/第X集）
    openSmart(projectName, 'dest');
  } else {
    // 未输出 → 打开修改文件夹或 source
    openSmart(projectName, 'source');
  }
}

