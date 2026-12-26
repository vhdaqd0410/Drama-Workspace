// 项目级操作: batchRefresh, openFolder, syncMaterial
// === 批量刷新某个 section 下所有项目的输出进度 ===
async function batchRefreshSection(sectionKey, btn){
  const sec = (allSections || []).find(s => s.key === sectionKey);
  if (!sec) return;
  const names = [...new Set((sec.projects || []).map(p => p.name))];
  if (names.length === 0) { toast('没有可刷新的项目', 'warning'); return; }

  const label=btn.querySelector?.('.section-refresh-label')||btn;
  const oldText = label.textContent;
  btn.disabled = true;
  const CONCURRENCY = 6;
  let done = 0;
  let idx = 0;
  let success = 0;

  function updateBtn(){
    label.textContent = `核对中 ${done}/${names.length}`;
  }
  updateBtn();

  async function worker(){
    const i = idx++;
    if (i >= names.length) return;
    const name = names[i];
    try {
      const data = await fetchEpisodeStatus(name, true);
      if (data && data.ok) success++;
    } catch(e) {}
    done++;
    updateBtn();
    await worker();
  }

  await Promise.all(Array.from({length: Math.min(CONCURRENCY, names.length)}, worker));

  btn.disabled = false;
  label.textContent = oldText;
  toast(`批量刷新完成：${success}/${names.length} 个项目成功`, success === names.length ? 'success' : 'info');
}

let _projectsLoading = false, _projectReloadRequested = false;
let _nextBoardForce = false;
async function loadProjects(force=false){
  _nextBoardForce ||= force === true;
  // 保存、手动刷新与实时推送可能重叠，合并成一轮尾随请求。
  if (_projectsLoading) {
    _projectReloadRequested = true;
    return _projectsLoading;
  }
  _projectsLoading = (async () => {
    let ok;
    do {
      _projectReloadRequested = false;
      const latest = _nextBoardForce;
      _nextBoardForce = false;
      ok = await readProjectBoard(latest);
    } while (_projectReloadRequested);
    return ok;
  })();
  try { return await _projectsLoading; }
  finally { _projectsLoading = null; }
}
async function readProjectBoard(force=false){
  // 冷启动时 /api/projects 要全量扫盘（几秒），先出骨架屏+扫光，避免空白转圈。
  // 只在首次加载（还没有数据）时显示；延迟 120ms 触发，避免快加载时闪一下。
  try{
    if(!projects || !projects.length){
      if(window._skTimer){ clearTimeout(window._skTimer); }
      window._skTimer = setTimeout(function(){
        window._skTimer = null;
        try{ showProjectsSkeleton(); }catch(_){}
      }, 120);
    }
  }catch(_){}
  try{
    const [d] = await Promise.all([api('GET',force?'/api/projects?board=1&refresh=1':'/api/projects?board=1'), window.boardConfigReady]);
    if(!d || d.ok===false || !Array.isArray(d.sections))
      throw new Error(d?.message || '项目列表响应异常');
    if(d.group_unavailable && projects.length) throw new Error('组内 NAS 暂时无法访问');
    const byName = new Map();
    for(const sec of d.sections){
      for(const p of sec.projects || []){
        const prev = byName.get(p.name);
        if(!prev || (!hasProjectActivity(prev) && hasProjectActivity(p))) byName.set(p.name,p);
      }
    }
    // 以服务端实际阶段为准。同步分集和手动改状态返回看板时都保留原查询上下文。
    const target=window._lastStatusChanged;
    const filter=$('filterStatus');
    if(target && filter?.value && window.WB?.flow){
      const previous=projects.find(p=>p.name===target);
      const updated=byName.get(target);
      if(previous && updated && previous.custom_status!==updated.custom_status)
        filter.value=window.WB.flow.follow(filter.value,previous,updated.custom_status || '');
    }
    projects=Array.from(byName.values());
    allSections=d.sections;
    const rows = d.sections.flatMap(section => section.projects || []);
    const bucket = key => d.board_indices?.[key]?.map(i => rows[i]) || d[key] || [];
    allProjects={production:bucket('production'),group_all:bucket('group_all'),group_completed:bucket('group_completed')};
    window.WB?.fmReview?.seed(d.reviews);
    window._overviewStats=d.overview_stats || null;
    window.__projectsCache=projects;
    const notice = $('boardNotice');
    if(notice){
      notice.hidden = !d.group_unavailable;
      notice.textContent = d.group_unavailable ? '组内 NAS 暂时无法访问，仅显示可用项目。' : '';
    }
    renderDashboard();
    hideProjectsSkeleton();
    await loadAllEpisodeSummary(force);
    return !d.group_unavailable;
  }catch(e){
    hideProjectsSkeleton();
    const notice=$('boardNotice');
    if(notice){
      notice.hidden=false;
      notice.textContent=(projects.length?'保留上次项目列表。':'暂时无法加载项目。') + e.message + '。请点击顶部刷新重试。';
    }
    if(!projects.length) $('statsRow').textContent='';
    return false;
  }
}
let scanBusy=false;
async function scanProjects(){
  if(scanBusy) return;
  scanBusy=true;
  const btn=document.getElementById('wbScan');
  if(btn){btn.disabled=true;btn.setAttribute('aria-busy','true');btn.querySelector('span').textContent='扫描中…';}
  try{
    toast('正在扫描制作部 NAS，查找新增项目…','info');
    const r=await api('POST','/api/scan');
    if(!r || r.ok===false)throw new Error(r?.message || '扫描未完成');
    const ok=await loadProjects(true);
    if(ok) toast('扫描完成，项目清单已更新','success');
    else toast('扫描完成，项目列表刷新失败，请重试','warning');
  }catch(e){toast('扫描失败: '+e.message,'error')}
  finally{
    scanBusy=false;
    if(btn){btn.disabled=false;btn.removeAttribute('aria-busy');btn.querySelector('span').textContent='扫描 NAS';}
  }
}

async function onStatusChange(pname, sel){
  const newStatus = sel.value;
  const _oldStatus = sel.getAttribute('data-prev') || '';

  // 改为「待交付」：先让用户选交付模板（不同部门/项目模板不一样），
  // 用户取消则不改状态（回退下拉选中值）。
  if(newStatus==='已完成' && _oldStatus!=='已完成'){
    const ok=await showConfirm('将「'+pname+'」标为已完成，并把组内项目移入 00已完成。请先确认所有交付都已完成。','完成并归档','完成并归档');
    if(!ok){sel.value=_oldStatus;return;}
  }
  var _deliveryTpl = null;
  if(newStatus === '待交付' && typeof pickDeliveryTemplate === 'function'){
    sel.disabled = true;
    try{
      _deliveryTpl = await pickDeliveryTemplate(pname);
    }catch(_e){ _deliveryTpl = null; }
    sel.disabled = false;
    if(!_deliveryTpl){
      // 取消：恢复原选中值，不提交
      try{ sel.value = _oldStatus; }catch(_e2){}
      toast('已取消交付，状态未修改', 'info');
      return;
    }
  }

  sel.disabled = true;
  sel.title = '保存中...';
  try{
    var _body = { custom_status: newStatus, expected_status: _oldStatus };
    if(_deliveryTpl) _body.delivery_template = _deliveryTpl;
    const r = await api('POST', `/api/project/${encodeURIComponent(pname)}/custom_status`, _body);
    if(r.ok){
      showStatusResult(r, newStatus, pname);
      sel.setAttribute('data-prev',newStatus);
      const newCls = getBadge(newStatus).cls;
      sel.className = 'badge editable-badge ' + newCls;
      await refreshAfterStatus(pname,newStatus);
    }else{
      toast('❌ 更新失败: ' + (r.message||''), 'error');
      sel.value = _oldStatus;
    }
  }catch(e){
    sel.value = sel.getAttribute('data-prev') || _oldStatus;
    toast('❌ 更新失败: ' + e.message, 'error');
  }finally{
    sel.disabled = false;
    sel.title = '左键改状态，右键定位文件';
  }
}
async function refreshAfterStatus(pname,newStatus){
  window._lastStatusChanged=pname;
  // 新项目表会自动渲染。若组盘离线则保留本地卡片，并明确提示数据未刷新。
  const loaded=await loadProjects();
  if(loaded===false){renderDashboard();return;}
  if(newStatus === '已完成')delete window._episodeStatusCache?.[pname];
  if(typeof refreshProjectStatus==='function')refreshProjectStatus(pname, null, true);
}
function showStatusResult(r,status,name){
  if(r.prompt_review && status.includes('审') && status !== '待提交审核'){
    window.WB?.fmReview?.open(name, 'link');
  }
  if(typeof loadNotifications==='function') loadNotifications();
  const warning = /失败|异常|未能/.test(r.message||'');
  const label=window.WB?.flow?.label({custom_status:status}) || status || '未设置';
  const message=(r.message||'').replace(/^状态已更新为[:：]?\s*[^，]+/, '状态已更新为 '+label);
  toast(message || ('状态已更新为 ' + label), warning?'warning':'success');
}
async function updateStatus(name,status,reviewToken){
  try{
    const body={custom_status:status};
    if(reviewToken)body.expected_review=reviewToken;
    const project=projects.find(p=>p.name===name);
    if(project)body.expected_status=project.custom_status||'';
    if(status==='待交付' && typeof pickDeliveryTemplate==='function'){
      body.delivery_template=await pickDeliveryTemplate(name);
      if(!body.delivery_template) return false;
    }
    const r=await api('POST','/api/project/'+encodeURIComponent(name)+'/custom_status',body);
    if(!r?.ok)throw new Error(r?.message || '保存未完成');
    showStatusResult(r,status,name);
    await refreshAfterStatus(name,status);
    return true;
  }catch(e){toast('更新失败: '+e.message,'error');return false}
}
async function syncMaterial(name){
  // 目录存在不等于同步成功。中断残留只能在确认后继续补齐。
  try{
    const check = await api('POST', `/api/project/${encodeURIComponent(name)}/check_on_group`);
    if(check.active){toast('该项目正在同步中','info');return;}
    if(check.on_group && !check.retry){
      toast('组盘已有同名项目，已跳过复制，请核对素材','info');
      await loadProjects();
      return;
    }
    const question=check.retry?'上次同步未完成。确认保留原文件并补齐「'+name+'」缺少的素材？':
      '确认将「'+name+'」从制作部 NAS 同步到组内 NAS？';
    if(!confirm(question))return;
  }catch(e){
    toast('无法核对组盘目录，未启动同步。'+e.message,'error');
    return;
  }

  // 防重：同一项目已有轮询在跑则不重复启动
  window._syncPolling = window._syncPolling || {};
  window._syncPollingAt = window._syncPollingAt || {};
  // 旧锁超过 6 分钟视为失效（上次同步异常退出不会永久卡住按钮）
  if(window._syncPolling[name]){
    var _at = window._syncPollingAt[name] || 0;
    if(Date.now() - _at < 360000){
      toast('该项目正在同步中...','info');
      return;
    }
    delete window._syncPolling[name];
  }

  toast(`正在同步: ${name}...`,'info');
  const ticket=window._syncPolling[name]={};
  window._syncPollingAt[name] = Date.now();

  try{
    const r = await api('POST', `/api/sync/${encodeURIComponent(name)}`);
    if(!r || !r.ok){
      delete window._syncPolling[name];
      toast('同步失败: ' + ((r && r.message) || ''), 'error');
      return;
    }
    toast('同步已启动，请关注进度','success');
    await loadProjects();

    const syncProgId = 'sync-prog-' + WB.projectKey(name);
    let _syncDone = false;
    const _syncStart = Date.now();

    const _finish = async function(){
      if(_syncDone) return;
      _syncDone = true;
      delete window._syncPolling[name];
      toast(`✅ 同步完成: ${name}，自动进入分集`,'success');
      try{ await loadProjects(); }catch(_){}
      setTimeout(function(){ if(typeof openFenjiFor === 'function') openFenjiFor(name); }, 300);
    };

    const _pollOnce = async () => {
      if(_syncDone || window._syncPolling[name]!==ticket)return;
      try {
        const st=await api('GET','/api/sync_status/'+encodeURIComponent(name));
        if(_syncDone || window._syncPolling[name]!==ticket)return;
        if(!st?.ok)throw new Error(st?.message||'读取进度失败');
        const sp=st.sync_progress||'';
        if(st.sync_status==='synced'){
          await _finish();
          return;
        }
        if(st.alive === false || st.sync_status==='error'){
          _syncDone=true;
          delete window._syncPolling[name];
          toast('同步未完成。'+(sp||'任务中断，请检查组盘。'),'error');
          await loadProjects();
          return;
        }
        const m=sp.match(/^(\d+)%\s*(.*)$/);
        const pct=m?Number(m[1]):0;
        const bar=document.getElementById(syncProgId);
        if(bar){
          bar.querySelector('.sync-fill').style.width=pct+'%';
          bar.querySelector('.sync-pct').textContent=pct+'%';
          bar.querySelector('.card-progress-text span').textContent='📦 '+(m?m[2]:sp);
        }
      } catch(e){ /* 短暂掉线时保留进度，下一轮再查。 */ }
      if(_syncDone) return;
      // 超 10 分钟停止（首次同步大项目可能很久）
      if(Date.now() - _syncStart > 600000){
        delete window._syncPolling[name];
        toast('暂时无法确认同步结果，请稍后刷新查看','warning');
        return;
      }
      setTimeout(_pollOnce, 2000);
    };
    setTimeout(_pollOnce, 2000);
  }catch(e){
    delete window._syncPolling[name];
    toast('同步请求失败: ' + e.message,'error');
  }
}
// 打开分秒帧：桌面版在软件内开独立窗口（登录态持久、不跳浏览器）；
// 浏览器访问时仍走新标签页。项目传进去让后端把成片目录复制到剪贴板，
// 方便在分秒帧的上传对话框里直接 Ctrl+V 定位目录。
function openFenmiaozhenWindow(url, title, project){
  if(window.__IS_DESKTOP__){
    return fetch('/api/_self/fenmiaozhen', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({url: url, title: title || '分秒帧', project: project || ''})
    }).then(function(r){ return r.json(); });
  }
  window.open(url, '_blank');
  return Promise.resolve({ok: true, external: true});
}

async function openFenmiaozhen(name){
  // 桌面版：直接切到「分秒帧」板块并定位到该项目（板块内可再开独立窗口）
  if(window.__IS_DESKTOP__ && typeof fmOpenForProject === 'function'){
    try{ await fmOpenForProject(name); return; }catch(_){}
  }
  const enc = encodeURIComponent(name);
  const setBtn = (txt, disabled) => {
    const b = document.querySelector(`button[data-fm-proj="${CSS.escape(name)}"]`);
    if(b){ b.textContent = txt; b.disabled = disabled; }
  };
  setBtn('⏳ 读取中...', true);
  try {
    let d = await fetch(`/api/fenmiaozhen/link/${enc}`).then(r => r.json());
    if (d.ok && d.has_link) {
      const _r = await openFenmiaozhenWindow(d.url, '分秒帧 - ' + name, name);
      setBtn('🔗 分秒帧', false);
      if(_r && _r.ok){
        if(_r.path_copied) toast('✅ 已打开分秒帧，成片目录路径已复制（上传时可直接 Ctrl+V 粘贴）', 'success', 5000);
        else toast('✅ 已在软件内打开分秒帧', 'success');
      }else{
        window.open(d.url, '_blank');
        toast('已在浏览器打开分秒帧', 'info');
      }
      return;
    }
    const entered = prompt('🔗 请输入用于上传的分秒帧项目页地址：', 'https://app.mediatrack.cn/');
    if (!entered) { setBtn('🔗 分秒帧', false); return; }
    setBtn('⏳ 保存中...', true);
    const saved = await fetch(`/api/fenmiaozhen/link/${enc}`, {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({url: entered})
    }).then(r => r.json());
    if (saved.ok) {
      const _r2 = await openFenmiaozhenWindow(saved.url, '分秒帧 - ' + name, name);
      setBtn('🔗 分秒帧', false);
      if(_r2 && _r2.ok){
        if(_r2.path_copied) toast('✅ 链接已保存，成片目录路径已复制（上传时可直接 Ctrl+V 粘贴）', 'success', 5000);
        else toast('✅ 链接已保存，已在软件内打开分秒帧', 'success', 4000);
      }else{
        window.open(saved.url, '_blank');
        toast('✅ 链接已保存，已在浏览器打开', 'success', 4000);
      }
    } else {
      setBtn('🔗 分秒帧', false);
      toast('❌ 保存失败: ' + (saved.msg || ''), 'error');
    }
  } catch (e) {
    setBtn('🔗 分秒帧', false);
    toast('❌ 操作失败: ' + e.message, 'error');
  }
}

// 打开分集页并定位到指定项目
// 优化：直接传 name（避免目标项目不在列表时再发一次 episodes_plan 请求），
// 并先把 Tab 切过去让页面立即有反馈，再等数据回来填下拉。
async function openFenjiFor(name){
  // 告诉 switchTab 不要自己再发一次无参加载（否则两次串行请求 → 打开卡很久）
  window._fjSkipAutoLoadUntil = Date.now() + 4000;
  switchTab('fenji');
  try{
    await loadFenjiProjects(name);
    var sel = $('fjProject');
    if(sel){ sel.value = name; }
    readFromProject();
  }catch(e){
    if(typeof toast === 'function') toast('打开分集失败: ' + (e && e.message || e), 'error');
  } finally {
    window._fjSkipAutoLoadUntil = 0;
  }
}
let qaLocateSeq=0;
async function qaStartFor(name){
  const seq=++qaLocateSeq;
  switchTab('qa');
  const busy=()=>typeof qa2State!=='undefined' && (qa2State.running || qa2State.starting);
  if(busy()){toast('正在质检，已保留当前任务','info');return;}
  const scan=typeof qa2ScanSeq!=='undefined' ? qa2ScanSeq : null;
  // 调用后端获取项目目录（按本项目交付模板定位）
  try {
    var d = await api('GET', '/api/qa/project_dir?name=' + encodeURIComponent(name));
    if (seq!==qaLocateSeq || busy() || (scan!==null && qa2ScanSeq!==scan)) return;
    if (d && d.ok && d.project_path) {
      // 自动填入目录并触发扫描
      qa2SetDir(d.project_path,d.project_name||name);
      // 项目名称自动填
      if (d.project_name) $('qa2ProjectName').value = d.project_name;
      if (d.source === 'delivery') {
        toast('已定位到项目交付目录', 'success');
      }
    } else {
      toast(d && d.message ? d.message : '未找到项目目录，请手动选择', 'warning');
    }
  } catch(e) {
    if(seq===qaLocateSeq)toast('获取项目目录失败: ' + e.message, 'error');
  }
}
async function editFenmiaozhenLink(name){
  const enc = encodeURIComponent(name);
  try {
    const d = await fetch(`/api/fenmiaozhen/link/${enc}`).then(r => r.json());
    if (!d.ok) throw new Error(d.message || '无法读取上传地址');
    const curUrl = d.url || '';
    const entered = prompt('🔗 修改分秒帧上传项目页地址：', curUrl || 'https://app.mediatrack.cn/');
    if(!entered) return;
    const saved = await fetch(`/api/fenmiaozhen/link/${enc}`, {
      method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({url: entered})
    }).then(r => r.json());
    if(saved.ok){
      toast('上传地址已更新', 'success');
    } else {
      toast('❌ 保存失败: '+(saved.msg||''), 'error');
    }
  } catch(e){
    toast('❌ 操作失败: '+e.message, 'error');
  }
}

function updateLightLists(){
  // 刷新看板时保留分集页正在编辑的选择和带标签的选项。
  const selects=[$('fjProject'),$('qaProject')].filter(s=>s && !s.value);
  if(!selects.length)return;
  const opts='<option value="">— 选择项目 —</option>'+projects.map(p=>{
    const name=WB.escHtml(p.name);
    return `<option value="${name}">${name}</option>`;
  }).join('');
  for(const select of selects)select.innerHTML=opts;
}

/* ============ Project Detail Modal ============ */
