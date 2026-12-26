// 分集面板 + 粘贴分集
// === 分集面板展开/收起 ===
function toggleEpisodesPanel(projectName, btn){
  const id = 'ep-panel-' + WB.projectKey(projectName);
  const panel = btn?.closest('.card')?.querySelector('.card-episodes-panel') || document.getElementById(id);
  if (!panel) return;
  
  if (panel.classList.contains('open')) {
    panel.classList.remove('open');
    btn.textContent = '分集';
    btn.setAttribute('aria-expanded','false');
    return;
  }
  
  panel.classList.add('open');
  btn.textContent = '收起';
  btn.setAttribute('aria-expanded','true');
  const cached=window._episodeStatusCache?.[projectName];
  if(cached?.ok&&cached.total){panel.innerHTML=renderEpisodesGrid(projectName,cached);return;}
  
  // 失败或未设置集数时，再次展开可以直接重试。
  panel.textContent='加载分集数据中…';
  fetchEpisodeStatus(projectName).then(data=>{
    if(!data?.ok){
      panel.textContent='分集加载失败，请刷新进度或重新展开。';
    }else if(!data.total){
      panel.textContent='暂无分集数据（未设置总集数）';
    }else if(!panel.querySelector('.card-episodes-grid')){
      panel.innerHTML=renderEpisodesGrid(projectName,data);
    }
  }).catch(()=>{panel.textContent='分集加载失败，请重新展开。'});
}

// === 刷新已展开的分集面板（替换分集后调用）===
function refreshEpisodesPanel(projectName){
  const id = 'ep-panel-' + WB.projectKey(projectName);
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
  const ranges = Object.create(null);
  for(const raw of text.split(/\r?\n/)){
    const line = raw.trim();
    if(!line || /^(?:[a-z]:[\\/]|\\\\|https?:\/\/)/i.test(line)) continue;
    const rev=line.match(/^(?:第\s*)?(\d+)\s*集?\s*[-:：]\s*(.+)$/);
    const m = rev ? [null,rev[2],rev[1]] : (line.match(/^([^:：]+?)\s*[:：]\s*(.+)$/) || line.match(/^([^\d:：]+?)\s*(\d.+|\d)$/));
    if(!m) return {error:'未识别分集行 '+line.slice(0,45)};
    const p = m[1].trim();
    if(!p || p==='__proto__') return {error:'请检查人员姓名'};
    ranges[p] = (ranges[p] ? ranges[p]+',' : '') + m[2];
  }
  return FenjiCore.inspect(ranges);
}

function openPasteEpisodesModal(projectName, currentTotal){
  const modalId = 'pasteEpModal';
  const existing = document.getElementById(modalId);
  if (existing) existing.remove();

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
        <textarea id="pasteEpInput" rows="10" style="width:100%;padding:10px;border:1px solid var(--border);border-radius:6px;font-family:monospace;font-size:13px;resize:vertical" placeholder="例如 小夏：1-10，15-20"></textarea>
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
  const {assign,error} = parsePasteEpisodes(el.value);
  if(error){ pv.innerHTML='<strong style="color:var(--danger)">'+htm(error)+'</strong>'; return; }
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
  const {assign,error} = parsePasteEpisodes(el.value);
  if(error) return toast(error,'error');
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

  const numbers=Object.keys(assign).map(Number);
  if(numbers.some(n=>n<1 || n>total))return toast('分集范围超出总集数，请检查后再保存','error');
  try {
    const live=await api('GET','/api/project/'+encodeURIComponent(projectName)+'/episodes_plan');
    if(!live?.ok || !live.plan)throw Error('无法核对原分集，请刷新后重试');
    const scope=Number(live.leader_partial_episodes)||0;
    const payload={project_name:projectName,expected_scope:scope,previous_plan:live.plan,total_episodes:scope?0:total,assign};
    const limit=projectEpisodeLimit(live);
    if(limit && numbers.some(ep=>ep>limit))return toast('当前只剪前 '+limit+' 集，请检查范围','error');
    const tail=limit?Object.keys(live.plan).map(Number).filter(n=>n>limit):[];
    const note=tail.length?'将移除第 '+FenjiCore.numbersToRanges(tail)+' 集的原任务。':'';
    if(!confirm(`将用这 ${numbers.length} 集的分配替换「${projectName}」原有分集，${limit?'只剪前 '+limit:'共 '+total} 集。${note}确认保存？`))return;
    const result=await api('POST','/api/bulk/import_episodes',payload);
    if(!result?.ok)throw new Error(result?.message||'保存未完成');
    toast('已保存 '+numbers.length+' 集分集数据'+(result.file_synced===false?'，提成项目文件未同步':''), result.file_synced===false?'warning':'success');
    document.getElementById(modalId).remove();
    // 刷新分集面板
    delete _episodeStatusCache[projectName];
    refreshProjectStatus(projectName, null, true);
    loadProjects();
  } catch(e) {
    toast('❌ 保存失败: ' + (e.message || e), 'error');
  }
}

function renderEpisodesGrid(projectName, data){
  const total = data.total || 0;
  const present = data.present || [];
  const missing = data.missing || [];
  const editorPlan = data.editor_plan || {};

  const presentSet = new Set(present);

  const cells = [];

  for (let i = 1; i <= total; i++) {
    const isPresent = presentSet.has(i);
    const creator = editorPlan[String(i)] || editorPlan[i] || '';
    let cls = isPresent ? 'card-ep-cell present' : 'card-ep-cell missing';
    const title = (isPresent ? '已输出' : '未输出')
      + (creator ? ' · ' + creator : '') + ' ｜ 双击打开文件或文件夹';
    const creatorHtml = creator
      ? `<div class="card-ep-creator" title="${htm(creator)}">${htm(creator)}</div>`
      : '';
    cells.push(`
      <div class="${cls}" data-ep="${i}" data-proj="${htm(projectName)}" title="${htm(title)}"
           ondblclick="openEpisodeFile('${jsq(projectName)}', ${i}, '${isPresent ? 'present' : 'missing'}')">
        ${i}${creatorHtml}
      </div>`);
  }

  const missingCount = missing.length;

  const header = `<div style="font-size:11px;color:#86868b;margin-bottom:6px;display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">
    <span>📺 ${total} 集 · 已输出 <b style="color:#34c759">${present.length}</b> · 缺 <b style="color:#ff3b30">${missingCount}</b></span>
    <span style="display:flex;gap:6px;align-items:center">
      <button class="btn btn-sm" style="padding:2px 8px;font-size:11px;background:#fff7e6;border:1px solid #d97706;color:#b45309;border-radius:4px;cursor:pointer" onclick="adjustEpisodesFromCard('${jsq(projectName)}')" title="进入分集页编辑该项目分集，完成后可替换并同步到工作台">✏️ 调整分集</button>
      <button class="btn btn-sm" style="padding:2px 8px;font-size:11px;background:#f0f7ff;border:1px solid #007aff;color:#007aff;border-radius:4px;cursor:pointer" onclick="openPasteEpisodesModal('${jsq(projectName)}', ${total})">📋 粘贴分集</button>
      <span style="cursor:pointer;color:#007aff" onclick="refreshProjectStatus('${jsq(projectName)}', null)">🔄 刷新进度</span>
    </span>
  </div>`;

  return header + '<div class="card-episodes-grid">' + cells.join('') + '</div>';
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

